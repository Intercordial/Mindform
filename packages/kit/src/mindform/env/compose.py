"""Composition of modules.

- Independent modules compose in parallel: namespaces must not collide; the
  empty composition is the unit.
- Dependent modules declare required interfaces (name, major version, optional
  structural Protocol) that are resolved against the members' provided
  interfaces when the composition is formed: exactly one provider per
  requirement (found by interface, or named by an explicit bind), all of them
  for a `many` requirement. Sharing is reference: several members may bind the
  same provider. A composition must contain every dependency of every member,
  and members start in dependency order (a DAG) and stop in reverse.
- A plan (instance name -> functor) can be checked statically from the
  functors' types alone, before anything is instantiated (`Composite.check`,
  `Composite.resolve_plan`); only the Protocol check needs instances.
- Forming a composition is all or nothing: the members are bound only after
  every requirement resolved and every member accepted its providers
  (`Module.check_bindings`); if a bind still fails, the bindings the members
  had before are restored.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from mindform.env.base import ActionResult, ActionSpec, Env, EnvContext, Interface, Requirement, SegmentDecl
from mindform.module import Module, Signature, bound_members, check_name, reserved_kind
from mindform.perception import StreamSpec

if TYPE_CHECKING:
    from mindform.catalog import Functor

Binds = dict[tuple[str, str], str]  # (instance name, interface name) -> provider instance name
Binding = Module | list[Module] | None


class CompositionError(ValueError):
    pass


class Typed(Protocol):
    """What resolution needs from a member: an instance (structural check) or a functor's type (static)."""

    name: str
    provides: tuple[Interface, ...]
    requires: tuple[Requirement, ...]


@dataclass(frozen=True)
class _Static:
    """A planned instance, typed by its functor; stands in for the member in a static check."""

    name: str
    provides: tuple[Interface, ...]
    requires: tuple[Requirement, ...]


def resolve(modules: list[Module], binds: Binds | None = None) -> dict[tuple[str, str], Binding]:
    """Match every member's required interfaces to providers among the members (pure: binds nothing).

    Returns {(module name, interface name): provider, None for an absent optional requirement, or the list of
    providers of a `many` requirement}. Raises CompositionError for a missing, ambiguous, wrong-version or
    structurally incompatible provider, or an explicit bind that does not fit.
    """
    return _resolve(modules, binds or {}, structural=True)


def _resolve(members: list[Any], binds: Binds, *, structural: bool) -> dict[tuple[str, str], Any]:
    by_name = {m.name: m for m in members}
    for (name, iface), target in sorted(binds.items()):
        m = by_name.get(name)
        if m is None:
            raise CompositionError(f"bind {name}.{iface}: {name!r} is not in the composition")
        if not any(r.name == iface for r in m.requires):
            raise CompositionError(f"bind {name}.{iface}: module {name!r} does not require {iface!r}")
        if target not in by_name:
            raise CompositionError(f"bind {name}.{iface} = {target!r}: {target!r} is not in the composition")
    out: dict[tuple[str, str], Any] = {}
    for m in members:
        for req in m.requires:
            explicit = binds.get((m.name, req.name))
            candidates = [by_name[explicit]] if explicit is not None else [p for p in members if p is not m]
            offers = [(p, i) for p in candidates for i in p.provides if i.name == req.name]
            fits, wrong = [], []
            for p, i in offers:
                if i.version != req.version:
                    wrong.append((p, f"version {i.version}"))
                elif structural and i.protocol is not None and not isinstance(p, i.protocol):
                    wrong.append((p, "an incompatible implementation"))
                else:
                    fits.append(p)
            if explicit is not None and not offers:
                raise CompositionError(f"bind {m.name}.{req.name} = {explicit!r}: it does not provide {_req(req)}")
            if wrong and (req.many or not fits):
                p, why = wrong[0]
                raise CompositionError(f"module {m.name!r} requires {_req(req)}, but {p.name!r} offers {why}")
            if req.many:
                out[(m.name, req.name)] = sorted(fits, key=lambda p: p.name)
            elif len(fits) > 1:
                raise CompositionError(
                    f"module {m.name!r} requires {_req(req)}, provided by several: {', '.join(p.name for p in fits)}"
                )
            elif fits:
                out[(m.name, req.name)] = fits[0]
            elif req.optional:
                out[(m.name, req.name)] = None
            else:
                raise CompositionError(f"module {m.name!r} requires {_req(req)}, which no module provides")
    return out


def _req(req: Requirement) -> str:
    return f"{req.name} v{req.version}"


def _check_reserved(name: str, kind: str) -> None:
    """The kernel members' instance names belong to their kinds: no environment may be named `codec`."""
    expected = reserved_kind(name)
    if expected is not None and kind != expected:
        raise CompositionError(
            f"instance name {name!r} is reserved for the mind's {expected} member; a {kind} cannot take it"
        )


def _members(binding: Any) -> list[Any]:
    return binding if isinstance(binding, list) else ([] if binding is None else [binding])


def _topo_order(members: list[Any], deps_of: Callable[[Any], list[Any]]) -> list[Any]:
    """Members in dependency order (ties broken by name); raises CompositionError on a cycle."""
    order: list[Any] = []
    state: dict[int, int] = {}  # 1 = visiting, 2 = done

    def visit(m: Any) -> None:
        s = state.get(id(m))
        if s == 2:
            return
        if s == 1:
            raise CompositionError(f"dependency cycle through {m.name!r}")
        state[id(m)] = 1
        for d in deps_of(m):
            visit(d)
        state[id(m)] = 2
        order.append(m)

    for m in sorted(members, key=lambda e: e.name):
        visit(m)
    return order


class Composite:
    """A set of named module instances seen by one mind."""

    def __init__(
        self, modules: Iterable[Module | Composite] = (), *, bind: bool = True, binds: Binds | None = None
    ) -> None:
        """Form a composition. With bind=False it is only checked (a dry run): members are not bound.
        `binds` names providers explicitly ({(instance, interface): provider instance}) where the interface
        search would be ambiguous. Binding is all or nothing: nothing is bound before every check passed, and a
        bind that fails leaves every member with the bindings it had."""
        flat: list[Module] = []
        for m in modules:
            flat.extend(m.modules if isinstance(m, Composite) else [m])
        names: dict[str, Module] = {}
        for m in flat:
            if m.name in names:
                if names[m.name] is m:
                    continue  # the same module listed twice is idempotent
                raise CompositionError(f"namespace conflict: two modules are named {m.name!r}")
            _check_reserved(m.name, m.kind)
            names[m.name] = m
        self.modules: list[Module] = list(names.values())
        self.segments()  # segment names must be unique within each module
        self.binds: Binds = dict(binds or {})
        bindings = resolve(self.modules, self.binds)
        self._check_deps(bindings)
        self.modules = _topo_order(self.modules, lambda m: self._deps(m, bindings))
        self.bindings = bindings
        for m in self.modules:  # every member may refuse its providers, before any member is touched
            m.check_bindings({iface: p for (name, iface), p in bindings.items() if name == m.name})
        if bind:  # only a composition that checks out touches its members
            self._bind_all(bindings)

    def _bind_all(self, bindings: dict[tuple[str, str], Binding]) -> None:
        """Bind every member; if one bind fails, restore the bindings every touched member had before."""
        by_name = {m.name: m for m in self.modules}
        before = {name: dict(m.bound) for name, m in by_name.items()}
        touched: list[str] = []
        try:
            for (module, iface), provider in sorted(bindings.items()):
                if module not in touched:
                    touched.append(module)
                by_name[module].bind(iface, provider)
        except BaseException:
            for name in reversed(touched):
                m, old = by_name[name], before[name]
                for iface, provider in old.items():
                    with contextlib.suppress(Exception):
                        m.bind(iface, provider)
                m.bound = dict(old)
            raise

    @classmethod
    def view(cls, modules: Iterable[Module]) -> Composite:
        """A view over members of a composition that is already formed, in the given order: nothing is resolved,
        bound or checked (e.g. the environments of a mind, as the organizer and the codecs see them)."""
        out = cls.__new__(cls)
        out.modules = list(modules)
        out.binds = {}
        out.bindings = {}
        return out

    def _deps(self, m: Module, bindings: dict[tuple[str, str], Binding]) -> list[Module]:
        """Constructor dependencies plus the providers this composition resolves (not bindings left over from an
        earlier composition)."""
        old = bound_members(getattr(m, "bound", {}))
        static = [d for d in m.deps() if not any(d is o for o in old)]
        resolved = [p for (name, _), b in bindings.items() if name == m.name for p in _members(b)]
        return [*static, *(p for p in resolved if not any(p is d for d in static))]

    def _check_deps(self, bindings: dict[tuple[str, str], Binding]) -> None:
        members = {id(m) for m in self.modules}
        for m in self.modules:
            for d in self._deps(m, bindings):
                if id(d) not in members:
                    raise CompositionError(f"module {m.name!r} depends on {d.name!r}, which is not in the composition")

    @staticmethod
    def check(plan: dict[str, Functor], binds: Binds | None = None) -> list[str]:
        """Statically check a plan (instance name -> functor) from the functors' types alone: names (the kernel
        members' names are reserved for their kinds), missing, ambiguous and wrong-version providers, explicit
        binds and the dependency DAG. Protocols need instances and are checked when the composition is formed.
        Returns the start order (dependency order, ties by name); raises CompositionError (ValueError for an
        invalid instance name)."""
        members, bindings = Composite._resolve_plan(plan, binds)
        by_name = {m.name: m for m in members}

        def deps_of(m: _Static) -> list[_Static]:
            return [by_name[p.name] for (name, _), b in bindings.items() if name == m.name for p in _members(b)]

        return [m.name for m in _topo_order(members, deps_of)]

    @staticmethod
    def resolve_plan(plan: dict[str, Functor], binds: Binds | None = None) -> dict[tuple[str, str], Any]:
        """The bindings a plan resolves to from the functors' types alone: {(instance, interface): provider
        instance name, None for an absent optional requirement, or the sorted names of a `many` requirement's
        providers}. What the composition of the plan's instances binds, provider for provider (the structural
        check aside). Raises CompositionError like `check`."""
        _, bindings = Composite._resolve_plan(plan, binds)
        out: dict[tuple[str, str], Any] = {}
        for key, b in bindings.items():
            out[key] = [p.name for p in b] if isinstance(b, list) else (None if b is None else b.name)
        return out

    @staticmethod
    def _resolve_plan(
        plan: dict[str, Functor], binds: Binds | None
    ) -> tuple[list[_Static], dict[tuple[str, str], Any]]:
        members: list[_Static] = []
        for name, f in sorted(plan.items()):
            requires, provides = f.type()
            _check_reserved(check_name("module", name), f.kind)
            members.append(_Static(name, provides, requires))
        return members, _resolve(members, binds or {}, structural=False)

    # ---- signature -------------------------------------------------------
    def get(self, name: str) -> Module | None:
        return next((m for m in self.modules if m.name == name), None)

    def envs(self) -> list[Env]:
        """The environment members, by name."""
        return sorted((m for m in self.modules if isinstance(m, Env)), key=lambda e: e.name)

    def by_kind(self, kind: str) -> list[Module]:
        return sorted((m for m in self.modules if m.kind == kind), key=lambda m: m.name)

    def signatures(self) -> list[Signature]:
        """The members' full signatures, by name (deterministic)."""
        return [m.signature() for m in sorted(self.modules, key=lambda m: m.name)]

    def actions(self) -> dict[str, tuple[Env, ActionSpec]]:
        """Qualified action name ("env.action") -> (module, spec), sorted by name."""
        out: dict[str, tuple[Env, ActionSpec]] = {}
        for m in self.envs():
            for a in m.actions():
                q = f"{m.name}.{a.name}"
                if q in out:
                    raise CompositionError(f"action name conflict: {q}")
                out[q] = (m, a)
        return dict(sorted(out.items()))

    def streams(self) -> dict[str, StreamSpec]:
        out: dict[str, StreamSpec] = {}
        for m in self.envs():
            for s in m.streams():
                q = f"{m.name}.{s.name}"
                if q in out:
                    raise CompositionError(f"stream name conflict: {q}")
                out[q] = s
        return dict(sorted(out.items()))

    def signature(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return tuple(self.actions()), tuple(self.streams())

    # ---- context ------------------------------------------------------------
    def instructions(self) -> list[tuple[str, str]]:
        return [(m.name, t) for m in self.envs() if (t := m.instructions())]

    def observe(self) -> list[tuple[str, str]]:
        return [(m.name, t) for m in self.envs() if (t := m.observe())]

    def segments(self) -> dict[str, tuple[Env, SegmentDecl]]:
        """Context segments the environments offer: "module/segment" -> (module, declaration), sorted by key."""
        out: dict[str, tuple[Env, SegmentDecl]] = {}
        for m in self.envs():
            for d in m.segments():
                q = f"{m.name}/{d.name}"
                if q in out:
                    raise CompositionError(f"segment name conflict: {q}")
                out[q] = (m, d)
        return dict(sorted(out.items()))

    # ---- lifecycle -------------------------------------------------------------
    async def start(self, make_ctx: Any) -> None:
        """Start modules in dependency order. `make_ctx(module) -> ModuleContext`."""
        for m in self.modules:
            ctx: EnvContext = make_ctx(m)
            await m.start(ctx)

    async def stop(self) -> None:
        for m in reversed(self.modules):
            await m.stop()

    async def act(self, qualified: str, args: dict[str, Any]) -> ActionResult:
        entry = self.actions().get(qualified)
        if entry is None:
            return ActionResult(f"unknown action {qualified}", is_error=True)
        module, spec = entry
        return await module.act(spec.name, args)


EMPTY = Composite()


def compose(*modules: Module | Composite) -> Composite:
    return Composite(modules)
