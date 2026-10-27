"""What one mind may be, in one run: the bridge from definitions to compositions (docs/design/R2.md §3, §5).

`DesignSpace` holds a mind's catalog (the functors and their types), its
operator's configuration (the bounds and the operator's design) and the facts of
this run (the profile, what yields nothing, pre-built backends). It turns a
definition's source into a checked plan — strictly for a proposal, leniently
for a stored version ([D-10]) — and a plan into the member table the mind
instantiates: instance name -> (functor id, arguments), with the kernel's own
additions (the meta codec, the router over the LLM routes) and the backends
named as M8 named them (`llm` when every route shares one, else
`llm_<route>`), so the operator's design composes exactly as before R2.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mindform.definition.bounds import PINNED, Bounds, check_bounds, route_param_specs, spec_of
from mindform.definition.check import Globals, check
from mindform.definition.eval import Evaluator, MindV, Plan, operator_from
from mindform.definition.operator import ROUTES, operator_source
from mindform.definition.syntax import DefinitionError, parse
from mindform.definition.types import SELF_INTERFACE, ParamSpec

if TYPE_CHECKING:
    from mindform.catalog import Catalog
    from mindform.config import MindConfig

Table = dict[str, tuple[str, dict[str, Any]]]  # instance name -> (functor id, arguments)


@dataclass(frozen=True)
class Checked:
    """A definition evaluated in this run: the plan as written and the plan as it runs, with the notes."""

    source: str  # canonical
    plan: Plan  # as written
    run: Plan  # as it runs here: what this run lacks skipped ([D-10])
    notes: tuple[str, ...] = ()


@dataclass
class DesignSpace:
    catalog: Catalog
    config: MindConfig
    args: Any  # (name, functor, overrides) -> Args: the mind's way of applying a functor (services, home)
    kernel: Iterable[tuple[str, int]]  # the interfaces the kernel provides (including the mind's own)
    profile: str | None = None
    unavailable: frozenset[str] = frozenset()  # functors that yield nothing in this run
    prebuilt_routes: dict[str, str] | None = None  # route -> pre-built backend member (tests): they replace llm
    _cache: dict[str, Any] = field(default_factory=dict)

    # ---- types and bounds ---------------------------------------------------------------------------
    def params(self) -> dict[str, dict[str, ParamSpec]]:
        """The settable parameters of every functor, with this configuration's bounds."""
        if "params" not in self._cache:
            out: dict[str, dict[str, ParamSpec]] = {}
            for fid in self.catalog.ids():
                f = self.catalog.get(fid)
                make = getattr(f, "params", None)
                out[fid] = dict(make(self.args(fid, fid, {}))) if make else {}
            self._cache["params"] = out
        return self._cache["params"]

    def globals(self) -> Globals:
        if "globals" not in self._cache:
            rows = []
            for fid in self.catalog.ids():
                f = self.catalog.get(fid)
                req, prov = f.type()
                rows.append((fid, f.kind, req, [(i.name, i.version) for i in prov]))
            self._cache["globals"] = Globals.build(rows, list(self.kernel), self.params())
        return self._cache["globals"]

    def functor_of(self, name: str) -> str:
        from mindform.catalog import functor_of

        return functor_of(self.config, name)[0]

    def routes(self) -> dict[str, str]:
        """This run's configured backend spec of each LLM route."""
        return {r: str(self.config.route_backend(r, self.profile)) for r in ROUTES}

    def operator_source(self) -> str:
        if "operator" not in self._cache:
            from mindform.catalog import binds_of

            takes_self = frozenset(
                fid
                for fid, ft in self.globals().functors.items()
                if any(r.name == SELF_INTERFACE for r in ft.positional)
            )
            self._cache["operator"] = operator_source(
                list(self.config.envs), self.functor_of, self.routes(), binds_of(self.config), takes_self
            )
        return self._cache["operator"]

    def operator(self):
        """`operator(me)`: the operator's design, evaluated."""
        g = self.globals()
        return operator_from(check(parse(self.operator_source()), g), g)

    def bounds(self) -> Bounds:
        if "bounds" not in self._cache:
            c = self.config
            enabled = list(c.envs)
            listed = frozenset([*enabled, *c.get("envs.available", [])])
            table = c.get("envs.instances") or {}
            instances = {n: str(spec.get("functor", n)) for n, spec in table.items() if isinstance(spec, dict)}
            functors = frozenset(self.functor_of(n) for n in listed)
            # a functor the operator lists only through instances with fixed settings may be applied only as those
            # instances (a new name would run it with the functor's defaults, outside the operator's settings)
            plain = {self.functor_of(n) for n in listed if not (n in instances and len(table[n]) > 1)}
            restricted = {
                f: frozenset(n for n in listed if self.functor_of(n) == f) for f in functors if f not in plain
            }
            fixed = {n: frozenset(k for k in table[n] if k != "functor") for n in instances if n in listed}
            limits = {str(k): int(v) for k, v in (c.get("definition.instances") or {}).items()}
            routes = self.routes()
            allowed = c.get("llm.allowed") or {}
            models = {}
            for r, spec in routes.items():
                specs = set(allowed.get(r, [])) | {spec}
                if self.profile != "test" and (self.profile or c.profile) != "test":
                    specs = {s for s in specs if s.partition(":")[0] != "fake"}  # the fake backend only in tests
                models[r] = frozenset(specs)
            route_params = {
                r: route_param_specs(c.get(f"llm.params.{r}", {}) or {}) for r in (c.get("llm.params") or {})
            }
            pinned = tuple(p for p in PINNED if p in enabled)
            self._cache["bounds"] = Bounds(
                listed=listed,
                instances=instances,
                functors=functors,
                limits=limits,
                params=self.params(),
                models=models,
                configured=routes,
                route_params=route_params,
                unavailable=self.unavailable,
                pinned=pinned,
                restricted=restricted,
                fixed=fixed,
            )
        return self._cache["bounds"]

    # ---- definitions ----------------------------------------------------------------------------------
    def check(self, source: str, *, strict: bool) -> Checked:
        """Parse, type-check, evaluate and bound a definition. Raises DefinitionError (strict: on any violation of
        the bounds; lenient: only on errors of the definition itself)."""
        from mindform.definition.eval import build_plan

        program = parse(source)
        g = self.globals()
        try:
            checked = check(program, g)
            ev = Evaluator(checked, g, self.operator())
            m: MindV = ev.mind()
            plan = build_plan(m, ev.warnings)
        except (RecursionError, MemoryError) as exc:  # the evaluator's budget should come first; this is the floor
            raise DefinitionError(f"the definition is too large to evaluate ({type(exc).__name__})") from None
        run, notes = check_bounds(plan, self.bounds(), strict=strict)
        return Checked(program.source, plan, run, (*plan.warnings, *notes))

    # ---- the member table -------------------------------------------------------------------------------
    def table(self, run: Plan) -> tuple[Table, dict[tuple[str, str], str]]:
        """The members to build (the kernel and pre-built members excepted) and the explicit bindings."""
        out: Table = {}
        binds: dict[tuple[str, str], str] = {}
        for name, m in run.members.items():
            if m.kind == "llm":
                continue  # named below, from the routes
            overrides: dict[str, Any] = dict(m.args)
            if m.kind == "env":
                overrides.update(self.fixed(name))  # what the operator fixed for this instance always wins
            out[name] = (m.functor, overrides)
            for iface, provider in m.binds.items():
                if provider != "kernel":
                    binds[(name, iface)] = provider
        out["codec"] = ("meta", {})
        routes = self.prebuilt_routes
        if routes is None:
            from mindform.mind import llm_names

            specs = {}
            configured = self.routes()
            for route in ROUTES:
                inst = run.routes.get(route) or ""
                specs[route] = spec_of(run.members[inst]) if inst in run.members else configured[route]
            routes = llm_names([(r, specs[r]) for r in ROUTES])
            for route, name in routes.items():
                kind, _, model = specs[route].partition(":")
                out.setdefault(name, (kind, {"model": model} if model else {}))
        out["router"] = ("router", {"routes": dict(routes)})
        return dict(sorted(out.items())), binds

    def fixed(self, name: str) -> dict[str, Any]:
        """The settings the operator fixed for an instance of theirs (`[envs.instances.<name>]`, functor excepted)."""
        from mindform.catalog import functor_of

        return dict(functor_of(self.config, name)[1]) if name in self.bounds().instances else {}

    def tunable(self, functor: str) -> frozenset[str]:
        """The parameters of a functor applied in place (Module.tune) rather than by replacing the member."""
        return frozenset(n for n, p in self.params().get(functor, {}).items() if p.tunable)

    def key(self, functor: str, overrides: dict[str, Any], binds: dict[str, str]) -> str:
        """What a member is, for hot-plug: its functor, its fixed arguments and its explicit bindings (the tunable
        arguments are applied in place and left out)."""
        fixed = {k: v for k, v in overrides.items() if k not in self.tunable(functor)}
        return json.dumps([functor, fixed, binds], sort_keys=True, default=repr)
