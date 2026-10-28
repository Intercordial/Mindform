"""The operator's bounds on a definition (docs/design/R2.md §5.2, §3.2; spec/definition.md [D-8], [D-10]).

A plan is checked against the bounds in one of two modes:

- strict (a proposal): every violation is an error, named precisely;
- lenient (a stored definition at start or at a wake boundary): what this run
  or the operator's current configuration does not allow is skipped with a
  note — a member left out (with the members bound to it), a value back to its
  default, a model replaced by the route's configured one — and the stored
  version stays as it is. Only structural problems (a pinned member missing)
  remain errors there, and lead to a rollback ([G-4]).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from mindform.definition.eval import Member, Plan
from mindform.definition.syntax import DefinitionError
from mindform.definition.types import ParamSpec

PINNED = ("time", "user", "self", "design")  # by instance name and functor
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "high"  # what an unset effort means (the provider's default)
MIN_MAX_TOKENS = 2000


@dataclass(frozen=True)
class Bounds:
    """What the operator (mind.toml) and this run allow."""

    listed: frozenset[str]  # instance names in envs.enabled ∪ envs.available
    instances: dict[str, str]  # [envs.instances]: operator instance name -> its functor
    functors: frozenset[str]  # environment functors the mind may apply (those of the listed instances)
    limits: dict[str, int] = field(default_factory=dict)  # functor -> most instances (default 1)
    params: dict[str, dict[str, ParamSpec]] = field(default_factory=dict)  # functor -> settable parameters
    models: dict[str, frozenset[str]] = field(default_factory=dict)  # LLM route -> allowed "provider:model"
    configured: dict[str, str] = field(default_factory=dict)  # LLM route -> this run's configured spec
    route_params: dict[str, dict[str, ParamSpec]] = field(default_factory=dict)  # param route -> settable keys
    kernel_kinds: frozenset[str] = frozenset({"organizer", "harness", "llm"})
    unavailable: frozenset[str] = frozenset()  # functors that yield nothing in this run (e.g. no world)
    pinned: tuple[str, ...] = PINNED  # of these, the ones the operator's design has (design may be absent)
    restricted: dict[str, frozenset[str]] = field(default_factory=dict)  # functor -> the only instance names allowed
    fixed: dict[str, frozenset[str]] = field(default_factory=dict)  # operator instance -> settings it fixed

    def limit(self, functor: str) -> int:
        if functor in self.limits:
            return self.limits[functor]
        listed = sum(1 for n in self.listed if self.instances.get(n, n) == functor)
        return max(1, listed)


def route_param_specs(operator: dict[str, Any]) -> dict[str, ParamSpec]:
    """The keys a definition may set for one parameter route, given the operator's values: only lower."""
    effort = operator.get("effort") or DEFAULT_EFFORT
    levels = EFFORT_ORDER[: EFFORT_ORDER.index(effort) + 1] if effort in EFFORT_ORDER else (effort,)
    top = int(operator.get("max_tokens", 16000))
    return {
        "effort": ParamSpec("effort", "str", effort, choices=tuple(levels), description="only lower"),
        "max_tokens": ParamSpec("max_tokens", "int", top, min(MIN_MAX_TOKENS, top), top),
        "thinking_display": ParamSpec(
            "thinking_display", "str", operator.get("thinking_display"), choices=("summarized", "omitted")
        ),  # fmt: skip
    }


def spec_of(m: Member) -> str:
    model = m.args.get("model")
    return f"{m.functor}:{model}" if model else m.functor


def check_bounds(plan: Plan, b: Bounds, *, strict: bool) -> tuple[Plan, list[str]]:
    """The plan as it will run, and notes. Strict: raises DefinitionError on the first violation."""
    notes: list[str] = []

    def violation(msg: str) -> None:
        if strict:
            raise DefinitionError(msg)
        notes.append(msg)

    members = dict(plan.members)
    # pinned members: by name and functor (structural: an error in both modes)
    for name in b.pinned:
        m = members.get(name)
        if m is None or m.functor != name:
            what = "missing" if m is None else f"bound to the functor {m.functor!r}"
            raise DefinitionError(f"{name!r} is part of your kernel and must stay as {name}() ({what})")
    drop: set[str] = set()
    counts: dict[str, int] = {}
    for name, m in members.items():
        if m.kind != "env":
            continue
        counts[m.functor] = counts.get(m.functor, 0) + 1
        if m.functor in b.unavailable:
            notes.append(f"{name} is not available in this run (skipped)")
            drop.add(name)
            continue
        if m.functor not in b.functors and name not in b.pinned:
            violation(f"{name}: the functor {m.functor!r} is not available to you (available: {_list(b.functors)})")
            drop.add(name)
            continue
        if m.functor in b.restricted and name not in b.restricted[m.functor]:
            allowed = ", ".join(sorted(b.restricted[m.functor]))
            violation(f"{name}: {m.functor} is available to you only as your operator's instance(s) {allowed}")
            drop.add(name)
            continue
        if name in b.instances and (name not in b.listed or b.instances[name] != m.functor):
            violation(
                f"{name}: this name is one of your operator's instances; it may only be {b.instances[name]}(...) "
                "and only when it is listed for you"
            )
            drop.add(name)
    for functor, n in sorted(counts.items()):
        if n > b.limit(functor):
            extra = sorted(x for x, m in members.items() if m.functor == functor and x not in drop)[b.limit(functor) :]
            violation(f"at most {b.limit(functor)} instance(s) of {functor}; you have {n} ({', '.join(extra)} skipped)")
            drop |= set(extra)
    # parameters within bounds
    for name, m in list(members.items()):
        specs = b.params.get(m.functor, {})
        args = dict(m.args)
        for key, value in m.args.items():
            spec = specs.get(key)
            if key in b.fixed.get(name, ()):
                violation(f"{name}: {key} is fixed by your operator for this instance")
                args.pop(key)
                continue
            if spec is None:
                violation(f"{name}: {key} is not a parameter you can set here")
                args.pop(key)
                continue
            try:
                args[key] = spec.check(value)
            except ValueError as exc:
                violation(f"{name}: {exc}" + ("" if strict else f"; using {spec.default!r}"))
                args.pop(key)
        if args != m.args or any(type(v) is not type(m.args.get(k)) for k, v in args.items()):  # 900.0 -> 900
            members[name] = replace(m, args=args)
    # models, per route
    routes = dict(plan.routes)
    for route, inst in plan.routes.items():
        m = members[inst]
        allowed = b.models.get(route, frozenset())
        if spec_of(m) not in allowed:
            violation(
                f"route {route}: {spec_of(m)} is not allowed (allowed: {_list(allowed)})"
                + ("" if strict else f"; using {b.configured.get(route, '?')} in this run")
            )
            routes[route] = ""  # filled from the run's configuration by the kernel
    # route parameters: white-listed keys, only lower
    params: dict[str, Any] = {}
    for route, values in plan.params.items():
        specs = b.route_params.get(route)
        if specs is None:
            violation(f"params: there is no parameter route {route!r} (routes: {_list(b.route_params)})")
            continue
        if not isinstance(values, dict):
            violation(f"params[{route!r}] must be a dictionary of settings")
            continue
        kept = {}
        for key, value in values.items():
            spec = specs.get(key)
            if spec is None:
                violation(f"params[{route!r}]: {key} cannot be set (settable: {_list(specs)})")
                continue
            try:
                kept[key] = spec.check(value)
            except ValueError as exc:
                violation(f"params[{route!r}]: {exc}")
        if kept:
            params[route] = dict(sorted(kept.items()))
    # members bound to a dropped one go too
    changed = True
    while changed:
        changed = False
        for name, m in members.items():
            if name not in drop and any(p in drop for p in m.binds.values()):
                notes.append(
                    f"{name} is skipped too: it is bound to {', '.join(p for p in m.binds.values() if p in drop)}"
                )
                drop.add(name)
                changed = True
    kept_members = {n: m for n, m in members.items() if n not in drop}
    for name in drop:
        if name in b.pinned:
            raise DefinitionError(f"{name!r} is part of your kernel and cannot be left out")
    return Plan(kept_members, routes, params, plan.warnings), notes


def _list(xs) -> str:
    return ", ".join(sorted(xs)) or "none"
