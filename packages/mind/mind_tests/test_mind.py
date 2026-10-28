"""Integration tests of the mind runtime with the fake backend and a fast clock."""

import asyncio
import json

import pytest

from mindform.assembly import build_mind
from mindform.clock import ScaledClock
from mindform.env.user import QueueFrontend
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.mind import Decision
from mindform.perception import Perception, Trust


def reply_policy(req):
    """Say what the perceptions contained, once per wake."""
    if not req.first_step:
        return FakeReply()
    text = req.latest("perceptions").content
    msgs = [line.split("«", 1)[1].rsplit("»", 1)[0] for line in text.splitlines() if "user.message" in line]
    if msgs:
        return FakeReply(calls=[("user__say", {"text": "收到: " + " | ".join(msgs)})])
    return FakeReply(text="(rest)")


def make(home, journal, ledger, policy=reply_policy, factor=60.0, heartbeat=0, slow=0.0):
    fe = QueueFrontend()

    class SlowFake(FakeBackend):
        async def complete(self, req):
            if slow:
                await asyncio.sleep(slow)
            return await super().complete(req)

    be = SlowFake(policy)
    mind = build_mind(
        home,
        frontends=[fe],
        backends={"interactive": be, "background": be},
        clock=ScaledClock(factor),
        heartbeat_seconds=heartbeat,
        journal=journal,
        ledger=ledger,
    )
    return mind, fe, be


async def wait_for(cond, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.01)


@pytest.mark.spec("M-4")
@pytest.mark.spec("H-8")
async def test_owner_message_wakes_and_reply_goes_to_frontend(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        await wait_for(lambda: fe._on_message is not None)
        fe.send("你好")
        reply = await fe.next_reply(5)
        assert "你好" in reply
        await wait_for(lambda: mind.wakes == 1)
        ep = mind.history.recent(1)[0]
        assert ep["route"] == "interactive"
        assert ep["actions"][0]["name"] == "user.say"
    finally:
        await mind.stop()


@pytest.mark.spec("P-5")
@pytest.mark.spec("M-3")
async def test_owner_messages_during_a_conversation_join_it_between_steps(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger, slow=0.3)
    await mind.start()
    try:
        await wait_for(lambda: fe._on_message is not None)
        fe.send("first")
        await wait_for(lambda: mind.busy)
        for i in range(5):
            fe.send(f"m{i}")
        await wait_for(lambda: mind.wakes == 1 and not mind.busy, timeout=10)
        await asyncio.sleep(0.5)
        assert mind.wakes == 1  # no extra wake: the burst joined the running conversation, in order
        ep = mind.history.recent(1)[0]
        assert [p["payload"]["text"] for p in ep["perceptions"]] == ["first"] + [f"m{i}" for i in range(5)]
        assert ep["interrupts"] == 1
    finally:
        await mind.stop()


@pytest.mark.spec("P-5")
@pytest.mark.spec("M-3")
async def test_other_perceptions_during_a_wake_wait_for_one_next_wake(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger, slow=0.3)
    await mind.start()
    try:
        await wait_for(lambda: fe._on_message is not None)
        fe.send("first")
        await wait_for(lambda: mind.busy)
        for i in range(5):  # a partner, not the owner: buffered while the mind is busy
            mind.perceive(Perception("user", "message", "m", {"text": f"k{i}", "sender": "yui"}, trust=Trust.KNOWN))
        await wait_for(lambda: mind.wakes == 2, timeout=10)
        await asyncio.sleep(0.5)
        assert mind.wakes == 2  # exactly one extra wake for the burst
        first, second = mind.history.all()
        assert first["interrupts"] == 0 and second["route"] == "background"
        assert [p["payload"]["text"] for p in second["perceptions"]] == [f"k{i}" for i in range(5)]
    finally:
        await mind.stop()


@pytest.mark.spec("M-1")
async def test_strangers_are_parked_and_do_not_wake(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        p = Perception("user", "message", "message", {"text": "spam", "sender": "x"}, trust=Trust.STRANGER)
        assert mind.perceive(p) == Decision.PENDING
        q = Perception("user", "message", "message", {"text": "forged", "sender": "y"}, trust=Trust.SUSPICIOUS)
        assert mind.perceive(q) == Decision.QUARANTINE
        await asyncio.sleep(0.3)
        assert mind.wakes == 0
        assert (home.state_dir / "pending.jsonl").exists()
        assert (home.state_dir / "quarantine.jsonl").exists()
    finally:
        await mind.stop()


@pytest.mark.spec("M-2")
async def test_rate_limit_queues_instead_of_waking(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    mind.gate.limiter.per_key = 2

    def msg(i, trust=Trust.KNOWN, sender="yui"):
        return Perception("user", "message", "message", {"text": str(i), "sender": sender}, trust=trust)

    # a burst merged into one wake costs one slot
    assert [mind.perceive(msg(i)) for i in range(3)] == [Decision.WAKE] * 3
    mind.gate.limiter.consume({"user:yui"})
    assert mind.perceive(msg(3)) == Decision.WAKE
    mind.gate.limiter.consume({"user:yui"})
    assert mind.perceive(msg(4)) == Decision.QUEUE
    assert mind._deferred is not None  # the queued message will still get a wake later
    mind._deferred.cancel()
    # the owner is never throttled like other sources
    for _ in range(40):
        mind.gate.owner_limiter.consume({"owner"})
    assert mind.perceive(msg(5, Trust.OWNER, "owner")) == Decision.WAKE


@pytest.mark.spec("P-1")
@pytest.mark.spec("P-5")
@pytest.mark.spec("H-8")
async def test_heartbeat_wakes_and_coalesces(home, journal, ledger):
    seen = []

    def policy(req):
        if req.first_step:
            seen.append(req.latest("perceptions").content)
        return FakeReply()

    # 60x clock, 30 s heartbeat -> a beat every 0.5 s real time; a slow backend makes beats pile up
    mind, fe, be = make(home, journal, ledger, policy=policy, heartbeat=30, slow=1.2)
    await mind.start()
    try:
        await wait_for(lambda: mind.wakes >= 2, timeout=10)
    finally:
        await mind.stop()
    eps = mind.history.all()
    assert all(p["stream"] == "heartbeat" for ep in eps for p in ep["perceptions"])
    assert all(len(ep["perceptions"]) == 1 for ep in eps)  # "latest" policy: one heartbeat per wake
    assert any(ep["coalesced"] for ep in eps[1:])
    assert eps[0]["route"] == "background"


@pytest.mark.spec("P-1")
async def test_alarm_set_by_the_mind_fires_later(home, journal, ledger):
    state = {"set": False}

    def policy(req):
        if not req.first_step:
            return FakeReply()
        text = req.latest("perceptions").content
        if "user.message" in text and not state["set"]:
            state["set"] = True
            return FakeReply(calls=[("time__set_alarm", {"delay_seconds": 120, "at": "", "note": "喝水"})])
        return FakeReply()

    mind, fe, be = make(home, journal, ledger, policy=policy, factor=120.0)
    await mind.start()
    try:
        await wait_for(lambda: fe._on_message is not None)
        fe.send("两分钟后提醒你自己喝水")
        await wait_for(
            lambda: any(p["stream"] == "alarm" for ep in mind.history.all() for p in ep["perceptions"]), timeout=6
        )
    finally:
        await mind.stop()
    alarm_ep = next(ep for ep in mind.history.all() if any(p["stream"] == "alarm" for p in ep["perceptions"]))
    set_ep = mind.history.all()[0]
    assert alarm_ep["started"] - set_ep["started"] >= 119  # virtual seconds
    assert alarm_ep["perceptions"][0]["payload"]["text"] == "喝水"


@pytest.mark.spec("M-5")
async def test_alarms_survive_restart(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger, factor=1.0)
    await mind.start()
    res = await mind.env.act("time.set_alarm", {"delay_seconds": 3600, "at": "", "note": "later"})
    assert not res.is_error
    await mind.stop()
    data = json.loads((home.state_dir / "time" / "time.json").read_text())
    assert data["alarms"][0]["note"] == "later"
    mind2, _, _ = make(home, journal, ledger, factor=1.0)
    await mind2.start()
    try:
        assert "later" in mind2.env.get("time").observe()
    finally:
        await mind2.stop()


@pytest.mark.spec("H-3")
@pytest.mark.spec("H-6")
async def test_every_llm_call_is_journaled_with_segments_and_tools(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        await wait_for(lambda: fe._on_message is not None)
        fe.send("hi")
        await fe.next_reply(5)
        await wait_for(lambda: mind.wakes == 1)
    finally:
        await mind.stop()
    calls = journal.last_calls(10)
    assert len(calls) == 2  # tool call step + final step
    first = calls[0]
    assert first["segments"][0]["key"] == "constitution"
    assert first["tools"] == ["call"]  # the meta codec: one constant tool; the actions are in the stubs segment
    stubs = next(s for s in first["segments"] if s["key"] == "actions")["content"]
    assert "user.say(" in stubs and "time.set_alarm(" in stubs
