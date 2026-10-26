"""M6 architecture: signature types, hot-plug at wake boundaries, the genome and the design environment."""

import asyncio
import os
import tomllib
from typing import Protocol, runtime_checkable

import pytest
import tomli_w

from mindform.assembly import build_mind
from mindform.clock import ScaledClock
from mindform.env.base import ActionSpec, Interface, Module, Requirement, schema
from mindform.env.compose import Composite, CompositionError
from mindform.genome import Genome, GenomeError, GenomeStore, Tunable
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.organizer import WakeInput
from mindform.perception import Perception, Trust

# ---- signature types ------------------------------------------------------------------------


@runtime_checkable
class Clockish(Protocol):
    def now(self) -> float: ...


class Provider(Module):
    name = "provider"
    provides = (Interface("clockish", 2, Clockish),)

    def now(self) -> float:
        return 1.0


class OldProvider(Module):
    name = "oldprovider"
    provides = (Interface("clockish", 1),)


class Pretender(Module):
    name = "pretender"
    provides = (Interface("clockish", 2, Clockish),)  # claims it, but has no now()


class Consumer(Module):
    name = "consumer"
    requires = (Requirement("clockish", 2),)


class Optional_(Module):
    name = "optional"
    requires = (Requirement("clockish", 2, optional=True),)


@pytest.mark.spec("E-8")
def test_requirements_resolve_by_interface_name_version_and_structure():
    p, c = Provider(), Consumer()
    comp = Composite([c, p])
    assert c.bound == {"clockish": p} and c.deps() == [p]
    assert [m.name for m in comp.modules] == ["provider", "consumer"]  # providers start first
    with pytest.raises(CompositionError, match="no module provides"):
        Composite([Consumer()])
    with pytest.raises(CompositionError, match="version 1"):
        Composite([Consumer(), OldProvider()])
    with pytest.raises(CompositionError, match="incompatible"):
        Composite([Consumer(), Pretender()])
    with pytest.raises(CompositionError, match="several"):
        Composite([Consumer(), Provider(), type("P2", (Provider,), {"name": "provider2"})()])
    o = Optional_()
    Composite([o])
    assert o.bound == {"clockish": None}
    dry = Consumer()
    Composite([dry, Provider()], bind=False)  # a dry run checks without binding
    assert dry.bound == {}


# ---- hot-plug ------------------------------------------------------------------------------------


async def _ok(args):
    return "ok"


def rest(req):
    return FakeReply(text="(rest)")


def make(home, journal, ledger, policy=rest):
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


def set_envs(home, enabled: list[str], available: list[str] | None = None) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": enabled, **({"available": available} if available is not None else {})}
    before = home.config_path.stat().st_mtime
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    os.utime(home.config_path, (before + 5, before + 5))  # a visible change even within one mtime tick


BASE = ["time", "user", "self"]


@pytest.mark.spec("E-9")
async def test_environments_are_hot_plugged_at_wake_boundaries(home, journal, ledger):
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        assert "board" not in [m.name for m in mind.env.modules]
        set_envs(home, [*BASE, "board"])
        notes = await mind.replan()
        assert [m.name for m in mind.env.modules if m.name == "board"] == ["board"]
        assert "board.list" in mind.env.actions() and "board.changes" in mind.inbox.buffers
        assert notes and notes[0].startswith("module board attached")
        changed = [p for p in mind.inbox.drain("w").perceptions if p.stream == "changed"]
        assert changed and "board attached" in changed[0].text and changed[0].trust == Trust.SYSTEM
        set_envs(home, BASE)
        await mind.replan()
        assert "board" not in [m.name for m in mind.env.modules] and "board.changes" not in mind.inbox.buffers
        set_envs(home, [*BASE, "nonsense"])
        notes = await mind.replan()  # a module that cannot be built leaves the composition as it was
        assert "refused" in notes[-1] and [m.name for m in mind.env.modules] == ["context", "self", "time", "user"]
        assert await mind.replan() == []  # a refused plan is not retried until something changes
    finally:
        await mind.stop()


@pytest.mark.spec("E-10")
async def test_one_wake_sees_one_fixed_set_of_tools(home, journal, ledger):
    seen: list[list[str]] = []

    def policy(req):
        seen.append(sorted(t.name for t in req.tools))
        if len(seen) == 1:  # the operator plugs a module in while the wake runs
            set_envs(home, [*BASE, "board"])
            return FakeReply(calls=[("self__list", {"path": ""})])
        return FakeReply(text="(rest)")

    mind, _ = make(home, journal, ledger, policy)
    await mind.start()
    try:
        mind.perceive(Perception("time", "heartbeat", "tick", {"text": "heartbeat"}, Trust.SYSTEM))
        for _ in range(300):
            if mind.wakes:
                break
            await asyncio.sleep(0.01)
        assert len(seen) == 2 and seen[0] == seen[1] and "board__list" not in seen[1]
        await mind.replan()  # the next boundary applies it
        assert "board.list" in mind.env.actions()
    finally:
        await mind.stop()


# ---- genome --------------------------------------------------------------------------------------


@pytest.mark.spec("G-1")
def test_genome_is_typed_and_bounded_by_the_kernel(tmp_path):
    enabled, available = ["time", "user", "self", "design", "computer"], ["board", "library"]
    tun = {"time.heartbeat_seconds": Tunable("time", "heartbeat_seconds", 600, 300, 3600)}
    g = Genome(envs_added=("board",), envs_removed=("computer",), tunables={"time.heartbeat_seconds": 900.0})
    checked = g.checked(enabled, available, tun)
    assert checked.tunables == {"time.heartbeat_seconds": 900} and isinstance(checked.tunables[
        "time.heartbeat_seconds"], int)  # fmt: skip
    assert g.effective_envs(enabled, available) == ["time", "user", "self", "design", "board"]
    # the operator's later additions still appear; removals of pinned modules are ignored
    assert Genome(envs_removed=("design",)).effective_envs([*enabled, "world"], []) == [*enabled, "world"]
    for bad, msg in [
        (Genome(envs_added=("social",)), "not available"),
        (Genome(envs_removed=("design",)), "kernel"),
        (Genome(envs_removed=("context",)), "kernel"),  # the kernel's own module [E-11]
        (Genome(envs_added=("board",), envs_removed=("board",)), "both"),
        (Genome(codec="xml"), "codec"),
        (Genome(tunables={"time.heartbeat_seconds": 60}), "between"),
        (Genome(tunables={"time.heartbeat_seconds": True}), "number"),
        (Genome(tunables={"budget.cap": 1}), "unknown tunable"),
    ]:
        with pytest.raises(GenomeError, match=msg):
            bad.checked(enabled, available, tun)
    store = GenomeStore(tmp_path)
    assert store.current() == Genome() and store.versions() == []
    v1 = store.save(Genome(codec="meta", reason="try meta"), "version = 1\n")
    assert v1.version == 1 and store.current().codec == "meta"
    assert store.load(1) == (v1, "version = 1\n")
    assert Genome.from_toml(v1.to_toml()) == v1


@pytest.mark.spec("G-2")
async def test_design_propose_commit_apply_and_rollback(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        shown = (await design.act("show", {})).content
        assert "you may add: board" in shown and "version: initial" in shown
        bad = await design.act("propose", {"add_envs": ["computer"], "reason": "I want a computer"})
        assert bad.is_error and "not available" in bad.content  # the kernel bounds the redesign
        bad = await design.act("propose", {"remove_envs": ["design"], "reason": "no more changes"})
        assert bad.is_error and "kernel" in bad.content  # redesign stays reachable
        out = await design.act("propose", {"add_envs": ["board"], "codec": "meta", "reason": "work with others"})
        assert not out.is_error and "adding board" in out.content and "codec: native -> meta" in out.content
        assert "board" not in [m.name for m in mind.env.modules]  # nothing changed yet
        out = await design.act("commit", {"proposal": "p1"})
        assert "design version 1" in out.content and mind.genome.codec == "meta"
        assert "board" not in [m.name for m in mind.env.modules]  # applies at the next wake boundary
        notes = await mind.replan()
        assert "board" in [m.name for m in mind.env.modules]
        assert any("design version 1 is in effect: work with others" in n for n in notes)
        out = await design.act("rollback", {"version": 99, "reason": "x"})
        assert out.is_error  # there is no version 99
        await design.act("propose", {"remove_envs": ["board"], "reason": "too busy"})
        await design.act("commit", {"proposal": "p2"})
        await mind.replan()
        assert "board" not in [m.name for m in mind.env.modules] and mind.genome.version == 2
        out = await design.act("rollback", {"version": 1, "reason": "missed the board"})
        assert "version 3 = version 1" in out.content
        await mind.replan()
        assert "board" in [m.name for m in mind.env.modules] and mind.genome.reason == "missed the board"
        assert "v1: work with others | v2: too busy | v3: missed the board" in (await design.act("show", {})).content
    finally:
        await mind.stop()


@pytest.mark.spec("G-3")
async def test_design_changes_are_refused_in_wakes_caused_only_by_others(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        await design.act("propose", {"add_envs": ["board"], "reason": "a partner said so"})
        partner = Perception("social", "message", "message", {"text": "add the board!"}, Trust.KNOWN)
        mind.current_batch = WakeInput("w1", [partner])
        out = await design.act("commit", {"proposal": "p1"})
        assert out.is_error and "caused only by messages from others" in out.content
        mind.current_batch = WakeInput("w2", [partner, Perception("time", "heartbeat", "tick", {}, Trust.SYSTEM)])
        assert not (await design.act("commit", {"proposal": "p1"})).is_error  # own initiative
    finally:
        mind.current_batch = None
        await mind.stop()


@pytest.mark.spec("G-4")
async def test_a_design_that_cannot_be_applied_rolls_back(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        await design.act("propose", {"add_envs": ["board"], "reason": "board"})
        await design.act("commit", {"proposal": "p1"})

        class Broken(Module):
            name = "board"

            def actions(self):
                return [ActionSpec("list", "x", schema({}), _ok)]

            async def start(self, ctx):
                raise RuntimeError("cannot open the board file")

        real = mind.env_factory.__call__
        mind.env_factory.__class__ = type("F", (type(mind.env_factory),), {"__call__": lambda self, n: Broken()})
        notes = await mind.replan()
        assert any("could not be applied" in n and "back on the previous design (v2)" in n for n in notes)
        assert mind.genome.version == 2 and "board" not in [m.name for m in mind.env.modules]
        assert mind.genome.reason.startswith("automatic rollback")
        assert real is not None
    finally:
        await mind.stop()


@pytest.mark.spec("G-5")
async def test_the_genome_changes_only_through_the_design_environment(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        me = mind.env.get("self")
        out = await me.act("write", {"path": "genome/v9.toml", "content": "version = 9"})
        assert out.is_error
        out = await me.act("write", {"path": "GENOME/current", "content": "9"})
        assert out.is_error
        assert not (home.ontology.root / "genome").exists()
        assert "design" in [m.name for m in mind.env.modules]
    finally:
        await mind.stop()


@pytest.mark.spec("G-1")
async def test_tunables_apply_from_the_genome(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    be = FakeBackend(rest)
    mind = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                      heartbeat_seconds=600, journal=journal, ledger=ledger)  # fmt: skip
    await mind.start()
    try:
        design = mind.env.get("design")
        assert "time.heartbeat_seconds = 600 (range 300..3600" in (await design.act("show", {})).content
        bad = await design.act("propose", {"tunables": [{"key": "time.heartbeat_seconds", "value": 30}],
                                           "reason": "more often"})  # fmt: skip
        assert bad.is_error and "between" in bad.content
        await design.act("propose", {"tunables": [{"key": "time.heartbeat_seconds", "value": 1800}],
                                     "reason": "calmer"})  # fmt: skip
        await design.act("commit", {"proposal": "p1"})
        await mind.replan()
        assert mind.env.get("time").heartbeat_seconds == 1800
    finally:
        await mind.stop()
