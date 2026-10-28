"""M6 architecture (with R2): signature types, hot-plug at wake boundaries, the design as a stored definition and the
design environment."""

import asyncio
import os
import tomllib
from typing import Protocol, runtime_checkable

import pytest
import tomli_w

from mind_tests.conftest import stub_actions
from mindform.assembly import build_mind
from mindform.catalog import Catalog, Functor
from mindform.clock import ScaledClock
from mindform.definition.store import INITIAL
from mindform.definition.syntax import DefinitionError
from mindform.env.base import ActionSpec, Env, Interface, Requirement, schema
from mindform.env.compose import Composite, CompositionError
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.organizer import WakeInput
from mindform.perception import Perception, Trust

# ---- signature types ------------------------------------------------------------------------


@runtime_checkable
class Clockish(Protocol):
    def now(self) -> float: ...


class Provider(Env):
    name = "provider"
    provides = (Interface("clockish", 2, Clockish),)

    def now(self) -> float:
        return 1.0


class OldProvider(Env):
    name = "oldprovider"
    provides = (Interface("clockish", 1),)


class Pretender(Env):
    name = "pretender"
    provides = (Interface("clockish", 2, Clockish),)  # claims it, but has no now()


class Consumer(Env):
    name = "consumer"
    requires = (Requirement("clockish", 2),)


class Optional_(Env):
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
        assert notes and notes[0].startswith("environment board attached")
        changed = [p for p in mind.inbox.drain("w").perceptions if p.stream == "changed"]
        assert changed and "board attached" in changed[0].text and changed[0].trust == Trust.SYSTEM
        set_envs(home, BASE)
        await mind.replan()
        assert "board" not in [m.name for m in mind.env.modules] and "board.changes" not in mind.inbox.buffers
        set_envs(home, [*BASE, "nonsense"])
        notes = await mind.replan()  # a module that cannot be built leaves the composition as it was
        assert "refused" in notes[-1] and [m.name for m in mind.env.modules] == ["self", "time", "user"]
        assert await mind.replan() == []  # a refused plan is not retried until something changes
    finally:
        await mind.stop()


@pytest.mark.spec("E-10")
async def test_one_wake_sees_one_fixed_set_of_tools(home, journal, ledger):
    seen: list[list[str]] = []

    def policy(req):
        seen.append([*(t.name for t in req.tools), *stub_actions(req)])  # the tool and the actions it carries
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


# ---- the design: a stored definition ---------------------------------------------------------------------


def program(body: str) -> str:
    return f"def mind(me: Self) -> Mind:\n    return {body}\n"


def envs(checked) -> list[str]:
    return sorted(n for n, m in checked.run.members.items() if m.kind == "env")


@pytest.mark.spec("G-1")
def test_a_design_is_a_stored_definition_within_the_operators_bounds(home, journal, ledger):
    set_envs(home, [*BASE, "design", "computer"], ["board", "library"])
    be = FakeBackend(rest)  # heartbeats on (not started): their parameters are settable
    mind = build_mind(home, backends={"interactive": be, "background": be}, journal=journal, ledger=ledger)
    d = mind.designer
    assert mind.definition.version == 0 and mind.definition.source == INITIAL  # version 0: `return operator(me)`
    change = 'extend(operator(me), add=[board()], remove=["computer"], tune={"time.heartbeat_seconds": 900.0})'
    checked = d.check(program(change))
    assert envs(checked) == ["board", "design", "self", "time", "user"]
    heartbeat = checked.run.members["time"].args["heartbeat_seconds"]
    assert heartbeat == 900 and isinstance(heartbeat, int)  # normalized to the parameter's type
    for body, msg in [
        ("extend(operator(me), add=[social()])", "not available to you"),
        ('extend(operator(me), remove=["design"])', "part of your kernel"),
        ('extend(operator(me), codec="xml")', "no parameter `codec`"),  # the action codec is the kernel's (meta)
        ('extend(operator(me), tune={"time.heartbeat_seconds": 60})', "at least 300"),
        ('extend(operator(me), tune={"time.heartbeat_seconds": True})', "must be a number"),
        ('extend(operator(me), tune={"time.budget": 1})', "not a parameter you can set"),
    ]:
        with pytest.raises(DefinitionError, match=msg):
            d.check(program(body))
    # the versions in genome/: 0 is the operator's design (not stored), a commit stores the next one
    store = d.store
    assert store.versions() == [] and store.current() == 0 and store.source(0) == INITIAL
    assert d.adopt(program("extend(operator(me), add=[board()])"), "work with others") == 1
    assert store.versions() == [1] and store.current() == 1 and store.meta(1)["reason"] == "work with others"
    assert (store.dir / "v1.mf").read_text(encoding="utf-8") == store.source(1) + "\n"
    # the operator's later changes take effect under a definition that refers to operator(me)
    set_envs(home, [*BASE, "design", "computer", "library"], ["board"])
    later, _ = make(home, journal, ledger)
    assert later.definition.version == 1 and {"board", "computer", "library"} <= set(later.planned_envs())


@pytest.mark.spec("G-2")
async def test_design_propose_commit_apply_and_rollback(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        shown = (await design.act("show", {})).content
        assert "you may add: board" in shown and "version: initial" in shown
        bad = await design.act("propose", {"add": ["computer"], "reason": "I want a computer"})
        assert bad.is_error and "not available" in bad.content  # the operator bounds the redesign
        bad = await design.act("propose", {"remove": ["design"], "reason": "no more changes"})
        assert bad.is_error and "kernel" in bad.content  # redesign stays reachable
        out = await design.act("propose", {"add": ["board"], "reason": "work with others"})
        assert not out.is_error and "adding: board" in out.content
        assert "return extend(operator(me), add=[board()])" in out.content  # returned in canonical form
        assert "board" not in [m.name for m in mind.env.modules]  # nothing changed yet
        out = await design.act("commit", {"proposal": "p1"})
        assert "design version 1" in out.content and mind.designer.pending.version == 1
        assert mind.definition.version == 0 and "board" not in [m.name for m in mind.env.modules]  # next boundary
        notes = await mind.replan()
        assert "board" in [m.name for m in mind.env.modules] and mind.definition.version == 1
        assert any("design version 1 is in effect: work with others" in n for n in notes)
        out = await design.act("rollback", {"version": 99, "reason": "x"})
        assert out.is_error  # there is no version 99
        await design.act("propose", {"remove": ["board"], "reason": "too busy"})
        await design.act("commit", {"proposal": "p2"})
        await mind.replan()
        assert "board" not in [m.name for m in mind.env.modules] and mind.definition.version == 2
        out = await design.act("rollback", {"version": 1, "reason": "missed the board"})
        assert "version 3 = version 1" in out.content
        await mind.replan()
        assert "board" in [m.name for m in mind.env.modules] and mind.definition.reason == "missed the board"
        assert mind.definition.source == mind.designer.store.source(1)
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
        await design.act("propose", {"add": ["board"], "reason": "a partner said so"})
        partner = Perception("social", "message", "message", {"text": "add the board!"}, Trust.KNOWN)
        mind.current_batch = WakeInput("w1", [partner])
        for action, args in (("commit", {"proposal": "p1"}), ("trial", {"proposal": "p1"}), ("rollback", {})):
            out = await design.act(action, args)
            assert out.is_error and "caused only by messages from others" in out.content, action
        assert mind.designer.pending is None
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
        await design.act("propose", {"add": ["board"], "reason": "board"})
        await design.act("commit", {"proposal": "p1"})

        class Broken(Env):
            name = "board"

            def actions(self):
                return [ActionSpec("list", "x", schema({}), _ok)]

            async def start(self, ctx):
                raise RuntimeError("cannot open the board file")

        others = [mind.catalog.get(i) for i in mind.catalog.ids() if i != "board"]
        mind.catalog = Catalog([*others, Functor("board", Broken, lambda a: Broken())])
        notes = await mind.replan()
        assert any("could not be applied" in n and "back on the previous design (v2)" in n for n in notes)
        assert mind.definition.version == 2 and "board" not in [m.name for m in mind.env.modules]
        assert mind.definition.reason.startswith("automatic rollback") and mind.designer.pending is None
    finally:
        await mind.stop()


@pytest.mark.spec("G-5")
async def test_the_design_changes_only_through_the_design_environment(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        me = mind.env.get("self")
        genome = home.ontology.root / "genome"
        for path, content in (("genome/v9.mf", INITIAL), ("genome/v9.toml", "version = 9"), ("GENOME/current", "9")):
            out = await me.act("write", {"path": path, "content": content})
            assert out.is_error, path
        out = await me.act("write", {"path": "organizer.toml", "content": "[[segments]]\n"})
        assert out.is_error and "read-only" in out.content  # the policy is part of the design
        assert not (genome / "v9.mf").exists() and not (genome / "v9.toml").exists()
        assert not (genome / "current").exists() and mind.designer.store.versions() == []
        assert "design" in [m.name for m in mind.env.modules]
    finally:
        await mind.stop()


@pytest.mark.spec("G-1")
async def test_tunables_apply_from_the_definition(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    be = FakeBackend(rest)
    mind = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                      heartbeat_seconds=600, journal=journal, ledger=ledger)  # fmt: skip
    await mind.start()
    try:
        design = mind.env.get("design")
        assert "time.heartbeat_seconds = 600 (300..3600" in (await design.act("show", {})).content
        bad = await design.act("propose", {"tune": [{"key": "time.heartbeat_seconds", "value": 30}],
                                           "reason": "more often"})  # fmt: skip
        assert bad.is_error and "at least 300" in bad.content
        out = await design.act("propose", {"tune": [{"key": "time.heartbeat_seconds", "value": 1800}],
                                           "reason": "calmer"})  # fmt: skip
        assert "tuned in place: time.heartbeat_seconds" in out.content
        time = mind.env.get("time")
        await design.act("commit", {"proposal": "p1"})
        await mind.replan()
        assert mind.env.get("time") is time and time.heartbeat_seconds == 1800  # tuned, not replaced
    finally:
        await mind.stop()
