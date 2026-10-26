"""Composition of modules.

- Independent modules compose in parallel: namespaces must not collide; the
  empty composition is the unit.
- Dependent modules receive their dependencies as constructor arguments
  (functor style), or declare required interfaces (name, major version,
  optional structural Protocol) that are resolved against the members'
  provided interfaces when the composition is formed. A composition must
  contain every dependency of every member, and members start in dependency
  order (a DAG) and stop in reverse.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from mindform.env.base import ActionResult, ActionSpec, Module, ModuleContext, Requirement, SegmentDecl
from mindform.perception import StreamSpec


class CompositionError(ValueError):
    pass


def resolve(modules: list[Module]) -> dict[tuple[str, str], Module | None]:
    """Match every member's required interfaces to providers among the members (pure: binds nothing).

    Returns {(module name, interface name): provider or None for an absent optional requirement}. Raises
    CompositionError for a missing, ambiguous, wrong-version or structurally incompatible provider.
    """
    out: dict[tuple[str, str], Module | None] = {}
    for m in modules:
        for req in m.requires:
            offers = [(p, i) for p in modules if p is not m for i in p.provides if i.name == req.name]
            fits = [
                p for p, i in offers if i.version == req.version and (i.protocol is None or isinstance(p, i.protocol))
            ]
            if len(fits) > 1:
                raise CompositionError(
                    f"module {m.name!r} requires {_req(req)}, provided by several: {', '.join(p.name for p in fits)}"
                )
            if fits:
                out[(m.name, req.name)] = fits[0]
            elif offers:
                p, i = offers[0]
                why = f"version {i.version}" if i.version != req.version else "an incompatible implementation"
                raise CompositionError(f"module {m.name!r} requires {_req(req)}, but {p.name!r} offers {why}")
            elif req.optional:
                out[(m.name, req.name)] = None
            else:
                raise CompositionError(f"module {m.name!r} requires {_req(req)}, which no module provides")
    return out


def _req(req: Requirement) -> str:
    return f"{req.name} v{req.version}"


class Composite:
    """A set of modules seen by one mind."""

    def __init__(self, modules: Iterable[Module | Composite] = (), *, bind: bool = True) -> None:
        """Form a composition. With bind=False it is only checked (a dry run): members are not bound."""
        flat: list[Module] = []
        for m in modules:
            flat.extend(m.modules if isinstance(m, Composite) else [m])
        names: dict[str, Module] = {}
        for m in flat:
            if m.name in names:
                if names[m.name] is m:
                    continue  # the same module listed twice is idempotent
                raise CompositionError(f"namespace conflict: two modules are named {m.name!r}")
            names[m.name] = m
        self.modules: list[Module] = list(names.values())
        self.segments()  # segment names must be unique within each module
        bindings = resolve(self.modules)
        self._check_deps(bindings)
        self.modules = self._topo_order(bindings)
        if bind:  # only a composition that checks out touches its members
            by_name = {m.name: m for m in self.modules}
            for (module, iface), provider in sorted(bindings.items()):
                by_name[module].bind(iface, provider)

    def _deps(self, m: Module, bindings: dict[tuple[str, str], Module | None]) -> list[Module]:
        """Constructor dependencies plus the providers this composition resolves (not bindings left over from an
        earlier composition)."""
        old = [p for p in getattr(m, "bound", {}).values() if p is not None]
        static = [d for d in m.deps() if not any(d is o for o in old)]
        resolved = [p for (name, _), p in bindings.items() if name == m.name and p is not None]
        return [*static, *(p for p in resolved if not any(p is d for d in static))]

    def _check_deps(self, bindings: dict[tuple[str, str], Module | None]) -> None:
        members = {id(m) for m in self.modules}
        for m in self.modules:
            for d in self._deps(m, bindings):
                if id(d) not in members:
                    raise CompositionError(f"module {m.name!r} depends on {d.name!r}, which is not in the composition")

    def _topo_order(self, bindings: dict[tuple[str, str], Module | None]) -> list[Module]:
        order: list[Module] = []
        state: dict[int, int] = {}  # 1 = visiting, 2 = done

        def visit(m: Module) -> None:
            s = state.get(id(m))
            if s == 2:
                return
            if s == 1:
                raise CompositionError(f"dependency cycle through {m.name!r}")
            state[id(m)] = 1
            for d in self._deps(m, bindings):
                visit(d)
            state[id(m)] = 2
            order.append(m)

        for m in sorted(self.modules, key=lambda e: e.name):
            visit(m)
        return order

    # ---- signature -------------------------------------------------------
    def get(self, name: str) -> Module | None:
        return next((m for m in self.modules if m.name == name), None)

    def actions(self) -> dict[str, tuple[Module, ActionSpec]]:
        """Qualified action name ("module.action") -> (module, spec), sorted by name."""
        out: dict[str, tuple[Module, ActionSpec]] = {}
        for m in self.modules:
            for a in m.actions():
                q = f"{m.name}.{a.name}"
                if q in out:
                    raise CompositionError(f"action name conflict: {q}")
                out[q] = (m, a)
        return dict(sorted(out.items()))

    def streams(self) -> dict[str, StreamSpec]:
        out: dict[str, StreamSpec] = {}
        for m in self.modules:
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
        return [(m.name, t) for m in sorted(self.modules, key=lambda e: e.name) if (t := m.instructions())]

    def observe(self) -> list[tuple[str, str]]:
        return [(m.name, t) for m in sorted(self.modules, key=lambda e: e.name) if (t := m.observe())]

    def segments(self) -> dict[str, tuple[Module, SegmentDecl]]:
        """Context segments the members offer: "module/segment" -> (module, declaration), sorted by key."""
        out: dict[str, tuple[Module, SegmentDecl]] = {}
        for m in self.modules:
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
            ctx: ModuleContext = make_ctx(m)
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
