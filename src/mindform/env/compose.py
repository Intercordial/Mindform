"""Composition of environment modules.

- Independent modules compose in parallel: namespaces must not collide; the
  empty composition is the unit.
- Dependent modules receive their dependencies as constructor arguments
  (functor style). A composition must contain every dependency of every
  member, and members start in dependency order (a DAG) and stop in reverse.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from mindform.env.base import ActionResult, ActionSpec, Env, EnvContext
from mindform.perception import StreamSpec


class CompositionError(ValueError):
    pass


class Composite:
    """A set of environment modules seen by one mind."""

    def __init__(self, modules: Iterable[Env | Composite] = ()) -> None:
        flat: list[Env] = []
        for m in modules:
            flat.extend(m.modules if isinstance(m, Composite) else [m])
        names: dict[str, Env] = {}
        for m in flat:
            if m.name in names:
                if names[m.name] is m:
                    continue  # the same module listed twice is idempotent
                raise CompositionError(f"namespace conflict: two modules are named {m.name!r}")
            names[m.name] = m
        self.modules: list[Env] = list(names.values())
        self._check_deps()
        self.modules = self._topo_order()

    def _check_deps(self) -> None:
        members = {id(m) for m in self.modules}
        for m in self.modules:
            for d in m.deps():
                if id(d) not in members:
                    raise CompositionError(f"module {m.name!r} depends on {d.name!r}, which is not in the composition")

    def _topo_order(self) -> list[Env]:
        order: list[Env] = []
        state: dict[int, int] = {}  # 1 = visiting, 2 = done

        def visit(m: Env) -> None:
            s = state.get(id(m))
            if s == 2:
                return
            if s == 1:
                raise CompositionError(f"dependency cycle through {m.name!r}")
            state[id(m)] = 1
            for d in m.deps():
                visit(d)
            state[id(m)] = 2
            order.append(m)

        for m in sorted(self.modules, key=lambda e: e.name):
            visit(m)
        return order

    # ---- signature -------------------------------------------------------
    def get(self, name: str) -> Env | None:
        return next((m for m in self.modules if m.name == name), None)

    def actions(self) -> dict[str, tuple[Env, ActionSpec]]:
        """Qualified action name ("env.action") -> (module, spec), sorted by name."""
        out: dict[str, tuple[Env, ActionSpec]] = {}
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

    # ---- lifecycle -------------------------------------------------------------
    async def start(self, make_ctx: Any) -> None:
        """Start modules in dependency order. `make_ctx(module) -> EnvContext`."""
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


def compose(*modules: Env | Composite) -> Composite:
    return Composite(modules)
