"""Design environment: the Redesign functor, MIND -> MIND (docs/design/M6.md §4.4).

A mind is its kernel applied to its genome. This module is parameterized by the
mind's kernel (`requires = kernel.design`: the `KernelDesign` interface is its
whole power, [S-5]) and lets the mind change its own genome: which environments it
has (from what the operator made available), bounded tunables, the action
encoding (codec) and its context organizer policy.

    show      the current genome, what can change, and the version history
    propose   type-check a change and dry-run it: compose the new environment
              set (without starting it), render a context with the new
              organizer, and report sizes, tools and cache effects
    commit    store the proposal as the next genome version; it applies at the
              next wake boundary (a failed application rolls back by itself)
    rollback  return to an earlier version (as a new version)

Because `design` is itself one of the genome's environments, the mind's power
to redesign itself is part of what it redesigns: Mind = Kernel(Genome(Mind)).
The kernel pins `design` (with time, user, self), so redesign stays reachable.
Commits are refused in wakes caused only by others (as for the computer), so a
partner's message cannot talk the mind into dismantling itself.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, Requirement, schema
from mindform.env.compose import CompositionError
from mindform.env.context import NEEDS_CONTEXT, ask_reorganize
from mindform.genome import CODECS, PINNED, Genome, GenomeError
from mindform.kernel import KernelDesign
from mindform.module import Module
from mindform.organizer import PolicyError
from mindform.perception import Trust

MAX_COMMITS_PER_DAY = 12
NATIVE_STRICT_TOOLS = 20  # beyond this, native tools are sent non-strict (see llm/anthropic.py)
CHARS_PER_TOKEN = 2.5  # rough, for mixed Chinese/English context


@dataclass
class Proposal:
    id: str
    genome: Genome
    organizer: str | None  # new organizer.toml text, or None to keep the current one
    report: str
    created: float


class DesignEnv(Env):
    name = "design"
    requires = (Requirement("kernel.design", 1), NEEDS_CONTEXT)  # context@1: a new design starts a fresh context

    def __init__(self) -> None:
        super().__init__()
        self._kernel: KernelDesign | None = None
        self.proposals: dict[str, Proposal] = {}
        self._n = 0
        self._commits: list[float] = []

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        super().bind(name, provider)
        if name == "kernel.design":
            self._kernel = provider  # type: ignore[assignment]

    @property
    def kernel(self) -> KernelDesign:
        if self._kernel is None:
            raise ActionError("the design environment is not bound to a mind's kernel")
        return self._kernel

    # ---- signature -----------------------------------------------------------------
    def actions(self) -> list[ActionSpec]:
        names = {"type": "array", "items": {"type": "string"}}
        return [
            ActionSpec(
                "show",
                "Show your current design (genome), what you may change, and its history.",
                schema({}),
                self._show,
            ),  # fmt: skip
            ActionSpec(
                "propose",
                "Propose a change to your design and dry-run it (nothing changes yet). Leave out what you keep. "
                "organizer: the complete new organizer.toml text, or empty to keep yours.",
                schema(
                    {
                        "add_envs": names,
                        "remove_envs": names,
                        "tunables": {
                            "type": "array",
                            "items": schema({"key": {"type": "string"}, "value": {"type": "number"}}),
                        },
                        "codec": {"type": "string", "enum": ["", *CODECS]},
                        "organizer": {"type": "string"},
                        "reason": {"type": "string"},
                    },
                    required=["reason"],
                ),
                self._propose,
            ),
            ActionSpec(
                "commit",
                "Adopt a proposal; it takes effect when you next wake.",
                schema({"proposal": {"type": "string"}}),
                self._commit,
            ),  # fmt: skip
            ActionSpec(
                "rollback",
                "Return to an earlier version of your design (as a new version).",
                schema({"version": {"type": "integer"}, "reason": {"type": "string"}}),
                self._rollback,
            ),
        ]

    def instructions(self) -> str:
        return (
            "You can redesign yourself. Your design (genome) is which environments you have (from those your "
            "owner made available), a few bounded tunables, how your actions are encoded (codec: 'native' tools "
            "or one 'meta' call tool), and your organizer policy. design__propose checks a change and dry-runs "
            "it; design__commit adopts it from your next wake; design__rollback returns to an earlier version. "
            f"{', '.join(PINNED)} are your kernel and always stay. Change yourself deliberately, one thing at a "
            "time, with a reason; your owner can see every version."
        )

    def observe(self) -> str | None:
        g = self.kernel.genome
        if not g.version and not self.proposals:
            return None
        open_ = f"; open proposals: {', '.join(self.proposals)}" if self.proposals else ""
        return f"Design version {g.version or 'initial'} (codec {g.codec}){open_}."

    # ---- helpers -----------------------------------------------------------------------
    def _kernel_lists(self) -> tuple[list[str], list[str]]:
        enabled, available = self.kernel.env_lists()
        return list(enabled), list(available)

    def _envs_now(self) -> list[str]:
        return [s.name for s in self.kernel.members() if s.kind == "env"]

    def _wake_allows_change(self) -> None:
        wake = self.ctx.current_wake() if self.ctx else None
        if wake is not None and not any(p.trust in (Trust.OWNER, Trust.SYSTEM) for p in wake.causes):
            raise ActionError(
                "refused: this wake was caused only by messages from others; you change your design only on your "
                "own initiative or with your owner"
            )

    def _dry_run(self, genome: Genome, organizer: str | None) -> str:
        """Compose (without starting) and render the proposed design; raises ActionError if it cannot work."""
        k = self.kernel
        try:
            dr = k.dry_run(genome, organizer)
        except GenomeError as exc:
            raise ActionError(f"type check failed: {exc}") from None
        except PolicyError as exc:
            raise ActionError(f"organizer rejected: {exc}") from None
        except CompositionError as exc:
            raise ActionError(f"the environments do not compose: {exc}") from None
        except (ValueError, OSError, KeyError) as exc:  # a member cannot be built, or has no functor
            raise ActionError(f"the design cannot be built: {exc}") from None
        genome = dr.genome
        (s0, s1), (t0, t1) = dr.stable_chars, dr.chars
        tools_now, tools_new = dr.actions
        lines = [
            f"environments: {', '.join(dr.envs)}"
            + (f" (adding {', '.join(dr.added)})" if dr.added else "")
            + (f" (removing {', '.join(dr.removed)})" if dr.removed else ""),
            f"actions: {tools_now} -> {tools_new}"
            + (
                " (above 20 native tools lose strict type-checking by the provider; the meta codec avoids that)"
                if genome.codec == "native" and tools_new > NATIVE_STRICT_TOOLS
                else ""
            ),  # fmt: skip
            f"context: ~{t0 / CHARS_PER_TOKEN:.0f} -> ~{t1 / CHARS_PER_TOKEN:.0f} tokens "
            f"(stable part ~{s0 / CHARS_PER_TOKEN:.0f} -> ~{s1 / CHARS_PER_TOKEN:.0f})",
        ]
        if genome.tunables:
            lines.append("tunables: " + ", ".join(f"{key} = {v}" for key, v in sorted(genome.tunables.items())))
        if genome.codec != k.genome.codec:
            lines.append(f"codec: {k.genome.codec} -> {genome.codec}")
        if dr.added or dr.removed or genome.codec != k.genome.codec:
            lines.append("cache: your cached context is rebuilt once after this change")
        if dr.unavailable:
            lines.append(f"not available in this run (will be skipped): {', '.join(dr.unavailable)}")
        if dr.policy is not None and dr.policy.warnings:
            lines.append("organizer warnings: " + "; ".join(dr.policy.warnings))
        return "\n".join(lines)

    # ---- actions ------------------------------------------------------------------------
    async def _show(self, args: dict[str, Any]) -> str:
        k = self.kernel
        g = k.genome
        enabled, available = self._kernel_lists()
        have = self._envs_now()
        addable = [e for e in [*enabled, *available] if e not in have]
        tunables = k.bounds()
        lines = [
            f"version: {g.version or 'initial (the operator design)'}; codec: {g.codec}",
            f"environments now: {', '.join(have)}",
            f"you may add: {', '.join(dict.fromkeys(addable)) or 'nothing'}; "
            f"you may remove: {', '.join(n for n in have if n not in PINNED) or 'nothing'}",
            "tunables: "
            + (
                "; ".join(
                    f"{key} = {g.tunables.get(key, t.default)} (range {t.minimum}..{t.maximum}; {t.description})"
                    for key, t in sorted(tunables.items())
                )
                or "none"
            ),
            "organizer: ontology file organizer.toml (read it with self__read)",
        ]
        history = []
        for v in k.genome_versions()[-8:]:
            old, _ = k.genome_version(v)
            history.append(f"v{v}: {old.reason or '-'}")
        if history:
            lines.append("history: " + " | ".join(history))
        return "\n".join(lines)

    async def _propose(self, args: dict[str, Any]) -> str:
        g = self.kernel.genome
        added = [*g.envs_added]
        removed = [*g.envs_removed]
        for e in args.get("add_envs") or []:
            if e in removed:
                removed.remove(e)
            elif e not in added:
                added.append(e)
        for e in args.get("remove_envs") or []:
            if e in added:
                added.remove(e)
            elif e not in removed:
                removed.append(e)
        tunables = dict(g.tunables)
        for item in args.get("tunables") or []:
            tunables[str(item["key"])] = item["value"]
        reason = str(args.get("reason") or "").strip()[:300]
        if not reason:
            raise ActionError("give a reason for the change")
        new = replace(
            g,
            envs_added=tuple(added),
            envs_removed=tuple(removed),
            tunables=tunables,
            codec=args.get("codec") or g.codec,
            reason=reason,
        )
        organizer = args.get("organizer") or None
        if new == replace(g, reason=reason) and organizer is None:
            raise ActionError("this proposal changes nothing")
        report = self._dry_run(new, organizer)
        self._n += 1
        pid = f"p{self._n}"
        self.proposals = {pid: Proposal(pid, new, organizer, report, time.time())}  # only the latest is kept
        return f"proposal {pid} passes the checks (nothing has changed yet):\n{report}\ncommit with design__commit"

    async def _commit(self, args: dict[str, Any]) -> str:
        self._wake_allows_change()
        prop = self.proposals.get(str(args.get("proposal", "")))
        if prop is None:
            raise ActionError(f"no open proposal {args.get('proposal')!r}; propose first")
        self._rate_limit()
        self._dry_run(prop.genome, prop.organizer)  # the world may have changed since the proposal
        saved = self.kernel.adopt_genome(prop.genome, prop.organizer)
        ask_reorganize(self, f"design version {saved.version}")
        self._commits.append(time.time())
        self.proposals.clear()
        return f"committed as design version {saved.version}; it takes effect when you next wake"

    def _rate_limit(self) -> None:
        now = time.time()
        self._commits = [t for t in self._commits if now - t < 86400]
        if len(self._commits) >= MAX_COMMITS_PER_DAY:
            raise ActionError(f"at most {MAX_COMMITS_PER_DAY} design changes a day; try again tomorrow")

    async def _rollback(self, args: dict[str, Any]) -> str:
        self._wake_allows_change()
        self._rate_limit()
        k = self.kernel
        try:
            old, organizer = k.genome_version(int(args.get("version", 0)))
        except GenomeError as exc:
            raise ActionError(str(exc)) from None
        reason = str(args.get("reason") or "").strip()[:300] or f"rollback to v{old.version}"
        self._dry_run(old, organizer)
        saved = k.adopt_genome(replace(old, reason=reason), organizer)
        ask_reorganize(self, f"design version {saved.version}")
        self._commits.append(time.time())
        self.proposals.clear()
        return f"design version {saved.version} = version {old.version}; it takes effect when you next wake"
