"""The mind's side of its own design (docs/design/R2.md §3–§7): what the kernel's `mind v1` interface serves.

The `Designer` belongs to a running mind. It keeps

- the stored versions (genome/: programs, blobs, the operator's organizer
  policy, the daily limits),
- the stage in effect (`applied`) and the latest decision (`target`, which is
  the pending stage when it differs),
- this run's design space (the catalog's types, the operator's bounds and
  design), rebuilt when the operator's configuration changes,

and turns a definition into what the mind composes: the member table with the
explicit bindings, the hot-plug key of each member, the organizer policy text.
It checks, dry-runs and tries proposals for the design environment, and adopts
them as new versions. Nothing here starts or stops a member: the mind applies a
new stage at its next wake boundary.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from mindform.definition.edit import Edit, apply_edit
from mindform.definition.interface import Definition, DesignReport, Situation, TrialReport
from mindform.definition.runtime import Checked, DesignSpace
from mindform.definition.store import INITIAL, DefinitionStore
from mindform.definition.syntax import DefinitionError
from mindform.env.base import Env
from mindform.env.compose import Composite
from mindform.llm.base import LLMParams, Tier
from mindform.ontology import ORGANIZER_PATH
from mindform.organizer import Organizer, PolicyError, WakeInput, parse_policy
from mindform.paths import assets_dir

if TYPE_CHECKING:
    from mindform.catalog import Args
    from mindform.mind import Mind
    from mindform.module import Module

log = logging.getLogger("mindform.design")

OPERATOR_POLICY = "operator.organizer.toml"  # in genome/: the operator's organizer policy (organizer() without one)
LIMITS = "limits.json"
MIGRATED = "r2"  # marker: the one-time migration of the organizer policy has run
DAILY = {"commit": 12, "trial": 6}
MAX_BLOB_CHARS = 32_000


@dataclass
class Staged:
    """A stage of the design in this run: its definition and its member table."""

    definition: Definition
    table: dict[str, Args]
    binds: dict[tuple[str, str], str]


class Designer:
    def __init__(self, mind: Mind) -> None:
        self.mind = mind
        self.store = DefinitionStore(mind.home.ontology.root, functor_of=self._functor_of)
        self._space: DesignSpace | None = None
        self.notes: list[str] = []  # for the mind at its first wake boundary
        self._ensure_operator_policy()
        self.target = self._load_or_fall_back()
        self.applied = self.target

    # ---- the design space of this run -----------------------------------------------------------------
    def _functor_of(self, name: str) -> str:
        from mindform.catalog import functor_of

        return functor_of(self.mind.config, name)[0]

    def space(self) -> DesignSpace:
        if self._space is None:
            m = self.mind
            self._space = DesignSpace(
                m.catalog,
                m.config,
                lambda name, functor, overrides: m._args(name, functor, overrides, m.config),
                [(i.name, i.version) for i in m.kernel.provides],
                profile=m.profile,
                unavailable=frozenset(),
                prebuilt_routes=m._routes,
            )
        return self._space

    def invalidate(self) -> None:
        """The operator's configuration changed: the bounds, the operator's design and the table follow."""
        self._space = None
        self.target = self._staged(self.target.definition.version, self.target.definition.source,
                                   self.target.definition.reason)  # fmt: skip
        if self.applied.definition.version == self.target.definition.version:
            self.applied = self.target

    # ---- stages --------------------------------------------------------------------------------------
    def _staged(self, version: int, source: str, reason: str, *, strict: bool = False) -> Staged:
        from types import MappingProxyType

        checked = self.space().check(source, strict=strict)
        table, binds = self.space().table(checked.run)
        members = checked.run.members
        envs = MappingProxyType({n: f for n, (f, _) in table.items() if n in members and members[n].kind == "env"})
        args = {
            n: self.mind._args(n, f, o, self.mind.config, envs if n in envs else None) for n, (f, o) in table.items()
        }
        return Staged(Definition(version, checked.source, reason, checked), args, binds)

    def _composing(self, version: int, source: str, reason: str) -> Staged:
        """A stored stage, checked leniently, whose plan also composes from the functors' types (an operator's
        change may leave a member without the provider it needs); raises CompositionError if not."""
        staged = self._staged(version, source, reason)
        Composite.check(self.mind._static_plan(staged.table), staged.binds)
        return staged

    def _version(self, n: int) -> tuple[str, str]:
        return self.store.source(n), str(self.store.meta(n).get("reason", ""))

    def _load_or_fall_back(self) -> Staged:
        """The current stored version, checked leniently ([D-10]). One that is no longer a valid design under
        the operator's configuration falls back to the latest version that is (the operator's design at last),
        adopted as a new version; the mind is told at its first wake boundary."""
        current = self.store.current()
        try:
            return self._composing(current, *self._version(current))
        except (DefinitionError, PolicyError, ValueError, KeyError) as exc:  # CompositionError is a ValueError
            if not current:
                raise
            failed, why = current, exc
        log.error("%s: design v%d is no longer valid: %s", self.mind.name, failed, why)
        for v in [*reversed(self.store.versions()), 0]:
            if v == failed:
                continue
            try:
                source, _ = self._version(v)
                self._composing(v, source, "")
            except (DefinitionError, PolicyError, ValueError, KeyError):
                continue
            reason = f"automatic rollback: v{failed} is no longer valid under your operator's configuration"
            n = self.store.save(source, reason, parent=v)
            self.mind.journal.event("design_fallback", failed=failed, back=v, error=str(why))
            self.notes.append(f"your design v{failed} could not be applied at start ({why}); you are back on "
                              f"design v{v or 'initial'} (as v{n})")  # fmt: skip
            return self._staged(n, source, reason)
        raise why

    @property
    def pending(self) -> Definition | None:
        t, a = self.target.definition, self.applied.definition
        return t if t.version != a.version else None

    def history(self) -> list[tuple[int, str]]:
        return [(v, str(self.store.meta(v).get("reason", ""))) for v in self.store.versions()]

    def version(self, n: int) -> Definition:
        if n and n not in self.store.versions():
            have = ", ".join(map(str, self.store.versions())) or "none"
            raise DefinitionError(f"there is no design version {n} (versions: {have})")
        return self._staged(n, *self._version(n)).definition

    # ---- the organizer policy ----------------------------------------------------------------------------
    def _ensure_operator_policy(self) -> None:
        """The operator's organizer policy (what `organizer()` without one uses), fixed at R2's first start: M6's
        baseline (what rolling back to 'initial' restored), else the mind's organizer.toml, else the default.
        A mind whose organizer.toml differs from its current design's policy then gets one more version, so the
        policy in force does not change."""
        path = self.store.dir / OPERATOR_POLICY
        if not path.exists():
            self.store.dir.mkdir(parents=True, exist_ok=True)
            old = self.store.dir / "v0.organizer.toml"
            mine = self.mind.home.ontology.root / ORGANIZER_PATH
            src = old if old.exists() else mine if mine.exists() else assets_dir() / "organizer.default.toml"
            path.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    def operator_policy(self) -> str:
        return (self.store.dir / OPERATOR_POLICY).read_text(encoding="utf-8")

    def policy_text(self, d: Definition, blobs: dict[str, str] | None = None) -> str:
        org = d.checked.run.members.get("organizer")
        ref = org.args.get("policy") if org is not None else None
        if not ref:
            return self.operator_policy()
        if blobs and ref in blobs:
            return blobs[ref]
        return self.store.blob(ref)

    def migrate_policy(self) -> None:
        """Once (R2's first start): keep the policy in force when organizer.toml says something else than the
        current design (edits made with self.write before R2, which old versions do not record)."""
        marker = self.store.dir / MIGRATED
        if marker.exists():
            return
        marker.write_text("1\n", encoding="utf-8")
        mine = self.mind.home.ontology.root / ORGANIZER_PATH
        if not mine.exists():
            return
        text = mine.read_text(encoding="utf-8")
        d = self.target.definition
        if text == self.policy_text(d):
            return
        try:
            parse_policy(text)
        except PolicyError:
            return  # a broken file: the design's policy replaces it at the next boundary
        ref = self.store.put_blob(text)
        source = apply_edit(d.source, Edit(organizer=ref))
        n = self.store.save(source, "migrated: organizer policy", parent=d.version)
        self.target = self.applied = self._staged(n, source, "migrated: organizer policy")

    def mirror_policy(self) -> None:
        """organizer.toml shows the policy of the stage in effect (written at a wake boundary, never mid-wake)."""
        text = self.policy_text(self.applied.definition)
        path = self.mind.home.ontology.root / ORGANIZER_PATH
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)

    # ---- checks, dry runs, trials -------------------------------------------------------------------------
    def check(self, source: str, blobs: dict[str, str] | None = None) -> Checked:
        """Strict: the program, the bounds, the organizer policy and the composition's types."""
        staged = self._staged(-1, source, "", strict=True)
        for ref, text in (blobs or {}).items():
            if len(text) > MAX_BLOB_CHARS:
                raise DefinitionError(f"blob {ref} is too large (at most {MAX_BLOB_CHARS} characters)")
        parse_policy(self.policy_text(staged.definition, blobs))  # PolicyError
        Composite.check(self.mind._static_plan(staged.table), staged.binds)  # CompositionError
        return staged.definition.checked

    def _candidate(self, checked: Checked, *, fresh: bool) -> tuple[Staged, list[Module], list[str]]:
        staged = self._staged(-1, checked.source, "")
        current = {m.name: m for m in self.mind.composition.modules}
        members: list[Module] = []
        unavailable: list[str] = []
        for name, a in staged.table.items():
            if not fresh and name in current and self.mind._applied.get(name) == self.mind._key(name, a, staged):
                members.append(current[name])
                continue
            built = self.mind.catalog.apply(a.functor, a)
            if built is None:
                unavailable.append(name)
            else:
                members.append(built)
        return staged, members, unavailable

    def dry_run(self, checked: Checked, blobs: dict[str, str] | None = None) -> DesignReport:
        m = self.mind
        staged, members, unavailable = self._candidate(checked, fresh=False)
        candidate = Composite([m.kernel, *m._extra, *members], bind=False, binds=staged.binds)
        probe = WakeInput("dry-run", [])
        policy_then = parse_policy(self.policy_text(staged.definition, blobs))
        then = Organizer(m.home.ontology, Composite.view(candidate.envs()), m.history, m.clock)
        now = Organizer(m.home.ontology, m.env, m.history, m.clock)
        segs_then, segs_now = then.organize(probe, policy_then, count=False), now.organize(probe, count=False)

        def size(segs: list[Any]) -> tuple[int, int]:
            stable = sum(len(s.content) for s in segs if s.tier == Tier.STABLE)
            return stable, sum(len(s.content) for s in segs)

        (s0, t0), (s1, t1) = size(segs_now), size(segs_then)
        current = {x.name: x for x in m.composition.modules}
        fixed = {m.kernel.name, *(x.name for x in m._extra)}
        envs = tuple(n for n, mem in staged.definition.checked.run.members.items() if mem.kind == "env")
        replaced = tuple(n for n, a in staged.table.items()
                         if n in current and m._applied.get(n) != m._key(n, a, staged))  # fmt: skip
        tuned = []
        for name, mem in staged.definition.checked.run.members.items():
            old = self.applied.definition.checked.run.members.get(name)
            for key in sorted(self.space().tunable(mem.functor)):
                a, b = (old.args.get(key) if old else None), mem.args.get(key)
                if a != b and key != "policy":
                    tuned.append(
                        f"{name}.{key} {a if a is not None else 'default'} -> {b if b is not None else 'default'}"
                    )
        notes = [*checked.notes, *(f"{n} is not available in this run (skipped)" for n in unavailable)]
        notes += [f"organizer: {w}" for w in policy_then.warnings]
        return DesignReport(
            envs=envs,
            added=tuple(n for n in envs if n not in current),
            removed=tuple(n for n, x in current.items() if isinstance(x, Env) and n not in envs and n not in fixed),
            replaced=tuple(n for n in replaced if n not in fixed and (n in envs or n in ("organizer", "harness"))),
            tuned=tuple(tuned),
            actions=(len(m.env.actions()), len(candidate.actions())),
            chars=(t0, t1),
            stable_chars=(s0, s1),
            notes=tuple(notes),
        )

    async def trial(self, checked: Checked, blobs: dict[str, str] | None, situations: list[Situation]) -> TrialReport:
        from mindform.trial import Side, run_trial

        m = self.mind
        staged, members, _ = self._candidate(checked, fresh=True)
        # fresh members only (and the pre-built ones that need nothing: backends): nothing running is rebound
        providers = [x for x in m._extra if not x.requires]
        clone = Composite([m.kernel, *providers, *members], binds=staged.binds)
        then = Side("then", Composite.view(clone.envs()), parse_policy(self.policy_text(staged.definition, blobs)),
                    self._background(staged))  # fmt: skip
        now = Side(
            "now", m.env, parse_policy(self.policy_text(self.applied.definition)), self._background(self.applied)
        )
        report = await run_trial(
            now=now, then=then, situations=situations, ontology=m.home.ontology, history=m.history, clock=m.clock,
            journal=m.journal, ledger=m.ledger, mind=m.name, params=LLMParams(effort="low", max_tokens=2000),
        )  # fmt: skip
        return report

    def _background(self, staged: Staged):
        """A fresh backend for a stage's background route (pre-built backends in tests are used as they are)."""
        m = self.mind
        name = staged.table["router"].overrides["routes"]["background"]
        prebuilt = next((x for x in m._extra if x.name == name and x.kind == "llm"), None)
        if prebuilt is not None:
            return prebuilt
        a = staged.table[name]
        return m.catalog.apply(a.functor, a)

    # ---- adoption and limits ---------------------------------------------------------------------------------
    def adopt(self, source: str, reason: str, blobs: dict[str, str] | None = None) -> int:
        for text in (blobs or {}).values():
            self.store.put_blob(text)
        n = self.store.save(source, reason, parent=self.target.definition.version)
        self.target = self._staged(n, source, reason)
        self.mind.journal.event("design", version=n, reason=reason)
        return n

    def revert(self, why: str) -> str | None:
        """A stage that could not be applied falls back to the one in effect (as a new version)."""
        t, a = self.target.definition, self.applied.definition
        if t.version == a.version:
            return None
        reason = f"automatic rollback: v{t.version} could not be applied"
        n = self.store.save(a.source, reason, parent=t.version)
        self.target = self.applied = replace(self.applied, definition=replace(a, version=n, reason=reason))
        return f"your design v{t.version} could not be applied ({why}); you are back on the previous design (v{n})"

    def allow(self, kind: str) -> str | None:
        """Count one `kind` (commit / trial) against its daily limit; or say why not now."""
        path = self.store.dir / LIMITS
        now = self.mind.clock.now()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            data = {}
        recent = [t for t in data.get(kind, []) if isinstance(t, int | float) and now - t < 86400]
        if len(recent) >= DAILY[kind]:
            return f"at most {DAILY[kind]} {kind}s a day; try again tomorrow"
        data[kind] = [*recent, now]
        self.store.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        tmp.replace(path)
        return None

    def initial_source(self) -> str:
        return INITIAL
