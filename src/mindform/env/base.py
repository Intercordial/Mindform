"""Modules.

A module is anything outside the mind that it can perceive or act on. It
declares a name (its namespace), the modules it depends on (functor
parameters: injected at construction, or required by interface and bound when
a composition is formed), actions (tools), perception streams (pushed, with an
overflow policy), stable usage instructions, a dynamic state snapshot and
context segments of its own that the organizer policy may place (SegmentDecl).
"""

from __future__ import annotations

import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mindform.clock import Clock
from mindform.genome import Tunable
from mindform.llm.base import TIER_ORDER, Tier
from mindform.perception import Modality, Perception, StreamSpec, Trust

NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
WIRE_SEP = "__"


def check_name(kind: str, name: str) -> str:
    if not NAME_RE.match(name) or WIRE_SEP in name:
        raise ValueError(f"invalid {kind} name {name!r}: use lowercase letters, digits and single underscores")
    return name


def to_wire(qualified: str) -> str:
    """ "time.set_alarm" -> "time__set_alarm" (tool names may not contain dots)."""
    module, _, action = qualified.partition(".")
    return f"{module}{WIRE_SEP}{action}"


def from_wire(wire: str) -> str:
    module, _, action = wire.partition(WIRE_SEP)
    return f"{module}.{action}"


@dataclass
class ActionResult:
    content: str
    is_error: bool = False
    data: dict[str, Any] | None = None  # structured extras, logged but not shown to the model


Handler = Callable[[dict[str, Any]], Awaitable["ActionResult | str"]]


@dataclass(frozen=True)
class ActionSpec:
    name: str
    description: str
    params: dict[str, Any]  # JSON schema of an object
    handler: Handler
    confirm: bool = False  # destructive actions may require confirmation (policy decides)

    def __post_init__(self) -> None:
        check_name("action", self.name)


def schema(properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    """Small helper for strict object schemas."""
    props = properties or {}
    return {
        "type": "object",
        "properties": props,
        "required": list(required if required is not None else props.keys()),
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Interface:
    """A named, versioned capability a module provides: the signature type its dependents ask for."""

    name: str
    version: int = 1  # major version: a requirement of version v is met only by a provider of version v
    protocol: type | None = None  # a runtime_checkable Protocol the provider must satisfy (structural check)


@dataclass(frozen=True)
class Requirement:
    """A capability a module needs from another member of its composition."""

    name: str
    version: int = 1
    optional: bool = False


@dataclass(frozen=True)
class SegmentDecl:
    """A piece of context a module offers; an organizer policy places it with the source `module:<module>/<name>`.

    `tier` is the most stable tier the content may be placed in. A STABLE or SEMI segment must render
    deterministically (the same state gives the same bytes: no timestamps, ids or unordered collections)."""

    name: str  # lowercase id, unique within the module
    tier: Tier
    description: str
    render: Callable[[], str | None]

    def __post_init__(self) -> None:
        check_name("segment", self.name)


def allowed_in(declared: Tier, placed: Tier) -> bool:
    """A segment may be placed in the tier it declares or in a less stable one."""
    return TIER_ORDER[placed] >= TIER_ORDER[declared]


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


class Module:
    """Base class for modules. Subclasses override what they need."""

    name: str = ""
    version: int = 1
    provides: tuple[Interface, ...] = ()
    requires: tuple[Requirement, ...] = ()

    def __init__(self, name: str | None = None) -> None:
        if name is not None:
            self.name = name
        check_name("module", self.name)
        self.ctx: ModuleContext | None = None
        self.bound: dict[str, Module | None] = {}

    # ---- signature -------------------------------------------------------
    def deps(self) -> list[Module]:
        """Modules this one depends on (functor parameters): by default the providers bound to its requirements."""
        return [p for p in getattr(self, "bound", {}).values() if p is not None]

    def tunables(self) -> list[Tunable]:
        """Parameters the mind may tune within bounds through its genome (design module)."""
        return []

    def tune(self, name: str, value: Any) -> None:
        """Apply a tunable value (already checked against its bounds)."""
        raise KeyError(name)

    def bind(self, name: str, provider: Module | None) -> None:
        """Receive the provider of required interface `name` (None: an absent optional one). Called when a
        composition is formed; override to use the provider, or raise CompositionError to refuse it."""
        self.bound[name] = provider

    def actions(self) -> list[ActionSpec]:
        return []

    def streams(self) -> list[StreamSpec]:
        return []

    # ---- context contributions -----------------------------------------
    def instructions(self) -> str | None:
        """Stable usage notes; must be byte-identical across wakes unless the module changes."""
        return None

    def observe(self) -> str | None:
        """Dynamic state snapshot for the current wake."""
        return None

    def segments(self) -> list[SegmentDecl]:
        """Context segments this module offers to the organizer policy (`module:<name>/<segment>`)."""
        return []

    # ---- lifecycle -------------------------------------------------------
    async def start(self, ctx: ModuleContext) -> None:
        self.ctx = ctx

    async def stop(self) -> None:
        pass

    # ---- helpers -----------------------------------------------------------
    def emit(
        self,
        stream: str,
        kind: str,
        payload: dict[str, Any],
        trust: Trust = Trust.SYSTEM,
        modality: Modality = Modality.TEXT,
    ) -> Perception:
        if self.ctx is None:
            raise RuntimeError(f"module {self.name!r} emitted before start()")
        p = Perception(
            source=self.name,
            stream=stream,
            kind=kind,
            payload=payload,
            trust=trust,
            modality=modality,
            ts=self.ctx.clock.now(),
        )
        self.ctx.emit(p)
        return p

    async def act(self, action: str, args: dict[str, Any]) -> ActionResult:
        spec = next((a for a in self.actions() if a.name == action), None)
        if spec is None:
            return ActionResult(f"unknown action {self.name}.{action}", is_error=True)
        try:
            out = spec.handler(args)
            if inspect.isawaitable(out):
                out = await out
        except ActionError as exc:
            return ActionResult(str(exc), is_error=True)
        except (KeyError, TypeError, ValueError) as exc:  # malformed arguments from the model
            return ActionResult(
                f"invalid arguments for {self.name}.{action}: {type(exc).__name__}: {exc}", is_error=True
            )
        return out if isinstance(out, ActionResult) else ActionResult(str(out))


class ActionError(Exception):
    """Raised by handlers for expected failures; becomes an error tool result."""


def assert_segments_deterministic(module: Module) -> None:
    """Test helper: every STABLE/SEMI segment of `module` renders byte-identically twice in a row."""
    for decl in module.segments():
        if decl.tier == Tier.DYNAMIC:
            continue
        first, second = decl.render(), decl.render()
        assert first == second, f"segment {module.name}/{decl.name} ({decl.tier}) is not deterministic"


# Legacy names ("environment modules"), kept until M7 (Xirang) lands.
Env = Module
EnvContext = ModuleContext
