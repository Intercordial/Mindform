"""Evaluation of a definition program to its plan (docs/design/R2.md §2.4–2.5, spec/definition.md [D-4], [D-5]).

Evaluation is symbolic and pure: `mind(ME)` is computed with a placeholder for
the mind itself, and no module is built. Every application of a catalog
functor is a new node (generative); a value bound with `x = ...` and used
twice is the same node (sharing is reference); a module passed as a positional
argument becomes an explicit binding. The result is a `Plan`: the members by
instance name, the LLM routes and their parameters. Two programs with the same
plan are the same design.

`me` is opaque: it may only be passed on, to `design` (the fixed point) and to
`operator` (the operator's design, which contains `design(me)`). Extending or
listing `me` would define the mind in terms of itself being built.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mindform.definition.check import Checked, Globals
from mindform.definition.syntax import ENTRY, Call, Def, DictE, Expr, ListE, Lit, Pos, Splat, Var, fail
from mindform.definition.types import SELF_INTERFACE
from mindform.module import check_name, reserved_kind

ROUTES = ("interactive", "background")  # required LLM routes, in this order (then any others, sorted)
BLOB_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
MAX_MEMBERS = 64
MAX_STEPS = 50_000  # expressions evaluated, all defs included: defs applying defs cannot blow up
MAX_LIST = 128  # items in one list
MAX_NODES = 256  # functor applications
KERNEL_PROVIDER = "kernel"  # the member a `me` argument binds to: the kernel serves the mind's own interface


class _Me:
    def __repr__(self) -> str:
        return "me"


ME = _Me()


class Node:
    """One application of a catalog functor (compared by identity: the same node is the same instance)."""

    __slots__ = ("functor", "kind", "args", "deps", "name", "pos", "origin")

    def __init__(
        self, functor: str, kind: str, args: dict[str, Any], deps: list, name: str | None, pos: Pos, origin=""
    ):
        self.functor, self.kind, self.args, self.deps, self.name, self.pos = functor, kind, args, deps, name, pos
        self.origin = origin  # "" for the program being evaluated, else the program it comes from

    def label(self) -> str:
        return self.name or self.functor

    def where(self) -> str:
        return f"line {self.pos.line}" + (f" of {self.origin}" if self.origin else "")


@dataclass
class MindV:
    """A mind structure being built: what `compose` / `extend` / `operator` return."""

    envs: list[Node]
    organizer: Node
    harness: Node
    llm: dict[str, Node]
    params: dict[str, Any] = field(default_factory=dict)
    tune: dict[str, dict[str, Any]] = field(default_factory=dict)  # instance -> parameter -> value
    removed: dict[str, Pos] = field(default_factory=dict)
    binds: dict[tuple[str, str], tuple[str, Pos]] = field(default_factory=dict)  # (instance, iface) -> provider
    pos: Pos = Pos(0, 0)  # the call that built this structure (errors about the whole mind point here)


@dataclass(frozen=True)
class FnV:
    kind: str  # "functor" | "def" | "operator"
    name: str


@dataclass(frozen=True)
class Member:
    name: str
    functor: str
    kind: str
    args: dict[str, Any]  # the parameters the program set (sorted by name)
    binds: dict[str, str]  # interface -> provider instance, for explicit (positional) arguments
    line: int = 0

    def key(self) -> dict[str, Any]:
        return {"functor": self.functor, "args": self.args, "binds": self.binds}


@dataclass(frozen=True)
class Plan:
    members: dict[str, Member]  # by instance name, sorted; no kernel, codec or router (the kernel adds them)
    routes: dict[str, str]  # LLM route -> member name
    params: dict[str, Any]  # LLM route -> parameter overrides
    warnings: tuple[str, ...] = ()

    def to_json(self) -> str:
        data = {
            "members": {n: m.key() for n, m in self.members.items()},
            "routes": self.routes,
            "params": self.params,
        }
        return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    def envs(self) -> list[str]:
        return [n for n, m in self.members.items() if m.kind == "env"]


OPERATOR_ORIGIN = "the operator's design"


class Evaluator:
    def __init__(
        self, checked: Checked, g: Globals, operator: Callable[[], MindV] | None = None, origin: str = ""
    ) -> None:
        self.checked, self.g, self._operator, self.origin = checked, g, operator, origin
        self.warnings: list[str] = []
        self.steps = 0
        self.nodes = 0

    # ---- entry --------------------------------------------------------------------------------------
    def mind(self) -> MindV:
        v = self._call_def(self.checked.program.entry, [ME], self.checked.program.entry.pos)
        assert isinstance(v, MindV)  # the type checker guarantees it
        return v

    def plan(self) -> Plan:
        return build_plan(self.mind(), self.warnings)

    # ---- expressions ---------------------------------------------------------------------------------
    def _defs(self) -> dict[str, Def]:
        return {d.name: d for d in self.checked.program.defs}

    def _call_def(self, d: Def, args: list[Any], at: Pos) -> Any:
        env: dict[str, Any] = {p.name: a for p, a in zip(d.params, args, strict=True)}
        for let in d.lets:
            env[let.name] = self._eval(let.expr, env)
        return self._eval(d.ret, env)

    def _eval(self, e: Expr | Splat, env: dict[str, Any]) -> Any:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise fail(f"the definition takes too long to evaluate (more than {MAX_STEPS} steps)", e.pos)
        if isinstance(e, Lit):
            return e.value
        if isinstance(e, Var):
            if e.name in env:
                return env[e.name]
            if e.name in self._defs():
                return FnV("def", e.name)
            if e.name in self.g.functors:
                return FnV("functor", e.name)
            return FnV("operator", e.name)  # the only builtin that is a value (checked)
        if isinstance(e, ListE):
            out: list[Any] = []
            for item in e.items:
                v = self._eval(item.expr if isinstance(item, Splat) else item, env)
                if v is ME:
                    raise fail("`me` is the mind itself and cannot be listed", item.pos)
                out.extend(v if isinstance(item, Splat) else [v])
                if len(out) > MAX_LIST:
                    raise fail(f"a list may hold at most {MAX_LIST} items", item.pos)
            return out
        if isinstance(e, DictE):
            out_d = {}
            for k, v in e.items:
                val = self._eval(v, env)
                if val is ME:
                    raise fail("`me` is the mind itself and cannot be stored in a dictionary", v.pos)
                out_d[k] = val
            return out_d
        assert isinstance(e, Call)
        return self._call(e, env)

    def _call(self, e: Call, env: dict[str, Any]) -> Any:
        args = [self._eval(a, env) for a in e.args]
        kwargs = {k: self._eval(v, env) for k, v in e.kwargs}
        if e.func in env:
            f = env[e.func]
        elif e.func in self._defs():
            f = FnV("def", e.func)
        elif e.func in self.g.functors:
            f = FnV("functor", e.func)
        else:
            return self._builtin(e, args, kwargs)
        return self._apply(f, args, kwargs, e)

    def _apply(self, f: FnV, args: list[Any], kwargs: dict[str, Any], e: Call) -> Any:
        if f.kind == "def":
            if kwargs:
                raise fail(f"`{f.name}` is a def: it takes no keyword arguments (not even name=)", e.pos)
            return self._call_def(self._defs()[f.name], args, e.pos)
        if f.kind == "operator":
            return self._operator_of(args[0], e)
        ft = self.g.functors[f.name]
        args = list(args)
        for i, req in enumerate(ft.positional):  # bindings written by interface name
            if req.name in kwargs:
                while len(args) <= i:
                    args.append(None)
                args[i] = kwargs.pop(req.name)
        deps: list[tuple[str, Any]] = []
        for arg, req in zip(args, ft.positional, strict=False):
            if arg is None:
                continue  # omitted: resolved by interface in the composition
            if req.name == SELF_INTERFACE:
                if arg is not ME:
                    raise fail(f"`{ft.id}` takes `me`, the mind itself (the fixed point), not another mind", e.pos)
            elif not isinstance(arg, Node):  # the checker allows only modules here
                raise fail(f"`{ft.id}`: argument for {req.name} is not a module", e.pos)
            deps.append((req.name, arg))
        name = kwargs.pop("name", None)
        if name is not None:
            try:
                check_name("instance", name)
            except ValueError as exc:
                raise fail(str(exc), e.pos) from None
            if ft.kind == "env" and reserved_kind(name) is not None:
                raise fail(f"the instance name {name!r} is reserved for the mind's {reserved_kind(name)}", e.pos)
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise fail(f"too many functor applications (at most {MAX_NODES})", e.pos)
        return Node(ft.id, ft.kind, dict(sorted(kwargs.items())), deps, name, e.pos, self.origin)

    def _operator_of(self, arg: Any, e: Call) -> MindV:
        if arg is not ME:
            raise fail("write `operator(me)`: the operator's design is a design of the mind itself", e.pos)
        if self._operator is None:
            raise fail("there is no operator design here", e.pos)
        m = self._operator()
        m.pos = e.pos
        return m

    def _builtin(self, e: Call, args: list[Any], kwargs: dict[str, Any]) -> Any:
        if e.func == "blob":
            ref = args[0]
            if not BLOB_RE.match(ref):
                raise fail('a blob is `blob("sha256:<64 hexadecimal digits>")`', e.pos)
            return ref
        if e.func == "operator":
            return self._operator_of(args[0], e)
        if e.func == "compose":
            return MindV(
                envs=list(kwargs["envs"]),
                organizer=kwargs["organizer"],
                harness=kwargs["harness"],
                llm=dict(kwargs["llm"]),
                params=dict(kwargs.get("params") or {}),
                pos=e.pos,
            )
        base = args[0]
        if base is ME:
            raise fail("`me` is the mind itself; extend a mind structure such as `operator(me)`", e.pos)
        m = MindV(
            envs=list(base.envs),
            organizer=kwargs.get("organizer", base.organizer),
            harness=kwargs.get("harness", base.harness),
            llm={**base.llm, **(kwargs.get("llm") or {})},
            params=_merge(base.params, kwargs.get("params") or {}),
            tune={k: dict(v) for k, v in base.tune.items()},
            removed=dict(base.removed),
            binds=dict(base.binds),
            pos=e.pos,
        )
        for name in kwargs.get("remove") or []:
            before = len(m.envs)
            m.envs = [n for n in m.envs if n.label() != name]
            if len(m.envs) < before or name in _dep_labels(m.envs):
                m.removed[name] = e.pos  # still needed by another member: refused when the plan is built
            else:
                self.warnings.append(f"remove: there is no environment {name!r} (nothing removed)")
        m.envs.extend(kwargs.get("add") or [])
        for key, value in (kwargs.get("tune") or {}).items():
            inst, dot, param = key.partition(".")
            if not dot or not inst or not param:
                raise fail(f'tune keys are "instance.parameter", not {key!r}', e.pos)
            m.tune.setdefault(inst, {})[param] = value
        for key, provider in (kwargs.get("bind") or {}).items():
            inst, dot, iface = key.partition(".")
            if not dot or not inst or not iface or not isinstance(provider, str):
                raise fail(f'bind entries are "instance.interface": "provider instance", not {key!r}', e.pos)
            m.binds[(inst, iface)] = (provider, e.pos)
        return m


def _dep_labels(nodes: list[Node]) -> set[str]:
    out: set[str] = set()
    todo = list(nodes)
    while todo:
        for _, d in todo.pop().deps:
            if isinstance(d, Node) and d.label() not in out:
                out.add(d.label())
                todo.append(d)
    return out


def _merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = {k: dict(v) if isinstance(v, dict) else v for k, v in a.items()}
    for k, v in b.items():
        out[k] = {**out[k], **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _route_order(routes: dict[str, Any]) -> list[str]:
    return [*(r for r in ROUTES if r in routes), *sorted(r for r in routes if r not in ROUTES)]


def build_plan(m: MindV, warnings: list[str] | None = None) -> Plan:
    """The plan of a mind structure: every node reachable from it is a member (a module passed as an argument
    joins the mind with its dependent); names are checked; tuned values are applied."""
    warnings = list(warnings or [])
    missing = [r for r in ROUTES if r not in m.llm]
    if missing:
        raise fail(f"the mind needs LLM routes {', '.join(missing)} (llm={{...}})", m.pos)
    names: dict[int, str] = {}
    order: list[Node] = []

    def visit(n: Node) -> None:
        if id(n) in names:
            return
        names[id(n)] = ""  # placeholder: being visited
        for _, dep in n.deps:
            if isinstance(dep, Node):
                visit(dep)
        order.append(n)

    for n in [*m.envs, m.organizer, m.harness]:
        visit(n)
    routes = _route_order(m.llm)
    llm_nodes = [m.llm[r] for r in routes]
    first: dict[int, str] = {}
    for r, n in zip(routes, llm_nodes, strict=True):
        first.setdefault(id(n), r)
    for n in llm_nodes:
        visit(n)
    for n in order:
        if n.kind == "llm":
            names[id(n)] = "llm" if len(first) == 1 else f"llm_{first[id(n)]}"
        elif n.kind in ("organizer", "harness"):
            names[id(n)] = n.kind
        else:
            names[id(n)] = n.label()
    for role, n in (("organizer", m.organizer), ("harness", m.harness)):
        if n.kind != role:
            raise fail(f"{role}= must be the {role}, not {n.functor}", m.pos)
    by_name: dict[str, Node] = {}
    for n in order:
        name = names[id(n)]
        if name in by_name and by_name[name] is not n:
            other = by_name[name]
            same = (other.functor, other.args, [(i, names.get(id(d), d)) for i, d in other.deps]) == (
                n.functor,
                n.args,
                [(i, names.get(id(d), d)) for i, d in n.deps],
            )
            if same and other.origin != n.origin:  # added by the mind, later enabled by the operator too: one member
                continue
            raise fail(
                f"two instances are named {name!r} ({other.where()} and {n.where()}); "
                f'give one of them a name, e.g. {n.functor}(..., name="{name}_2")',
                m.pos,
            )
        by_name[name] = n
    if len(by_name) > MAX_MEMBERS:
        raise fail(f"too many members ({len(by_name)}; at most {MAX_MEMBERS})", m.pos)
    for name, at in m.removed.items():
        if name in by_name:
            users = [names[id(n)] for n in order if any(d is by_name[name] for _, d in n.deps)]
            why = f": {', '.join(users)} depends on it" if users else " (it is added again)"
            raise fail(f"cannot remove {name!r}{why}", at)
    selfs = [name for name, n in by_name.items() if any(d is ME for _, d in n.deps)]
    if len(selfs) > 1:  # none: a mind its operator gave no design environment (the fixed point is trivial)
        raise fail(f"a mind has at most one design(me), the fixed point (found: {', '.join(selfs)})", m.pos)
    members: dict[str, Member] = {}
    for name in sorted(by_name):
        n = by_name[name]
        args = dict(n.args)
        args.update(m.tune.get(name, {}))
        binds = {iface: (KERNEL_PROVIDER if d is ME else names[id(d)]) for iface, d in n.deps}
        args, binds = dict(sorted(args.items())), dict(sorted(binds.items()))
        members[name] = Member(name, n.functor, n.kind, args, binds, n.pos.line)
    for inst in sorted(m.tune):
        if inst not in members:
            warnings.append(f"tune: there is no instance {inst!r} (ignored)")
    for (inst, iface), (provider, at) in sorted(m.binds.items()):
        if inst not in members:
            warnings.append(f"bind: there is no instance {inst!r} (ignored)")
            continue
        if provider not in members:
            raise fail(f"bind {inst}.{iface}: there is no instance {provider!r}", at)
        mem = members[inst]
        if mem.binds.get(iface, provider) != provider:
            raise fail(f"bind {inst}.{iface}: it is already bound to {mem.binds[iface]!r} by an argument", at)
        members[inst] = Member(
            mem.name, mem.functor, mem.kind, mem.args, dict(sorted({**mem.binds, iface: provider}.items())), mem.line
        )
    route_names = {r: names[id(m.llm[r])] for r in routes}
    return Plan(members, route_names, {k: m.params[k] for k in sorted(m.params)}, tuple(warnings))


def evaluate(checked: Checked, g: Globals, operator: Callable[[], MindV] | None = None) -> Plan:
    """The plan of a checked program (`operator` gives the operator's design for `operator(me)`)."""
    return Evaluator(checked, g, operator).plan()


def operator_from(checked: Checked, g: Globals) -> Callable[[], MindV]:
    """`operator(me)` from the operator's own (generated) program; it may not refer to `operator` itself."""

    def run() -> MindV:
        return Evaluator(checked, g, operator=None, origin=OPERATOR_ORIGIN).mind()

    return run


__all__ = ["ENTRY", "ME", "Member", "MindV", "Node", "Plan", "build_plan", "evaluate", "operator_from"]
