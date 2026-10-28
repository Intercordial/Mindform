"""Module packages: the manifest (`module.toml`), loading a package into the catalog, and `module check`.

A package is a directory with a manifest, a Python package the manifest's `entry` points into, and optionally
its own `tests/` (design M11 §2). The manifest declares the functor (id, version, kind, entry, make), what it
reads (config keys, house services), the capabilities it needs, how it is hosted, and a restatement of the
result class's static signature, so a tool can read a package's type without importing Python. Loading a
package (§3) reads and validates the manifest, imports the entry, checks that the class is a `Module` of the
declared kind and that the restated signature equals `cls.static_signature()`, applies the operator's
capability policy (`allowed.toml` next to the package: `needs ⊆ allowed`, §4) and yields a `Functor` with its
origin and manifest. Each result is a `LoadReport`; one package's failure never affects another. A package
hosted out of process (`[host] out_of_process = true`, §6) is not imported here: its functor's class is a
`RemoteEnv` subclass carrying the manifest's restated signature, and the module host checks the restatement
against the real class in the child.

The Python package a manifest's `entry` names is imported from the package directory under its own namespace,
`mindform_modules.<dir>.<package>` (`import_entry`): two module packages may bundle Python packages of the same
name and each gets its own code; a package imports itself relatively (`from . import x`). An entry whose package
is not in the directory (a manifest written from a builtin, `mindform.env.board:BoardEnv`) is imported from the
environment as is. Nothing is added to `sys.path`.

Loading executes the package's import with the house's privileges: `allowed.toml` is a review record, not a
sandbox. Capabilities are declared and reviewed only: an in-process module cannot be confined, so the policy
decides whether a package is registered, and the report shows what each one declared (a known limitation of M11).
"""

from __future__ import annotations

import importlib
import importlib.metadata
import re
import sys
import tomllib
import types
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import tomli_w

from mindform.catalog import Args, Catalog, Functor
from mindform.module import Interface, Module, Requirement, check_name, reserved_kind

if TYPE_CHECKING:
    from importlib.metadata import EntryPoint

__all__ = [
    "CAPABILITIES",
    "CONFIG_TYPES",
    "ENTRY_POINT_GROUP",
    "KINDS",
    "MANIFEST",
    "SERVICE_NAMES",
    "HOST_TRUST",
    "LoadReport",
    "Manifest",
    "PackageError",
    "allowed_of",
    "load_package",
    "load_packages",
    "manifest_of",
    "module_entry_points",
    "package_dirs",
    "parse_manifest",
    "registered_ids",
    "remote_functor",
]

MANIFEST = "module.toml"
ALLOWED = "allowed.toml"
ENTRY_POINT_GROUP = "mindform.modules"
KINDS = ("env", "organizer", "codec", "llm", "router", "harness")  # a package never provides the kernel
CAPABILITIES = ("network", "subprocess", "docker", "files")  # files: outside the instance's state directory
SERVICE_NAMES = ("frontends", "heartbeat", "relay", "xirang")  # the house services (`catalog.Services`)
CONFIG_TYPES = ("string", "integer", "float", "boolean", "list", "table", "any")
HOST_TRUST = ("system", "known", "stranger", "suspicious")  # what an out-of-process module may emit; never owner
HOST_KEYS = ("out_of_process", "trust", "timeout_s", "budget_reset_s")
HOST_SECONDS = ("timeout_s", "budget_reset_s")  # the host's timing settings, positive seconds (env/remote.py)
NAMESPACE = "mindform_modules"  # a module package's Python packages import as mindform_modules.<dir>.<package>
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
IMPORT_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$"
)
TOP_KEYS = ("id", "version", "kind", "entry", "make", "description", "author", "licence")
TABLES = ("config", "services", "capabilities", "host", "signature")


class PackageError(ValueError):
    """A manifest that does not validate, a package that does not load, or a class that does not match it."""


@dataclass(frozen=True)
class Manifest:
    """`module.toml`, validated. `to_dict()` / `to_toml()` are deterministic (sorted, nothing volatile)."""

    id: str
    version: str
    kind: str
    entry: str
    make: str | None = None
    description: str = ""
    author: str = ""
    licence: str = ""
    config: dict[str, dict[str, Any]] = field(default_factory=dict)  # key -> {type, default?, description?}
    services: tuple[str, ...] = ()  # `[services] needs`
    capabilities: tuple[str, ...] = ()  # `[capabilities] needs`
    out_of_process: bool = False  # `[host] out_of_process`
    trust: str = "system"  # `[host] trust`: the ceiling of the trust its perceptions carry (out of process)
    timeout_s: float | None = None  # `[host] timeout_s`: how long the mind waits for the child's reply (default 60)
    budget_reset_s: float | None = None  # `[host] budget_reset_s`: uptime after which the restart budget is whole
    provides: tuple[Interface, ...] = ()  # `[signature]` restated: name and version only (no protocol)
    requires: tuple[Requirement, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "kind": self.kind,
            "entry": self.entry,
            "make": self.make,
            "description": self.description,
            "author": self.author,
            "licence": self.licence,
            "config": {k: dict(sorted(v.items())) for k, v in sorted(self.config.items())},
            "services": list(self.services),
            "capabilities": list(self.capabilities),
            "host": {"out_of_process": self.out_of_process, "trust": self.trust, **self.host_settings()},
            "signature": {
                "provides": [{"name": i.name, "version": i.version} for i in self.provides],
                "requires": [r.to_dict() for r in self.requires],
            },
        }

    def host_settings(self) -> dict[str, float]:
        """The `[host]` timing settings that were given (the defaults live in `env/remote.py`)."""
        given = {"timeout_s": self.timeout_s, "budget_reset_s": self.budget_reset_s}
        return {k: v for k, v in given.items() if v is not None}

    def to_toml(self) -> str:
        return tomli_w.dumps(toml_form(self.to_dict()))

    def static_type(self) -> tuple[tuple[Requirement, ...], tuple[Interface, ...]]:
        return self.requires, self.provides


def toml_form(d: dict[str, Any]) -> dict[str, Any]:
    """A `Manifest.to_dict()` (or a functor's `manifest`) as the tables of `module.toml`."""
    top = {k: d[k] for k in TOP_KEYS if d.get(k) is not None}
    return {
        **top,
        "config": d.get("config", {}),
        "services": {"needs": list(d.get("services", []))},
        "capabilities": {"needs": list(d.get("capabilities", []))},
        "host": {"out_of_process": False, "trust": "system", **dict(d.get("host", {}))},
        "signature": d["signature"],
    }


# ---- parsing and validation --------------------------------------------------------------------------------
def parse_manifest(text: str) -> Manifest:
    """A manifest from its TOML text; raises PackageError naming the first key that is wrong."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PackageError(f"{MANIFEST}: not valid TOML: {exc}") from None
    return manifest_from_dict(data)


def manifest_from_dict(data: dict[str, Any]) -> Manifest:
    unknown = sorted(set(data) - set(TOP_KEYS) - set(TABLES))
    if unknown:
        raise PackageError(f"{MANIFEST}: unknown keys {', '.join(unknown)}")
    for key in ("id", "version", "kind", "entry"):
        if key not in data:
            raise PackageError(f"{MANIFEST}: missing {key!r}")
    for key in TOP_KEYS:
        if key in data and not isinstance(data[key], str):
            raise PackageError(f"{MANIFEST}: {key} must be a string")
    for key in TABLES:
        if key in data and not isinstance(data[key], dict):
            raise PackageError(f"{MANIFEST}: [{key}] must be a table")
    pid = data["id"]
    try:
        check_name("functor", pid)
    except ValueError as exc:
        raise PackageError(f"{MANIFEST}: id: {exc}") from None
    if (kind := reserved_kind(pid)) is not None:
        raise PackageError(f"{MANIFEST}: id {pid!r} is reserved for the mind's {kind} member")
    if not SEMVER_RE.match(data["version"]):
        raise PackageError(f"{MANIFEST}: version {data['version']!r} is not a semantic version (e.g. 0.1.0)")
    if data["kind"] not in KINDS:
        raise PackageError(f"{MANIFEST}: kind {data['kind']!r} is not one of {', '.join(KINDS)}")
    for key in ("entry", "make"):
        if key in data and not IMPORT_RE.match(data[key]):
            raise PackageError(f"{MANIFEST}: {key} {data[key]!r} is not 'package.module:attribute'")
    config = _config_table(data.get("config", {}))
    services = _needs(data.get("services", {}), "services", SERVICE_NAMES)
    capabilities = _needs(data.get("capabilities", {}), "capabilities", CAPABILITIES)
    host = data.get("host", {})
    if set(host) - set(HOST_KEYS):
        raise PackageError(f"{MANIFEST}: [host]: unknown keys {', '.join(sorted(set(host) - set(HOST_KEYS)))}")
    oop = host.get("out_of_process", False)
    if not isinstance(oop, bool):
        raise PackageError(f"{MANIFEST}: [host] out_of_process must be true or false")
    trust = host.get("trust", "system")
    if trust not in HOST_TRUST:
        raise PackageError(f"{MANIFEST}: [host] trust {trust!r} is not one of {', '.join(HOST_TRUST)} (never owner)")
    seconds: dict[str, float | None] = {}
    for key in HOST_SECONDS:
        v = host.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int | float) or v <= 0):
            raise PackageError(f"{MANIFEST}: [host] {key} must be a positive number of seconds")
        seconds[key] = None if v is None else float(v)
    if "signature" not in data:
        raise PackageError(
            f"{MANIFEST}: missing [signature] (provides / requires; `mindform module manifest` writes it)"
        )
    provides, requires = _signature_table(data["signature"])
    if data["kind"] == "env" and not any(i.name == "env" and i.version == 1 for i in provides):
        raise PackageError(
            f"{MANIFEST}: [signature] an env package provides env v1 (every Env does, by its base class)"
        )
    return Manifest(
        id=pid,
        version=data["version"],
        kind=data["kind"],
        entry=data["entry"],
        make=data.get("make"),
        description=data.get("description", ""),
        author=data.get("author", ""),
        licence=data.get("licence", ""),
        config=config,
        services=services,
        capabilities=capabilities,
        out_of_process=oop,
        trust=trust,
        timeout_s=seconds["timeout_s"],
        budget_reset_s=seconds["budget_reset_s"],
        provides=provides,
        requires=requires,
    )


def _config_table(table: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key, spec in table.items():
        if not isinstance(spec, dict) or "type" not in spec:
            raise PackageError(f"{MANIFEST}: [config] {key}: expected a table with a 'type' (and default, description)")
        if spec["type"] not in CONFIG_TYPES:
            raise PackageError(
                f"{MANIFEST}: [config] {key}.type {spec['type']!r} is not one of {', '.join(CONFIG_TYPES)}"
            )
        if extra := sorted(set(spec) - {"type", "default", "description"}):
            raise PackageError(f"{MANIFEST}: [config] {key}: unknown keys {', '.join(extra)}")
        if "description" in spec and not isinstance(spec["description"], str):
            raise PackageError(f"{MANIFEST}: [config] {key}.description must be a string")
        out[key] = dict(spec)
    return out


def _needs(table: dict[str, Any], name: str, known: tuple[str, ...]) -> tuple[str, ...]:
    if set(table) - {"needs"}:
        raise PackageError(f"{MANIFEST}: [{name}]: unknown keys {', '.join(sorted(set(table) - {'needs'}))}")
    needs = table.get("needs", [])
    if not isinstance(needs, list) or not all(isinstance(n, str) for n in needs):
        raise PackageError(f"{MANIFEST}: [{name}] needs must be a list of names")
    for n in needs:
        if n not in known:
            raise PackageError(f"{MANIFEST}: [{name}] needs: unknown {n!r} (known: {', '.join(known)})")
    return tuple(sorted(set(needs)))


def _signature_table(table: dict[str, Any]) -> tuple[tuple[Interface, ...], tuple[Requirement, ...]]:
    if set(table) - {"provides", "requires"}:
        raise PackageError(
            f"{MANIFEST}: [signature]: unknown keys {', '.join(sorted(set(table) - {'provides', 'requires'}))}"
        )
    provides: list[Interface] = []
    for i in _entries(table.get("provides", []), "provides"):
        if set(i) - {"name", "version"}:
            raise PackageError(
                f"{MANIFEST}: [signature] provides: unknown keys {', '.join(sorted(set(i) - {'name', 'version'}))}"
            )
        provides.append(Interface(_iface_name(i, "provides"), _version(i, "provides")))
    requires: list[Requirement] = []
    for r in _entries(table.get("requires", []), "requires"):
        if extra := sorted(set(r) - {"name", "version", "optional", "many"}):
            raise PackageError(f"{MANIFEST}: [signature] requires: unknown keys {', '.join(extra)}")
        for flag in ("optional", "many"):
            if not isinstance(r.get(flag, False), bool):
                raise PackageError(f"{MANIFEST}: [signature] requires {r.get('name')!r}: {flag} must be true or false")
        requires.append(
            Requirement(
                _iface_name(r, "requires"), _version(r, "requires"), r.get("optional", False), r.get("many", False)
            )
        )
    return tuple(provides), tuple(requires)


def _entries(value: Any, key: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(e, dict) for e in value):
        raise PackageError(f"{MANIFEST}: [signature] {key} must be a list of tables {{ name, version }}")
    return value


def _iface_name(entry: dict[str, Any], key: str) -> str:
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        raise PackageError(f"{MANIFEST}: [signature] {key}: every entry needs a name")
    return name


def _version(entry: dict[str, Any], key: str) -> int:
    v = entry.get("version", 1)
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise PackageError(f"{MANIFEST}: [signature] {key} {entry.get('name')!r}: version must be a whole number")
    return v


# ---- the policy ---------------------------------------------------------------------------------------------
def allowed_of(package: Path) -> tuple[str, ...]:
    """The capabilities the operator allowed this package (`allowed.toml`: `allowed = [...]`); none without it."""
    path = package / ALLOWED
    if not path.exists():
        return ()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise PackageError(f"{ALLOWED}: {exc}") from None
    allowed = data.get("allowed", [])
    if not isinstance(allowed, list) or not all(isinstance(a, str) for a in allowed):
        raise PackageError(f"{ALLOWED}: allowed must be a list of capability names")
    for a in allowed:
        if a not in CAPABILITIES:
            raise PackageError(f"{ALLOWED}: unknown capability {a!r} (known: {', '.join(CAPABILITIES)})")
    return tuple(sorted(set(allowed)))


def write_allowed(package: Path, allowed: Iterable[str]) -> None:
    (package / ALLOWED).write_text(tomli_w.dumps({"allowed": sorted(set(allowed))}), encoding="utf-8")


def refused_capabilities(manifest: Manifest, allowed: Iterable[str]) -> tuple[str, ...]:
    """The capabilities the package needs beyond what the operator allowed (empty: the policy lets it in)."""
    return tuple(c for c in manifest.capabilities if c not in set(allowed))


# ---- loading ------------------------------------------------------------------------------------------------
def read_manifest(package: Path) -> Manifest:
    path = package / MANIFEST
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PackageError(f"{path}: {exc.strerror or exc}") from None
    return parse_manifest(text)


def import_entry(ref: str, package: Path | None = None) -> Any:
    """`package.module:attribute`: the Python package bundled in `package`, imported under the module package's
    own namespace (`mindform_modules.<dir>.<package.module>`, so same-named packages of different module packages
    never share code), or, when the directory holds no such package, whatever is importable (a builtin's class).
    Whatever the import raises, `SystemExit` included, is a PackageError; only KeyboardInterrupt passes."""
    module_name, _, attr = ref.partition(":")
    top = module_name.split(".")[0]
    target = module_name
    if package is not None and ((package / top / "__init__.py").is_file() or (package / f"{top}.py").is_file()):
        target = f"{_namespace(package)}.{module_name}"
    try:
        module = importlib.import_module(target)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: BLE001 - whatever the import raised (a sys.exit() too) is the reason
        raise PackageError(f"cannot import {module_name!r}: {type(exc).__name__}: {exc}") from None
    obj: Any = module
    for part in attr.split("."):
        try:
            obj = getattr(obj, part)
        except AttributeError:
            raise PackageError(f"{module_name!r} has no attribute {attr!r}") from None
    return obj


def _namespace(package: Path) -> str:
    """`mindform_modules.<dir name>`: a package module whose `__path__` is the package directory, so the Python
    packages in it import under that prefix. A namespace that pointed at another directory (the same directory
    name elsewhere) is dropped with its submodules first; the classes built from it keep their modules."""
    root = package.resolve()
    parent = sys.modules.get(NAMESPACE)
    if parent is None:
        parent = types.ModuleType(NAMESPACE, "The Python packages of the loaded module packages (packages.py).")
        parent.__path__ = []  # type: ignore[attr-defined]
        sys.modules[NAMESPACE] = parent
    slot = re.sub(r"[^0-9A-Za-z_]", "_", root.name)
    name = f"{NAMESPACE}.{slot}"
    ns = sys.modules.get(name)
    if ns is not None and list(getattr(ns, "__path__", [])) != [str(root)]:
        for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
            del sys.modules[key]
        ns = None
    if ns is None:
        ns = types.ModuleType(name, f"The module package at {root}.")
        ns.__path__ = [str(root)]  # type: ignore[attr-defined]
        sys.modules[name] = ns
        setattr(parent, slot, ns)
    return name


def entry_class(manifest: Manifest, package: Path | None = None) -> type[Module]:
    """The result class of a manifest: a `Module` subclass of the declared kind."""
    cls = import_entry(manifest.entry, package)
    if not isinstance(cls, type) or not issubclass(cls, Module):
        raise PackageError(f"entry {manifest.entry!r} is not a Module class")
    if cls.kind != manifest.kind:
        raise PackageError(f"entry {manifest.entry!r} is a {cls.kind!r} module, the manifest says {manifest.kind!r}")
    return cls


def signature_mismatch(manifest: Manifest, cls: type[Module]) -> str | None:
    """Why the manifest's `[signature]` differs from the class's static signature, or None if they agree."""
    sig = cls.static_signature()
    restated = ([(i.name, i.version) for i in manifest.provides], [r.to_dict() for r in manifest.requires])
    actual = ([(i.name, i.version) for i in sig.provides], [r.to_dict() for r in sig.requires])
    if restated[0] != actual[0]:
        return f"[signature] provides {_fmt(restated[0])} but the class provides {_fmt(actual[0])}"
    if restated[1] != actual[1]:
        return f"[signature] requires {_fmt_reqs(manifest.requires)} but the class requires {_fmt_reqs(sig.requires)}"
    return None


def _fmt(ifaces: list[tuple[str, int]]) -> str:
    return "(" + ", ".join(f"{n} v{v}" for n, v in ifaces) + ")"


def _fmt_reqs(reqs: tuple[Requirement, ...]) -> str:
    return "(" + ", ".join(f"{r.name}{'*' if r.many else '?' if r.optional else ''} v{r.version}" for r in reqs) + ")"


def make_of(manifest: Manifest, cls: type[Module], package: Path | None = None) -> Callable[[Args], Module | None]:
    """The functor's constructor: the manifest's `make`, else `cls.from_args`, else `cls()`."""
    if manifest.make is not None:
        make = import_entry(manifest.make, package)
        if not callable(make):
            raise PackageError(f"make {manifest.make!r} is not callable")
        return make
    from_args = getattr(cls, "from_args", None)
    if callable(from_args):
        return from_args
    return lambda a: cls()


def load_package(package: Path | str, *, allow: Iterable[str] = (), origin: str | None = None) -> Functor:
    """A package directory as a functor: the manifest read and validated, the entry imported and reconciled with
    it, the capability policy applied (`allowed.toml`, plus `allow` from the operator). Raises PackageError."""
    package = Path(package)
    manifest = read_manifest(package)
    allowed = tuple(sorted({*allowed_of(package), *allow}))
    refused = refused_capabilities(manifest, allowed)
    if refused:
        raise PackageError(
            f"{manifest.id}: needs the capabilities {', '.join(refused)} the operator has not allowed "
            f"(allowed: {', '.join(allowed) or 'none'}; write them to {ALLOWED})"
        )
    if manifest.out_of_process:
        cls, make = remote_functor(manifest, package)  # nothing of the package is imported here
    else:
        cls = entry_class(manifest, package)
        if (why := signature_mismatch(manifest, cls)) is not None:
            raise PackageError(f"{manifest.id}: {why}")
        make = make_of(manifest, cls, package)
    return Functor(
        manifest.id,
        cls,
        make,
        kind=manifest.kind,
        config=tuple(sorted(manifest.config)),
        origin=origin or str(package),
        manifest={**manifest.to_dict(), "allowed": list(allowed)},
    )


def remote_functor(manifest: Manifest, package: Path) -> tuple[type[Module], Callable[[Args], Module]]:
    """The class and constructor of a package hosted out of process (design §6): a `RemoteEnv` subclass whose
    static signature is the manifest's restatement, and a `make` that proxies the package directory. In v1 only
    environments without requirements can be hosted (a binding is an object; it cannot cross a process)."""
    from mindform.env.remote import RemoteEnv

    if manifest.kind != "env":
        raise PackageError(f"{manifest.id}: [host] out_of_process: only environments can be hosted in v1")
    if manifest.requires:
        raise PackageError(
            f"{manifest.id}: [host] out_of_process: an out-of-process module may have no requires in v1 "
            f"(it requires {', '.join(r.name for r in manifest.requires)})"
        )
    cls = type(
        f"Remote_{manifest.id}",
        (RemoteEnv,),
        {
            "__module__": RemoteEnv.__module__,
            "__doc__": manifest.description or f"The out-of-process module {manifest.id}.",
            "name": manifest.id,
            "provides": tuple(Interface(i.name, i.version) for i in manifest.provides),
            "requires": (),
        },
    )
    root = Path(package).resolve()
    config = dict(manifest.config)
    settings = {"trust": manifest.trust, **manifest.host_settings()}

    def make(args: Args) -> Module:
        values = {k: args.get(k, spec.get("default")) for k, spec in sorted(config.items())}
        return cls(root, name=args.name, config=values, **settings)

    return cls, make


@dataclass(frozen=True)
class LoadReport:
    """What loading one source came to: registered, or refused with the reason; the manifest when it was read."""

    id: str | None
    origin: str
    ok: bool
    reason: str | None = None
    manifest: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "origin": self.origin, "ok": self.ok, "reason": self.reason, "manifest": self.manifest}


def package_dirs(root: Path) -> list[Path]:
    """The package directories under `root` (`var/modules/<id>/`): those with a manifest, by name; a dot-directory
    (an installation in progress, `modpkg.py`) is not one."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / MANIFEST).exists())


def module_entry_points() -> list[EntryPoint]:
    """The installed entry points of group `mindform.modules`, by name (each one names a package directory, or a
    module with a `PACKAGE_DIR`)."""
    return sorted(importlib.metadata.entry_points(group=ENTRY_POINT_GROUP), key=lambda e: e.name)


def resolve_source(source: Path | str | EntryPoint) -> tuple[Path, str]:
    """(package directory, origin) of a source: a path, or an entry point whose value is a path or a module
    exposing `PACKAGE_DIR`."""
    if isinstance(source, Path | str):
        return Path(source), str(source)
    origin = f"entry_point:{source.name}"
    try:
        loaded = source.load()
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: BLE001 - an entry point's import may raise anything, sys.exit() included
        raise PackageError(f"{origin}: cannot load {source.value!r}: {type(exc).__name__}: {exc}") from None
    target = loaded if isinstance(loaded, str | Path) else getattr(loaded, "PACKAGE_DIR", None)
    if not isinstance(target, str | Path):
        raise PackageError(f"{origin}: {source.value!r} is neither a path nor a module with PACKAGE_DIR")
    return Path(target), origin


def load_packages(
    catalog: Catalog, sources: Iterable[Path | str | EntryPoint], *, allow: Iterable[str] = ()
) -> list[LoadReport]:
    """Load every source into `catalog`, in order; a source that fails (whatever its import raises, a `sys.exit()`
    included) is reported and the rest go on. A functor id already registered (a builtin, an earlier source) is
    refused: no shadowing. Loading executes each package's import in this process, with its privileges."""
    reports: list[LoadReport] = []
    for source in sources:
        pid: str | None = None
        manifest: dict[str, Any] | None = None
        origin = str(source) if isinstance(source, Path | str) else f"entry_point:{source.name}"
        try:
            package, origin = resolve_source(source)
            m = read_manifest(package)
            pid, manifest = m.id, {**m.to_dict(), "allowed": list(sorted({*allowed_of(package), *allow}))}
            if pid in catalog:
                raise PackageError(
                    f"functor {pid!r} is already registered (from {catalog.get(pid).origin}); no shadowing"
                )
            f = load_package(package, allow=allow, origin=origin)
            catalog.register(f)
        except PackageError as exc:
            reports.append(LoadReport(pid, origin, False, str(exc), manifest))
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # noqa: BLE001 - a package's trouble (a sys.exit() too) never reaches the others
            reports.append(LoadReport(pid, origin, False, f"{type(exc).__name__}: {exc}", manifest))
        else:
            reports.append(LoadReport(pid, origin, True, None, f.manifest))
    catalog.reports.extend(reports)
    return reports


def registered_ids(
    modules: Path, *, entry_points: bool = True, skip: Iterable[Path] = (), builtins: Iterable[str] = ()
) -> dict[str, str]:
    """id -> origin of what a house catalog would register, from the manifests alone: the `builtins` given, the
    entry points and the packages under `modules` (default `var/modules`); nothing of a package is imported (an
    entry point's own module is loaded to read its `PACKAGE_DIR`). The directories in `skip` (an installation
    being replaced) are left out. A package whose manifest does not read is not listed; one the policy would
    refuse still is: its id is taken."""
    out = {i: "builtin" for i in builtins}
    skipped = {Path(p).resolve() for p in skip}
    sources: list[Any] = list(module_entry_points()) if entry_points else []
    sources.extend(package_dirs(modules))
    for source in sources:
        try:
            package, origin = resolve_source(source)
            if package.resolve() in skipped:
                continue
            pid = read_manifest(package).id
        except PackageError:
            continue
        out.setdefault(pid, origin)
    return out


# ---- a manifest from a registered functor ------------------------------------------------------------------
def manifest_of(f: Functor) -> Manifest:
    """A manifest for any registered functor (a builtin too): the starting point of a new package. The entry
    names the result class; `make` names the functor's constructor when it is a named function."""
    if f.manifest is not None:
        return manifest_from_dict(toml_form(f.manifest))
    requires, provides = f.type()
    doc = (f.cls.__doc__ or "").strip().splitlines()
    make = f.make
    ref = (
        f"{make.__module__}:{make.__qualname__}"
        if callable(make) and "<" not in getattr(make, "__qualname__", "<")
        else None
    )
    return Manifest(
        id=f.id,
        version="0.1.0",
        kind=f.kind,
        entry=f"{f.cls.__module__}:{f.cls.__qualname__}",
        make=ref if ref and IMPORT_RE.match(ref) else None,
        description=doc[0] if doc else "",
        config={k: {"type": "any"} for k in sorted(f.config)},
        provides=tuple(Interface(i.name, i.version) for i in provides),
        requires=tuple(requires),
    )


# ---- the result of `module check` (run by the house's checker, `python -m mindform.modcheck`) -----------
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


def render_check(result: CheckResult) -> str:
    lines = [f"{result.id or result.target}: {'ok' if result.ok else 'FAILED'}"]
    for lv in result.levels:
        mark = "ok  " if lv.ok else "skip" if lv.ok is None else "FAIL"
        lines.append(f"  {lv.level} {lv.name:<12} {mark}  {lv.detail}")
        for n in lv.notes:
            lines.append(f"      - {n}")
    return "\n".join(lines) + "\n"
