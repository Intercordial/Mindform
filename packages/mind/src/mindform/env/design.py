"""The design environment of R2: Redesign : Fn[Self, Env] (docs/design/R2.md §6, §7).

A mind is the fixed point of its definition, `def mind(me: Self) -> Mind`. This
environment is the one member bound to `me`: its whole power is the `mind v1`
interface (definition/interface.py). It takes a definition and gives one back:

    show      the definition in effect (and the one pending), the operator's design,
              what may change and within which bounds, the history
    propose   a whole new definition, or a short change (add / remove / tune / bind and
              a new organizer policy) turned into one; checked, dry-run, and returned
              in canonical form with what it would change
    trial     the proposal and the current design side by side on a few probe
              situations, on an isolated clone where nothing is executed
    commit    the proposal becomes the next version, in effect from the next wake
    rollback  an earlier version becomes the next version

Commits, rollbacks and trials are refused in wakes caused only by others ([G-3]);
the daily limits are kept by the kernel.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

from mindform.definition.edit import Edit, apply_edit
from mindform.definition.interface import MindSelf, Situation
from mindform.definition.runtime import Checked
from mindform.definition.store import blob_ref
from mindform.definition.syntax import DefinitionError
from mindform.env.base import ActionError, ActionSpec, Env, Requirement, schema
from mindform.env.compose import CompositionError
from mindform.env.context import NEEDS_CONTEXT, ask_reorganize
from mindform.module import Module
from mindform.organizer import PolicyError, parse_policy
from mindform.perception import Trust

CHARS_PER_TOKEN = 2.5  # rough, for mixed Chinese/English context
MAX_POLICY_CHARS = 32_000
MAX_SITUATIONS = 3
MAX_SITUATION_CHARS = 300


@dataclass
class Proposal:
    id: str
    source: str
    reason: str
    checked: Checked
    blobs: dict[str, str] = field(default_factory=dict)  # new organizer policies, written at commit
    by_others: bool = False  # proposed in a wake caused only by others: never committed or tried ([G-3])


class DesignEnv(Env):
    name = "design"
    requires = (Requirement("mind", 1), NEEDS_CONTEXT)  # me, and a new design starts a fresh context

    def __init__(self) -> None:
        super().__init__()
        self._mind: MindSelf | None = None
        self.proposals: dict[str, Proposal] = {}
        self._ids = itertools.count(1)

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        super().bind(name, provider)
        if name == "mind":
            self._mind = provider  # type: ignore[assignment]

    @property
    def me(self) -> MindSelf:
        if self._mind is None:
            raise ActionError("the design environment is not bound to a mind")
        return self._mind

    # ---- signature -------------------------------------------------------------------------
    def actions(self) -> list[ActionSpec]:
        names = {"type": "array", "items": {"type": "string"}}
        return [
            ActionSpec(
                "show",
                "Show your definition (the one in effect, and one pending), your operator's design, what you may "
                "change and within which bounds, and your history.",
                schema({}),
                self._show,
            ),
            ActionSpec(
                "propose",
                "Propose a new design and dry-run it (nothing changes yet). Either `definition`: a whole new "
                "program `def mind(me: Self) -> Mind: ...`; or a short change of your current one: `add` / "
                '`remove` environments by name, `tune` parameters ({"key": "time.active_every", "value": 2}), '
                '`bind` an instance\'s interface to a provider ({"key": "social.identity", "provider": "id2"}). '
                "`organizer`: the complete text of a new organizer policy (with either form).",
                schema(
                    {
                        "definition": {"type": "string"},
                        "add": names,
                        "remove": names,
                        "tune": {"type": "array", "items": schema({"key": {"type": "string"}, "value": {}})},
                        "bind": {
                            "type": "array",
                            "items": schema({"key": {"type": "string"}, "provider": {"type": "string"}}),
                        },
                        "organizer": {"type": "string"},
                        "reason": {"type": "string"},
                    },
                    required=["reason"],
                ),
                self._propose,
            ),
            ActionSpec(
                "trial",
                "Try a proposal before committing: it and your current design answer the same probe situations "
                "on an isolated copy of you; nothing is said or done. Situations (at most 3) are optional: "
                '[{"source": "owner" | "partner" | "heartbeat", "text": "..."}].',
                schema(
                    {
                        "proposal": {"type": "string"},
                        "situations": {
                            "type": "array",
                            "items": schema(
                                {
                                    "source": {"type": "string", "enum": ["owner", "partner", "heartbeat"]},
                                    "text": {"type": "string"},
                                },
                                required=["source"],
                            ),  # fmt: skip
                        },
                    },
                    required=["proposal"],
                ),
                self._trial,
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
            "You can redesign yourself. Your design is a small program, your definition: "
            "`def mind(me: Self) -> Mind`, where `me` is you, and you are its fixed point. It says which "
            "environments you have (from those your owner made available), their parameters, your organizer "
            "policy, your harness and your models, within your owner's bounds; it may define functors of its "
            "own. `operator(me)` is the design your owner gave you, and `extend(operator(me), add=[...], "
            "tune={...})` changes it. design.show shows it all; design.propose checks a change (whole or short) "
            "and dry-runs it; design.trial tries it on a copy of you; design.commit adopts it from your next "
            "wake; design.rollback returns to an earlier version. time, user, self and design always stay. "
            "Change yourself deliberately, one thing at a time, with a reason; your owner can see every version."
        )

    def observe(self) -> str | None:
        me = self.me
        try:
            d, pending = me.definition, me.pending
        except DefinitionError:
            return None
        if not d.version and pending is None and not self.proposals:
            return None
        parts = [f"Design version {d.version or 'initial'}"]
        if pending is not None:
            parts.append(f"v{pending.version} pending (from your next wake)")
        if self.proposals:
            parts.append(f"open proposal {', '.join(self.proposals)}")
        return "; ".join(parts) + "."

    # ---- helpers -----------------------------------------------------------------------------
    def _by_others(self) -> bool:
        wake = self.ctx.current_wake() if self.ctx else None
        return wake is not None and not any(p.trust in (Trust.OWNER, Trust.SYSTEM) for p in wake.causes)

    def _wake_allows_change(self, prop: Proposal | None = None) -> None:
        if prop is not None and prop.by_others:
            raise ActionError(
                f"refused: {prop.id} was proposed in a wake caused only by messages from others; propose it again "
                "on your own initiative or with your owner"
            )
        if self._by_others():
            raise ActionError(
                "refused: this wake was caused only by messages from others; you change your design only on your "
                "own initiative or with your owner"
            )

    def _latest(self) -> str:
        """The definition a short change builds on: the latest decision (pending, else in effect)."""
        me = self.me
        return (me.pending or me.definition).source

    def _checked(self, source: str, blobs: dict[str, str]) -> Checked:
        try:
            return self.me.check(source, blobs)
        except DefinitionError as exc:
            raise ActionError(f"refused: {exc}") from None
        except PolicyError as exc:
            raise ActionError(f"organizer policy rejected: {exc}") from None
        except CompositionError as exc:
            raise ActionError(f"the design does not compose: {exc}") from None
        except (ValueError, OSError, KeyError) as exc:  # a member cannot be built, or has no functor
            raise ActionError(f"the design cannot be built: {exc}") from None

    def _report(self, checked: Checked, blobs: dict[str, str]) -> str:
        try:
            r = self.me.dry_run(checked, blobs)
        except (CompositionError, ValueError, OSError, KeyError) as exc:
            raise ActionError(f"the dry run failed: {exc}") from None
        (s0, s1), (t0, t1) = r.stable_chars, r.chars
        lines = [f"environments: {', '.join(r.envs)}"]
        for label, items in (("adding", r.added), ("removing", r.removed), ("rebuilding", r.replaced)):
            if items:
                lines.append(f"{label}: {', '.join(items)}")
        if r.tuned:
            lines.append("tuned in place: " + "; ".join(r.tuned))
        lines.append(f"actions: {r.actions[0]} -> {r.actions[1]}")
        lines.append(
            f"context: ~{t0 / CHARS_PER_TOKEN:.0f} -> ~{t1 / CHARS_PER_TOKEN:.0f} tokens "
            f"(stable part ~{s0 / CHARS_PER_TOKEN:.0f} -> ~{s1 / CHARS_PER_TOKEN:.0f})"
        )
        if r.added or r.removed or r.replaced or s0 != s1:
            lines.append("cache: your cached context is rebuilt once after this change")
        lines += [f"note: {n}" for n in r.notes]
        return "\n".join(lines)

    def _proposal(self, args: dict[str, Any]) -> Proposal:
        pid = str(args.get("proposal", ""))
        prop = self.proposals.get(pid)
        if prop is None:
            raise ActionError(f"no open proposal {pid!r}; propose first")
        return prop

    # ---- actions ------------------------------------------------------------------------------
    async def _show(self, args: dict[str, Any]) -> str:
        me = self.me
        d, pending, b = me.definition, me.pending, me.bounds()
        members = d.checked.run.members
        envs = [n for n, m in members.items() if m.kind == "env"]
        addable = sorted(n for n in b.listed if n not in envs)
        removable = [n for n in envs if n not in b.pinned]
        head = f"version: {d.version or 'initial (your operator design)'}"
        lines = [head + (f"; reason: {d.reason}" if d.reason else "")]
        lines += ["your definition (in effect):", _indent(d.source)]
        if pending is not None:
            lines.append(f"pending, from your next wake (v{pending.version}: {pending.reason}):")
            lines.append(_indent(pending.source))
        lines += ["your operator's design, operator(me):", _indent(me.operator_source())]
        lines.append(f"you may add: {', '.join(addable) or 'nothing'}")
        lines.append(f"you may remove: {', '.join(removable) or 'nothing'}")
        lines.append("parameters: " + ("; ".join(_params(members, b)) or "none"))
        lines.append("models: " + "; ".join(f"{r}: {', '.join(sorted(ms))}" for r, ms in sorted(b.models.items())))
        if b.route_params:
            lines.append("route parameters (only lower): " + "; ".join(_route_params(b)))
        hist = me.design_history()[-8:]
        if hist:
            lines.append("history: " + " | ".join(f"v{v}: {r or '-'}" for v, r in hist))
        lines += [f"note: {n}" for n in d.checked.notes]
        return "\n".join(lines)

    async def _propose(self, args: dict[str, Any]) -> str:
        reason = str(args.get("reason") or "").strip()[:300]
        if not reason:
            raise ActionError("give a reason for the change")
        blobs: dict[str, str] = {}
        ref = None
        policy = args.get("organizer") or None
        if policy is not None:
            if len(policy) > MAX_POLICY_CHARS:
                raise ActionError(f"the organizer policy is too long (at most {MAX_POLICY_CHARS} characters)")
            try:
                parse_policy(policy)
            except PolicyError as exc:
                raise ActionError(f"organizer policy rejected: {exc}") from None
            ref = blob_ref(policy)
            blobs[ref] = policy
        source = args.get("definition") or None
        try:
            short = Edit(
                add=[(self._functor_of(str(n)), str(n)) for n in args.get("add") or []],
                remove=[str(n) for n in args.get("remove") or []],
                tune={str(t["key"]): t.get("value") for t in args.get("tune") or []},
                bind={str(x["key"]): str(x["provider"]) for x in args.get("bind") or []},
                organizer=ref,
            )
        except ValueError as exc:  # a name reserved for a kernel member, a malformed instance table entry
            raise ActionError(f"refused: {exc}") from None
        try:
            if source is not None:
                if not (short.empty() or (ref and Edit(organizer=ref).__dict__ == short.__dict__)):
                    raise ActionError("give either a whole definition or a short change, not both")
                source = apply_edit(source, Edit(organizer=ref)) if ref else source
            else:
                if short.empty():
                    raise ActionError("this proposal changes nothing (give a definition or a short change)")
                source = apply_edit(self._latest(), short)
        except DefinitionError as exc:
            raise ActionError(f"refused: {exc}") from None
        checked = self._checked(source, blobs)
        current = self.me.pending or self.me.definition
        if checked.plan.to_json() == current.checked.plan.to_json() and not blobs:
            raise ActionError("this proposal changes nothing")
        report = self._report(checked, blobs)
        pid = f"p{next(self._ids)}"
        self.proposals = {pid: Proposal(pid, checked.source, reason, checked, blobs, self._by_others())}  # the latest
        return (
            f"proposal {pid} passes the checks (nothing has changed yet):\ndefinition:\n{_indent(checked.source)}\n"
            f'{report}\ntry it with design.trial(proposal="{pid}"), or commit with design.commit(proposal="{pid}")'
        )

    def _functor_of(self, name: str) -> str:
        return self.me.bounds().instances.get(name, name)

    async def _trial(self, args: dict[str, Any]) -> str:
        prop = self._proposal(args)
        self._wake_allows_change(prop)
        situations = []
        for s in (args.get("situations") or [])[:MAX_SITUATIONS]:
            situations.append(Situation(str(s.get("source")), str(s.get("text") or "")[:MAX_SITUATION_CHARS]))
        if why := self.me.allow("trial"):
            raise ActionError(why)
        try:
            report = await self.me.trial(prop.checked, prop.blobs, situations)
        except (CompositionError, DefinitionError, PolicyError, ValueError, KeyError, OSError) as exc:
            raise ActionError(f"the trial could not be run: {exc}") from None
        lines = [f"trial of {prop.id} (nothing was said or done; cost ${report.cost_usd:.4f}):"]
        for row in report.rows:
            lines.append(f"- {row['situation']}")
            for side in ("now", "then"):
                r = row.get(side) or {}
                said = r.get("text") or "-"
                calls = ", ".join(r.get("calls") or []) or "none"
                lines.append(f"  {'current' if side == 'now' else 'proposed'}: says {said!r}; calls {calls}")
                if r.get("error"):
                    lines.append(f"    error: {r['error']}")
        lines += [f"note: {n}" for n in report.notes]
        return "\n".join(lines)

    async def _commit(self, args: dict[str, Any]) -> str:
        prop = self._proposal(args)
        self._wake_allows_change(prop)
        self._checked(prop.source, prop.blobs)  # the world may have changed since the proposal
        if why := self.me.allow("commit"):  # counted only once the commit can go through
            raise ActionError(why)
        n = self.me.adopt(prop.source, prop.reason, prop.blobs)
        ask_reorganize(self, f"design version {n}")
        self.proposals.clear()
        return f"committed as design version {n}; it takes effect when you next wake"

    async def _rollback(self, args: dict[str, Any]) -> str:
        self._wake_allows_change()
        me = self.me
        try:
            old = me.design_version(int(args.get("version", 0)))
        except DefinitionError as exc:
            raise ActionError(str(exc)) from None
        reason = str(args.get("reason") or "").strip()[:300] or f"rollback to v{old.version}"
        self._checked(old.source, {})
        if why := me.allow("commit"):
            raise ActionError(why)
        n = me.adopt(old.source, reason, {})
        ask_reorganize(self, f"design version {n}")
        self.proposals.clear()
        return f"design version {n} = version {old.version}; it takes effect when you next wake"


def _range(spec) -> str:
    if spec.choices:
        return "|".join(map(str, spec.choices))
    if spec.minimum is not None and spec.maximum is not None:
        return f"{spec.minimum:g}..{spec.maximum:g}"
    return "any"


def _params(members, b) -> list[str]:
    out = []
    for name, m in sorted(members.items()):
        if m.kind == "llm":
            continue
        for key, spec in sorted(b.params.get(m.functor, {}).items()):
            if key == "policy":
                continue
            now = m.args.get(key, spec.default)
            about = f"; {spec.description}" if spec.description else ""
            out.append(f"{name}.{key} = {now!r} ({_range(spec)}{about})")
    return out


def _route_params(b) -> list[str]:
    return [
        f"{r}: " + ", ".join(f"{k} ({_range(s)})" for k, s in specs.items())
        for r, specs in sorted(b.route_params.items())
    ]


def _indent(text: str) -> str:
    return "\n".join(f"  {line}" for line in text.splitlines())
