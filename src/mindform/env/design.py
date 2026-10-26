"""Design module: the Redesign functor, MIND -> MIND (docs/design/M6.md §4.4).

A mind is its kernel applied to its genome. This module is parameterized by the
mind it belongs to and lets the mind change its own genome: which modules it
has (from what the operator made available), bounded tunables, the action
encoding (codec) and its context organizer policy.

    show      the current genome, what can change, and the version history
    propose   type-check a change and dry-run it: compose the new module set
              (without starting it), render a context with the new
              organizer, and report sizes, tools and cache effects
    commit    store the proposal as the next genome version; it applies at the
              next wake boundary (a failed application rolls back by itself)
    rollback  return to an earlier version (as a new version)

Because `design` is itself one of the genome's modules, the mind's power
to redesign itself is part of what it redesigns: Mind = Kernel(Genome(Mind)).
The kernel pins `design` (with time, user, self), so redesign stays reachable.
Commits are refused in wakes caused only by others (as for the computer), so a
partner's message cannot talk the mind into dismantling itself. After a commit
or rollback it asks the kernel's context module (optional `context@1`) for a
reorganization, so the next wake starts from the new design.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from mindform.env.base import ActionError, ActionSpec, Module, allowed_in, schema
from mindform.env.compose import Composite, CompositionError
from mindform.env.context import NEEDS_CONTEXT, ask_reorganize
from mindform.genome import CODECS, KERNEL, PINNED, Genome, GenomeError
from mindform.llm.base import Tier
from mindform.organizer import Organizer, Policy, PolicyError, WakeInput, module_segment, parse_policy
from mindform.perception import Trust

if TYPE_CHECKING:
    from mindform.mind import Mind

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


class DesignEnv(Module):
    name = "design"
    requires = (NEEDS_CONTEXT,)

    def __init__(self, mind: Callable[[], Mind | None]) -> None:
        super().__init__()
        self._mind = mind
        self.proposals: dict[str, Proposal] = {}
        self._n = 0
        self._commits: list[float] = []

    @property
    def mind(self) -> Mind:
        m = self._mind()
        if m is None:
            raise ActionError("the design module is not connected to a mind")
        return m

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
                "add_envs / remove_envs: module names. "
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
            "You can redesign yourself. Your design (genome) is which modules you have (from those your "
            "owner made available), a few bounded tunables, how your actions are encoded (codec: 'native' tools "
            "or one 'meta' call tool), and your organizer policy. design__propose checks a change and dry-runs "
            "it; design__commit adopts it from your next wake; design__rollback returns to an earlier version. "
            f"{', '.join((*PINNED, *KERNEL))} are your kernel and always stay. Change yourself deliberately, one "
            "thing at a time, with a reason; your owner can see every version."
        )

    def observe(self) -> str | None:
        g = self.mind.genome
        if not g.version and not self.proposals:
            return None
        open_ = f"; open proposals: {', '.join(self.proposals)}" if self.proposals else ""
        return f"Design version {g.version or 'initial'} (codec {g.codec}){open_}."

    # ---- helpers -----------------------------------------------------------------------
    def _kernel_lists(self) -> tuple[list[str], list[str]]:
        mind = self.mind
        available = [e for e in mind.config.get("envs.available", []) if e not in mind.without]
        return mind.config.envs, available

    def _wake_allows_change(self) -> None:
        wake = self.ctx.current_wake() if self.ctx else None
        if wake is not None and not any(p.trust in (Trust.OWNER, Trust.SYSTEM) for p in wake.causes):
            raise ActionError(
                "refused: this wake was caused only by messages from others; you change your design only on your "
                "own initiative or with your owner"
            )

    def _dry_run(self, genome: Genome, organizer: str | None) -> str:
        """Compose (without starting) and render the proposed design; raises ActionError if it cannot work."""
        mind = self.mind
        enabled, available = self._kernel_lists()
        try:
            genome = genome.checked(enabled, available, mind.tunables())
        except GenomeError as exc:
            raise ActionError(f"type check failed: {exc}") from None
        policy = None
        if organizer is not None:
            try:
                policy = parse_policy(organizer)
            except PolicyError as exc:
                raise ActionError(f"organizer rejected: {exc}") from None
        target = mind.planned_envs(genome)
        current = {m.name: m for m in mind.env.modules}
        factory = mind.env_factory
        modules: list[Module] = []
        unavailable = []
        for name in target:
            if name in current:
                modules.append(current[name])
            elif factory is not None and name in factory.names:
                try:
                    built = factory(name)
                except (ValueError, OSError) as exc:
                    raise ActionError(f"module {name} cannot be built: {exc}") from None
                if built is None:
                    unavailable.append(name)
                else:
                    modules.append(built)
        keep_extra = [m for n, m in current.items() if factory is None or n not in factory.names]
        try:
            candidate = Composite([*modules, *keep_extra], bind=False)
        except CompositionError as exc:
            raise ActionError(f"the modules do not compose: {exc}") from None
        probe = WakeInput("dry-run", [])
        organizer = Organizer(mind.home.ontology, candidate, mind.history, mind.clock)
        segments = organizer.organize(probe, policy)
        now_segments = Organizer(mind.home.ontology, mind.env, mind.history, mind.clock).organize(probe)

        def size(segs) -> tuple[int, int]:
            stable = sum(len(s.content) for s in segs if s.tier == Tier.STABLE)
            return stable, sum(len(s.content) for s in segs)

        (s0, t0), (s1, t1) = size(now_segments), size(segments)
        tools_now, tools_new = len(mind.env.actions()), len(candidate.actions())
        names = [m.name for m in candidate.modules]  # as design__show lists them (with the kernel's own)
        added = [n for n in names if n not in current]
        removed = [n for n in current if n not in names]
        lines = [
            f"modules: {', '.join(names)}"
            + (f" (adding {', '.join(added)})" if added else "")
            + (f" (removing {', '.join(removed)})" if removed else ""),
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
            lines.append("tunables: " + ", ".join(f"{k} = {v}" for k, v in sorted(genome.tunables.items())))
        if genome.codec != mind.genome.codec:
            lines.append(f"codec: {mind.genome.codec} -> {genome.codec}")
        if added or removed or genome.codec != mind.genome.codec:
            lines.append("cache: your cached context is rebuilt once after this change")
        if unavailable:
            lines.append(f"not available in this run (will be skipped): {', '.join(unavailable)}")
        if policy is not None and policy.warnings:
            lines.append("organizer warnings: " + "; ".join(policy.warnings))
        elif policy is None and organizer.policy_problem:
            lines.append(f"organizer: {organizer.policy_problem}")
        effective = policy or organizer.last_policy
        if effective is not None:
            lines += _segment_problems(effective, candidate)
        return "\n".join(lines)

    # ---- actions ------------------------------------------------------------------------
    async def _show(self, args: dict[str, Any]) -> str:
        mind = self.mind
        g = mind.genome
        enabled, available = self._kernel_lists()
        have = [m.name for m in mind.env.modules]
        addable = [e for e in [*enabled, *available] if e not in have]
        tunables = mind.tunables()
        lines = [
            f"version: {g.version or 'initial (the operator design)'}; codec: {g.codec}",
            f"modules now: {', '.join(have)}",
            f"you may add: {', '.join(dict.fromkeys(addable)) or 'nothing'}; "
            f"you may remove: {', '.join(n for n in have if n not in PINNED and n not in KERNEL) or 'nothing'}",
            "tunables: "
            + (
                "; ".join(
                    f"{k} = {g.tunables.get(k, t.default)} (range {t.minimum}..{t.maximum}; {t.description})"
                    for k, t in sorted(tunables.items())
                )
                or "none"
            ),
            "organizer: ontology file organizer.toml (read it with self__read)",
        ]
        history = []
        for v in mind.genomes.versions()[-8:]:
            old, _ = mind.genomes.load(v)
            history.append(f"v{v}: {old.reason or '-'}")
        if history:
            lines.append("history: " + " | ".join(history))
        return "\n".join(lines)

    async def _propose(self, args: dict[str, Any]) -> str:
        mind = self.mind
        g = mind.genome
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
        saved = self.mind.adopt_genome(prop.genome, prop.organizer)
        self._commits.append(time.time())
        self.proposals.clear()
        ask_reorganize(self, f"design version {saved.version}")
        return f"committed as design version {saved.version}; it takes effect when you next wake"

    def _rate_limit(self) -> None:
        now = time.time()
        self._commits = [t for t in self._commits if now - t < 86400]
        if len(self._commits) >= MAX_COMMITS_PER_DAY:
            raise ActionError(f"at most {MAX_COMMITS_PER_DAY} design changes a day; try again tomorrow")

    async def _rollback(self, args: dict[str, Any]) -> str:
        self._wake_allows_change()
        self._rate_limit()
        mind = self.mind
        try:
            old, organizer = mind.genomes.load(int(args.get("version", 0)))
        except GenomeError as exc:
            raise ActionError(str(exc)) from None
        reason = str(args.get("reason") or "").strip()[:300] or f"rollback to v{old.version}"
        self._dry_run(old, organizer)
        saved = mind.adopt_genome(replace(old, reason=reason), organizer)
        self._commits.append(time.time())
        self.proposals.clear()
        ask_reorganize(self, f"design version {saved.version}")
        return f"design version {saved.version} = version {old.version}; it takes effect when you next wake"


def _segment_problems(policy: Policy, modules: Composite) -> list[str]:
    """Module segments (`module:<m>/<s>`) the policy places that this composition would leave out [O-9]."""
    out = []
    for spec in policy.segments:
        ms = module_segment(spec.source)
        if ms is None:
            continue
        module = modules.get(ms[0])
        decl = next((d for d in module.segments() if d.name == ms[1]), None) if module is not None else None
        if module is None:
            out.append(f"segment {spec.key}: module {ms[0]} is not in this design, so the segment is skipped")
        elif decl is None:
            out.append(f"segment {spec.key}: module {ms[0]} has no segment {ms[1]!r}; it would be left out")
        elif not allowed_in(decl.tier, spec.tier):
            out.append(
                f"segment {spec.key}: {ms[0]}/{ms[1]} is declared {decl.tier} and cannot be placed in the "
                f"{spec.tier} tier; it would be left out"
            )
    return out
