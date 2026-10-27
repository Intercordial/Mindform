"""Types of the definition language (docs/design/R2.md §2.3, spec/definition.md [D-2]).

    type := module type (the interfaces a module provides; `A & B` provides both)
          | list[type] | dict[str, type] | Fn[[type, ...], type] | Mind | str | int | float | bool | data

Subtyping is by width on modules (a module providing more interfaces is a
subtype), contravariant in a functor's parameters and covariant in its result,
covariant in list and dict elements; `int <= float`. `data` is any value
built from literals (no modules, minds or functors): the type of LLM route
parameters and of tuned values.

A catalog functor's type is derived from its result class (`requires ->
provides`): its positional parameters are its requirements on interfaces that
environments provide; requirements on the kernel's interfaces, on the kernel
members' interfaces (organizer, codec, router, harness, llm) and `many`
requirements are resolved implicitly and never written. The mind's own
interface (`mind`) is always explicit, so the fixed point shows in the program
(`design(me)`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from mindform.module import Requirement

SELF_INTERFACE = "mind"  # the mind's interface to itself: bound only through `me`


@dataclass(frozen=True)
class ModT:
    """A module type: the interfaces (name, major version) a module provides. Empty: any module."""

    ifaces: frozenset[tuple[str, int]]


@dataclass(frozen=True)
class ListT:
    elem: Type


@dataclass(frozen=True)
class DictT:
    value: Type


@dataclass(frozen=True)
class FnParam:
    type: Type
    optional: bool = False


@dataclass(frozen=True)
class FnT:
    params: tuple[FnParam, ...]
    result: Type


@dataclass(frozen=True)
class MindT:
    """A description of what a mind is made of: what `compose`, `extend` and `operator` return."""


@dataclass(frozen=True)
class SelfT:
    """The mind itself, the fixed point: the type of `me` only. It may be passed on, never stored or returned."""


@dataclass(frozen=True)
class Scalar:
    name: str  # "str" | "int" | "float" | "bool" | "none"


@dataclass(frozen=True)
class DataT:
    """Any value built from literals: scalars, lists and dicts of them."""


@dataclass(frozen=True)
class Never:
    """The element type of an empty list: a subtype of everything."""


Type = ModT | ListT | DictT | FnT | MindT | SelfT | Scalar | DataT | Never

MIND = MindT()
SELF = SelfT()
DATA = DataT()
NEVER = Never()
STR, INT, FLOAT, BOOL, NONE = (Scalar(n) for n in ("str", "int", "float", "bool", "none"))
SCALARS = {"str": STR, "int": INT, "float": FLOAT, "bool": BOOL}


def is_data(t: Type) -> bool:
    if isinstance(t, Scalar | DataT | Never):
        return True
    if isinstance(t, ListT):
        return is_data(t.elem)
    if isinstance(t, DictT):
        return is_data(t.value)
    return False


def sub(a: Type, b: Type) -> bool:
    """a <= b."""
    if isinstance(a, Never) or a == b:
        return True
    if isinstance(b, DataT):
        return is_data(a)
    if isinstance(a, ModT) and isinstance(b, ModT):
        return b.ifaces <= a.ifaces
    if isinstance(a, Scalar) and isinstance(b, Scalar):
        return a.name == "int" and b.name == "float"
    if isinstance(a, ListT) and isinstance(b, ListT):
        return sub(a.elem, b.elem)
    if isinstance(a, DictT) and isinstance(b, DictT):
        return sub(a.value, b.value)
    if isinstance(a, FnT) and isinstance(b, FnT):
        if len(b.params) > len(a.params) or not sub(a.result, b.result):
            return False
        for p, q in zip(a.params, b.params, strict=False):  # p: what `a` takes, q: what a caller of `b` passes
            if not sub(q.type, p.type) or (q.optional and not p.optional):
                return False
        return all(p.optional for p in a.params[len(b.params) :])
    return False


def join(a: Type, b: Type) -> Type | None:
    """The least common supertype of two list elements, or None if there is none worth having."""
    if sub(a, b):
        return b
    if sub(b, a):
        return a
    if isinstance(a, ModT) and isinstance(b, ModT):
        return ModT(a.ifaces & b.ifaces)
    if is_data(a) and is_data(b):
        return DATA
    return None


# ---- names -------------------------------------------------------------------------------------------
SPECIAL = {"llm": "LLM"}


def type_name(iface: str) -> str:
    """The type name of an interface: `identity` -> Identity, `kernel.events` -> KernelEvents, `llm` -> LLM."""
    if iface in SPECIAL:
        return SPECIAL[iface]
    return "".join(part[:1].upper() + part[1:] for seg in iface.split(".") for part in seg.split("_"))


@dataclass
class TypeNames:
    """Type names known to a program: one per interface of the catalog, plus Mind and the scalars."""

    ifaces: dict[str, tuple[str, int]] = field(default_factory=dict)  # type name -> (interface, version)

    @classmethod
    def of(cls, interfaces: Iterable[tuple[str, int]]) -> TypeNames:
        out = cls()
        for name, version in sorted(set(interfaces)):
            tn = type_name(name)
            if tn in out.ifaces and out.ifaces[tn] != (name, version):
                raise ValueError(f"two interfaces have the type name {tn}: {out.ifaces[tn]} and {(name, version)}")
            out.ifaces[tn] = (name, version)
        return out

    def module(self, name: str) -> ModT | None:
        iface = self.ifaces.get(name)
        return ModT(frozenset({iface})) if iface else None

    def show(self, t: Type) -> str:
        if isinstance(t, ModT):
            if not t.ifaces:
                return "Module"
            back = {v: k for k, v in self.ifaces.items()}
            names = sorted(back.get(i, f"{type_name(i[0])}@{i[1]}") for i in t.ifaces)
            if len(names) > 1 and "Env" in names:  # `Identity & Env` reads better than `Env & Identity`
                names = [n for n in names if n != "Env"] + ["Env"]
            return " & ".join(names)
        if isinstance(t, ListT):
            return f"list[{self.show(t.elem)}]"
        if isinstance(t, DictT):
            return f"dict[str, {self.show(t.value)}]"
        if isinstance(t, FnT):
            ps = ", ".join(self.show(p.type) + ("?" if p.optional else "") for p in t.params)
            return f"Fn[[{ps}], {self.show(t.result)}]"
        if isinstance(t, MindT):
            return "Mind"
        if isinstance(t, SelfT):
            return "Self"
        if isinstance(t, Scalar):
            return "None" if t.name == "none" else t.name
        if isinstance(t, DataT):
            return "data"
        return "nothing"


# ---- settable parameters of a functor --------------------------------------------------------------------
@dataclass(frozen=True)
class ParamSpec:
    """A parameter of a functor the mind may set in its definition (the M6 tunables, generalized)."""

    name: str
    type: str  # "int" | "float" | "str" | "bool"
    default: Any = None
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[Any, ...] = ()  # allowed values (e.g. the model white list), when not empty
    description: str = ""
    tunable: bool = False  # applied in place (Module.tune) rather than by replacing the member
    pattern: str | None = None  # a string value must match it whole (e.g. a blob reference)

    def scalar(self) -> Scalar:
        return SCALARS[self.type]

    def check(self, value: Any) -> Any:
        """The value normalized, or ValueError naming the bound it breaks."""
        if self.type in ("int", "float"):
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"{self.name} must be a number")
            if self.type == "int" and isinstance(value, float) and not value.is_integer():
                raise ValueError(f"{self.name} must be a whole number")
            if self.minimum is not None and value < self.minimum:
                raise ValueError(f"{self.name} must be at least {self.minimum:g}")
            if self.maximum is not None and value > self.maximum:
                raise ValueError(f"{self.name} must be at most {self.maximum:g}")
            value = int(value) if self.type == "int" else float(value)
        elif self.type == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{self.name} must be True or False")
        elif not isinstance(value, str):
            raise ValueError(f"{self.name} must be a string")
        elif self.pattern is not None and not re.fullmatch(self.pattern, value):
            raise ValueError(f"{self.name} must look like {self.pattern}")
        if self.choices and value not in self.choices:
            raise ValueError(f"{self.name} must be one of {', '.join(map(repr, self.choices))}")
        return value


# ---- the types of catalog functors -------------------------------------------------------------------------
@dataclass(frozen=True)
class FunctorType:
    """How a program may apply a catalog functor."""

    id: str
    kind: str
    positional: tuple[Requirement, ...]  # explicit parameters (bindings), in declaration order
    result: ModT
    params: dict[str, ParamSpec]  # keyword parameters the mind may set

    def fn(self) -> FnT:
        """The functor as a value."""
        # every parameter but the mind itself may be omitted (resolved by interface in the composition)
        return FnT(tuple(FnParam(param_type(r), r.name != SELF_INTERFACE) for r in self.positional), self.result)


def param_type(req: Requirement) -> Type:
    """The type of a positional parameter: the mind itself for the self interface, else the module type."""
    return SELF if req.name == SELF_INTERFACE else ModT(frozenset({(req.name, req.version)}))


def contains_self(t: Type) -> bool:
    """Whether a type would store `me` (a list or dict of Self) or return it."""
    if isinstance(t, SelfT):
        return True
    if isinstance(t, ListT):
        return contains_self(t.elem)
    if isinstance(t, DictT):
        return contains_self(t.value)
    if isinstance(t, FnT):
        return contains_self(t.result)
    return False


def explicit(req: Requirement, implicit: frozenset[str]) -> bool:
    """Whether a requirement is a positional parameter of its functor in a program."""
    if req.name == SELF_INTERFACE:
        return True
    return not req.many and req.name not in implicit


def functor_type(
    id: str,
    kind: str,
    requires: Iterable[Requirement],
    provides: Iterable[tuple[str, int]],
    implicit: frozenset[str],
    params: dict[str, ParamSpec] | None = None,
) -> FunctorType:
    return FunctorType(
        id,
        kind,
        tuple(r for r in requires if explicit(r, implicit)),
        ModT(frozenset(provides)),
        dict(params or {}),
    )
