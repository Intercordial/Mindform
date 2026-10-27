"""Conversation sessions (R1 section 4): policy, reorganization, delta context, flush, interruptions, yielding."""

import asyncio
import json
from datetime import datetime

import pytest

from mindform.assembly import build_mind
from mindform.clock import ScaledClock
from mindform.env.base import ActionSpec, Env, schema
from mindform.env.user import QueueFrontend
from mindform.history import Episode, History
from mindform.llm.base import (
    AssistantTurn,
    EffortTurn,
    LLMError,
    LLMParams,
    Segment,
    Tier,
    ToolResultsTurn,
    UserTurn,
)
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.organizer import (
    MEANWHILE_KEY,
    Organizer,
    PolicyError,
    default_policy,
    parse_policy,
    session_delta,
)
from mindform.perception import Modality, Perception, StreamSpec, Trust
from mindform.session import Session, SessionPolicy, reorganize_reason

P_OK = '[[segments]]\nkey="perceptions"\ntier="dynamic"\nsource="wake:perceptions"\n'


async def until(cond, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.01)


def said_policy(req):
    """Answer each new message once (also messages that arrived mid-activation)."""
    last = req.turns[-1] if req.turns else None
    if not (req.first_step or isinstance(last, UserTurn)):
        return FakeReply()
    text = req.latest("perceptions").content
    msgs = [line.split("«", 1)[1].rsplit("»", 1)[0] for line in text.splitlines() if "user.message" in line]
    return FakeReply(calls=[("user__say", {"text": "收到: " + " | ".join(msgs)})] if msgs else [])


class Mic(Env):
    """An interactive audio stream, like voice.utterance."""

    name = "mic"

    def streams(self):
        return [StreamSpec("utterance", Modality.AUDIO, interactive=True)]

    def hear(self, text):
        self.emit("utterance", "speech", {"text": text, "sender": "owner"}, trust=Trust.OWNER, modality=Modality.AUDIO)


class Probe(Env):
    """Records what caused the activation in which its action runs (the basis of provenance checks)."""

    name = "probe"

    def __init__(self):
        super().__init__()
        self.causes = []

    def actions(self):
        async def check(args):
            self.causes.append([p.text for p in self.ctx.current_wake().causes])
            return "checked"

        return [ActionSpec("check", "record the causes", schema({}), check)]


NOON = datetime.now().replace(hour=12, minute=0, second=0).timestamp()  # no test crosses midnight ("a new day")


def make(home, journal, ledger, policy=said_policy, backend=None, extra=None, factor=60.0):
    fe = QueueFrontend()
    be = backend or FakeBackend(policy)
    mind = build_mind(
        home,
        frontends=[fe],
        backends={"interactive": be, "background": be},
        clock=ScaledClock(factor, start=NOON),
        heartbeat_seconds=0,
        journal=journal,
        ledger=ledger,
        extra_envs=extra,
    )
    return mind, fe, be


async def converse(mind, fe, text):
    """Send a message; the episode of the activation that handled it (once the mind is idle again)."""
    n = len(mind.history.all())

    def handled():
        return next(
            (e for e in mind.history.all()[n:] if any(p["payload"].get("text") == text for p in e["perceptions"])), None
        )

    fe.send(text)
    await until(lambda: handled() is not None and not mind.busy)
    return handled()


def write_policy(home, extra):
    """Append to organizer.toml; a [session] table replaces the one the default policy has."""
    text = home.ontology.read("organizer.toml")
    if extra.startswith("[session]") and "[session]\n" in text:
        head, _, rest = text.partition("[session]\n")
        text = head + rest.split("\n\n", 1)[1]
    home.ontology.write("organizer.toml", text + "\n" + extra)


# ---- the [session] policy ------------------------------------------------------------------------------------


@pytest.mark.spec("O-11")
def test_the_session_table_is_optional_and_bounds_checked():
    assert parse_policy(P_OK).session == SessionPolicy()  # absent: the defaults, sessions on
    assert default_policy().session == SessionPolicy(enabled=True, idle_minutes=55, max_tokens=60000)
    pol = parse_policy("[session]\nenabled=false\nidle_minutes=1440\nmax_tokens=8000\nnew_day=false\n" + P_OK)
    assert pol.session == SessionPolicy(enabled=False, idle_minutes=1440, max_tokens=8000, new_day=False)
    for bad in (
        "idle_minutes=0",
        "idle_minutes=1441",
        "max_tokens=7999",
        "max_tokens=400001",
        "max_tokens=9000.5",
        "idle_minutes=true",
        'enabled="yes"',
        "flush=1",
        "idle=5",
    ):
        with pytest.raises(PolicyError, match="session"):
            parse_policy(f"[session]\n{bad}\n" + P_OK)
    with pytest.raises(PolicyError):
        parse_policy('session = "on"\n' + P_OK)


def _session(**kw):
    base = dict(
        backend="fake",
        codec="meta",
        params=LLMParams(effort="medium"),
        segments=[],
        tools=[],
        policy_text="p",
        day="2026-10-26",
        now=1000.0,
    )
    return Session.begin(**(base | kw))


@pytest.mark.spec("O-11")
def test_reorganize_reasons_in_order():
    pol = SessionPolicy()
    cur = _session()
    cur.last_active = 1000.0
    assert reorganize_reason(None, _session(), pol, None).startswith("no session")
    assert reorganize_reason(cur, _session(now=1060), pol, None) is None
    assert reorganize_reason(cur, _session(now=1060), pol, "design version 3") == "requested: design version 3"
    cur.ended_early = "activation budget ($1) reached"
    assert "ended early" in reorganize_reason(cur, _session(now=1060), pol, None)
    cur.ended_early = None
    assert "model changed" in reorganize_reason(cur, _session(backend="other", codec="meta"), pol, None)
    assert "encoding changed" in reorganize_reason(cur, _session(codec="other"), pol, None)  # kept for safety
    tool = [__import__("mindform.llm.base", fromlist=["ToolSpec"]).ToolSpec("a__b", "d", {})]
    assert reorganize_reason(cur, _session(tools=tool, policy_text="q"), pol, None) == "my tools changed"
    assert reorganize_reason(cur, _session(policy_text="q"), pol, None) == "organizer.toml changed"
    soul = [Segment(Tier.STABLE, "soul", "new soul")]
    assert "stable context" in reorganize_reason(cur, _session(segments=soul, now=99999), pol, None)
    semi = [Segment(Tier.SEMI, "goals", "new goals"), Segment(Tier.DYNAMIC, "mood", "x")]
    assert reorganize_reason(cur, _session(segments=semi), pol, None) is None  # semi/dynamic changes continue
    assert reorganize_reason(cur, _session(now=1000 + 55 * 60, day="2026-10-27"), pol, None) == "idle for 55 minutes"
    assert reorganize_reason(cur, _session(now=1000 + 54 * 60, day="2026-10-27"), pol, None).startswith("a new day")
    no_day = SessionPolicy(new_day=False)
    assert reorganize_reason(cur, _session(day="2026-10-27"), no_day, None) is None
    cur.last_input_tokens = 60000
    assert "60000 tokens" in reorganize_reason(cur, _session(), pol, None)
    cur.base_tokens = 60000  # a fresh session would be just as large: reorganizing would not help
    assert reorganize_reason(cur, _session(), pol, None) is None


@pytest.mark.spec("O-10")
def test_the_delta_carries_perceptions_always_and_other_dynamic_segments_when_they_changed():
    pol = default_policy()
    fresh = [
        Segment(Tier.STABLE, "constitution", "C", "1h"),
        Segment(Tier.SEMI, "goals", "G", "1h"),
        Segment(Tier.DYNAMIC, "mood", "calm"),
        Segment(Tier.DYNAMIC, "state", "alarm at 10:00"),
        Segment(Tier.DYNAMIC, "perceptions", "1 perception: hi"),
    ]
    shown = _session(segments=fresh).shown
    assert set(shown) == {"mood", "state", "perceptions"}
    meanwhile = Segment(Tier.DYNAMIC, MEANWHILE_KEY, "a heartbeat")
    delta = session_delta(fresh, pol, shown, meanwhile)
    assert [s.key for s in delta] == [MEANWHILE_KEY, "perceptions"]  # unchanged mood and state are not re-sent
    changed = [*fresh[:2], Segment(Tier.DYNAMIC, "mood", "happy"), *fresh[3:]]
    assert [s.key for s in session_delta(changed, pol, shown)] == ["mood", "perceptions"]
    assert [s.key for s in session_delta(changed, pol, shown)] == ["perceptions"]  # shown was updated


def test_meanwhile_tells_the_other_wakes_since_the_last_activation(home, journal, ledger):
    mind, _, _ = make(home, journal, ledger)
    org: Organizer = mind.organizer

    def ep(t, route, text):
        p = Perception("time", "heartbeat", "tick", {"text": text}, ts=t)
        return Episode(f"w{t}", t, t + 1, route, "fake", [p.to_json()])

    for t, route, text in [(10, "background", "old"), (20, "interactive", "talk"), (30, "background", "new")]:
        mind.history.append(ep(t, route, text))
    seg = org.meanwhile(15)
    assert seg.key == MEANWHILE_KEY and seg.tier == Tier.DYNAMIC
    assert "time.heartbeat" in seg.content and "(interactive)" not in seg.content and seg.content.count("\n- ") == 1
    assert org.meanwhile(31) is None
    for t in range(100, 125):
        mind.history.append(ep(t, "background", str(t)))
    assert "(6 earlier wakes not shown)" in org.meanwhile(15).content


def test_old_episode_records_read_back_with_defaults(tmp_path):
    old = {
        "wake_id": "w1",
        "started": 1.0,
        "ended": 2.0,
        "route": "interactive",
        "model": "fake",
        "perceptions": [],
        "actions": [{"name": "user.say", "args": {"text": "hi"}, "result": "ok", "is_error": False}],
        "thoughts": ["plain text from before R1"],
        "usage": {},
        "cost_usd": 0.0,
        "steps": 2,
        "error": None,
        "coalesced": {},
        "dropped": {},
    }
    (tmp_path / "episodes.jsonl").write_text(json.dumps(old) + "\n")
    ep = Episode.from_json(History(tmp_path).all()[0])
    assert (ep.texts, ep.session, ep.reorganized, ep.yielded, ep.interrupts) == ([], None, None, False, 0)
    assert ep.thoughts == ["plain text from before R1"] and ep.actions[0].name == "user.say"
    assert Episode.from_json(ep.to_json()) == ep


# ---- sessions in the mind ------------------------------------------------------------------------------------


@pytest.mark.spec("O-10")
async def test_three_messages_are_one_session_with_an_append_only_transcript(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        eps = [await converse(mind, fe, text) for text in ("一", "二", "三")]
    finally:
        await mind.stop()
    assert fe.said == ["收到: 一", "收到: 二", "收到: 三"]
    assert len({ep["session"] for ep in eps}) == 1 and eps[0]["session"] == mind.session.id
    assert eps[0]["reorganized"].startswith("no session") and eps[1]["reorganized"] is None
    assert mind.session.activations == 3 and mind.session.info()["turns"] == len(mind.session.turns)
    reqs = be.requests
    assert len(reqs) == 6
    for a, b in zip(reqs, reqs[1:], strict=False):  # one transcript: every request extends the previous one
        assert b.segments == a.segments and b.tools == a.tools and b.turns[: len(a.turns)] == a.turns
    second = reqs[2]
    assert second.anchor == 3 and second.moving_ttl == "1h" and second.first_step
    [delta] = second.current_turns
    keys = [s.key for s in delta.segments]
    assert keys[-1] == "perceptions" and "mood" not in keys  # an unchanged mood is not re-sent
    assert "«二»" in second.latest("perceptions").content and "«一»" not in second.latest("perceptions").content
    calls = journal.last_calls(6)
    assert calls[2]["session"] == mind.session.id and calls[2]["anchor"] == 3
    start = [json.loads(line) for line in journal.events_path.read_text().splitlines() if '"wake_start"' in line]
    assert start[0]["session"] == mind.session.id and start[0]["reorganized"].startswith("no session")


async def test_sessions_can_be_turned_off(home, journal, ledger):
    write_policy(home, "[session]\nenabled = false\n")
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        eps = [await converse(mind, fe, text) for text in ("一", "二")]
    finally:
        await mind.stop()
    assert [ep["session"] for ep in eps] == [None, None] and mind.session is None
    assert be.requests[2].turns == [] and be.requests[2].anchor is None  # organized from scratch: the M6 behaviour


@pytest.mark.spec("O-11")
async def test_reorganize_on_soul_edit_idle_new_day_and_request(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        first = await converse(mind, fe, "一")
        home.ontology.write("self/soul.md", "# Soul\n\nNEW-SOUL\n")
        soul = await converse(mind, fe, "二")
        same = await converse(mind, fe, "三")
        mind.session.last_active -= 3600  # an hour of silence
        idle = await converse(mind, fe, "四")
        mind.session.day = "2000-01-01"
        day = await converse(mind, fe, "五")
        mind.organizer.request_reorganize("design version 2")
        asked = await converse(mind, fe, "六")
        write_policy(home, "# a hand edit\n")  # organizer.toml mirrors the design's policy (R2): not a change
        mirrored = await converse(mind, fe, "七")
        operator = home.ontology.root / "genome" / "operator.organizer.toml"  # the policy of `organizer()`
        operator.write_text(operator.read_text(encoding="utf-8") + "\n# a comment\n", encoding="utf-8")
        policy = await converse(mind, fe, "八")  # mirrored at the wake boundary: the policy in force changed
    finally:
        await mind.stop()
    assert "stable context changed" in soul["reorganized"] and soul["session"] != first["session"]
    assert same["reorganized"] is None and same["session"] == soul["session"]
    assert idle["reorganized"].startswith("idle for ")
    assert day["reorganized"].startswith("a new day")
    assert asked["reorganized"] == "requested: design version 2" and mind.organizer.reorganize_requested is None
    assert mirrored["reorganized"] is None and mirrored["session"] == asked["session"]
    assert policy["reorganized"] == "organizer.toml changed"
    assert home.ontology.read("organizer.toml") == operator.read_text(encoding="utf-8")
    soul_req = next(r for r in be.requests if any("NEW-SOUL" in s.content for s in r.segments))
    assert soul_req.turns == [] and soul_req.anchor == 0  # a new session is a fresh first request


async def test_a_failed_activation_ends_the_session(home, journal, ledger):
    def policy(req):
        return FakeReply(calls=[("user__say", {"text": "again"})])  # never stops: the repetition guard ends it

    mind, fe, be = make(home, journal, ledger, policy=policy)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        first = await converse(mind, fe, "一")
        second = await converse(mind, fe, "二")
    finally:
        await mind.stop()
    assert first["error"].startswith("stopped: the same actions")
    assert second["reorganized"].startswith("the last activation ended early")


@pytest.mark.spec("O-10")
async def test_typed_after_spoken_changes_effort_with_an_effort_turn(home, journal, ledger):
    mic = Mic()
    mind, fe, be = make(home, journal, ledger, extra=[mic])
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        n = mind.wakes
        mic.hear("你好")
        await until(lambda: mind.wakes > n and not mind.busy)
        await converse(mind, fe, "打字")
        await converse(mind, fe, "再打字")
    finally:
        await mind.stop()
    voice, typed, again = (r for r in be.requests if r.first_step)
    assert voice.params.effort == "low" and voice.params.max_tokens == 4000  # [llm.params.voice]
    assert typed.params.effort == "low"  # the top-level effort stays pinned for the whole session
    assert typed.params.max_tokens == 16000  # max_tokens follows the route
    assert isinstance(typed.current_turns[0], EffortTurn) and typed.current_turns[0].effort == "medium"
    assert not any(isinstance(t, EffortTurn) for t in again.current_turns)  # already medium
    assert mind.session.current_effort == "medium"


@pytest.mark.spec("O-10")
async def test_other_wakes_are_told_as_meanwhile(home, journal, ledger):
    mind, fe, be = make(home, journal, ledger)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        await converse(mind, fe, "一")
        n = mind.wakes
        mind.perceive(Perception("time", "alarm", "alarm", {"text": "water the plants", "alarm_id": "a1"}))
        await until(lambda: mind.wakes > n and not mind.busy)
        await converse(mind, fe, "二")
        await converse(mind, fe, "三")
    finally:
        await mind.stop()
    two, three = [r for r in be.requests if r.first_step][-2:]
    keys = [s.key for s in two.current_turns[-1].segments]
    assert keys[-2:] == [MEANWHILE_KEY, "perceptions"]
    assert "water the plants" in two.latest(MEANWHILE_KEY).content
    assert MEANWHILE_KEY not in [s.key for s in three.current_turns[-1].segments]


class Big(FakeBackend):
    """Reports large inputs once a session has turns, so it crosses max_tokens (a fresh one would not)."""

    async def complete(self, req):
        r = await super().complete(req)
        if req.turns:
            r.usage.input_tokens += 9000
        return r


@pytest.mark.spec("O-11")
async def test_a_long_session_gets_a_flush_activation_then_reorganizes(home, journal, ledger):
    write_policy(home, "[session]\nmax_tokens = 8000\n")
    mind, fe, be = make(home, journal, ledger, backend=Big(said_policy))
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("一")
        await until(lambda: mind.wakes == 2 and not mind.busy)
        first, flush = mind.history.all()
        second = await converse(mind, fe, "二")
    finally:
        await mind.stop()
    assert flush["session"] == first["session"] and flush["route"] == "interactive"
    assert [(p["source"], p["stream"], p["trust"]) for p in flush["perceptions"]] == [
        ("context", "reorganize", "system")
    ]
    flush_req = next(r for r in be.requests if r.first_step and "No need to speak" in str(r.turns))
    assert flush_req.anchor == 3 and flush_req.turns[:2] == be.requests[1].turns  # the same session, continued
    assert isinstance(flush_req.turns[2], AssistantTurn) and flush_req.segments == be.requests[0].segments
    assert "context.reorganize (system)" in flush_req.latest("perceptions").content
    assert second["session"] != first["session"] and "tokens" in second["reorganized"]
    assert fe.said == ["收到: 一", "收到: 二"]  # the flush said nothing (its perception is not a message)


async def test_no_flush_or_size_reorganization_when_a_fresh_session_would_be_as_large(home, journal, ledger):
    write_policy(home, "[session]\nmax_tokens = 8000\n")

    class Huge(FakeBackend):
        async def complete(self, req):
            r = await super().complete(req)
            r.usage.input_tokens += 9000  # already the first request of a session is over the limit
            return r

    mind, fe, be = make(home, journal, ledger, backend=Huge(said_policy))
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        await converse(mind, fe, "一")
        second = await converse(mind, fe, "二")
    finally:
        await mind.stop()
    assert mind.wakes == 2 and second["reorganized"] is None  # no flush storm


async def test_no_flush_when_turned_off(home, journal, ledger):
    write_policy(home, "[session]\nmax_tokens = 8000\nflush = false\n")
    mind, fe, be = make(home, journal, ledger, backend=Big(said_policy))
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        await converse(mind, fe, "一")
        await asyncio.sleep(0.2)
        second = await converse(mind, fe, "二")
    finally:
        await mind.stop()
    assert mind.wakes == 2 and "tokens" in second["reorganized"]


# ---- interruptions and yielding ------------------------------------------------------------------------------


def slow_policy(req):
    """The first step thinks for a while and speaks; a mid-activation message gets probe.check, then the end."""
    if req.first_step:
        return FakeReply(calls=[("user__say", {"text": "嗯…"})], delay_s=0.4)
    if isinstance(req.turns[-1], UserTurn):
        return FakeReply(calls=[("probe__check", {})])
    return FakeReply()


@pytest.mark.spec("H-9")
@pytest.mark.spec("M-3")
@pytest.mark.parametrize("sessions", [True, False])
async def test_the_owner_interrupts_a_conversation_between_steps(home, journal, ledger, sessions):
    if not sessions:
        write_policy(home, "[session]\nenabled = false\n")
    probe = Probe()
    mind, fe, be = make(home, journal, ledger, policy=slow_policy, extra=[probe])
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("先说一件事")
        await until(lambda: mind.busy and be.requests)
        fe.send("等一下！")
        await until(lambda: mind.wakes == 1 and not mind.busy)
        await asyncio.sleep(0.2)
    finally:
        await mind.stop()
    assert mind.wakes == 1
    ep = mind.history.recent(1)[0]
    assert ep["interrupts"] == 1 and [p["payload"]["text"] for p in ep["perceptions"]] == ["先说一件事", "等一下！"]
    req = be.requests[1]
    *_, results, news = req.turns
    assert isinstance(results, ToolResultsTurn) and isinstance(news, UserTurn)
    assert all("等一下" not in r.content for r in results.results)  # never inside a tool result
    [seg] = news.segments
    assert seg.key == "perceptions" and seg.content.startswith("# New while I was acting")
    assert "«等一下！»" in seg.content and "while I was acting" in seg.content
    assert probe.causes == [["先说一件事", "等一下！"]]  # the running activation's provenance includes it
    assert len(mind.gate.owner_limiter._all) == 2  # the wake and the interruption
    assert [a["name"] for a in ep["actions"]] == ["user.say", "probe.check"]


async def test_only_the_owner_on_a_conversation_stream_interrupts(home, journal, ledger):
    probe = Probe()
    mind, fe, be = make(home, journal, ledger, policy=slow_policy, extra=[probe])
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("先说一件事")
        await until(lambda: mind.busy and be.requests)
        mind.perceive(Perception("time", "alarm", "alarm", {"text": "ring", "alarm_id": "a"}))
        await until(lambda: mind.wakes == 2 and not mind.busy)
    finally:
        await mind.stop()
    first, second = mind.history.all()
    assert first["interrupts"] == 0 and second["route"] == "background"


@pytest.mark.spec("M-8")
async def test_a_background_activation_yields_to_the_owner(home, journal, ledger):
    def policy(req):
        if "time.alarm" in req.latest("perceptions").content:  # background chores, one slow step after another
            return FakeReply(calls=[("self__write_diary", {"entry": f"chore {len(req.turns)}"})], delay_s=0.2)
        return said_policy(req)

    mind, fe, be = make(home, journal, ledger, policy=policy)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        mind.perceive(Perception("time", "alarm", "alarm", {"text": "tidy up", "alarm_id": "a"}))
        await until(lambda: mind.busy and be.requests)
        fe.send("在吗？")
        await until(lambda: mind.wakes == 2 and not mind.busy)
    finally:
        await mind.stop()
    chores, talk = mind.history.all()
    assert chores["route"] == "background" and chores["yielded"] and chores["error"] is None
    assert chores["steps"] == 1  # stopped right after the step during which the owner spoke
    assert talk["route"] == "interactive" and fe.said == ["收到: 在吗？"]
    assert talk["started"] - chores["ended"] < 5  # (virtual seconds) the conversation started right away


def test_activation_budgets_and_the_optional_step_limit(home, journal, ledger):
    mind, _, _ = make(home, journal, ledger)
    assert mind.config.get("llm.max_steps") is None  # no step limit in the defaults
    budget = mind.harness.activation_budget
    assert [budget(r) for r in ("interactive", "voice", "background")] == [1.0, 0.5, 0.1]
    mind.config.data["llm"]["activation_budget_usd"]["background"] = 0.3
    assert budget("background") == 0.3
    del mind.config.data["llm"]["activation_budget_usd"]
    assert budget("background") == 0.1  # the defaults also apply to older mind.toml files


@pytest.mark.spec("H-5")
async def test_an_activation_stops_at_its_route_budget(home, journal, ledger):
    def policy(req):
        return FakeReply(calls=[("self__write_diary", {"entry": f"note {len(req.turns)}"})], cost_usd=0.04)

    mind, fe, be = make(home, journal, ledger, policy=policy)
    await mind.start()
    try:
        mind.perceive(Perception("time", "alarm", "alarm", {"text": "write", "alarm_id": "a"}))
        await until(lambda: mind.wakes == 1 and not mind.busy)
    finally:
        await mind.stop()
    ep = mind.history.recent(1)[0]
    assert ep["error"] == "activation budget ($0.1) reached" and ep["steps"] == 3 and not mind.paused_reason


# ---- review fixes: the offline echo backend, failed flushes, unseen interruptions -------------------------------


async def test_the_offline_fake_backend_answers_every_message_of_a_session(home, journal, ledger):
    from mindform.assembly import make_backend

    mind, fe, be = make(home, journal, ledger, backend=make_backend("fake"))
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        first = await converse(mind, fe, "一")
        second = await converse(mind, fe, "二")
    finally:
        await mind.stop()
    assert second["session"] == first["session"] and second["reorganized"] is None  # a continued session
    assert fe.said == ["(fake backend) 我听到了：一", "(fake backend) 我听到了：二"]


class FailingFlush(Big):
    """Crosses max_tokens like Big; the flush activation's call fails (or hangs, to be cancelled)."""

    hang = False

    async def complete(self, req):
        if "context.reorganize" in req.latest("perceptions").content:
            if self.hang:
                await asyncio.sleep(3600)
            raise LLMError("provider down")
        return await super().complete(req)


@pytest.mark.parametrize("hang", [False, True])
async def test_a_failed_flush_is_never_requeued_or_persisted(home, journal, ledger, hang):
    write_policy(home, "[session]\nmax_tokens = 8000\n")
    be = FailingFlush(said_policy)
    be.hang = hang
    mind, fe, _ = make(home, journal, ledger, backend=be)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("一")
        if hang:
            await until(lambda: mind.wakes == 1 and mind.busy)  # the flush is running
        else:
            await until(lambda: mind.wakes == 2 and not mind.busy)
            flush = mind.history.recent(1)[0]
            assert flush["error"].startswith("LLM error") and "requeued" not in flush["error"]
            assert mind.inbox.pending_count() == 0 and mind._failures == 0
    finally:
        await mind.stop()  # (cancels a hanging flush)
    inbox = home.state_dir / "inbox.jsonl"
    assert not inbox.exists() or "reorganize" not in inbox.read_text()
    assert [ep["perceptions"][0]["stream"] for ep in mind.history.all()] == ["message", "reorganize"]


class FailAfterInterruption(FakeBackend):
    """The model call that follows the `fail_after`-th successful one raises (once)."""

    def __init__(self, policy, fail_at):
        super().__init__(policy)
        self.fail_at, self.calls = fail_at, 0

    async def complete(self, req):
        self.calls += 1
        if self.calls == self.fail_at:
            raise LLMError("provider down")
        return await super().complete(req)


def interrupted_policy(req):
    """Speak slowly at first; after the interruption speak again; then stop."""
    if req.first_step:
        return FakeReply(calls=[("user__say", {"text": "嗯…"})], delay_s=0.4)
    if isinstance(req.turns[-1], UserTurn):
        return FakeReply(calls=[("user__say", {"text": "好的"})])
    return FakeReply()


@pytest.mark.spec("M-3")
@pytest.mark.parametrize("seen", [False, True])
async def test_interruptions_the_model_never_saw_are_requeued(home, journal, ledger, seen):
    # unseen: the call right after the interruption fails; seen: that call succeeds and the next one fails
    be = FailAfterInterruption(interrupted_policy, fail_at=3 if seen else 2)
    mind, fe, _ = make(home, journal, ledger, backend=be)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("先说一件事")
        await until(lambda: mind.busy and be.requests)
        fe.send("等一下！")
        await until(lambda: mind.wakes == 1 and not mind.busy)
        ep = mind.history.recent(1)[0]
        assert ep["interrupts"] == 1 and ep["error"].startswith("LLM error") and ep["actions"]
        waiting = [p.text for b in mind.inbox.buffers.values() for _, p in b]
        if seen:
            assert waiting == [] and "requeued" not in ep["error"]  # the model saw it (and answered)
        else:
            assert waiting == ["等一下！"] and ep["error"].endswith("perceptions requeued")
            assert mind.inbox.has_trigger(lambda p: p.text == "等一下！")  # still a cause of a wake
            await until(lambda: mind.wakes == 2 and not mind.busy, timeout=10)  # retried after the backoff
            again = mind.history.recent(1)[0]
            assert [p["payload"]["text"] for p in again["perceptions"]] == ["等一下！"]
            assert again["route"] == "interactive"
    finally:
        await mind.stop()
