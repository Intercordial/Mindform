"""The functor catalog: named constructors of modules, typed `requires -> provides`.

A functor is applied to `Args` (the instance name, the mind's config and home,
and the house-level services that are constants from the composition's point of
view) and yields a new module every time (generative): the same functor may be
applied several times in one composition under different instance names. A
plan (instance name -> functor id) can be checked statically from the functors'
types alone (`Composite.check`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mindform.env.compose import Binds, Composite
from mindform.module import Interface, Module, Requirement, check_name

if TYPE_CHECKING:
    from mindform.config import MindConfig
    from mindform.ontology import MindHome


@dataclass
class Services:
    """External services of the house a functor may take as constants: not modules, outside the composition."""

    frontends: list[Any] = field(default_factory=list)  # the owner's chat frontends (user environment)
    heartbeat_seconds: float | None = None  # operator override of the heartbeat (time environment)
    relay_url: str | None = None  # the house's message relay (social environment)
    world: Any | None = None  # the shared studio server under `mindform up`, else None


@dataclass(frozen=True)
class Args:
    """What a functor gets when applied: the instance name and what the instance may be built from."""

    name: str  # instance name (by default the functor id)
    config: MindConfig
    home: MindHome
    services: Services = field(default_factory=Services)
    functor: str = ""  # the functor id: its configuration section in mind.toml
    overrides: dict[str, Any] = field(default_factory=dict)  # per-instance settings ([envs.instances.<name>])

    def get(self, key: str, default: Any = None) -> Any:
        """A setting of this application: the instance's override, else `<functor>.<key>` of the mind's config."""
        if key in self.overrides:
            return self.overrides[key]
        return self.config.get(f"{self.functor}.{key}", default)


@dataclass(frozen=True)
class Functor:
    id: str
    cls: type[Module]  # the result class: the static signature (the functor's type) comes from it
    make: Callable[[Args], Module | None]  # None: not available in this run (e.g. no shared world)
    kind: str = "env"  # "env" | "organizer" | "codec" | "llm" | "router" | "harness" | "kernel"
    config: tuple[str, ...] = ()  # the configuration keys it reads (documentation and visualization)

    def __post_init__(self) -> None:
        check_name("functor", self.id)

    def type(self) -> tuple[tuple[Requirement, ...], tuple[Interface, ...]]:
        """requires -> provides, derived from the result class."""
        return tuple(self.cls.requires), tuple(self.cls.provides)


class Catalog:
    def __init__(self, functors: Iterable[Functor] = ()) -> None:
        self._functors: dict[str, Functor] = {}
        for f in functors:
            self.register(f)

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
def functor_of(config: MindConfig, name: str) -> tuple[str, dict[str, Any]]:
    """(functor id, per-instance overrides) of instance `name`: `[envs.instances.<name>]` if declared, else the
    name is the functor id."""
    spec = config.get(f"envs.instances.{name}") or {}
    if not isinstance(spec, dict):
        raise ValueError(f"[envs.instances] {name}: expected a table with a 'functor' key")
    return str(spec.get("functor", name)), {k: v for k, v in spec.items() if k != "functor"}


def instances_of(config: MindConfig, names: list[str]) -> dict[str, str]:
    """Instance name -> functor id for the planned `names`."""
    return {n: functor_of(config, n)[0] for n in names}


def binds_of(config: MindConfig) -> Binds:
    """`[envs.bind] <instance>.<interface> = "<provider instance>"` as a binding table."""
    table = config.get("envs.bind") or {}
    return {
        (inst, iface): str(provider)
        for inst, ifaces in sorted(table.items())
        for iface, provider in sorted((ifaces or {}).items())
    }
