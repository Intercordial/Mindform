"""The functor catalog: named constructors of modules, typed `requires -> provides`.

A functor is applied to `Args` (the instance name, the mind's config and home,
and the house-level services that are constants from the composition's point of
view) and yields a new module every time (generative): the same functor may be
applied several times in one composition under different instance names. A
plan (instance name -> functor id) can be checked statically from the functors'
types alone (`Composite.check`).

Constructors must be inert: applying a functor builds an object and nothing
else — no connection, process, file or subscription until `start` (a dry run
instantiates a whole composition without starting it, and discards it).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from mindform.env.compose import Binds, Composite
from mindform.module import Interface, Module, Requirement, check_name, reserved_kind

if TYPE_CHECKING:
    from importlib.metadata import EntryPoint

    from mindform.packages import LoadReport


class Config(Protocol):
    """What the catalog reads of a mind's configuration (the mind's `MindConfig`): dotted keys."""

    def get(self, key: str, default: Any = None) -> Any: ...


class Services:
    """External services of the house a functor may take as constants, by name: not modules, outside the
    composition. The module system does not know them; a functor names the ones it uses (the house's are
    `frontends`, `heartbeat_seconds`, `relay_url` and `xirang`). An absent service reads as None."""

    def __init__(self, **services: Any) -> None:
        self._services = {k: v for k, v in services.items() if v is not None}

    def get(self, name: str, default: Any = None) -> Any:
        return self._services.get(name, default)

    def __contains__(self, name: str) -> bool:
        return name in self._services

    def names(self) -> list[str]:
        return sorted(self._services)

    def __repr__(self) -> str:
        return f"Services({', '.join(self.names())})"


@dataclass(frozen=True)
class Args:
    """What a functor gets when applied: the instance name and what the instance may be built from."""

    name: str  # instance name (by default the functor id)
    config: Config
    home: Any  # the mind's home (`ontology.MindHome`)
    services: Services = field(default_factory=Services)
    functor: str = ""  # the functor id: its configuration section in mind.toml
    overrides: dict[str, Any] = field(default_factory=dict)  # per-instance settings ([envs.instances.<name>])
    # the environments planned with this one (instance name -> functor id), for a functor that yields nothing
    # without a partner; None when it is applied outside a mind's plan (a factory, a test). Not part of what
    # decides a rebuild (a mind retries a member that yielded nothing after a config change).
    plan: Mapping[str, str] | None = None

    def get(self, key: str, default: Any = None) -> Any:
        """A setting of this application: the instance's override, else `<functor>.<key>` of the mind's config."""
        if key in self.overrides:
            return self.overrides[key]
        return self.config.get(f"{self.functor}.{key}", default)


@dataclass(frozen=True)
class Functor:
    id: str
    cls: type[Module]  # the result class: the static signature (the functor's type) comes from it
    make: Callable[[Args], Module | None]  # inert; None: not available in this run (e.g. no Xirang deployment)
    kind: str = "env"  # "env" | "organizer" | "codec" | "llm" | "router" | "harness" | "kernel"
    config: tuple[str, ...] = ()  # the configuration keys it reads (documentation and visualization)
    origin: str = "builtin"  # "builtin", a package directory, or "entry_point:<name>" (packages.py)
    manifest: dict[str, Any] | None = field(default=None, compare=False, hash=False)  # the package's, if any
    # the parameters a mind's definition may set, with this configuration's bounds (R2; none by default)
    params: Callable[[Args], dict[str, Any]] | None = None  # name -> the definition's ParamSpec

    def __post_init__(self) -> None:
        check_name("functor", self.id)

    def type(self) -> tuple[tuple[Requirement, ...], tuple[Interface, ...]]:
        """requires -> provides, derived from the result class."""
        return tuple(self.cls.requires), tuple(self.cls.provides)


class Catalog:
    def __init__(self, functors: Iterable[Functor] = ()) -> None:
        self._functors: dict[str, Functor] = {}
        self.reports: list[LoadReport] = []  # what loading packages into this catalog came to (`load`)
        for f in functors:
            self.register(f)

    def load(self, sources: Iterable[Path | str | EntryPoint], *, allow: Iterable[str] = ()) -> list[LoadReport]:
        """Load module packages (directories with a `module.toml`, or entry points of group `mindform.modules`)
        in the given order; an id already registered is refused (no shadowing), and a failing package is reported
        without affecting the others. `allow` grants capabilities beyond each package's `allowed.toml`."""
        from mindform.packages import load_packages

        return load_packages(self, sources, allow=allow)

    def functors(self) -> list[Functor]:
        """Every functor, by id."""
        return [self._functors[i] for i in self.ids()]

    def register(self, f: Functor) -> None:
        if f.id in self._functors:
            raise ValueError(f"functor {f.id!r} is already registered")
        self._functors[f.id] = f

    def get(self, id: str) -> Functor:
        try:
            return self._functors[id]
        except KeyError:
            raise KeyError(f"unknown functor {id!r} (known: {', '.join(self.ids()) or 'none'})") from None

    def __contains__(self, id: str) -> bool:
        return id in self._functors

    def ids(self, kind: str | None = None) -> list[str]:
        return sorted(i for i, f in self._functors.items() if kind is None or f.kind == kind)

    def apply(self, id: str, args: Args) -> Module | None:
        """Apply functor `id`: a new instance named `args.name`, or None if it is not available in this run."""
        f = self.get(id)
        module = f.make(args)
        if module is not None and module.name != args.name:
            module.name = check_name(module.kind, args.name)
        return module

    def plan(self, instances: dict[str, str]) -> dict[str, Functor]:
        """Instance name -> functor for a table of functor ids; raises KeyError for an unknown id."""
        return {name: self.get(fid) for name, fid in instances.items()}

    def check(self, instances: dict[str, str], binds: Binds | None = None) -> None:
        """Statically check a plan (see Composite.check); raises CompositionError or KeyError."""
        Composite.check(self.plan(instances), binds)


# ---- the instance table of a config ---------------------------------------------------------------
def functor_of(config: Config, name: str) -> tuple[str, dict[str, Any]]:
    """(functor id, per-instance overrides) of environment instance `name`: `[envs.instances.<name>]` if
    declared, else the name is the functor id. Raises ValueError (naming the key) for a malformed table or an
    instance name reserved for a kernel member."""
    if not isinstance(name, str):
        raise ValueError(f"[envs] instance names must be strings, not {name!r}")
    if (kind := reserved_kind(name)) is not None:
        raise ValueError(f"[envs] {name}: this instance name is reserved for the mind's {kind} member")
    table = config.get("envs.instances")
    if table is not None and not isinstance(table, dict):
        raise ValueError("[envs.instances]: expected a table of instances")
    spec = (table or {}).get(name) or {}
    if not isinstance(spec, dict):
        raise ValueError(f"[envs.instances] {name}: expected a table with a 'functor' key, not {spec!r}")
    functor = spec.get("functor", name)
    if not isinstance(functor, str):
        raise ValueError(f"[envs.instances] {name}.functor: expected a functor id (a string), not {functor!r}")
    return functor, {k: v for k, v in spec.items() if k != "functor"}


def instances_of(config: Config, names: list[str]) -> dict[str, str]:
    """Instance name -> functor id for the planned `names` (validated like `functor_of`)."""
    return {n: functor_of(config, n)[0] for n in names}


def binds_of(config: Config) -> Binds:
    """`[envs.bind] <instance>.<interface> = "<provider instance>"` as a binding table. Raises ValueError
    (naming the key) for a malformed table, e.g. `design = "kernel"` instead of `design.kernel = "..."`."""
    table = config.get("envs.bind") or {}
    if not isinstance(table, dict):
        raise ValueError("[envs.bind]: expected a table of instances")
    out: Binds = {}
    for inst, ifaces in sorted(table.items()):
        if not isinstance(ifaces, dict):
            raise ValueError(
                f"[envs.bind] {inst}: expected a table of interface -> provider instance "
                f'(e.g. {inst}.identity = "identity"), not {ifaces!r}'
            )
        for iface, provider in sorted(ifaces.items()):
            if not isinstance(provider, str):
                raise ValueError(f"[envs.bind] {inst}.{iface}: expected a provider instance name, not {provider!r}")
            out[(inst, iface)] = provider
    return out
