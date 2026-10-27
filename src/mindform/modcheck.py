"""`mindform module check <id | path>`: a module package checked level by level (design M11 §4, [S-11]).

1. manifest: the fields, semver, kind and id are valid (a builtin's manifest is generated), the id is free in
   the catalog, and the declared capabilities against what the operator allowed;
2. import: the entry imports, the class is a Module of the declared kind, and the functor is applied to inert
   arguments (a temporary mind home, no services): it builds an object and nothing else, by convention — the
   configuration keys it reads are recorded and compared with the manifest's `[config]`;
3. signature: the manifest's restatement equals the class's static signature;
4. composition: the functor next to the pinned kernel (time, user, self, design and the kernel members) checks
   statically — what each requirement binds to, which interfaces nobody provides — and composes at instance
   level (a dry run with the real kernel of a temporary mind, structural checks included, nothing started);
5. tests: the package's own `tests/` with pytest in a subprocess (only with `--tests`).

A failing level stops the check; the result is data (`check_package`) with a text form (`render_check`). Levels
2–5 execute the package's code (its import, its constructor, its tests) with this process's privileges. A package
that is already loaded from the very directory being checked is not a conflict at level 1 (the catalog's functor
of that origin is the package itself). `python -m mindform.modcheck <target> --json [--modules DIR] [--replacing
DIR]` runs the check in a fresh interpreter: the installer uses it so an upgrade is checked against its own code.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomli_w

from mindform.catalog import Args, Catalog, Functor, Services
from mindform.env.compose import Binds, Composite, CompositionError
from mindform.kernel import KERNEL_FUNCTOR
from mindform.module import Module, reserved_kind
from mindform.packages import (
    MANIFEST,
    Manifest,
    PackageError,
    allowed_of,
    entry_class,
    make_of,
    manifest_of,
    read_manifest,
    refused_capabilities,
    signature_mismatch,
)

__all__ = ["PINNED_PLAN", "CheckResult", "Level", "check_package", "main", "render_check"]

# the kernel a package is checked against: the pinned environments and the kernel members' default functors
PINNED_PLAN = {
    "kernel": "kernel",
    "time": "time",
    "user": "user",
    "self": "self",
    "design": "design",
    "organizer": "organizer",
    "codec": "native",
    "llm": "fake",
    "router": "router",
    "harness": "harness",
}
LEVELS = ("manifest", "import", "signature", "composition", "tests")
TESTS_TIMEOUT_S = 600


@dataclass(frozen=True)
class RecordingArgs(Args):
    """Inert arguments that record the configuration keys a functor reads."""

    touched: list[str] = field(default_factory=list, compare=False, hash=False)

    def get(self, key: str, default: Any = None) -> Any:
        if key not in self.touched:
            self.touched.append(key)
        return super().get(key, default)


@dataclass
class Level:
    level: int
    name: str
    ok: bool | None  # None: not run
    detail: str
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"level": self.level, "name": self.name, "ok": self.ok, "detail": self.detail, "notes": list(self.notes)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Level:
        return cls(int(d["level"]), str(d["name"]), d["ok"], str(d["detail"]), [str(n) for n in d.get("notes", [])])


@dataclass
class CheckResult:
    target: str
    id: str | None
    levels: list[Level]

    @property
    def ok(self) -> bool:
        return all(lv.ok is not False for lv in self.levels)

    def to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "id": self.id, "ok": self.ok, "levels": [lv.to_dict() for lv in self.levels]}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CheckResult:
        return cls(str(d["target"]), d.get("id"), [Level.from_dict(lv) for lv in d["levels"]])


def check_package(
    target: Path | str,
    *,
    catalog: Catalog,
    tests: bool = False,
    allow: tuple[str, ...] = (),
    registered: Mapping[str, str] | None = None,
) -> CheckResult:
    """Check a package directory, or a functor of `catalog` by id (a builtin's manifest is generated). `allow`
    grants capabilities beyond the package's `allowed.toml`. Level 1 takes an id for taken when `catalog` holds
    it or `registered` (id -> origin, e.g. `packages.registered_ids`: the manifests of a modules directory,
    nothing imported) lists it, unless its origin is the directory being checked."""
    package: Path | None = None
    functor: Functor | None = None
    if isinstance(target, Path) or (isinstance(target, str) and (os.sep in target or Path(target).is_dir())):
        package = Path(target)
    elif target in catalog:
        functor = catalog.get(target)
    else:
        return CheckResult(
            str(target), None, [Level(1, "manifest", False, f"no package directory and no functor named {target!r}")]
        )
    levels: list[Level] = []
    result = CheckResult(str(target), None, levels)
    try:
        manifest = _level_manifest(levels, package, functor, catalog, allow, registered or {})
        result.id = manifest.id
        cls, make, args, instance = _level_import(levels, manifest, package, functor)
        _level_signature(levels, manifest, cls)
        _level_composition(levels, manifest, cls, make, catalog)
        _level_tests(levels, package, tests)
    except _Stop:
        pass
    return result


class _Stop(Exception):
    """A level failed: the rest are not run."""


def _fail(levels: list[Level], level: int, detail: str, notes: list[str] | None = None) -> None:
    levels.append(Level(level, LEVELS[level - 1], False, detail, notes or []))
    raise _Stop


def _level_manifest(
    levels: list[Level],
    package: Path | None,
    functor: Functor | None,
    catalog: Catalog,
    allow: tuple[str, ...],
    registered: Mapping[str, str],
) -> Manifest:
    notes: list[str] = []
    if package is not None:
        try:
            manifest = read_manifest(package)
            allowed = tuple(sorted({*allowed_of(package), *allow}))
        except PackageError as exc:
            _fail(levels, 1, str(exc))
        where = catalog.get(manifest.id).origin if manifest.id in catalog else registered.get(manifest.id)
        if where is not None and not _same_origin(where, package):
            _fail(levels, 1, f"id {manifest.id!r} is already registered (from {where}): no shadowing",
                  [f"{MANIFEST}: id {manifest.id}, version {manifest.version}, kind {manifest.kind}"])  # fmt: skip
        if where is not None:
            notes.append(f"loaded in the catalog from this directory ({where}): checked as itself")
    else:
        assert functor is not None
        manifest = manifest_of(functor)
        allowed = tuple(sorted({*(functor.manifest or {}).get("allowed", []), *allow}))
        if functor.manifest is None:
            notes.append("a builtin functor: the manifest is generated from it (`mindform module manifest`)")
    declared = ", ".join(manifest.capabilities) or "none"
    refused = refused_capabilities(manifest, allowed)
    caps = f"capabilities declared: {declared}; allowed: {', '.join(allowed) or 'none'}"
    if refused:
        _fail(levels, 1, f"needs the capabilities {', '.join(refused)} the operator has not allowed ({caps})",
              [f"id {manifest.id}, version {manifest.version}, kind {manifest.kind}"])  # fmt: skip
    if manifest.out_of_process:
        notes.append("[host] out_of_process: runs under the module host (no requires, no alarms, no isolation in v1)")
    levels.append(
        Level(1, "manifest", True, f"id {manifest.id}, version {manifest.version}, kind {manifest.kind}; {caps}", notes)
    )
    return manifest


def _level_import(
    levels: list[Level], manifest: Manifest, package: Path | None, functor: Functor | None
) -> tuple[type[Module], Any, RecordingArgs, Module | None]:
    notes: list[str] = []
    try:
        if functor is not None:
            cls, make = functor.cls, functor.make
        else:
            cls = entry_class(manifest, package)
            make = make_of(manifest, cls, package)
    except PackageError as exc:
        _fail(levels, 2, str(exc))
    with tempfile.TemporaryDirectory(prefix="mindform-check-") as tmp:
        home = _temp_home(Path(tmp), manifest)
        from mindform.config import MindConfig

        args = RecordingArgs(_instance_name(manifest), MindConfig.load(home.config_path), home, Services(),
                             functor=manifest.id, plan=dict(PINNED_PLAN))  # fmt: skip
        try:
            instance = make(args)
        except Exception as exc:  # noqa: BLE001 - the reason is whatever the constructor raised
            _fail(
                levels,
                2,
                f"{_cls_name(cls)}: applying the functor to inert arguments raised {type(exc).__name__}: {exc}",
            )
    if instance is not None and not isinstance(instance, cls):
        _fail(levels, 2, f"the functor built a {_cls_name(type(instance))}, not the entry class {_cls_name(cls)}")
    if instance is not None and instance.kind != manifest.kind:
        _fail(levels, 2, f"the instance is a {instance.kind!r} module, the manifest says {manifest.kind!r}")
    read = sorted(args.touched)
    undeclared = [k for k in read if k not in manifest.config]
    if undeclared:
        notes.append(f"configuration keys read but not declared in [config]: {', '.join(undeclared)}")
    what = "yielded nothing (not available with no services)" if instance is None else f"built {_cls_name(cls)}"
    detail = f"{what} with inert arguments; configuration keys read: {', '.join(read) or 'none'}"
    notes.append("inertness (no network, process or file outside the state directory) is checked by convention only")
    levels.append(Level(2, "import", True, detail, notes))
    return cls, make, args, instance


def _level_signature(levels: list[Level], manifest: Manifest, cls: type[Module]) -> None:
    if (why := signature_mismatch(manifest, cls)) is not None:
        _fail(levels, 3, why)
    sig = cls.static_signature()
    req = ", ".join(f"{r.name}{'*' if r.many else '?' if r.optional else ''} v{r.version}" for r in sig.requires)
    prov = ", ".join(f"{i.name} v{i.version}" for i in sig.provides)
    levels.append(Level(3, "signature", True, f"({req}) -> ({prov}), as the manifest restates it"))


def _level_composition(levels: list[Level], manifest: Manifest, cls: type[Module], make: Any, catalog: Catalog) -> None:
    from mindform.report import check_plan

    name = _instance_name(manifest)
    functor = Functor(manifest.id, cls, make, kind=manifest.kind)
    plan: dict[str, Functor] = {}
    for inst, fid in PINNED_PLAN.items():
        if inst == name:
            continue
        plan[inst] = KERNEL_FUNCTOR if fid == "kernel" else catalog.get(fid)
    plan[name] = functor
    notes: list[str] = []
    requires, _ = functor.type()
    for r in requires:
        providers = sorted(
            i
            for i, f in plan.items()
            if i != name and any(p.name == r.name and p.version == r.version for p in f.type()[1])
        )
        shown = ", ".join(providers) if providers else "nobody provides it" + (" (optional)" if r.optional else "")
        notes.append(f"{r.name}{'*' if r.many else '?' if r.optional else ''} v{r.version} -> {shown}")
    static = check_plan(plan)
    if not static["ok"]:
        _fail(levels, 4, f"static check with the pinned kernel: {static['message']} ({static['error_kind']})", notes)
    order = static["order"]
    try:
        members = _dry_run(functor, name, catalog)
    except (CompositionError, ValueError, KeyError, OSError) as exc:
        _fail(levels, 4, f"instance-level dry run with the pinned kernel: {type(exc).__name__}: {exc}", notes)
    if members is None:
        notes.append("dry run: the functor yields nothing without services; the static check stands alone")
        levels.append(
            Level(4, "composition", True, f"composes with the pinned kernel; start order {', '.join(order)}", notes)
        )
        return
    detail = f"composes with the pinned kernel: {len(members)} members, start order {', '.join(order)}"
    levels.append(Level(4, "composition", True, detail, notes))


def _dry_run(functor: Functor, name: str, catalog: Catalog) -> list[str] | None:
    """Compose the functor's instance with the pinned kernel of a temporary mind (nothing started): the real
    kernel, the pinned environments and the kernel members, the instance replacing the member of its name.
    Returns the members' names in start order, or None if the functor yields nothing here."""
    from mindform.budget import Ledger
    from mindform.config import MindConfig
    from mindform.journal import Journal
    from mindform.mind import Mind

    with tempfile.TemporaryDirectory(prefix="mindform-check-") as tmp:
        root = Path(tmp)
        home = _temp_home(root, None)
        config = MindConfig.load(home.config_path)
        local = Catalog([*(f for f in catalog.functors() if f.id != functor.id), functor])
        mind = Mind(home, config, catalog=local, services=Services(), journal=Journal("check", root=root / "runs"),
                    ledger=Ledger(root / "ledger.jsonl", cap_usd=0.0), profile="test")  # fmt: skip
        instance = local.apply(
            functor.id, Args(name, config, home, Services(), functor=functor.id, plan=dict(PINNED_PLAN))
        )
        if instance is None:
            return None
        members = [m for m in mind.composition.modules if m.name != name]
        binds: Binds = {}
        candidate = Composite([*members, instance], bind=False, binds=binds)
        return [m.name for m in candidate.modules]


def _level_tests(levels: list[Level], package: Path | None, tests: bool) -> None:
    if not tests:
        levels.append(Level(5, "tests", None, "not run (--tests runs the package's own tests)"))
        return
    if package is None:
        levels.append(Level(5, "tests", True, "a registered functor has no package tests to run"))
        return
    package = package.resolve()
    tests_dir = package / "tests"
    if not tests_dir.is_dir():
        levels.append(Level(5, "tests", True, "the package has no tests/"))
        return
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(p for p in (str(package.resolve()), os.environ.get("PYTHONPATH")) if p),
    }
    try:
        run = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tests_dir)],
            cwd=package, env=env, capture_output=True, text=True, timeout=TESTS_TIMEOUT_S,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        _fail(levels, 5, f"pytest could not run: {exc}")
    summary = (run.stdout.strip().splitlines() or [""])[-1]
    if run.returncode == 5:
        levels.append(Level(5, "tests", True, f"no tests collected in {tests_dir}"))
    elif run.returncode != 0:
        tail = (run.stdout + run.stderr).strip().splitlines()[-20:]
        _fail(levels, 5, f"pytest exit {run.returncode}: {summary}", tail)
    else:
        levels.append(Level(5, "tests", True, summary))


# ---- helpers ------------------------------------------------------------------------------------------------
def _same_origin(origin: str, package: Path) -> bool:
    """Is a functor's origin (a path; never `builtin` or an entry point) the directory being checked?"""
    if origin == "builtin" or origin.startswith("entry_point:"):
        return False
    try:
        return Path(origin).resolve() == package.resolve()
    except OSError:
        return False


def _instance_name(manifest: Manifest) -> str:
    """Where the package's instance goes in the pinned plan: its id for an environment, the reserved name of its
    kind for a kernel member (it replaces the pinned one)."""
    if manifest.kind == "env":
        return manifest.id
    return next(n for n in PINNED_PLAN if reserved_kind(n) == manifest.kind)


def _temp_home(root: Path, manifest: Manifest | None) -> Any:
    """A temporary mind home with the pinned environments enabled (and the package's, for an environment)."""
    from mindform.ontology import birth
    from mindform.paths import prefab_dir

    prefabs = sorted(p.name for p in prefab_dir().iterdir() if (p / "ontology").is_dir())
    prefab = "sora" if "sora" in prefabs else prefabs[0]
    home = birth("check", prefab=prefab, owner="operator", root=root / "minds")
    import tomllib

    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    enabled = [n for n in PINNED_PLAN if n not in ("kernel", "organizer", "codec", "llm", "router", "harness")]
    if manifest is not None and manifest.kind == "env":
        enabled.append(manifest.id)
    data["envs"] = {"enabled": enabled}
    data.setdefault("llm", {})["profile"] = "test"
    data["llm"]["tools"] = "native"
    data.pop("social", None)
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    return home


def _cls_name(t: type) -> str:
    return f"{t.__module__}.{t.__qualname__}"


def render_check(result: CheckResult) -> str:
    lines = [f"{result.id or result.target}: {'ok' if result.ok else 'FAILED'}"]
    for lv in result.levels:
        mark = "ok  " if lv.ok else "skip" if lv.ok is None else "FAIL"
        lines.append(f"  {lv.level} {lv.name:<12} {mark}  {lv.detail}")
        for n in lv.notes:
            lines.append(f"      - {n}")
    return "\n".join(lines) + "\n"


# ---- the check in its own interpreter ------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    """`python -m mindform.modcheck <package dir> [--json] [--tests] [--allow CAP]... [--modules DIR] [--replacing
    DIR]`: the check of a package directory with nothing but the builtins imported. The id is checked against the
    manifests under the modules directory (default `var/modules`, `MINDFORM_MODULES`), the directory given with
    `--replacing` left out (the installer's: an upgrade is not shadowing). Exit 0 when the check passes."""
    ap = argparse.ArgumentParser(prog="python -m mindform.modcheck")
    ap.add_argument("target", help="a package directory (with module.toml)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--tests", action="store_true")
    ap.add_argument("--allow", action="append", metavar="CAP")
    ap.add_argument("--modules", metavar="DIR")
    ap.add_argument("--replacing", metavar="DIR")
    a = ap.parse_args(argv)
    from mindform.assembly import BUILTINS
    from mindform.packages import registered_ids

    modules = Path(a.modules) if a.modules else None
    registered = registered_ids(modules, skip=[Path(a.replacing)] if a.replacing else (), builtins=BUILTINS.ids())
    result = check_package(
        Path(a.target), catalog=Catalog(BUILTINS.functors()), tests=a.tests, allow=tuple(a.allow or []),
        registered=registered,
    )  # fmt: skip
    sys.stdout.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n" if a.json else render_check(result))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
