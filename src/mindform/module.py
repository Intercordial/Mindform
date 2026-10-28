"""The module system: the common root of environments and (from M8) the kernel components.

A module is an instance with a name (its namespace), a version, the interfaces
it provides and the interfaces it requires from other members of its
composition. Its signature is pure data: the static part (name, version,
provides, requires) is derived from the class; the full signature comes from
the instance (tunables, and for environments actions and streams).

Functors (constructors with an id, `catalog.py`) are typed `requires ->
provides` from the class they build; compositions (`env/compose.py`) resolve
requirements against members and start them in dependency order.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from mindform.clock import Clock
from mindform.perception import Perception, StreamSpec

__all__ = [
    "ActionSig",
    "EnvContext",
    "Interface",
    "Module",
    "ModuleContext",
    "Requirement",
    "Signature",
    "Tunable",
    "TunableError",
    "check_name",
    "reserved_kind",
]


class TunableError(ValueError):
    """A value outside what a tunable allows."""


@dataclass(frozen=True)
class Tunable:
    """A parameter an environment lets the mind tune within bounds."""

    env: str
    name: str
    default: int | float
    minimum: int | float
    maximum: int | float
    description: str = ""

    @property
    def key(self) -> str:
        return f"{self.env}.{self.name}"

    def check(self, value: Any) -> int | float:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TunableError(f"{self.key} must be a number")
        if not self.minimum <= value <= self.maximum:
            raise TunableError(f"{self.key} must be between {self.minimum} and {self.maximum}")
        return type(self.default)(value)


NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
WIRE_SEP = "__"

# instance names reserved for the mind's kernel members (`llm` and `llm_<route>` for its backends)
KERNEL_MEMBERS = {n: n for n in ("kernel", "organizer", "codec", "router", "harness")}


def check_name(kind: str, name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or WIRE_SEP in name:
        raise ValueError(f"invalid {kind} name {name!r}: use lowercase letters, digits and single underscores")
    return name


def reserved_kind(name: str) -> str | None:
    """The kind of kernel member an instance name is reserved for, or None if the name is free."""
    if name == "llm" or name.startswith("llm_"):
        return "llm"
    return KERNEL_MEMBERS.get(name)


@dataclass(frozen=True)
class Interface:
    """A named, versioned capability a module provides: the signature type its dependents ask for."""

    name: str
    version: int = 1  # major version: a requirement of version v is met only by a provider of version v
    protocol: type | None = None  # a runtime_checkable Protocol the provider must satisfy (structural check)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "protocol": _type_name(self.protocol)}


@dataclass(frozen=True)
class Requirement:
    """A capability a module needs from another member of its composition.

    optional: an absent provider binds None instead of failing the composition.
    many: binds the list of all providers (sorted by instance name, possibly empty) instead of exactly one.
    """

    name: str
    version: int = 1
    optional: bool = False
    many: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ActionSig:
    """An action as it appears in a signature: the spec without its handler."""

    name: str
    description: str
    params: dict[str, Any]
    confirm: bool = False


@dataclass(frozen=True)
class Signature:
    """What an instance looks like from outside. Pure data; `to_json()` is deterministic."""

    name: str
    version: int
    kind: str
    provides: tuple[Interface, ...]
    requires: tuple[Requirement, ...]
    tunables: tuple[Tunable, ...] = ()
    actions: tuple[ActionSig, ...] = ()
    streams: tuple[StreamSpec, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "provides": [i.to_dict() for i in self.provides],
            "requires": [r.to_dict() for r in self.requires],
            "tunables": [asdict(t) for t in sorted(self.tunables, key=lambda t: t.key)],
            "actions": [asdict(a) for a in sorted(self.actions, key=lambda a: a.name)],
            "streams": [_stream_dict(s) for s in sorted(self.streams, key=lambda s: s.name)],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)


def _type_name(t: type | None) -> str | None:
    return None if t is None else f"{t.__module__}.{t.__qualname__}"


def _stream_dict(s: StreamSpec) -> dict[str, Any]:
    d = asdict(s)
    d["modality"] = str(s.modality)
    return d


@dataclass
class ModuleContext:
    """What a running module gets from the mind: a push channel and services."""

    mind: str
    emit: Callable[[Perception], None]
    clock: Clock
    state_dir: Path
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("mindform.env"))
    # the wake in progress (its perceptions = the provenance of any action), or None between wakes
    current_wake: Callable[[], Any] = field(default=lambda: None)


EnvContext = ModuleContext  # the name before M8


class Module:
    """Base class of every member of a composition. Subclasses override what they need."""

    name: str = ""  # instance name (namespace); by default the functor id
    version: int = 1
    kind: str = "module"
    provides: tuple[Interface, ...] = ()
    requires: tuple[Requirement, ...] = ()

    def __init__(self, name: str | None = None) -> None:
        if name is not None:
            self.name = name
        check_name(self.kind, self.name)
        self.ctx: ModuleContext | None = None
        self.bound: dict[str, Module | list[Module] | None] = {}

    # ---- signature -------------------------------------------------------
    def deps(self) -> list[Module]:
        """Modules this one depends on (functor parameters): by default the providers bound to its requirements."""
        return bound_members(getattr(self, "bound", {}))

    def tunables(self) -> list[Tunable]:
        """Parameters the mind may tune within bounds through its genome (design environment)."""
        return []

    def tune(self, name: str, value: Any) -> None:
        """Apply a tunable value (already checked against its bounds)."""
        raise KeyError(name)

    def check_bindings(self, bindings: dict[str, Module | list[Module] | None]) -> None:
        """Look at the providers resolved for this module's requirements (interface name -> provider) before
        anything is bound: raise CompositionError to refuse them. Called when a composition is formed, after
        resolution and before any `bind` (in a dry run too), so a refusal leaves every member as it was."""

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        """Receive the provider of required interface `name` (None: an absent optional one; a list for a `many`
        requirement). Called when a composition is formed; override to use the provider. (A provider to refuse
        is refused in `check_bindings`, before any member is touched.)"""
        self.bound[name] = provider

    @classmethod
    def static_signature(cls, name: str | None = None) -> Signature:
        """The part of the signature known from the class alone (the functor's type); no tunables, actions or
        streams, which may depend on configuration."""
        return Signature(name or cls.name, cls.version, cls.kind, tuple(cls.provides), tuple(cls.requires))

    def signature(self) -> Signature:
        """The instance's full signature."""
        return Signature(
            self.name, self.version, self.kind, tuple(self.provides), tuple(self.requires), tuple(self.tunables())
        )

    # ---- lifecycle -------------------------------------------------------
    async def start(self, ctx: ModuleContext) -> None:
        self.ctx = ctx

    async def stop(self) -> None:
        pass


def bound_members(bound: dict[str, Module | list[Module] | None]) -> list[Module]:
    """The members in a binding table (lists of a `many` requirement expanded, absent optionals dropped)."""
    out: list[Module] = []
    for p in bound.values():
        out.extend(p if isinstance(p, list) else ([] if p is None else [p]))
    return out
