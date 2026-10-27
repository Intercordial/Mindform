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

import contextlib
import json
import logging
import os
import tempfile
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
STAGE_ERRORS = (DefinitionError, PolicyError, ValueError, KeyError, OSError)  # CompositionError is a ValueError


@dataclass
class Staged:
    """A stage of the design in this run: its definition and its member table."""

    definition: Definition
    table: dict[str, Args]
    binds: dict[tuple[str, str], str]


class Designer:
    def __init__(self, mind: Mind, *, read_only: bool = False) -> None:
        """`read_only` (reports): nothing is written — no operator policy file, migration or fallback version."""
        self.mind = mind
        self.read_only = read_only
        self.store = DefinitionStore(mind.home.ontology.root, functor_of=self._functor_of, read_only=read_only)
        self._space: DesignSpace | None = None
        self.notes: list[str] = []  # for the mind at its next wake boundary
        self.told: set[str] = set()  # this run's notes about a stage ([D-10]) already told to the mind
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
        """The operator's configuration changed: the bounds, the operator's design and the target stage follow.
        A target that is no longer a valid design under the new configuration falls back ([G-4]); the stage in
        effect is replaced only once the mind has applied the target at its wake boundary."""
        self._space = None
        t = self.target.definition
        try:
            self.target = self._composing(t.version, t.source, t.reason)
        except STAGE_ERRORS as exc:
            self.target = self._fall_back(t.version, exc, when="after your operator's change")

    # ---- stages --------------------------------------------------------------------------------------
    def _staged(self, version: int, source: str, reason: str, *, strict: bool = False, run=None) -> Staged:
        from types import MappingProxyType

        checked = self.space().check(source, strict=strict)
        if run is not None:
            checked = run(checked)
        table, binds = self.space().table(checked.run)
        members = checked.run.members
        envs = MappingProxyType({n: f for n, (f, _) in table.items() if n in members and members[n].kind == "env"})
        args = {
            n: self.mind._args(n, f, o, self.mind.config, envs if n in envs else None) for n, (f, o) in table.items()
        }
        return Staged(Definition(version, checked.source, reason, checked), args, binds)

    def _composing(self, version: int, source: str, reason: str) -> Staged:
        """A stored stage, checked leniently ([D-10]): members whose required provider this run or configuration
        lacks are left out with a note (with the members bound to them); its organizer policy must be readable;
        its plan must compose from the functors' types. Raises DefinitionError, PolicyError or CompositionError."""
        staged = self._staged(version, source, reason, run=self._prune)
        parse_policy(self.policy_text(staged.definition))
        Composite.check(self.mind._static_plan(staged.table), staged.binds)
        return staged

    def _prune(self, checked: Checked) -> Checked:
        """Leave out the members whose required interface no member provides (an implicit requirement: the
        operator withdrew the provider), repeatedly, each with a note."""
        from mindform.definition.bounds import PINNED

        m = self.mind
        run = checked.run
        members = dict(run.members)
        notes = list(checked.notes)
        given = {i.name for x in [m.kernel, *m._extra] for i in x.provides}
        while True:
            provided = set(given)
            for mem in members.values():
                if mem.functor in m.catalog:
                    provided |= {i.name for i in m.catalog.get(mem.functor).type()[1]}
            if m._routes is not None or any(x.kind == "llm" for x in members.values()):
                provided |= {"llm"}
            provided |= {"codec", "router"}  # added by the kernel
            gone = []
            for name, mem in members.items():
                if mem.kind != "env" or mem.functor not in m.catalog or name in PINNED:
                    continue
                req = m.catalog.get(mem.functor).type()[0]
                missing = [r.name for r in req if not r.optional and not r.many and r.name not in mem.binds
                           and r.name not in provided]  # fmt: skip
                if missing:
                    gone.append((name, missing))
            gone += [(n, [p]) for n, x in members.items() for p in x.binds.values() if p not in members
                     and p != "kernel" and n not in dict(gone)]  # fmt: skip
            if not gone:
                break
            for name, what in gone:
                members.pop(name, None)
                notes.append(f"{name} is skipped in this run: nothing provides {', '.join(what)}")
        if len(members) == len(run.members):
            return checked
        from dataclasses import replace as dc_replace

        return dc_replace(checked, run=dc_replace(run, members=members), notes=tuple(notes))

    def _version(self, n: int) -> tuple[str, str]:
        return self.store.source(n), str(self.store.meta(n).get("reason", ""))

    def _load_or_fall_back(self) -> Staged:
        """The current stored version, checked leniently ([D-10]). One that is no longer a valid design under
        the operator's configuration falls back to the latest version that is (the operator's design at last),
        adopted as a new version; the mind is told at its first wake boundary."""
        current = self.store.current()
        try:
            staged = self._composing(current, *self._version(current))
        except STAGE_ERRORS as exc:
            if not current:
                raise
            return self._fall_back(current, exc, when="at start")
        self.notes += [n for n in staged.definition.checked.notes if n not in self.told]
        self.told |= set(staged.definition.checked.notes)
        return staged

    def _fall_back(self, failed: int, why: Exception, *, when: str) -> Staged:
        log.error("%s: design v%d is no longer valid: %s", self.mind.name, failed, why)
        for v in [*reversed(self.store.versions()), 0]:
            if v == failed:
                continue
            try:
                source, _ = self._version(v)
                staged = self._composing(v, source, "")
            except STAGE_ERRORS:
                continue
            reason = f"automatic rollback: v{failed} is no longer valid under your operator's configuration"
            if self.read_only:  # a report: show what the mind would run, store nothing
                return staged
            n = self.store.save(source, reason, parent=v)
            self.mind.journal.event("design_fallback", failed=failed, back=v, error=str(why))
            self.notes.append(f"your design v{failed} could not be applied {when} ({why}); you are back on "
                              f"design v{v or 'initial'} (as v{n})")  # fmt: skip
            return self._composing(n, source, reason)
        raise why

    @property
    def pending(self) -> Definition | None:
        t, a = self.target.definition, self.applied.definition
        return t if t.version != a.version else None

    def history(self) -> list[tuple[int, str]]:
        return [(v, str(self.store.meta(v).get("reason", ""))) for v in self.store.versions()]

    def version(self, n: int) -> Definition:
        return self.stage(n).definition

    def stage(self, n: int) -> Staged:
        """A stored version (0: the operator's design) staged under this run's configuration, leniently ([D-10]):
        its definition, member table and explicit bindings, nothing instantiated (reports). Raises
        DefinitionError."""
        if n and n not in self.store.versions():
            have = ", ".join(map(str, self.store.versions())) or "none"
            raise DefinitionError(f"there is no design version {n} (versions: {have})")
        return self._staged(n, *self._version(n))

    def stage_notes(self) -> list[str]:
        """The target's notes about this run ([D-10]) not yet told to the mind."""
        new = [n for n in self.target.definition.checked.notes if n not in self.told]
        self.told |= set(new)
        return new

    # ---- the organizer policy ----------------------------------------------------------------------------
    def _ensure_operator_policy(self) -> None:
        """The operator's organizer policy (what `organizer()` without one uses), fixed at R2's first start: M6's
        baseline (what rolling back to 'initial' restored), else the mind's organizer.toml, else the default.
        A mind whose organizer.toml differs from its current design's policy then gets one more version, so the
        policy in force does not change."""
        path = self.store.dir / OPERATOR_POLICY
        if not path.exists() and not self.read_only:
            self.store.dir.mkdir(parents=True, exist_ok=True)
            old = self.store.dir / "v0.organizer.toml"
            mine = self.mind.home.ontology.root / ORGANIZER_PATH
            src = old if old.exists() else mine if mine.exists() else assets_dir() / "organizer.default.toml"
            path.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    def operator_policy(self) -> str:
        path = self.store.dir / OPERATOR_POLICY
        try:
            return path.read_text(encoding="utf-8")
        except OSError:  # removed by hand (or a report before the first start): the packaged default
            if not self.read_only:
                log.warning("%s: %s is missing; using the default organizer policy", self.mind.name, path)
            return (assets_dir() / "organizer.default.toml").read_text(encoding="utf-8")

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
        if self.read_only or marker.exists():
            return
        self.store.dir.mkdir(parents=True, exist_ok=True)
        marker.write_text("1\n", encoding="utf-8")
        mine = self.mind.home.ontology.root / ORGANIZER_PATH
        if not mine.is_file():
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
        self.target = self.applied = self._composing(n, source, "migrated: organizer policy")

    def mirror_policy(self) -> str | None:
        """organizer.toml shows the policy of the stage in effect (written at a wake boundary, never mid-wake).
        Returns a problem (the file could not be written) instead of raising."""
        if self.read_only:
            return None
        try:
            text = self.policy_text(self.applied.definition)
            path = self.mind.home.ontology.root / ORGANIZER_PATH
            if path.is_file() and path.read_text(encoding="utf-8") == text:
                return None
            self.store.dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".organizer.", dir=self.store.dir)  # not in the mind's file tree
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
            return None
        except (OSError, DefinitionError) as exc:
            log.error("%s: organizer.toml could not be written: %s", self.mind.name, exc)
            return f"your organizer policy could not be put in effect ({exc}); the previous one stays"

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
        # the clone renders like a dry run: the running members whose key is unchanged are read (never acted on:
        # a trial executes nothing), the others are built anew and not started; nothing is bound, so no running
        # member is rebound
        staged, members, _ = self._candidate(checked, fresh=False)
        clone = Composite([m.kernel, *m._extra, *members], bind=False, binds=staged.binds)
        backends = [self._background(staged), self._background(self.applied)]
        then = Side("then", Composite.view(clone.envs()), parse_policy(self.policy_text(staged.definition, blobs)),
                    backends[0])  # fmt: skip
        now = Side("now", m.env, parse_policy(self.policy_text(self.applied.definition)), backends[1])
        try:
            return await run_trial(
                now=now, then=then, situations=situations, ontology=m.home.ontology, history=m.history,
                clock=m.clock, journal=m.journal, ledger=m.ledger, mind=m.name,
                params=LLMParams(effort="low", max_tokens=2000),
            )  # fmt: skip
        finally:
            for be in backends:
                if not any(be is x for x in m._extra) and hasattr(be, "aclose"):
                    with contextlib.suppress(Exception):
                        await be.aclose()  # fresh clients of this trial only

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
        try:  # re-staged under the current configuration (the stage in effect may have been staged before it)
            self.target = self._composing(n, a.source, reason)
        except STAGE_ERRORS:
            self.target = replace(self.applied, definition=replace(a, version=n, reason=reason))
        return f"your design v{t.version} could not be applied ({why}); you are back on the previous design (v{n})"

    def allow(self, kind: str) -> str | None:
        """Count one `kind` (commit / trial) against its daily limit; or say why not now."""
        path = self.store.dir / LIMITS
        now = self.mind.clock.now()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        stamps = data.get(kind, [])
        # a stamp ahead of the clock (the clock was set back) counts from now: for one day at most
        recent = [min(t, now) for t in (stamps if isinstance(stamps, list) else []) if isinstance(t, int | float)
                  and now - min(t, now) < 86400]  # fmt: skip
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
