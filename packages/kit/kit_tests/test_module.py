"""M8: the module system (Module, Requirement.many, explicit binds, Signature, static check, generative functors)."""

from typing import Protocol, runtime_checkable

import pytest

from mindform.catalog import Args, Catalog, Functor, Services
from mindform.env.base import ENV, ActionSpec, Env, EnvContext, Interface, Requirement, schema
from mindform.env.compose import Composite, CompositionError, compose, resolve
from mindform.module import ActionSig, Module, ModuleContext, Signature, Tunable
from mindform.perception import StreamSpec


async def _ok(args):
    return "ok"


@runtime_checkable
class Clockish(Protocol):
    def now(self) -> float: ...


class Clock1(Env):
    name = "clock1"
    provides = (Interface("clockish", 1, Clockish),)

    def now(self) -> float:
        return 1.0


class Clock2(Clock1):
    name = "clock2"


class Pretender(Env):
    name = "pretender"
    provides = (Interface("clockish", 1, Clockish),)  # claims it, has no now()


class Consumer(Env):
    name = "consumer"
    requires = (Requirement("clockish", 1),)


class Collector(Module):
    """A non-environment module that takes every environment (like the organizer and harness will)."""

    name = "collector"
    kind = "collector"
    requires = (Requirement("env", 1, many=True),)


class AllClocks(Module):
    name = "allclocks"
    requires = (Requirement("clockish", 1, many=True),)


class Tool(Env):
    name = "tool"

    def __init__(self, name=None, limit: int = 3):
        super().__init__(name)
        self.limit = limit

    def actions(self):
        return [ActionSpec("run", "run it", schema({"x": {"type": "integer"}}), _ok, confirm=True)]

    def streams(self):
        return [StreamSpec("done", wake=False), StreamSpec("alerts")]

    def tunables(self):
        return [Tunable(self.name, "limit", self.limit, 1, 10, "how many")]


# ---- Module and Env ----------------------------------------------------------------------------------


def test_env_is_a_module_that_provides_env():
    assert issubclass(Env, Module) and Env.provides == (ENV,)
    assert Clock1.provides == (ENV, Interface("clockish", 1, Clockish))  # own interfaces come after `env`
    assert Tool.provides == (ENV,)
    assert Tool().kind == "env" and Module("bare").kind == "module"
    with pytest.raises(ValueError):
        Module("Bad.Name")
    assert EnvContext is ModuleContext


def test_static_and_full_signatures():
    static = Tool.static_signature()
    assert static == Signature("tool", 1, "env", (ENV,), (), (), (), ())
    assert Tool.static_signature("tool_b").name == "tool_b"
    full = Tool(limit=5).signature()
    assert full.tunables == (Tunable("tool", "limit", 5, 1, 10, "how many"),)
    assert full.actions == (ActionSig("run", "run it", schema({"x": {"type": "integer"}}), True),)
    assert [s.name for s in full.streams] == ["done", "alerts"]  # as declared; serialization sorts
    assert Collector.static_signature().requires == (Requirement("env", 1, many=True),)
    assert Collector().signature().kind == "collector"


def test_signature_json_is_deterministic():
    a, b = Tool(limit=5).signature().to_json(), Tool(limit=5).signature().to_json()
    assert a == b
    assert f'"protocol": "{__name__}.Clockish"' in Clock1().signature().to_json()
    d = Tool().signature().to_dict()
    assert [s["name"] for s in d["streams"]] == ["alerts", "done"]  # sorted, independent of declaration order
    assert d["streams"][0]["modality"] == "text" and d["actions"][0]["confirm"] is True
    assert Tool(limit=4).signature().to_json() != a  # the value of a tunable is part of the full signature


# ---- composition: many, explicit binds, sharing ---------------------------------------------------------


def test_many_binds_all_providers_sorted_by_name():
    c1, c2, col, tool = Clock1(), Clock2(), Collector(), Tool()
    comp = Composite([tool, col, c2, c1])
    assert col.bound == {"env": [c1, c2, tool]}  # by instance name
    assert col.deps() == [c1, c2, tool]
    assert comp.modules.index(col) > max(comp.modules.index(m) for m in (c1, c2, tool))  # providers start first
    assert comp.envs() == [c1, c2, tool] and comp.by_kind("collector") == [col]
    assert list(comp.actions()) == ["tool.run"] and list(comp.streams()) == ["tool.alerts", "tool.done"]
    only = Collector()
    Composite([only])
    assert only.bound == {"env": []}  # may be empty


def test_many_checks_every_provider():
    with pytest.raises(CompositionError, match="incompatible"):
        Composite([AllClocks(), Clock1(), Pretender()])
    ok = AllClocks()
    Composite([ok, Clock1(), Clock2()])
    assert [m.name for m in ok.bound["clockish"]] == ["clock1", "clock2"]


def test_explicit_binds_disambiguate_and_are_checked():
    c1, c2, consumer = Clock1(), Clock2(), Consumer()
    with pytest.raises(CompositionError, match="several"):
        Composite([consumer, c1, c2])
    comp = Composite([consumer, c1, c2], binds={("consumer", "clockish"): "clock2"})
    assert consumer.bound == {"clockish": c2} and comp.bindings[("consumer", "clockish")] is c2
    assert [m.name for m in comp.modules] == ["clock1", "clock2", "consumer"]
    # a bind is still checked: version, structure, and that it names a member requiring the interface
    with pytest.raises(CompositionError, match="incompatible"):
        Composite([Consumer(), Pretender(), c1], binds={("consumer", "clockish"): "pretender"})
    with pytest.raises(CompositionError, match="does not provide"):
        Composite([Consumer(), Tool(), c1], binds={("consumer", "clockish"): "tool"})
    with pytest.raises(CompositionError, match="not in the composition"):
        Composite([Consumer(), c1], binds={("consumer", "clockish"): "clock9"})
    with pytest.raises(CompositionError, match="not in the composition"):
        Composite([Consumer(), c1], binds={("nobody", "clockish"): "clock1"})
    with pytest.raises(CompositionError, match="does not require"):
        Composite([Consumer(), c1], binds={("clock1", "clockish"): "consumer"})
    dry = Consumer()
    Composite([dry, c1, c2], bind=False, binds={("consumer", "clockish"): "clock1"})
    assert dry.bound == {}


def test_sharing_is_reference():
    clock, a, b = Clock1(), Consumer(), type("Consumer2", (Consumer,), {"name": "consumer2"})()
    Composite([a, b, clock])
    assert a.bound["clockish"] is clock and b.bound["clockish"] is clock
    assert resolve([a, b, clock]) == {("consumer", "clockish"): clock, ("consumer2", "clockish"): clock}


def test_signatures_are_listed_by_name():
    comp = compose(Tool(), Clock2(), Clock1())
    assert [s.name for s in comp.signatures()] == ["clock1", "clock2", "tool"]


# ---- functors and the static check -------------------------------------------------------------------


def _catalog() -> Catalog:
    return Catalog(
        [
            Functor("clock", Clock1, lambda a: Clock1(a.name), config=("tz",)),
            Functor("consumer", Consumer, lambda a: Consumer(a.name)),
            Functor("tool", Tool, lambda a: Tool(a.name, limit=int(a.get("limit", 3))), config=("limit",)),
            Functor("collector", Collector, lambda a: Collector(a.name), kind="collector"),
            Functor("absent", Tool, lambda a: None),
        ]
    )


class Config:
    """What `Args` reads of a mind's configuration: dotted keys (a mind's is `MindConfig`)."""

    def __init__(self, data: dict) -> None:
        self.data = data
        self.name = data.get("name", "")

    def get(self, key: str, default=None):
        node = self.data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def _args(name: str, functor: str = "", **overrides) -> Args:
    config = Config({"name": "t", "tool": {"limit": 7}})
    return Args(name, config, None, Services(), functor=functor or name, overrides=overrides)  # type: ignore[arg-type]


def test_functor_type_is_derived_from_the_result_class():
    cat = _catalog()
    assert cat.get("consumer").type() == ((Requirement("clockish", 1),), (ENV,))
    assert cat.get("clock").type() == ((), (ENV, Interface("clockish", 1, Clockish)))
    assert cat.ids() == ["absent", "clock", "collector", "consumer", "tool"]
    assert cat.ids("env") == ["absent", "clock", "consumer", "tool"] and cat.ids("collector") == ["collector"]
    assert "tool" in cat and "nope" not in cat
    with pytest.raises(KeyError, match="unknown functor"):
        cat.get("nope")
    with pytest.raises(ValueError):
        cat.register(Functor("tool", Tool, lambda a: Tool()))
    with pytest.raises(ValueError):
        Functor("Bad Id", Tool, lambda a: Tool())


def test_application_is_generative_and_named_by_the_instance():
    cat = _catalog()
    a, b = cat.apply("tool", _args("tool")), cat.apply("tool", _args("tool_b", "tool", limit=2))
    assert a is not b and a.name == "tool" and b.name == "tool_b"
    assert a.limit == 7 and b.limit == 2  # config section of the functor, overridden per instance
    assert cat.apply("absent", _args("absent")) is None
    comp = Composite([a, b, cat.apply("collector", _args("collector"))])
    assert [m.name for m in comp.envs()] == ["tool", "tool_b"]
    assert list(comp.actions()) == ["tool.run", "tool_b.run"]
    assert comp.get("collector").bound == {"env": [a, b]}


def test_static_check_from_functor_types_alone():
    cat = _catalog()
    cat.check({"clock": "clock", "consumer": "consumer", "collector": "collector"})
    cat.check({"consumer": "consumer", "c1": "clock", "c2": "clock"}, {("consumer", "clockish"): "c2"})
    with pytest.raises(CompositionError, match="no module provides"):
        cat.check({"consumer": "consumer"})
    with pytest.raises(CompositionError, match="several"):
        cat.check({"consumer": "consumer", "c1": "clock", "c2": "clock"})
    with pytest.raises(CompositionError, match="does not provide"):
        cat.check({"consumer": "consumer", "clock": "clock"}, {("consumer", "clockish"): "consumer"})
    with pytest.raises(CompositionError, match="not in the composition"):
        cat.check({"consumer": "consumer", "clock": "clock"}, {("consumer", "clockish"): "other"})
    with pytest.raises(KeyError, match="unknown functor"):
        cat.check({"x": "nope"})
    with pytest.raises(ValueError, match="invalid module name"):
        cat.check({"Bad": "clock"})

    class Loop(Module):
        name = "loop"
        provides = (Interface("a"),)
        requires = (Requirement("b"),)

    class Loop2(Module):
        name = "loop2"
        provides = (Interface("b"),)
        requires = (Requirement("a"),)

    cat.register(Functor("loop", Loop, lambda a: Loop(), kind="x"))
    cat.register(Functor("loop2", Loop2, lambda a: Loop2(), kind="x"))
    with pytest.raises(CompositionError, match="cycle"):
        cat.check({"loop": "loop", "loop2": "loop2"})
    # the static check agrees with the instance-level one on what it can see; Protocols need instances
    cat.register(Functor("pretender", Pretender, lambda a: Pretender(), kind="env"))
    cat.check({"consumer": "consumer", "pretender": "pretender"})
    with pytest.raises(CompositionError, match="incompatible"):
        Composite([Consumer(), Pretender()])
