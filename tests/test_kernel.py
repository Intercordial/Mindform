"""M8 [S-5] / [S-7] (with R2): the mind as one composition — the kernel members and their bindings, the kernel's
interfaces (`mind v1` as the design environment's whole power), the Xirang body mirroring the kernel's events, a
router over several backends; hot-plug keyed on the functor and its arguments, a design that cannot be applied rolled
back, and refusals that leave the mind exactly as it was."""

import os
import tomllib
from collections.abc import Callable
from typing import Any

import pytest
import tomli_w

from mindform.catalog import Catalog, Functor, binds_of, functor_of, instances_of
from mindform.clock import Clock, ScaledClock
from mindform.codec import META_TOOL, MetaCodec
from mindform.config import MindConfig
from mindform.definition.interface import MIND_SELF, MindSelf
from mindform.definition.store import INITIAL
from mindform.definition.syntax import DefinitionError
from mindform.env.base import Env
from mindform.env.compose import Composite, CompositionError
from mindform.env.context import CONTEXT, NEEDS_CONTEXT
from mindform.env.design import DesignEnv
from mindform.harness import Harness
from mindform.history import History
from mindform.house_catalog import BUILTINS, build_mind
from mindform.kernel import (
    KERNEL_EVENTS,
    KERNEL_INTERFACES,
    KERNEL_SERVICES,
    Kernel,
    KernelEvents,
    KernelServices,
)
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.llm.router import Router
from mindform.mind import llm_names
from mindform.module import Module, Requirement
from mindform.organizer import Organizer
from mindform.perception import Perception, Trust
from mindform.rx import Stream
from tests.conftest import stub_envs

BASE = ["time", "user", "self"]


def edit_config(home, fn: Callable[[dict[str, Any]], None]) -> None:
    """Edit mind.toml in place with a visibly later mtime (a change within one mtime tick still counts)."""
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    fn(data)
    before = home.config_path.stat().st_mtime
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    os.utime(home.config_path, (before + 5, before + 5))


def set_envs(home, enabled: list[str], available: list[str] | None = None) -> None:
    def fn(data: dict[str, Any]) -> None:
        data["envs"] = {"enabled": enabled, **({"available": available} if available is not None else {})}

    edit_config(home, fn)


def set_routes(home, interactive: str, background: str, profile: str = "test") -> None:
    routes = {"interactive": interactive, "background": background}
    edit_config(home, lambda d: d["llm"]["profiles"].__setitem__(profile, routes))


def make(home, journal, ledger, policy=lambda req: FakeReply(text="(rest)")):
    be = FakeBackend(policy)
    mind = build_mind(
        home,
        backends={"interactive": be, "background": be},
        clock=ScaledClock(60.0),
        heartbeat_seconds=0,
        journal=journal,
        ledger=ledger,
    )
    return mind, be


class StubKernel(Module):
    """A kernel that is no mind: exactly what the kernel interfaces promise, and nothing else. It has no design of
    its own: every `mind v1` call that would need one refuses with DefinitionError (as a kernel does before its
    mind has started)."""

    kind = "kernel"
    name = "kernel"
    provides = KERNEL_INTERFACES

    def __init__(self, home=None, journal=None) -> None:
        super().__init__()
        self.mind = "stub"
        self.clock = Clock()
        self.ontology = home.ontology if home else None
        self.history = History(home.history_dir) if home else None
        self.journal = journal
        self.ledger = None
        self._config = MindConfig.load(home.config_path) if home else MindConfig({"name": "stub"})
        self.events: Stream[dict[str, Any]] = Stream()
        self.composition: list[Module] = []

    # kernel.services
    def setting(self, key, default=None):
        return self._config.get(key, default)

    def params(self, route):
        return self._config.params(route)

    def current_wake(self):
        return None

    # mind v1
    def _none(self):
        raise DefinitionError("a stub kernel has no design")

    @property
    def definition(self):
        self._none()

    @property
    def pending(self):
        return None

    def design_history(self):
        return []

    def design_version(self, n):
        self._none()

    def operator_source(self):
        self._none()

    def bounds(self):
        self._none()

    def check(self, source, blobs=None):
        self._none()

    def dry_run(self, checked, blobs=None):
        self._none()

    async def trial(self, checked, blobs, situations):
        self._none()

    def adopt(self, source, reason, blobs=None):
        self._none()

    def allow(self, kind):
        self._none()

    def members(self):
        return [m.signature() for m in self.composition]


# ---- the composition -----------------------------------------------------------------------------


@pytest.mark.spec("S-5")
async def test_the_mind_is_one_composition_with_the_kernel_members(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind, be = make(home, journal, ledger)
    names = [m.name for m in mind.composition.modules]
    assert sorted(names) == [
        "codec",
        "design",
        "harness",
        "kernel",
        "llm",
        "organizer",
        "router",
        "self",
        "time",
        "user",
    ]
    assert mind.plan() == {  # the pre-built backend is a member the catalog did not build
        "codec": "meta", "design": "design", "harness": "harness", "organizer": "organizer",
        "router": "router", "self": "self", "time": "time", "user": "user",
    }  # fmt: skip
    assert sorted(m.name for m in mind.env.modules) == ["design", "self", "time", "user"]  # the env view
    assert isinstance(mind.kernel, Kernel)
    assert all(isinstance(mind.kernel, p) for p in (KernelEvents, KernelServices, MindSelf))
    assert mind.composition.get("kernel") is mind.kernel and mind.kernel.mind == "testmind"
    assert isinstance(mind.organizer, Organizer) and isinstance(mind.codec, MetaCodec)
    assert isinstance(mind.router, Router) and isinstance(mind.harness, Harness)
    h, envs = mind.harness, mind.composition.envs()
    assert [m.name for m in envs] == ["design", "self", "time", "user"]
    assert h.bound == {
        "kernel.services": mind.kernel, "kernel.events": mind.kernel, "organizer": mind.organizer,
        "codec": mind.codec, "router": mind.router, "env": envs,
    }  # fmt: skip
    assert mind.organizer.bound == {"kernel.services": mind.kernel, "env": envs}
    assert mind.router.bound == {"llm": [be]} and be.name == "llm" and be.label == "fake"
    assert mind.router.pick("interactive") is be and mind.router.pick("background") is be
    assert mind.env.get("design").bound == {"mind": mind.kernel, "context": mind.kernel}  # design(me)
    assert names[-1] == "harness" and names.index("kernel") < names.index("design")  # dependency order
    assert names.index("organizer") > max(names.index(e) for e in ("design", "self", "time", "user"))
    with pytest.raises(DefinitionError, match="not started"):
        mind.kernel.members()  # `me` is not available while the mind is being built ([D-6])
    await mind.start()
    try:
        sigs = {s.name: s for s in mind.kernel.members()}
        assert sigs["kernel"].kind == "kernel" and sigs["harness"].requires == Harness.requires
        assert sigs["kernel"].version == 1  # the kernel's module version (not its mind interface's design versions)
        assert [r.name for r in sigs["organizer"].requires] == ["kernel.services", "env"]
        assert [i.name for i in sigs["kernel"].provides] == ["kernel.events", "kernel.services", "mind", "context"]
        assert mind.harness.ctx is not None and mind.kernel.ctx is not None  # every member is started
        state = home.state_dir  # only environments get a state directory
        assert {p.name for p in state.iterdir() if p.is_dir()} <= {"design", "self", "time", "user"}
        assert not (state / "kernel").exists() and not (state / "organizer").exists()
        assert not any((state / n).exists() for n in ("codec", "llm", "router", "harness"))
        mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
        ep = await mind.wake(mind.inbox.drain("w1"))
        assert ep.route == "interactive" and ep.model == "fake" and ep.error is None
        req = be.requests[-1]  # the stable context and the tools come from the environments only
        assert [t.name for t in req.tools] == ["call"] and stub_envs(req) == {"design", "self", "time", "user"}
        assert not any("harness" in s.key or "organizer" in s.key for s in req.segments)
    finally:
        await mind.stop()


@pytest.mark.spec("S-5")
async def test_backends_and_router_follow_the_config_routes(home, journal, ledger):
    mind = build_mind(home, profile="test", journal=journal, ledger=ledger, heartbeat_seconds=0)
    assert mind.plan()["llm"] == "fake" and isinstance(mind.composition.get("llm"), FakeBackend)
    assert mind.router.routes == {"interactive": "llm", "background": "llm"}
    assert mind.router.pick("interactive") is mind.router.pick("background")
    text = home.config_path.read_text(encoding="utf-8")  # two different models on the two routes
    home.config_path.write_text(
        text.replace('background = "anthropic:claude-sonnet-5-5"', 'background = "anthropic:claude-haiku-5-5"', 1),
        encoding="utf-8",
    )
    two = build_mind(home, profile="demo", journal=journal, ledger=ledger, heartbeat_seconds=0)
    assert {n: f for n, f in two.plan().items() if f == "anthropic"} == {
        "llm_background": "anthropic", "llm_interactive": "anthropic"
    }  # fmt: skip
    a, b = two.router.pick("interactive"), two.router.pick("background")
    assert a is not b and a.name == "llm_interactive" and b.name == "llm_background"
    assert a.label == "anthropic:claude-sonnet-5-5" and b.label == "anthropic:claude-haiku-5-5"
    assert two.router.bound == {"llm": [b, a]}  # all providers, by instance name
    assert llm_names([("interactive", "x"), ("background", "x")]) == {"interactive": "llm", "background": "llm"}
    assert llm_names([("interactive", "x"), ("background", "y")]) == {
        "interactive": "llm_interactive", "background": "llm_background"
    }  # fmt: skip
    # a router over two backends outside a mind, and a route table that names a missing member
    x, y = FakeBackend(name="x"), FakeBackend(name="y")
    r = Router({"interactive": "x", "background": "y"})
    Composite([r, x, y])
    assert r.pick("interactive") is x and r.pick("background") is y
    with pytest.raises(KeyError, match="no backend for route"):
        r.pick("voice")
    bad = Router({"interactive": "x", "background": "y"})
    with pytest.raises(CompositionError, match="no llm member named y"):
        Composite([bad, FakeBackend(name="x")])
    assert bad.bound == {}  # refused at resolution: nothing was bound
    with pytest.raises(CompositionError, match="no llm member named y"):
        Composite([bad, FakeBackend(name="x")], bind=False)  # a dry run finds it too


# ---- hot-plug of a kernel member --------------------------------------------------------------------


@pytest.mark.spec("T-1")
async def test_the_wire_carries_one_call_tool_and_the_stubs(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind, be = make(home, journal, ledger)
    await mind.start()
    try:
        assert isinstance(mind.codec, MetaCodec) and mind.harness.codec is mind.codec and mind.plan()["codec"] == "meta"
        mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
        await mind.wake(mind.inbox.drain("w1"))
        req = be.requests[-1]
        assert [t.name for t in req.tools] == [META_TOOL]
        stubs = next(s for s in req.segments if s.key == "actions")
        assert "design.propose(" in stubs.content and "harness" not in stubs.content
    finally:
        await mind.stop()


@pytest.mark.spec("S-6")
async def test_a_plan_that_does_not_compose_is_refused_when_proposed(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["social", "identity"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        out = await design.act("propose", {"add": ["social"], "reason": "friends"})
        assert out.is_error and "does not compose" in out.content and "requires identity" in out.content
        assert design.proposals == {}  # nothing to commit
        out = await design.act("propose", {"add": ["identity", "social"], "reason": "friends"})
        assert not out.is_error and "adding: identity, social" in out.content
        assert mind.composition.get("social") is None  # a proposal changes nothing
    finally:
        await mind.stop()


# ---- the kernel interface -----------------------------------------------------------------------------


@pytest.mark.spec("S-5")
async def test_the_kernel_is_three_interfaces_and_the_design_environment_sees_only_its_own(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    assert KernelEvents.__protocol_attrs__ == {"events"}
    assert KernelServices.__protocol_attrs__ == {
        "mind", "clock", "ontology", "history", "journal", "ledger", "setting", "params", "current_wake"
    }  # fmt: skip
    assert MindSelf.__protocol_attrs__ == {
        "definition", "pending", "design_history", "design_version", "operator_source", "bounds", "check",
        "dry_run", "trial", "adopt", "allow", "members",
    }  # fmt: skip
    assert (KERNEL_EVENTS.name, KERNEL_SERVICES.name, MIND_SELF.name) == ("kernel.events", "kernel.services", "mind")
    assert KERNEL_INTERFACES == (KERNEL_EVENTS, KERNEL_SERVICES, MIND_SELF) and MIND_SELF.protocol is MindSelf
    assert Kernel.provides == (*KERNEL_INTERFACES, CONTEXT)  # and context@1 for any module (R1, [E-11])
    # who requires what: the design environment exactly `mind` (me), nothing with the mutable config in it
    assert DesignEnv.requires == (Requirement("mind", 1), NEEDS_CONTEXT)
    assert [r.name for r in Organizer.requires] == ["kernel.services", "env"]
    assert [r.name for r in Harness.requires][:2] == ["kernel.services", "kernel.events"]
    assert not any("config" in a for p in (KernelEvents, KernelServices, MindSelf) for a in p.__protocol_attrs__)
    k = StubKernel(home, journal)
    design = DesignEnv()
    comp = Composite([design, k])  # the structural check accepts a stub that keeps the promise
    k.composition = comp.modules
    assert isinstance(k, MindSelf) and design.bound == {"mind": k, "context": None} and design.me is k
    assert [s.name for s in k.members()] == [m.name for m in comp.modules]
    # all the design environment can do is ask `me`: a kernel without a design gives it nothing to show or change
    assert design.observe() is None
    for action, args in (("show", {}), ("propose", {"add": ["board"], "reason": "x"}), ("rollback", {"version": 0})):
        out = await design.act(action, args)
        assert out.is_error and "a stub kernel has no design" in out.content, action
    # the mind's kernel serves its own design through the same interface
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        assert design.me is mind.kernel
        shown = (await design.act("show", {})).content
        assert "version: initial" in shown and "you may add: board" in shown
        out = await design.act("propose", {"add": ["board"], "reason": "x"})
        assert not out.is_error and "adding: board" in out.content
        assert "commit" in (await design.act("commit", {"proposal": "p1"})).content
        assert mind.kernel.pending.version == 1 and mind.kernel.definition.version == 0
        assert "history: v1: x" in (await design.act("show", {})).content
        assert "design version 2 = version 0" in (await design.act("rollback", {"version": 0})).content
        assert mind.kernel.design_history() == [(1, "x"), (2, "rollback to v0")]
    finally:
        await mind.stop()

    class Pretender(Module):  # claims the interfaces but lacks part of them
        kind = "kernel"
        name = "kernel"
        provides = KERNEL_INTERFACES

    with pytest.raises(CompositionError, match="incompatible"):
        Composite([DesignEnv(), Pretender()])
    with pytest.raises(CompositionError, match="no module provides"):
        Composite([DesignEnv()])

    class EventsOnly(Module):  # a provider of one kernel interface serves only the members that need that one
        kind = "kernel"
        name = "kernel"
        provides = (KERNEL_EVENTS,)
        events: Stream[dict[str, Any]] = Stream()

    with pytest.raises(CompositionError, match="requires mind v1, which no module provides"):
        Composite([DesignEnv(), EventsOnly()])


@pytest.mark.spec("S-7")
async def test_a_member_that_fails_to_start_rolls_the_design_back(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        await design.act("propose", {"add": ["board"], "reason": "board"})
        await design.act("commit", {"proposal": "p1"})

        class Broken(Module):
            name = "board"
            kind = "env"
            provides = BUILTINS.get("board").cls.provides

            async def start(self, ctx):
                raise RuntimeError("cannot open the board file")

        others = [BUILTINS.get(i) for i in BUILTINS.ids() if i != "board"]
        mind.catalog = Catalog([*others, Functor("board", Broken, lambda a: Broken())])
        notes = await mind.replan()
        assert any("could not be applied" in n and "back on the previous design (v2)" in n for n in notes)
        assert mind.definition.version == 2 and mind.designer.pending is None and mind.composition.get("board") is None
        assert mind.definition.source == INITIAL and mind.designer.store.current() == 2
        assert mind.harness.bound["env"] == mind.composition.envs()  # the running members' bindings are restored
    finally:
        await mind.stop()


# ---- hot-plug keyed on the functor and its arguments ----------------------------------------------------


class SpyCatalog(Catalog):
    def __init__(self, base: Catalog) -> None:
        super().__init__(base.get(i) for i in base.ids())
        self.applied: list[str] = []

    def apply(self, id, args):
        self.applied.append(args.name)
        return super().apply(id, args)


@pytest.mark.spec("S-7")
async def test_a_changed_model_replaces_the_backend_and_a_route_split_replaces_the_router(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind = build_mind(home, profile="test", journal=journal, ledger=ledger, heartbeat_seconds=0, clock=ScaledClock(60))
    await mind.start()
    try:
        llm, router, harness = mind.composition.get("llm"), mind.router, mind.harness
        assert isinstance(llm, FakeBackend) and mind.plan()["llm"] == "fake"
        # the same instance name, another model: the backend is replaced, the router keeps its identity and is
        # rebound to the new backend
        set_routes(home, "fake:v2", "fake:v2")
        notes = await mind.replan()
        new = mind.composition.get("llm")
        assert new is not llm and isinstance(new, FakeBackend) and "the llm is now fake" in notes
        assert mind.router is router and router.pick("interactive") is new and router.bound == {"llm": [new]}
        assert mind.harness is harness and harness.router is router
        assert await mind.replan() == []
        # one route per backend: the shared instance goes, two come, the router (its route table changed) too
        set_routes(home, "fake:a", "fake:b")
        notes = await mind.replan()
        names = sorted(m.name for m in mind.composition.modules)
        assert "llm" not in names and {"llm_background", "llm_interactive"} <= set(names)
        assert mind.router is not router and "the router is now router" in notes
        assert mind.router.routes == {"interactive": "llm_interactive", "background": "llm_background"}
        a, b = mind.router.pick("interactive"), mind.router.pick("background")
        assert a is not b and a.name == "llm_interactive" and b.name == "llm_background"
        assert harness.bound["router"] is mind.router and harness.router is mind.router
        assert mind.plan() == {**mind.plan(), "llm_background": "fake", "llm_interactive": "fake"}
        assert await mind.replan() == []
        # and back to one shared backend
        set_routes(home, "fake", "fake")
        await mind.replan()
        assert mind.router.routes == {"interactive": "llm", "background": "llm"} and mind.composition.get("llm")
        assert mind.composition.get("llm_interactive") is None and mind.harness.router is mind.router
    finally:
        await mind.stop()


@pytest.mark.spec("S-7")
def test_binding_a_composition_is_all_or_nothing():
    from mindform.module import Interface

    class Prov(Module):
        name = "prov"
        provides = (Interface("thing", 1),)

    class User(Module):
        name = "user_a"
        requires = (Requirement("thing", 1),)

    class Refuser(Module):
        name = "zrefuser"  # bound last (sorted): the users before it were already rebound when it refuses
        requires = (Requirement("thing", 1),)

        def bind(self, name, provider):
            raise CompositionError("no thanks")

    p1, u = Prov(), User()
    Composite([p1, u])
    assert u.bound == {"thing": p1}
    p2 = Prov()  # a replacement provider
    with pytest.raises(CompositionError, match="no thanks"):
        Composite([p2, u, Refuser()])
    assert u.bound == {"thing": p1}  # the earlier binding is back
    fresh = User()
    with pytest.raises(CompositionError, match="no thanks"):
        Composite([p2, fresh, Refuser()])
    assert fresh.bound == {}  # a member that had none has none

    class Checker(Module):  # refuses at resolution, before anything is bound
        name = "checker"
        requires = (Requirement("thing", 1),)

        def check_bindings(self, bindings):
            raise CompositionError("not that one")

    with pytest.raises(CompositionError, match="not that one"):
        Composite([p2, u, Checker()])
    assert u.bound == {"thing": p1}


@pytest.mark.spec("S-6")
def test_the_kernel_member_names_are_reserved(home):
    from mindform.kernel import KERNEL_FUNCTOR

    config = MindConfig({"name": "t", "envs": {"enabled": ["time", "codec"]}})
    with pytest.raises(ValueError, match="codec: this instance name is reserved for the mind's codec member"):
        functor_of(config, "codec")
    with pytest.raises(ValueError, match="reserved for the mind's llm member"):
        instances_of(config, ["time", "llm_extra"])
    with pytest.raises(CompositionError, match="'organizer' is reserved for the mind's organizer member; a env"):
        Composite.check({"organizer": BUILTINS.get("board"), "kernel": KERNEL_FUNCTOR})
    with pytest.raises(CompositionError, match="'llm_x' is reserved for the mind's llm member"):
        Composite.check({"llm_x": BUILTINS.get("time")})
    Composite.check({"llm_x": BUILTINS.get("fake"), "router": BUILTINS.get("router")})  # the right kind may
    with pytest.raises(CompositionError, match="'harness' is reserved"):
        Composite([type("H", (Env,), {"name": "harness"})()])
    set_envs(home, [*BASE, "codec"])
    with pytest.raises(ValueError, match="reserved for the mind's codec member"):
        build_mind(home, profile="test", heartbeat_seconds=0)


@pytest.mark.spec("S-7")
async def test_a_malformed_bind_or_instance_table_is_refused_as_a_whole(home, journal, ledger):
    bad_bind = MindConfig({"name": "t", "envs": {"bind": {"design": "kernel"}}})
    with pytest.raises(ValueError, match=r"\[envs\.bind\] design: expected a table of interface -> provider"):
        binds_of(bad_bind)
    with pytest.raises(ValueError, match=r"\[envs\.bind\] social_b\.identity: expected a provider instance name"):
        binds_of(MindConfig({"name": "t", "envs": {"bind": {"social_b": {"identity": 3}}}}))
    bad_inst = MindConfig({"name": "t", "envs": {"instances": {"social_b": "social"}}})
    with pytest.raises(ValueError, match=r"\[envs\.instances\] social_b: expected a table"):
        instances_of(bad_inst, ["time", "social_b"])
    with pytest.raises(ValueError, match=r"\[envs\.instances\] social_b\.functor: expected a functor id"):
        functor_of(MindConfig({"name": "t", "envs": {"instances": {"social_b": {"functor": 1}}}}), "social_b")
    assert functor_of(bad_inst, "time") == ("time", {})  # other instances are fine
    # at build time the operator's mistake is an error
    set_envs(home, [*BASE, "design"])
    edit_config(home, lambda d: d["envs"].__setitem__("bind", {"design": "kernel"}))
    with pytest.raises(ValueError, match=r"\[envs\.bind\] design"):
        build_mind(home, profile="test", heartbeat_seconds=0)
    edit_config(home, lambda d: d["envs"].pop("bind"))
    # while the mind runs, the edit is refused as a whole, the mind is told once, the running config is kept
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        before = {m.name: m for m in mind.composition.modules}
        edit_config(home, lambda d: d["envs"].__setitem__("bind", {"design": "kernel"}))
        notes = await mind.replan()
        assert len(notes) == 1 and "configuration change was refused" in notes[0] and "[envs.bind] design" in notes[0]
        assert mind.config.get("envs.bind") is None and {m.name: m for m in mind.composition.modules} == before
        assert [p.text for p in mind.inbox.drain("w").perceptions if p.stream == "changed"] == notes
        assert await mind.replan() == []  # told once
        edit_config(home, lambda d: d["envs"].update(bind={}, enabled=[*BASE, "design", "social_b"],
                                                      instances={"social_b": "social"}))  # fmt: skip
        notes = await mind.replan()
        assert len(notes) == 1 and "[envs.instances] social_b: expected a table" in notes[0]
        assert mind.config.envs == [*BASE, "design"] and await mind.replan() == []
        edit_config(home, lambda d: d["envs"].update(enabled=[*BASE, "design", "board"]))  # a good edit again
        assert any(n.startswith("environment board attached") for n in await mind.replan())
    finally:
        await mind.stop()


@pytest.mark.spec("S-7")
async def test_a_stored_design_that_no_longer_composes_is_skipped_where_it_must_be(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["identity", "social", "board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        await design.act("propose", {"add": ["identity", "social", "board"], "reason": "friends"})
        await design.act("commit", {"proposal": "p1"})
        await mind.replan()
        assert mind.composition.get("social") is not None and mind.definition.version == 1
    finally:
        await mind.stop()
    set_envs(home, [*BASE, "design"], ["social", "board"])  # the operator takes identity away
    mind, _ = make(home, journal, ledger)  # builds all the same ([D-10]): social has no identity, so it waits
    names = sorted(m.name for m in mind.composition.modules)
    assert "social" not in names and "identity" not in names and "board" in names and "design" in names
    assert mind.definition.version == 1 and mind.designer.store.current() == 1  # the stored design is kept
    await mind.start()
    try:
        notes = await mind.replan()  # the mind is told at its first wake boundary
        assert any("identity" in n and "not available" in n for n in notes)
        assert any("social is skipped in this run: nothing provides identity" in n for n in notes)
        assert await mind.replan() == []  # told once
    finally:
        await mind.stop()
    set_envs(home, [*BASE, "design"], ["identity", "social", "board"])  # given back: v1 composes in full again
    mind, _ = make(home, journal, ledger)
    assert mind.composition.get("social") is not None and mind.definition.version == 1


@pytest.mark.spec("S-7")
async def test_members_unavailable_in_this_run_are_silent_and_retried_after_a_config_change(home, journal, ledger):
    # no Xirang deployment in this run; and a legacy config: the M6 `world` (now `xirang`) without identity, which
    # the body needs: planned, it type-checks and yields nothing instead of failing the composition [X-43][E-5]
    set_envs(home, [*BASE, "design", "world", "voice"])
    mind, _ = make(home, journal, ledger)
    assert mind.config.envs == [*BASE, "design", "xirang", "voice"]
    assert mind.composition.get("xirang") is None and mind.composition.get("voice") is None
    await mind.start()
    try:
        assert await mind.replan() == []  # the first boundary does not re-plan them, nor complain
        spy = SpyCatalog(mind.catalog)
        mind.catalog = spy
        assert await mind.replan() == [] and spy.applied == []
        edit_config(home, lambda d: d.__setitem__("gate", {**d.get("gate", {}), "coalesce_seconds": 0.1}))
        assert await mind.replan() == []  # retried after the edit (a fixed PATH may have made them available)
        assert spy.applied == ["voice", "xirang"]  # ... but still silent: they were reported before
        assert await mind.replan() == [] and spy.applied == ["voice", "xirang"]
    finally:
        await mind.stop()
    # a member that becomes available is attached after the next config change
    ready = {"ok": False}
    others = [BUILTINS.get(i) for i in BUILTINS.ids() if i != "board"]
    board = BUILTINS.get("board")
    flaky = Catalog([*others, Functor("board", board.cls, lambda a: board.make(a) if ready["ok"] else None)])
    set_envs(home, [*BASE, "design", "board"])
    mind = build_mind(home, profile="test", journal=journal, ledger=ledger, heartbeat_seconds=0, catalog=flaky)
    assert mind.composition.get("board") is None
    await mind.start()
    try:
        ready["ok"] = True
        assert await mind.replan() == []  # nothing changed: not retried
        edit_config(home, lambda d: d.__setitem__("gate", {**d.get("gate", {}), "coalesce_seconds": 0.2}))
        notes = await mind.replan()
        assert mind.composition.get("board") is not None and notes[0].startswith("environment board attached")
    finally:
        await mind.stop()


@pytest.mark.spec("E-5")
@pytest.mark.spec("X-43")
def test_a_body_without_the_minds_identity_is_left_out_under_a_house_too(home, journal, ledger):
    """The Xirang body needs the mind's key: a mind whose environments lack `identity` (an M6 config with `world`)
    runs without it under a house as well (a deployment in its services), instead of failing to compose."""
    from mindform.report import xirang_standin
    from mindform.xirang.env import XirangEnv

    def built():
        be = FakeBackend(lambda req: FakeReply(text="(rest)"))
        return build_mind(home, backends={"interactive": be, "background": be}, heartbeat_seconds=0,
                          journal=journal, ledger=ledger, xirang=xirang_standin())  # fmt: skip

    set_envs(home, [*BASE, "design", "world", "voice"])
    mind = built()
    names = {m.name for m in mind.composition.modules}
    assert "xirang" in mind.plan() and "xirang" not in names and "voice" in names  # planned; yields nothing
    set_envs(home, [*BASE, "design", "identity", "world", "voice"])
    mind = built()
    body = mind.composition.get("xirang")
    assert isinstance(body, XirangEnv) and body.bound["identity"] is mind.composition.get("identity")
    lone = XirangEnv(me="sora", display="Sora", registry_url="ws://127.0.0.1:1/registry", world="w", owner_key=None,
                     owner_name="Yingte")  # fmt: skip
    with pytest.raises(CompositionError, match="requires identity"):
        Composite([lone])  # composed by hand without an identity, the body refuses


@pytest.mark.spec("S-7")
@pytest.mark.spec("X-43")
async def test_a_design_that_adds_identity_brings_the_body_it_was_missing(home, journal, ledger, tmp_path):
    """A member that yielded nothing for want of a partner is retried when a new design is applied, not only after
    a config edit: what the dry run promised (the body attached) is what the commit does; and a design that takes
    the identity away from a running body is refused by the dry run and at the boundary alike."""
    from mindform.xirang.deps import XirangDeps
    from mindform.xirang.env import XirangEnv
    from tests.xirang.fixtures import xirang_world

    set_envs(home, [*BASE, "design", "xirang"], available=["identity"])
    async with xirang_world(tmp_path / "xirang") as w:
        deps = XirangDeps(w.node.url, w.world, w.owner.key, "Tester", host=w.server)
        be = FakeBackend(lambda req: FakeReply(text="(rest)"))
        mind = build_mind(home, backends={"interactive": be, "background": be}, clock=w.clock, heartbeat_seconds=0,
                          journal=journal, ledger=ledger, xirang=deps)  # fmt: skip
        assert mind.composition.get("xirang") is None
        await mind.start()
        try:
            assert await mind.replan() == []
            d = mind.designer
            key = "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[identity()])\n"
            dry = d.dry_run(d.check(key))
            assert set(dry.added) == {"identity", "xirang"} and not any("not available" in n for n in dry.notes)
            d.adopt(key, "a key of my own")
            notes = await mind.replan()
            body = mind.composition.get("xirang")
            assert isinstance(body, XirangEnv) and body.bound["identity"] is mind.composition.get("identity")
            assert any(n.startswith("environment xirang attached") for n in notes) and body.online
            back = d.check(INITIAL)  # the operator's design type-checks (the body's identity is optional in its type)
            with pytest.raises(CompositionError, match="requires identity"):
                d.dry_run(back)  # ... but the running body would lose its key
            d.adopt(INITIAL, "no key after all")
            notes = await mind.replan()
            assert mind.composition.get("xirang") is body and mind.composition.get("identity") is not None
            assert any("refused" in n and "requires identity" in n for n in notes)
            assert mind.definition.version == 3 and mind.definition.source == key.strip()  # rolled back to v1
        finally:
            await mind.stop()


@pytest.mark.spec("S-6")
def test_a_plan_resolves_statically_to_the_bindings_the_composition_makes(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind = build_mind(home, profile="test", journal=journal, ledger=ledger, heartbeat_seconds=0)
    plan = mind.static_plan()
    assert set(plan) == {m.name for m in mind.composition.modules} and plan["kernel"].kind == "kernel"
    static = Composite.resolve_plan(plan, mind.binds)
    actual = {
        k: ([p.name for p in v] if isinstance(v, list) else (None if v is None else v.name))
        for k, v in mind.composition.bindings.items()
    }
    assert static == actual
    assert static[("design", "mind")] == "kernel" and static[("router", "llm")] == ["llm"]  # the knot
    assert static[("harness", "env")] == ["design", "self", "time", "user"]
    with pytest.raises(CompositionError, match="requires identity"):
        Composite.resolve_plan({**plan, "social": BUILTINS.get("social")})
