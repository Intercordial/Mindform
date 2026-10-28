import pytest

from mindform.env.base import ActionSpec, Env, from_wire, schema, to_wire
from mindform.env.compose import EMPTY, CompositionError, compose
from mindform.perception import StreamSpec


async def _ok(args):
    return "ok"


class A(Env):
    name = "alpha"

    def actions(self):
        return [ActionSpec("ping", "ping", schema({}), _ok)]

    def streams(self):
        return [StreamSpec("events")]


class B(Env):
    name = "beta"

    def actions(self):
        return [ActionSpec("ping", "ping", schema({}), _ok)]


class NeedsA(Env):
    name = "gamma"

    def __init__(self, a: Env):
        super().__init__()
        self.a = a

    def deps(self):
        return [self.a]


@pytest.mark.spec("E-2")
def test_parallel_composition_namespaces_actions():
    c = compose(A(), B())
    assert list(c.actions()) == ["alpha.ping", "beta.ping"]
    assert list(c.streams()) == ["alpha.events"]


@pytest.mark.spec("E-2")
def test_namespace_conflict_is_an_error():
    with pytest.raises(CompositionError):
        compose(A(), A())


@pytest.mark.spec("E-3")
def test_empty_is_unit():
    a = A()
    assert compose(a, EMPTY).signature() == compose(a).signature()
    assert compose(EMPTY, a).signature() == compose(a).signature()
    assert compose(EMPTY).signature() == ((), ())


@pytest.mark.spec("E-3")
def test_composition_is_associative():
    a, b = A(), B()
    assert compose(compose(a), b).signature() == compose(a, compose(b)).signature()


@pytest.mark.spec("E-4")
def test_functor_dependency_must_be_present_and_starts_first():
    a = A()
    with pytest.raises(CompositionError):
        compose(NeedsA(a))
    c = compose(NeedsA(a), a)
    assert [m.name for m in c.modules] == ["alpha", "gamma"]


@pytest.mark.spec("E-1")
def test_wire_names_roundtrip():
    assert to_wire("time.set_alarm") == "time__set_alarm"
    assert from_wire("time__set_alarm") == "time.set_alarm"


@pytest.mark.spec("E-1")
def test_invalid_names_rejected():
    with pytest.raises(ValueError):
        Env("Bad.Name")
    with pytest.raises(ValueError):
        ActionSpec("a__b", "x", schema({}), _ok)


@pytest.mark.spec("E-6")
async def test_composite_act_dispatch_and_unknown():
    c = compose(A(), B())
    assert (await c.act("beta.ping", {})).content == "ok"
    res = await c.act("beta.nope", {})
    assert res.is_error
