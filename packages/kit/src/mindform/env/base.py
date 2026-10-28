"""Environment modules.

An environment module is everything outside the mind that it can perceive or
act on. It is a module (`mindform.module`) with one port shape: actions
(tools) in, perception streams (pushed, with an overflow policy) out, stable
usage instructions, a dynamic state snapshot, and context segments of its own
that the organizer policy may place (`SegmentDecl`, `module:<name>/<segment>`). Every environment provides the
interface `env v1`; the modules it depends on are functor parameters, declared
as required interfaces and bound when a composition is formed.
"""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from mindform.module import (
    NAME_RE,
    WIRE_SEP,
    ActionSig,
    EnvContext,
    Interface,
    Module,
    ModuleContext,
    Requirement,
    Signature,
    check_name,
)
from mindform.perception import Modality, Perception, StreamSpec, Trust

__all__ = [
    "NAME_RE",
    "WIRE_SEP",
    "ENV",
    "ActionError",
    "ActionResult",
    "ActionSpec",
    "Env",
    "EnvContext",
    "Handler",
    "Interface",
    "Module",
    "ModuleContext",
    "Requirement",
    "SegmentDecl",
    "allowed_in",
    "assert_segments_deterministic",
    "check_name",
    "from_wire",
    "schema",
    "to_wire",
]


# where a piece of context goes: stable first (cached longest), dynamic last
class Tier(StrEnum):
    STABLE = "stable"
    SEMI = "semi"
    DYNAMIC = "dynamic"


TIER_ORDER = {Tier.STABLE: 0, Tier.SEMI: 1, Tier.DYNAMIC: 2}


def to_wire(qualified: str) -> str:
    """ "time.set_alarm" -> "time__set_alarm" (tool names may not contain dots)."""
    env, _, action = qualified.partition(".")
    return f"{env}{WIRE_SEP}{action}"


def from_wire(wire: str) -> str:
    env, _, action = wire.partition(WIRE_SEP)
    return f"{env}.{action}"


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


ENV = Interface("env", 1)  # what every environment provides


@dataclass(frozen=True)
class SegmentDecl:
    """A piece of context an environment offers; an organizer policy places it with the source
    `module:<module>/<name>`.

    `tier` is the most stable tier the content may be placed in. A STABLE or SEMI segment must render
    deterministically (the same state gives the same bytes: no timestamps, ids or unordered collections);
    text written by others belongs in the dynamic tier ([O-8])."""

    name: str  # lowercase id, unique within the module
    tier: Tier
    description: str
    render: Callable[[], str | None]

    def __post_init__(self) -> None:
        check_name("segment", self.name)


def allowed_in(declared: Tier, placed: Tier) -> bool:
    """A segment may be placed in the tier it declares or in a less stable one."""
    return TIER_ORDER[placed] >= TIER_ORDER[declared]


class Env(Module):
    """Base class for environment modules. Subclasses override what they need."""

    kind = "env"
    provides = (ENV,)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        own = cls.__dict__.get("provides")
        if own is not None and ENV not in own:  # a subclass's own interfaces come after `env`
            cls.provides = (ENV, *own)

    # ---- signature -------------------------------------------------------
    def actions(self) -> list[ActionSpec]:
        return []

    def streams(self) -> list[StreamSpec]:
        return []

    def signature(self) -> Signature:
        base = super().signature()
        actions = tuple(ActionSig(a.name, a.description, a.params, a.confirm) for a in self.actions())
        return dataclasses.replace(base, actions=actions, streams=tuple(self.streams()))

    # ---- context contributions -----------------------------------------
    def instructions(self) -> str | None:
        """Stable usage notes; must be byte-identical across wakes unless the module changes."""
        return None

    def observe(self) -> str | None:
        """Dynamic state snapshot for the current wake."""
        return None

    def segments(self) -> list[SegmentDecl]:
        """Context segments this module offers to the organizer policy (`module:<name>/<segment>`). Called when a
        composition is formed (names are checked there): return declarations only, without touching bindings or
        ctx; the `render` functions run later, at organize time."""
        return []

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
            raise RuntimeError(f"environment {self.name!r} emitted before start()")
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


def assert_segments_deterministic(module: Env) -> None:
    """Test helper: every STABLE/SEMI segment of `module` renders byte-identically twice in a row."""
    for decl in module.segments():
        if decl.tier == Tier.DYNAMIC:
            continue
        first, second = decl.render(), decl.render()
        assert first == second, f"segment {module.name}/{decl.name} ({decl.tier}) is not deterministic"
