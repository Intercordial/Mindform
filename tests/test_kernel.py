"""M8 [S-5] / [S-7]: the mind as one composition — the kernel members and their bindings, the codec replaced
through the genome at a wake boundary, the kernel interface as the design environment's whole power, the world
mirroring the kernel's events, a router over several backends."""

import os
import tomllib
from typing import Any

import pytest
import tomli_w

from mindform.assembly import BUILTINS, build_mind
from mindform.catalog import Catalog, Functor
from mindform.clock import Clock, ScaledClock
from mindform.codec import META_TOOL, MetaCodec, NativeCodec
from mindform.config import MindConfig
from mindform.env.compose import Composite, CompositionError
from mindform.env.design import DesignEnv
from mindform.genome import Genome, GenomeStore
from mindform.harness import Harness
from mindform.history import History
from mindform.kernel import KERNEL, DryRun, Kernel, KernelProto
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.llm.router import Router
from mindform.mind import llm_names
from mindform.module import Module, Requirement
from mindform.organizer import Organizer
from mindform.perception import Perception, Trust
from mindform.rx import Stream

BASE = ["time", "user", "self"]


def set_envs(home, enabled: list[str], available: list[str] | None = None) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": enabled, **({"available": available} if available is not None else {})}
    before = home.config_path.stat().st_mtime
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    os.utime(home.config_path, (before + 5, before + 5))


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
    """A kernel that is no mind: exactly what the `kernel` interface promises, and nothing else."""

    kind = "kernel"
    name = "kernel"
    provides = (KERNEL,)

    def __init__(self, home=None, journal=None) -> None:
        super().__init__()
        self.mind = "stub"
        self.clock = Clock()
        self.ontology = home.ontology if home else None
        self.history = History(home.history_dir) if home else None
        self.journal = journal
        self.ledger = None
        self.config = MindConfig.load(home.config_path) if home else MindConfig({"name": "stub"})
        self.events: Stream[dict[str, Any]] = Stream()
        self.genomes = GenomeStore(home.ontology.root) if home else None
        self.genome = Genome()
        self.composition: list[Module] = []

    def planned_envs(self, genome=None):
        g = genome if genome is not None else self.genome
        return g.effective_envs(self.config.envs, list(self.config.get("envs.available", [])))

    def bounds(self):
        return {}

    def adopt_genome(self, genome, organizer=None):
        self.genome = self.genomes.save(genome, organizer)
        return self.genome

    def dry_run(self, genome, organizer=None):
        envs = tuple(self.planned_envs(genome))
        added = tuple(e for e in envs if e not in self.planned_envs())
        return DryRun(genome, None, envs, added, (), (), (3, 3 + len(added)), (100, 120), (80, 90))

    def current_wake(self):
        return None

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
        "codec": "native", "design": "design", "harness": "harness", "organizer": "organizer",
        "router": "router", "self": "self", "time": "time", "user": "user",
    }  # fmt: skip
    assert sorted(m.name for m in mind.env.modules) == ["design", "self", "time", "user"]  # the env view
    assert isinstance(mind.kernel, Kernel) and isinstance(mind.kernel, KernelProto)
    assert mind.composition.get("kernel") is mind.kernel and mind.kernel.mind == "testmind"
    assert isinstance(mind.organizer, Organizer) and isinstance(mind.codec, NativeCodec)
    assert isinstance(mind.router, Router) and isinstance(mind.harness, Harness)
    h, envs = mind.harness, mind.composition.envs()
    assert [m.name for m in envs] == ["design", "self", "time", "user"]
    assert h.bound == {
        "kernel": mind.kernel, "organizer": mind.organizer, "codec": mind.codec, "router": mind.router, "env": envs
    }  # fmt: skip
    assert mind.organizer.bound == {"kernel": mind.kernel, "env": envs}
    assert mind.router.bound == {"llm": [be]} and be.name == "llm" and be.label == "fake"
    assert mind.router.pick("interactive") is be and mind.router.pick("background") is be
    assert mind.env.get("design").bound == {"kernel": mind.kernel}
    assert names[-1] == "harness" and names.index("kernel") < names.index("design")  # dependency order
    assert names.index("organizer") > max(names.index(e) for e in ("design", "self", "time", "user"))
    sigs = {s.name: s for s in mind.kernel.members()}
    assert sigs["kernel"].kind == "kernel" and sigs["harness"].requires == Harness.requires
    assert [r.name for r in sigs["organizer"].requires] == ["kernel", "env"]
    await mind.start()
    try:
        assert mind.harness.ctx is not None and mind.kernel.ctx is not None  # every member is started
        mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
        ep = await mind.wake(mind.inbox.drain("w1"))
        assert ep.route == "interactive" and ep.model == "fake" and ep.error is None
        req = be.requests[-1]  # the stable context and the tools come from the environments only
        assert {t.name.split("__")[0] for t in req.tools} == {"design", "self", "time", "user"}
        assert not any("harness" in s.key or "organizer" in s.key for s in req.segments)
    finally:
        await mind.stop()


@pytest.mark.spec("S-5")
async def test_backends_and_router_follow_the_config_routes(home, journal, ledger):
    mind = build_mind(home, profile="test", journal=journal, ledger=ledger, heartbeat_seconds=0)
    assert mind.plan()["llm"] == "fake" and isinstance(mind.composition.get("llm"), FakeBackend)
    assert mind.router.routes == {"interactive": "llm", "background": "llm"}
    assert mind.router.pick("interactive") is mind.router.pick("background")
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
    with pytest.raises(CompositionError, match="no llm member named y"):
        Composite([Router({"interactive": "x", "background": "y"}), FakeBackend(name="x")])


# ---- hot-plug of a kernel member --------------------------------------------------------------------


@pytest.mark.spec("S-7")
async def test_the_codec_is_replaced_through_the_genome_at_a_wake_boundary(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind, be = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        assert mind.codec.encoding == "native" and mind.harness.codec is mind.codec
        out = await design.act("propose", {"codec": "meta", "reason": "one tool"})
        assert not out.is_error and "codec: native -> meta" in out.content
        await design.act("commit", {"proposal": "p1"})
        old = mind.codec
        assert old.encoding == "native"  # nothing changes within a wake
        notes = await mind.replan()
        assert "the codec is now meta" in notes and any(n.startswith("design version 1") for n in notes)
        assert isinstance(mind.codec, MetaCodec) and mind.codec is not old and mind.plan()["codec"] == "meta"
        assert mind.harness.codec is mind.codec and [m.name for m in mind.composition.modules].count("codec") == 1
        mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
        await mind.wake(mind.inbox.drain("w1"))
        req = be.requests[-1]
        assert [t.name for t in req.tools] == [META_TOOL]
        stubs = next(s for s in req.segments if s.key == "actions")
        assert "design.propose(" in stubs.content and "harness" not in stubs.content
        assert not (await design.act("rollback", {"version": 0, "reason": "back"})).is_error
        notes = await mind.replan()
        assert "the codec is now native" in notes and isinstance(mind.codec, NativeCodec)
        assert mind.harness.codec is mind.codec and [t.name for t in mind.codec.tools(mind.env)][0] == "design__commit"
    finally:
        await mind.stop()


@pytest.mark.spec("S-6")
async def test_a_plan_that_does_not_compose_is_refused_when_proposed(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["social", "identity"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        out = await design.act("propose", {"add_envs": ["social"], "reason": "friends"})
        assert out.is_error and "type check failed" in out.content and "requires identity" in out.content
        out = await design.act("propose", {"add_envs": ["identity", "social"], "reason": "friends"})
        assert not out.is_error and "(adding identity, social)" in out.content
    finally:
        await mind.stop()


# ---- the kernel interface -----------------------------------------------------------------------------


@pytest.mark.spec("S-5")
async def test_the_design_environment_sees_exactly_the_kernel_interface(home, journal):
    set_envs(home, [*BASE, "design"], ["board"])
    assert KernelProto.__protocol_attrs__ == {
        "mind", "clock", "ontology", "history", "journal", "ledger", "config", "events", "genome", "genomes",
        "planned_envs", "bounds", "adopt_genome", "dry_run", "current_wake", "members",
    }  # fmt: skip
    assert DesignEnv.requires == (Requirement("kernel", 1),) and not hasattr(DesignEnv(), "mind")
    k = StubKernel(home, journal)
    design = DesignEnv()
    comp = Composite([design, k])  # the structural check accepts a stub that keeps the promise
    k.composition = comp.modules
    assert isinstance(k, KernelProto) and design.bound == {"kernel": k} and design.kernel is k
    shown = (await design.act("show", {})).content
    assert "environments now: design" in shown and "you may add: time, user, self, board" in shown
    out = await design.act("propose", {"add_envs": ["board"], "reason": "x"})
    assert not out.is_error and "environments: time, user, self, design, board (adding board)" in out.content
    assert "actions: 3 -> 4" in out.content and "context: ~40 -> ~48 tokens" in out.content
    await design.act("commit", {"proposal": "p1"})
    assert k.genome.version == 1 and k.genome.envs_added == ("board",)
    assert "history: v1: x" in (await design.act("show", {})).content

    class Pretender(Module):  # claims the interface but lacks part of it
        kind = "kernel"
        name = "kernel"
        provides = (KERNEL,)

    with pytest.raises(CompositionError, match="incompatible"):
        Composite([DesignEnv(), Pretender()])
    with pytest.raises(CompositionError, match="no module provides"):
        Composite([DesignEnv()])


@pytest.mark.spec("S-7")
async def test_a_member_that_fails_to_start_rolls_the_design_back(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        await design.act("propose", {"add_envs": ["board"], "reason": "board"})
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
        assert mind.genome.version == 2 and mind.composition.get("board") is None
        assert mind.harness.bound["env"] == mind.composition.envs()  # the running members' bindings are restored
    finally:
        await mind.stop()
