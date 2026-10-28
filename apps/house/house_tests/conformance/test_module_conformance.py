"""Conformance tests for packages/kit/spec/module.md ([S-1]..[S-8]): the module system as the root of a mind."""

import importlib
import inspect
import json
import pkgutil
import re
from pathlib import Path
from typing import Protocol, runtime_checkable

import pytest
from nacl.signing import SigningKey

import mindform.env as env_pkg
from house_tests.test_kernel import StubKernel, make, set_envs
from mind_tests.conftest import stub_envs
from mindform.assembly import BUILTINS, build_mind
from mindform.catalog import Args, Catalog, Functor, Services
from mindform.codec import MetaCodec
from mindform.config import MindConfig
from mindform.definition.interface import MIND_SELF, MindSelf
from mindform.env.base import ENV, ActionSpec, Env, Interface, Requirement, schema
from mindform.env.compose import Composite, CompositionError
from mindform.env.context import NEEDS_CONTEXT
from mindform.env.design import DesignEnv
from mindform.env.identity import IdentityEnv
from mindform.env.social import SocialEnv
from mindform.harness import Harness
from mindform.kernel import KERNEL_EVENTS, KERNEL_SERVICES, KernelEvents, KernelServices
from mindform.keys import Signer
from mindform.module import Module, Signature
from mindform.module import Requirement as Req
from mindform.perception import Perception, StreamSpec, Trust
from mindform.report import report_mind, to_json
from xirang.env import XirangEnv

# ---- a small module language for the tests ------------------------------------------------------------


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


class ClockV2(Clock1):
    name = "clockv2"
    provides = (Interface("clockish", 2, Clockish),)  # the right name, the wrong major version


class Pretender(Env):
    name = "pretender"
    provides = (Interface("clockish", 1, Clockish),)  # claims the interface, lacks now()


class Consumer(Env):
    name = "consumer"
    requires = (Requirement("clockish", 1),)


class AllClocks(Module):
    name = "allclocks"
    requires = (Requirement("clockish", 1, many=True),)


class Tool(Env):
    name = "tool"

    def actions(self):
        return [ActionSpec("run", "run it", schema({"x": {"type": "integer"}}), _ok)]

    def streams(self):
        return [StreamSpec("done", wake=False), StreamSpec("alerts")]


def _keys_sorted(obj) -> bool:
    """Every object in a JSON value has its keys in sorted order."""
    if isinstance(obj, dict):
        return list(obj) == sorted(obj) and all(_keys_sorted(v) for v in obj.values())
    if isinstance(obj, list):
        return all(_keys_sorted(v) for v in obj)
    return True


def _args(name: str, functor: str) -> Args:
    return Args(name, MindConfig({"name": "t"}), None, Services(), functor=functor)  # type: ignore[arg-type]


# ---- [S-1] signatures are data -------------------------------------------------------------------------


@pytest.mark.spec("S-1")
def test_static_signature_comes_from_the_class_alone():
    # no instance: SocialEnv needs a signer and a relay to be built, its type does not
    sig = SocialEnv.static_signature()
    assert sig == Signature("social", 1, "env", (ENV,), (Requirement("identity", 1),))
    assert Harness.static_signature().requires == Harness.requires and Harness.static_signature().kind == "harness"
    assert sig.tunables == () and sig.actions == () and sig.streams == ()  # may depend on configuration
    # the instance adds only what the class could not know: tunables, and for an environment actions and streams
    full = Tool().signature()
    assert (full.name, full.version, full.kind, full.provides, full.requires) == ("tool", 1, "env", (ENV,), ())
    assert Tool.static_signature() == Signature("tool", 1, "env", (ENV,), ())
    assert [a.name for a in full.actions] == ["run"] and {s.name for s in full.streams} == {"alerts", "done"}


@pytest.mark.spec("S-1")
def test_signature_serializes_deterministically():
    first, second = Tool().signature().to_json(), Tool().signature().to_json()
    assert first == second
    data = json.loads(first)
    assert _keys_sorted(data)
    assert set(data) == {"name", "version", "kind", "provides", "requires", "tunables", "actions", "streams"}
    assert [s["name"] for s in data["streams"]] == ["alerts", "done"]  # sorted, not declaration order
    assert not any(k in first for k in ('"ts"', '"id"', '"time"', '"created"'))
    static = json.loads(SocialEnv.static_signature().to_json())
    assert static["requires"] == [{"name": "identity", "version": 1, "optional": False, "many": False}]
    assert static["provides"] == [{"name": "env", "version": 1, "protocol": None}]


# ---- [S-2] functors ------------------------------------------------------------------------------------


@pytest.mark.spec("S-2")
def test_functors_are_typed_by_their_result_class_and_generative():
    cat = Catalog([Functor("clock", Clock1, lambda a: Clock1(a.name)), Functor("tool", Tool, lambda a: Tool(a.name))])
    assert cat.get("clock").type() == (Clock1.requires, Clock1.provides)
    assert cat.get("clock").type() == ((), (ENV, Interface("clockish", 1, Clockish)))
    for fid in BUILTINS.ids():  # every builtin functor's type is its result class's static signature
        f = BUILTINS.get(fid)
        assert f.type() == (tuple(f.cls.requires), tuple(f.cls.provides))
    # every application is a new instance; the same functor under two names in one composition
    a, b = cat.apply("tool", _args("tool", "tool")), cat.apply("tool", _args("tool_b", "tool"))
    assert a is not b and type(a) is type(b) and (a.name, b.name) == ("tool", "tool_b")
    assert cat.apply("tool", _args("tool", "tool")) is not a
    comp = Composite([a, b])
    assert [m.name for m in comp.modules] == ["tool", "tool_b"]
    assert list(comp.actions()) == ["tool.run", "tool_b.run"]
    with pytest.raises(CompositionError, match="namespace conflict"):
        Composite([a, cat.apply("tool", _args("tool", "tool"))])


# ---- [S-3] compositions: sharing by reference, explicit binds -------------------------------------------


@pytest.mark.spec("S-3")
def test_a_requirement_is_bound_to_exactly_one_member_shared_by_reference():
    clock, a, b = Clock1(), Consumer(), type("Consumer2", (Consumer,), {"name": "consumer2"})()
    comp = Composite([b, a, clock])
    assert comp.get("consumer") is a and comp.get("clock1") is clock  # a table from names to instances
    assert a.bound["clockish"] is clock and b.bound["clockish"] is clock  # one member, two dependents
    assert comp.bindings == {("consumer", "clockish"): clock, ("consumer2", "clockish"): clock}
    with pytest.raises(CompositionError, match="no module provides"):
        Composite([Consumer()])
    with pytest.raises(CompositionError, match="several"):
        Composite([Consumer(), Clock1(), Clock2()])


@pytest.mark.spec("S-3")
def test_an_explicit_bind_picks_the_member_and_is_still_checked():
    c1, c2, consumer = Clock1(), Clock2(), Consumer()
    Composite([consumer, c1, c2], binds={("consumer", "clockish"): "clock2"})
    assert consumer.bound["clockish"] is c2
    with pytest.raises(CompositionError, match="version 2"):  # [E-8]: the version check
        Composite([Consumer(), ClockV2()], binds={("consumer", "clockish"): "clockv2"})
    with pytest.raises(CompositionError, match="incompatible"):  # [E-8]: the structural check
        Composite([Consumer(), Pretender(), c1], binds={("consumer", "clockish"): "pretender"})
    with pytest.raises(CompositionError, match="does not provide"):
        Composite([Consumer(), Tool(), c1], binds={("consumer", "clockish"): "tool"})


# ---- [S-4] many ----------------------------------------------------------------------------------------


@pytest.mark.spec("S-4")
def test_a_many_requirement_binds_every_provider_sorted_by_name():
    c1, c2, alls = Clock1(), Clock2(), AllClocks()
    comp = Composite([alls, c2, c1])  # listed out of order
    assert alls.bound == {"clockish": [c1, c2]} and comp.bindings[("allclocks", "clockish")] == [c1, c2]
    assert [m.name for m in comp.modules] == ["clock1", "clock2", "allclocks"]  # providers start first
    alone = AllClocks()
    Composite([alone])
    assert alone.bound == {"clockish": []}  # possibly empty
    with pytest.raises(CompositionError, match="incompatible"):  # every provider passes the structural check
        Composite([AllClocks(), Clock1(), Pretender()])
    with pytest.raises(CompositionError, match="version 2"):
        Composite([AllClocks(), Clock1(), ClockV2()])


# ---- [S-5] the mind is one composition ------------------------------------------------------------------


@pytest.mark.spec("S-5")
async def test_a_built_mind_is_one_composition_of_kernel_members_and_environments(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"])
    mind, be = make(home, journal, ledger)
    members = {m.name: m for m in mind.composition.modules}
    assert {"kernel", "organizer", "codec", "llm", "router", "harness", "design", "self", "time", "user"} == set(
        members
    )
    assert {members[n].kind for n in ("kernel", "organizer", "codec", "llm", "router", "harness")} == {
        "kernel", "organizer", "codec", "llm", "router", "harness"
    }  # fmt: skip
    assert members["kernel"] is mind.kernel
    assert all(isinstance(mind.kernel, p) for p in (KernelEvents, KernelServices, MindSelf))
    assert members["llm"] is be  # a pre-built backend is a member like any other
    # the design environment's whole power is the `mind` interface: design(me), bound to the kernel
    design = members["design"]
    assert DesignEnv.requires == (Requirement("mind", 1), NEEDS_CONTEXT) and MIND_SELF.protocol is MindSelf
    assert design.bound == {"mind": mind.kernel, "context": mind.kernel}  # context@1 ([E-11])
    assert isinstance(design.bound["mind"], MindSelf)
    assert KERNEL_EVENTS.protocol is KernelEvents and KERNEL_SERVICES.protocol is KernelServices
    # the evaluator's bindings: everything a member gets comes from its context or its bindings
    assert mind.harness.bound["kernel.services"] is mind.kernel and mind.harness.bound["codec"] is members["codec"]
    assert mind.organizer.bound["kernel.services"] is mind.kernel
    assert mind.harness.bound["env"] == mind.composition.envs()
    assert mind.organizer.bound["env"] == mind.composition.envs()
    order = [m.name for m in mind.composition.modules]
    assert order.index("kernel") < order.index("design") < order.index("organizer") < order.index("harness")


@pytest.mark.spec("S-5")
def test_environments_reach_the_mind_only_through_context_and_bindings():
    envs: list[type[Env]] = []
    modules = [importlib.import_module(f"{env_pkg.__name__}.{i.name}") for i in pkgutil.iter_modules(env_pkg.__path__)]
    modules.append(importlib.import_module(XirangEnv.__module__))  # the mind's side of Xirang lives with Xirang
    for mod in modules:
        for _, cls in inspect.getmembers(mod, inspect.isclass):
            if issubclass(cls, Env) and cls is not Env and cls.__module__ == mod.__name__:
                envs.append(cls)
    assert {XirangEnv, DesignEnv, SocialEnv} <= set(envs)
    for cls in envs:
        assert not hasattr(cls, "attach"), f"{cls.__name__} has a back door besides its context and bindings"
        assert list(inspect.signature(cls.start).parameters) == ["self", "ctx"], cls.__name__
    # no environment module imports the mind (the evaluator): the kernel interfaces are all they may know of it
    importer = re.compile(
        r"^\s*(from\s+mindform\.mind\b|import\s+mindform\.mind\b|from\s+mindform\s+import\s+.*\bmind\b)", re.M
    )
    for mod in modules:
        assert not importer.search(Path(mod.__file__).read_text(encoding="utf-8")), f"{mod.__name__} imports the mind"
    # the Xirang body takes its key from its `identity` binding and mirrors the mind's activity through its optional
    # `kernel.events` binding, nothing else (identity is optional in its type only: composed, it is required)
    events = Requirement("kernel.events", 1, optional=True)
    assert XirangEnv.requires == (Requirement("identity", 1, optional=True), events)
    body = XirangEnv(me="sora", display="Sora", registry_url="ws://127.0.0.1:1/registry", world="w", owner_key=None,
                     owner_name="Yingte")  # fmt: skip
    with pytest.raises(CompositionError, match="requires identity"):
        Composite([body])
    identity = IdentityEnv(Signer(SigningKey(bytes(32)), {"xirang_land": "ask", "*": "auto"}), "sora")
    alone = Composite([body, identity])  # a body without a mind
    assert alone.bindings == {("xirang", "identity"): identity, ("xirang", "kernel.events"): None}
    kernel = StubKernel()
    comp = Composite([body, identity, kernel])
    assert comp.bindings == {("xirang", "identity"): identity, ("xirang", "kernel.events"): kernel}
    assert body.bound["kernel.events"] is kernel
    assert body._events is kernel.events  # what it subscribes to when started: the kernel's event stream


# ---- [S-6] static check of a plan ------------------------------------------------------------------------


@pytest.mark.spec("S-6")
def test_a_definition_whose_plan_does_not_compose_is_rejected_before_instantiation(home):
    from dataclasses import replace

    set_envs(home, ["time", "user", "self", "design"], ["social", "identity"])
    mind = build_mind(home, profile="test", heartbeat_seconds=0)
    applied: list[str] = []

    def boom(a: Args) -> Module:
        applied.append(a.name)
        raise AssertionError("a functor was applied during a static check")

    mind.catalog = Catalog([replace(BUILTINS.get(i), make=boom) for i in BUILTINS.ids()])
    mind.designer.invalidate()  # this run's design space, over the catalog that must not be applied
    entry = "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[{}])\n"
    with pytest.raises(CompositionError, match="requires identity"):
        mind.designer.check(entry.format("social()"))
    ok = mind.designer.check(entry.format("identity(), social()"))
    assert {"identity", "social"} <= set(ok.run.envs()) and applied == []


@pytest.mark.spec("S-6")
def test_the_static_check_finds_name_conflicts_missing_ambiguous_and_cycles():
    class Loop(Module):
        name = "loop"
        provides = (Interface("a"),)
        requires = (Requirement("b"),)

    class Loop2(Module):
        name = "loop2"
        provides = (Interface("b"),)
        requires = (Requirement("a"),)

    cat = Catalog(
        [
            Functor("clock", Clock1, lambda a: Clock1(a.name)),
            Functor("clockv2", ClockV2, lambda a: ClockV2(a.name)),
            Functor("consumer", Consumer, lambda a: Consumer(a.name)),
            Functor("loop", Loop, lambda a: Loop(), kind="x"),
            Functor("loop2", Loop2, lambda a: Loop2(), kind="x"),
        ]
    )
    cat.check({"consumer": "consumer", "clock": "clock"})
    with pytest.raises(CompositionError, match="cycle"):
        cat.check({"loop": "loop", "loop2": "loop2"})
    with pytest.raises(CompositionError, match="no module provides"):
        cat.check({"consumer": "consumer"})
    with pytest.raises(CompositionError, match="several"):
        cat.check({"consumer": "consumer", "c1": "clock", "c2": "clock"})
    with pytest.raises(CompositionError, match="version 2"):
        cat.check({"consumer": "consumer", "clock": "clockv2"})
    with pytest.raises(CompositionError, match="does not provide"):
        cat.check({"consumer": "consumer", "clock": "clock"}, {("consumer", "clockish"): "consumer"})
    with pytest.raises(ValueError, match="invalid module name"):
        cat.check({"Clock": "clock"})


# ---- [S-7] hot-plug of any member but the kernel --------------------------------------------------------


@pytest.mark.spec("S-7")
async def test_a_changed_argument_replaces_one_member_and_never_the_kernel(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        before = {m.name: m for m in mind.composition.modules}
        assert isinstance(before["codec"], MetaCodec)
        cfg = home.config_path.read_text(encoding="utf-8")
        home.config_path.write_text(cfg + '\n[envs.instances.user]\nfunctor = "user"\nowner_language = "English"\n')
        assert mind.composition.get("user") is before["user"]  # nothing changes until the wake boundary
        await mind.replan()
        after = {m.name: m for m in mind.composition.modules}
        assert set(after) == set(before)
        assert after["user"] is not before["user"]
        assert all(after[n] is before[n] for n in before if n != "user")  # exactly one member replaced
        assert mind.organizer.bound["env"] == mind.composition.envs()  # the dependents are rebound to it
        # an environment change at the next boundary: the kernel still keeps its identity
        set_envs(home, ["time", "user", "self", "design", "board"], ["board"])
        await mind.replan()
        assert mind.composition.get("board") is not None
        assert mind.composition.get("kernel") is mind.kernel is before["kernel"]
    finally:
        await mind.stop()


@pytest.mark.spec("S-7")
async def test_a_refused_change_leaves_every_member_and_binding_as_it_was(home, journal, ledger):
    """The same checks and rollback as [E-9]: a change refused while the candidate composition is formed (here a
    member that refuses its bindings, after the harness and the organizer were already rebound to the candidate)
    leaves the running members bound exactly as before; the next wake offers the tools of the running
    environments only."""
    set_envs(home, ["time", "user", "self", "design"])
    mind, be = make(home, journal, ledger)

    class Zed(Env):  # sorted after harness and organizer: those are rebound to the candidate before it refuses
        name = "zed"
        requires = (Req("kernel.events", 1, optional=True),)

        def actions(self):
            return [ActionSpec("go", "go", schema({}), _ok)]

        def bind(self, name, provider):
            raise CompositionError("zed refuses to be bound today")

    mind.catalog = Catalog([*(BUILTINS.get(i) for i in BUILTINS.ids()), Functor("zed", Zed, lambda a: Zed())])
    await mind.start()
    try:
        members = {m.name: m for m in mind.composition.modules}
        bound = {n: dict(m.bound) for n, m in members.items()}
        envs_before = list(mind.harness.env.modules)
        set_envs(home, ["time", "user", "self", "design", "zed"])
        notes = await mind.replan()
        assert len(notes) == 1 and "refused" in notes[0] and "zed refuses" in notes[0]
        assert {m.name: m for m in mind.composition.modules} == members  # the same members
        assert {n: dict(m.bound) for n, m in members.items()} == bound  # bound as before
        assert mind.harness.env.modules == envs_before and mind.organizer.env.modules == envs_before
        assert mind.harness.bound["env"] == mind.composition.envs() and "zed" not in mind.env.actions()
        mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
        ep = await mind.wake(mind.inbox.drain("w1"))
        assert ep.error is None
        assert stub_envs(be.requests[-1]) == {"design", "self", "time", "user"}
        assert await mind.replan() == []  # not retried until something changes
    finally:
        await mind.stop()


# ---- [S-8] the report ------------------------------------------------------------------------------------


@pytest.mark.spec("S-8")
def test_the_report_lists_the_catalog_and_every_member_byte_identically(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"])

    def build():
        return build_mind(home, profile="test", journal=journal, ledger=ledger, heartbeat_seconds=0)

    first, second = to_json(report_mind(build())), to_json(report_mind(build()))
    assert first == second
    data = json.loads(first)
    assert _keys_sorted(data) and data["mind"] == "testmind"
    assert {f["id"] for f in data["catalog"]} >= set(BUILTINS.ids())  # the functor catalog: types
    for f in data["catalog"]:
        assert set(f) >= {"id", "kind", "requires", "provides"}
    mind = build()
    comp = data["composition"]
    assert comp["order"] == [m.name for m in mind.composition.modules]  # the instances, in start order
    assert {"kernel", "organizer", "codec", "llm", "router", "harness", "design"} <= set(comp["order"])
    by_name = {i["name"]: i for i in comp["instances"]}
    for m in mind.composition.modules:  # full signatures, as the members report them
        sig = m.signature().to_dict()
        assert all(by_name[m.name][k] == v for k, v in sig.items()), m.name
    assert {"instance": "design", "interface": "mind", "to": "kernel"} in comp["bindings"]  # the knot
    assert {"instance": "harness", "interface": "kernel.services", "to": "kernel"} in comp["bindings"]
    assert {"instance": "router", "interface": "llm", "to": ["llm"]} in comp["bindings"]
    assert data["definition"]["version"] == mind.definition.version == 0
    assert data["definition"]["source"] == mind.definition.source
