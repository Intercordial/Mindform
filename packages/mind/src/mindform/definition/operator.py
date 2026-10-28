"""The operator's design as a program: what `operator(me)` means (docs/design/R2.md §2.5; spec/definition.md [D-9]).

The operator's configuration (mind.toml) is turned into a program every time
it is needed, so a definition written as `extend(operator(me), ...)` follows the
operator's changes. The program names instances and functors only: what the
operator fixed for an instance (`[envs.instances.<name>]`, a functor's section)
is applied when the instance is built, not written here; the route parameters
are the operator's and a definition may only lower them.

    def mind(me: Self) -> Mind:
        llm = anthropic(model="claude-sonnet-5-5")
        return compose(envs=[time(), user(), self(), identity(), social(), design(me)],
                       organizer=organizer(), harness=harness(), llm={"interactive": llm, "background": llm})
"""

from __future__ import annotations

from collections.abc import Callable

from mindform.definition.syntax import parse

ROUTES = ("interactive", "background")


def operator_source(
    enabled: list[str],
    functor_of: Callable[[str], str],
    routes: dict[str, str],
    binds: dict[tuple[str, str], str] | None = None,
    takes_self: frozenset[str] = frozenset({"design"}),
) -> str:
    """The canonical program of the operator's design.

    `enabled`: the operator's environment instances in order; `functor_of`: instance name -> functor id;
    `routes`: LLM route -> backend spec ("fake", "anthropic:<model>"); `binds`: the operator's explicit bindings
    `(instance, interface) -> provider`; `takes_self`: the functors whose parameter is the mind itself."""
    envs = []
    for name in enabled:
        functor = functor_of(name)
        args = ["me"] if functor in takes_self else []
        if functor != name:
            args.append(f"name={name!r}")
        envs.append(f"{functor}({', '.join(args)})")
    lets: list[str] = []
    var_of: dict[str, str] = {}
    for route in [*ROUTES, *sorted(r for r in routes if r not in ROUTES)]:
        spec = routes[route]
        if spec in var_of:
            continue
        kind, _, model = spec.partition(":")
        var = f"llm_{len(var_of) + 1}"
        var_of[spec] = var
        lets.append(f"    {var} = {kind}({f'model={model!r}' if model else ''})")
    llm = "{" + ", ".join(f"{r!r}: {var_of[routes[r]]}" for r in routes) + "}"
    body = f"compose(envs=[{', '.join(envs)}], organizer=organizer(), harness=harness(), llm={llm})"
    if binds:
        table = ", ".join(f"{f'{inst}.{iface}'!r}: {prov!r}" for (inst, iface), prov in sorted(binds.items()))
        body = f"extend({body}, bind={{{table}}})"
    src = "def mind(me: Self) -> Mind:\n" + "".join(f"{x}\n" for x in lets) + f"    return {body}\n"
    return parse(src).source
