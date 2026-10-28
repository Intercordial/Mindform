"""The router: which LLM backend serves a wake, by route (interactive or background).

A module of kind "router" over the composition's backends (`llm*`): its route
table names the backend instance of each route, so two routes may share one
instance (the usual case) or use different models. Changing a route in
mind.toml replaces the router (and any backend no route uses any more) at the
next wake boundary, like any other member. A route table that names a backend
the composition lacks is refused when the composition is resolved, before any
member is bound.
"""

from __future__ import annotations

from mindform.env.compose import CompositionError
from mindform.llm.base import LLMBackend
from mindform.module import Interface, Module, Requirement

ROUTER = Interface("router", 1)


class Router(Module):
    kind = "router"
    name = "router"
    provides = (ROUTER,)
    requires = (Requirement("llm", 1, many=True),)

    def __init__(self, routes: dict[str, str], name: str | None = None) -> None:
        """`routes`: route -> instance name of the backend that serves it."""
        super().__init__(name)
        self.routes = dict(routes)
        self._backends: dict[str, LLMBackend] = {}

    def _table(self, provider: Module | list[Module] | None) -> dict[str, LLMBackend]:
        backends = {b.name: b for b in (provider if isinstance(provider, list) else [])}
        missing = sorted(set(self.routes.values()) - set(backends))
        if missing:
            have = ", ".join(sorted(backends)) or "none"
            raise CompositionError(f"router: no llm member named {', '.join(missing)} (members: {have})")
        return {route: backends[inst] for route, inst in self.routes.items()}  # type: ignore[misc]

    def check_bindings(self, bindings: dict[str, Module | list[Module] | None]) -> None:
        """Every route's backend must be among the `llm` members: checked at resolution, before any bind."""
        self._table(bindings.get("llm"))

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        super().bind(name, provider)
        if name == "llm":
            self._backends = self._table(provider)

    def pick(self, route: str) -> LLMBackend:
        try:
            return self._backends[route]
        except KeyError:
            raise KeyError(
                f"no backend for route {route!r} (routes: {', '.join(sorted(self.routes)) or 'none'})"
            ) from None
