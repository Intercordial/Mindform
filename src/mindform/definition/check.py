"""Type checking of a definition program (docs/design/R2.md §2.2–2.3, spec/definition.md [D-2], [D-3]).

Every def is checked against its annotations; a local binding gets the type of
its right-hand side, so there is no inference. A def may refer only to defs
above it: the language has no recursion, and the only fixed point is the one
the kernel takes of `mind`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from mindform.definition.syntax import (
    ENTRY,
    Call,
    Def,
    DictE,
    Expr,
    ListE,
    Lit,
    Pos,
    Program,
    Splat,
    TAnd,
    TDict,
    TList,
    TName,
    TypeExpr,
    Var,
    fail,
)
from mindform.definition.types import (
    BOOL,
    DATA,
    FLOAT,
    INT,
    MIND,
    NEVER,
    NONE,
    SCALARS,
    SELF,
    SELF_INTERFACE,
    STR,
    DictT,
    FnParam,
    FnT,
    FunctorType,
    ListT,
    ModT,
    ParamSpec,
    Type,
    TypeNames,
    contains_self,
    functor_type,
    join,
    param_type,
    sub,
)

BUILTINS = ("compose", "extend", "operator", "blob")
NAME_KW = "name"  # every functor application may name its instance


@dataclass(frozen=True)
class Kw:
    type: Type
    required: bool = False


@dataclass
class Globals:
    """What a program can name: the catalog's functors with their types, the builtins, the type names."""

    names: TypeNames
    functors: dict[str, FunctorType] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        functors: Iterable[tuple[str, str, Iterable, Iterable[tuple[str, int]]]],
        kernel: Iterable[tuple[str, int]],
        params: dict[str, dict[str, ParamSpec]] | None = None,
    ) -> Globals:
        """`functors`: (id, kind, requires, provides) of every catalog functor; `kernel`: the interfaces the kernel
        provides; `params`: the settable parameters by functor id."""
        table = [(fid, kind, tuple(req), tuple(prov)) for fid, kind, req, prov in functors]
        kernel = tuple(kernel)
        implicit = {name for name, _ in kernel} - {SELF_INTERFACE}
        implicit |= {name for _, kind, _, prov in table if kind != "env" for name, _ in prov}
        interfaces = {*kernel, *(i for _, _, _, prov in table for i in prov)}
        interfaces |= {(r.name, r.version) for _, _, req, _ in table for r in req}
        names = TypeNames.of(interfaces)
        out = cls(names)
        for fid, kind, req, prov in table:
            ft = functor_type(fid, kind, req, prov, frozenset(implicit), (params or {}).get(fid))
            clash = {r.name for r in ft.positional} & {*ft.params, NAME_KW}
            if clash:
                raise ValueError(f"functor {fid}: parameter names clash with its interfaces: {sorted(clash)}")
            out.functors[fid] = ft
        return out

    @classmethod
    def from_catalog(cls, catalog, kernel, params: dict[str, dict[str, ParamSpec]] | None = None) -> Globals:
        """From a `Catalog` and the kernel's `Interface`s."""
        rows = []
        for fid in catalog.ids():
            f = catalog.get(fid)
            req, prov = f.type()
            rows.append((fid, f.kind, req, [(i.name, i.version) for i in prov]))
        return cls.build(rows, [(i.name, i.version) for i in kernel], params)

    def module(self, iface: str) -> ModT:
        t = self.names.module(next((n for n, i in self.names.ifaces.items() if i[0] == iface), ""))
        if t is None:
            raise KeyError(f"the catalog has no interface {iface!r}")
        return t

    def kwargs(self, builtin: str) -> dict[str, Kw]:
        env, org, har, llm = (self.module(i) for i in ("env", "organizer", "harness", "llm"))
        parts = {
            "envs": Kw(ListT(env)),
            "organizer": Kw(org),
            "harness": Kw(har),
            "llm": Kw(DictT(llm)),
            "params": Kw(DictT(DATA)),
        }
        if builtin == "compose":
            return {k: Kw(v.type, required=k != "params") for k, v in parts.items()}
        return {
            "add": Kw(ListT(env)),
            "remove": Kw(ListT(STR)),
            "tune": Kw(DictT(DATA)),
            "bind": Kw(DictT(STR)),
            **{k: v for k, v in parts.items() if k != "envs"},
        }


@dataclass
class Checked:
    """A program that type-checks: the type of every def."""

    program: Program
    types: dict[str, FnT]


def check(program: Program, g: Globals) -> Checked:
    """Type-check a parsed program; raises DefinitionError naming the position."""
    types: dict[str, FnT] = {}
    for d in program.defs:
        if d.name in g.functors or d.name in BUILTINS:
            raise fail(f"`{d.name}` is already a functor; give your def another name", d.pos)
        types[d.name] = _check_def(d, types, g)
    entry = types[ENTRY]
    if len(entry.params) != 1 or entry.params[0].type != SELF or entry.result != MIND:
        raise fail(f"the entry must read `def {ENTRY}(me: Self) -> Mind`", program.entry.pos)
    return Checked(program, types)


def resolve(t: TypeExpr, g: Globals) -> Type:
    if isinstance(t, TName):
        if t.name == "Mind":
            return MIND
        if t.name == "Self":
            return SELF
        if t.name in SCALARS:
            return SCALARS[t.name]
        m = g.names.module(t.name)
        if m is None:
            known = ", ".join(sorted([*g.names.ifaces, "Mind", "Self"]))
            raise fail(f"unknown type `{t.name}` (types: {known})", t.pos)
        return m
    if isinstance(t, TAnd):
        ifaces: set[tuple[str, int]] = set()
        for p in t.parts:
            r = resolve(p, g)
            if not isinstance(r, ModT):
                raise fail(f"`&` joins module types, not {g.names.show(r)}", p.pos)
            ifaces |= r.ifaces
        return ModT(frozenset(ifaces))
    if isinstance(t, TList):
        return ListT(resolve(t.elem, g))
    if isinstance(t, TDict):
        return DictT(resolve(t.value, g))
    return FnT(tuple(FnParam(resolve(p, g)) for p in t.params), resolve(t.result, g))


class _Scope:
    def __init__(self, d: Def, defs: dict[str, FnT], g: Globals) -> None:
        self.d, self.defs, self.g = d, defs, g
        self.local: dict[str, Type] = {}

    def bind(self, name: str, t: Type, pos: Pos) -> None:
        if name in self.g.functors or name in BUILTINS or name in self.defs:
            raise fail(f"`{name}` is the name of a functor; choose another name", pos)
        self.local[name] = t


def _check_def(d: Def, defs: dict[str, FnT], g: Globals) -> FnT:
    s = _Scope(d, defs, g)
    params = []
    for p in d.params:
        t = resolve(p.type, g)
        s.bind(p.name, t, p.pos)
        params.append(FnParam(t))
    result = resolve(d.result, g)
    if contains_self(result):
        raise fail(f"`{d.name}` cannot return `me` (Self): the mind itself is only passed on", d.result.pos)
    for p, fp in zip(d.params, params, strict=True):
        if contains_self(fp.type) and fp.type != SELF and not isinstance(fp.type, FnT):
            raise fail(f"`{p.name}`: Self may only be a parameter's whole type", p.type.pos)
    for let in d.lets:
        s.bind(let.name, _type(let.expr, s), let.pos)
    got = _type(d.ret, s)
    if not sub(got, result):
        raise fail(f"`{d.name}` returns {g.names.show(got)}, but its result type is {g.names.show(result)}", d.ret.pos)
    return FnT(tuple(params), result)


def _type(e: Expr | Splat, s: _Scope) -> Type:
    g = s.g
    if isinstance(e, Lit):
        v = e.value
        if v is None or isinstance(v, bool):
            return NONE if v is None else BOOL
        return INT if isinstance(v, int) else FLOAT if isinstance(v, float) else STR
    if isinstance(e, Var):
        return _var(e, s)
    if isinstance(e, ListE):
        elem: Type = NEVER
        for item in e.items:
            if isinstance(item, Splat):
                t = _type(item.expr, s)
                if not isinstance(t, ListT):
                    raise fail(f"`*` unpacks a list, not {g.names.show(t)}", item.pos)
                t = t.elem
            else:
                t = _type(item, s)
            if t == SELF:
                raise fail("`me` is the mind itself and cannot be listed", item.pos)
            j = join(elem, t)
            if j is None:
                raise fail(f"a list mixes {g.names.show(elem)} and {g.names.show(t)}", item.pos)
            elem = j
        return ListT(elem)
    if isinstance(e, DictE):
        value: Type = NEVER
        for key, v in e.items:
            t = _type(v, s)
            if t == SELF:
                raise fail("`me` is the mind itself and cannot be stored in a dictionary", v.pos)
            j = join(value, t)
            if j is None:
                others = g.names.show(value)
                raise fail(f"the value of {key!r} is {g.names.show(t)}, unlike the others ({others})", v.pos)
            value = j
        return DictT(value)
    if isinstance(e, Splat):
        raise fail("`*` may only stand in a list", e.pos)
    return _call(e, s)


def _var(e: Var, s: _Scope) -> Type:
    g = s.g
    if e.name in s.local:
        return s.local[e.name]
    if e.name in s.defs:
        return s.defs[e.name]
    if e.name in g.functors:
        return g.functors[e.name].fn()
    if e.name == "operator":
        return FnT((FnParam(SELF),), MIND)
    if e.name in BUILTINS:
        raise fail(f"`{e.name}` must be called: `{e.name}(...)`", e.pos)
    if e.name == s.d.name:
        raise fail(f"`{e.name}` cannot refer to itself: definitions are not recursive", e.pos)
    raise fail(f"unknown name `{e.name}` (a def may use only defs above it)", e.pos)


def _arg(what: str, i: int, got: Type, want: Type, pos: Pos, g: Globals) -> None:
    if not sub(got, want):
        raise fail(f"{what}(arg {i + 1}): expected {g.names.show(want)}, got {g.names.show(got)}", pos)


def _call(e: Call, s: _Scope) -> Type:
    g = s.g
    f = e.func
    if f in s.local:
        t = s.local[f]
        if not isinstance(t, FnT):
            raise fail(f"`{f}` is {g.names.show(t)}, not a functor", e.pos)
        return _apply_fn(f, t, e, s, kwargs_ok={NAME_KW: Kw(STR)})
    if f in s.defs:
        return _apply_fn(f, s.defs[f], e, s, kwargs_ok={})
    if f in g.functors:
        return _apply_functor(g.functors[f], e, s)
    if f in BUILTINS:
        return _builtin(e, s)
    if f == s.d.name:
        raise fail(f"`{f}` cannot call itself: definitions are not recursive", e.pos)
    raise fail(f"unknown functor `{f}` (a def may use only defs above it)", e.pos)


def _kwargs(e: Call, allowed: dict[str, Kw], s: _Scope, what: str) -> None:
    g = s.g
    given = set()
    for key, v in e.kwargs:
        if key not in allowed:
            known = ", ".join(sorted(allowed)) or "none"
            raise fail(f"{what} has no parameter `{key}` you can set (parameters: {known})", v.pos)
        t = _type(v, s)
        if not sub(t, allowed[key].type):
            raise fail(f"{what}({key}=...): expected {g.names.show(allowed[key].type)}, got {g.names.show(t)}", v.pos)
        given.add(key)
    missing = [k for k, kw in allowed.items() if kw.required and k not in given]
    if missing:
        raise fail(f"{what} needs {', '.join(f'{k}=...' for k in missing)}", e.pos)


def _apply_fn(name: str, t: FnT, e: Call, s: _Scope, kwargs_ok: dict[str, Kw]) -> Type:
    if len(e.args) > len(t.params):
        raise fail(f"`{name}` takes {len(t.params)} argument(s), got {len(e.args)}", e.pos)
    for i, p in enumerate(t.params):
        if i >= len(e.args):
            if not p.optional:
                raise fail(f"`{name}` needs argument {i + 1} ({s.g.names.show(p.type)})", e.pos)
            continue
        _arg(f"`{name}`", i, _type(e.args[i], s), p.type, e.args[i].pos, s.g)
    _kwargs(e, kwargs_ok, s, f"`{name}`")
    return t.result


def _apply_functor(ft: FunctorType, e: Call, s: _Scope) -> Type:
    g = s.g
    if len(e.args) > len(ft.positional):
        takes = ", ".join(g.names.show(g.module(r.name)) for r in ft.positional) or "no module arguments"
        raise fail(f"`{ft.id}` takes {takes}; got {len(e.args)} argument(s)", e.pos)
    for i, (arg, req) in enumerate(zip(e.args, ft.positional, strict=False)):
        _arg(f"`{ft.id}`", i, _type(arg, s), param_type(req), arg.pos, g)
    for i, req in enumerate(ft.positional):  # the mind itself is never resolved implicitly: it must be passed
        if req.name == SELF_INTERFACE and i >= len(e.args) and req.name not in dict(e.kwargs):
            raise fail(f"`{ft.id}` needs argument {i + 1}, `me` (Self): write `{ft.id}(me)`", e.pos)
    allowed = {k: Kw(p.scalar()) for k, p in ft.params.items()}
    for i, req in enumerate(ft.positional):  # a binding may also be written by its interface name
        if req.name.isidentifier():
            if req.name in dict(e.kwargs) and i < len(e.args):
                raise fail(f"`{ft.id}`: {req.name} is given twice (by position and by name)", e.pos)
            allowed[req.name] = Kw(param_type(req))
    if ft.kind not in ("llm", "organizer", "harness"):  # kernel members are named by their place in the mind
        allowed[NAME_KW] = Kw(STR)
    _kwargs(e, allowed, s, f"`{ft.id}`")
    return ft.result


def _builtin(e: Call, s: _Scope) -> Type:
    g = s.g
    if e.func == "compose":
        if e.args:
            raise fail("`compose` takes only keyword arguments (envs=..., organizer=..., harness=..., llm=...)", e.pos)
        _kwargs(e, g.kwargs("compose"), s, "`compose`")
        return MIND
    if e.func == "extend":
        if len(e.args) != 1:
            raise fail("`extend` takes one mind to extend, e.g. `extend(operator(me), add=[...])`", e.pos)
        _arg("`extend`", 0, _type(e.args[0], s), MIND, e.args[0].pos, g)
        _kwargs(e, g.kwargs("extend"), s, "`extend`")
        return MIND
    if e.func == "operator":
        if len(e.args) != 1 or e.kwargs:
            raise fail("write `operator(me)`", e.pos)
        _arg("`operator`", 0, _type(e.args[0], s), SELF, e.args[0].pos, g)
        return MIND
    if len(e.args) != 1 or e.kwargs or not isinstance(e.args[0], Lit) or not isinstance(e.args[0].value, str):
        raise fail('write `blob("sha256:<hash>")` with the hash as a string literal', e.pos)
    return STR
