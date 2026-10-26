"""Owner presence in XR (spec/presence.md): the pure tracker and addressing, the presence module, the World's
XR hub (body ownership, validation, rate limits, pointing, gestures) and viewer telemetry."""

import asyncio
import json
import logging
import math
import os
import re
from collections import Counter

import aiohttp
import pytest

from mindform import presence as pr
from mindform import xr as xr_mod
from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.presence import PresenceEnv
from mindform.env.voice import VoiceEnv
from mindform.env.world import WorldEnv
from mindform.organizer import render_episode, render_perception
from mindform.paths import REPO_ROOT
from mindform.perception import Modality, Trust
from mindform.rx import Coalescer
from mindform.world import World

LAYOUT = {
    "id": "house",
    "title": "Test house",
    "areas": [{"id": "studio", "label": "Studio"}, {"id": "garden", "label": "Spring garden"}],
    "zones": [
        {"id": "desk", "area": "studio", "label": "Computer desk", "pos": [0, 0, 0], "face": [0, 1, 1]},
        {"id": "sofa", "area": "studio", "label": "Sofa", "pos": [3, 0, 0], "face": [3, 1, 1]},
        {"id": "engawa", "area": "garden", "label": "On the engawa", "pos": [0, 0, -5], "face": [0, 1, -6]},
        {"id": "pond", "area": "garden", "label": "By the koi pond", "pos": [3, 0, -5], "face": [3, 1, -6]},
        {"id": "lantern", "area": "garden", "label": "By the stone lanterns", "pos": [6, 0, -5], "face": [6, 1, -6]},
    ],
    "objects": [
        {"id": "computer", "area": "studio", "zone": "desk", "label": "Computer", "kind": "computer", "state": {}},
        {"id": "lanterns", "area": "garden", "zone": "lantern", "label": "Stone lanterns", "kind": "stone_lantern",
         "state": {"lit": False}, "uses": [{"id": "light", "label": "Light the lanterns", "set": {"lit": True}}]},
    ],
    "spawn": {"sora": "desk", "yui": "sofa", "nana": "pond"},
}  # fmt: skip

NAMES = {"sora": ("天野空", ("空",)), "yui": ("白石结衣", ("小衣",)), "nana": ("水濑奈奈", ("奈奈",))}
SPOTS = {
    "sora": pr.Spot("studio", (0, 0, 0)),
    "yui": pr.Spot("studio", (3, 0, 0)),
    "nana": pr.Spot("garden", (3, 0, -5)),
}


def body(area="studio", x=1.5, z=0.0, facing=None, yaw=0.0):
    return pr.OwnerBody(area, (x, 1.6, z), yaw, facing)


def sample(area="studio", x=1.5, z=0.0, facing=None, **kw):
    return {"type": "presence", "xr": True, "area": area, "pos": [x, 1.6, z], "yaw": 0.0, "facing": facing, **kw}


def types(events):
    return [(e.type, e.agent or e.area) for e in events]


class StepClock(Clock):
    """Time moves only when the test says so; sleeping yields briefly (so tickers run, without real waiting)."""

    def __init__(self) -> None:
        super().__init__("UTC")
        self.t = 1_800_000_000.0

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(0.002)


class Mind:
    """One mind's world, voice and presence modules, with what each received."""

    def __init__(self, agent_id: str) -> None:
        self.id = agent_id
        self.got: list = []
        self.presence: PresenceEnv | None = None

    def on(self, source: str, stream: str | None = None):
        return [p for p in self.got if p.source == source and (stream is None or p.stream == stream)]


async def mind(world, tmp_path, agent_id, voice=True, presence=True) -> Mind:
    m = Mind(agent_id)
    name, aliases = NAMES[agent_id]
    modules = [WorldEnv(world, agent_id, name, aliases)]
    if voice:
        modules.append(VoiceEnv(world, agent_id))
    if presence:
        modules.append(PresenceEnv(world, agent_id))
    for env in modules:
        d = tmp_path / f"{agent_id}-{env.name}"
        d.mkdir()
        await env.start(EnvContext(mind=agent_id, emit=m.got.append, clock=Clock(), state_dir=d))
    m.presence = modules[-1] if presence else None
    return m


def make_world(tmp_path, clock=None, static_dir=None) -> World:
    (tmp_path / "house.json").write_text(json.dumps(LAYOUT), encoding="utf-8")
    return World.load(
        tmp_path / "house.json", clock=clock or StepClock(), port=0, owner="Yingte",
        static_dir=static_dir or tmp_path / "nodist",
    )  # fmt: skip


@pytest.fixture
async def world(tmp_path):
    w = make_world(tmp_path)
    yield w
    await w.stop()


@pytest.fixture
async def served(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>v1</title>", encoding="utf-8")
    w = make_world(tmp_path, static_dir=dist)
    await w.start()
    yield w
    await w.stop()


async def three(world, tmp_path, **kw):
    return [await mind(world, tmp_path, a, **kw) for a in ("sora", "yui", "nana")]


async def speak(world, text, to=None, by=None):
    """One utterance through the microphone path (segments coalesced quickly), delivered when this returns."""
    world._ear = Coalescer(world._utterance, quiet_s=0.02, max_wait_s=1.0)
    said = len(world.transcript)
    await world.voice(text, to, by)
    for _ in range(300):  # until the utterance has been dispatched (it is in the transcript), then a beat more
        await asyncio.sleep(0.01)
        if len(world.transcript) > said:
            break
    await asyncio.sleep(0.02)


OWNER = object()  # a stand-in viewer connection (the hub compares connections by identity)
OTHER = object()


async def enter(world, ws=OWNER, **kw):
    await world.xr.message(ws, "presence", sample(**kw))


async def point(world, target, ws=OWNER):
    await world.xr.message(ws, "point", {"type": "point", "target": target})


async def send(world, msg_type, ws=OWNER, dt=0.5, **msg):
    """An XR message a little later (so the per-connection rate limits refill while the clock stands still)."""
    world.clock.t += dt
    await world.xr.message(ws, msg_type, {"type": msg_type, **msg})


async def recv_until(ws, kind, timeout=3.0):
    while True:
        msg = await asyncio.wait_for(ws.receive_json(), timeout)
        if msg["type"] == kind:
            return msg


def ws_url(world):
    return f"http://127.0.0.1:{world.port}/ws"


async def until(cond, timeout=3.0):
    """Wait (real time, briefly) until `cond()` holds."""
    for _ in range(int(timeout / 0.005)):
        if cond():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("timed out waiting")


async def barrier(world, ws, text):
    """A round trip on one connection: once the owner's typed `text` is in the transcript, the server has handled
    everything this connection sent before it (messages of a connection are handled in order)."""
    await ws.send_json({"type": "user_say", "text": text})
    await until(lambda: any(t.get("text") == text for t in world.transcript))


# ---- the pure tracker ------------------------------------------------------------------------------


def test_places_map_positions_to_zones_of_the_area():
    places = pr.Places(LAYOUT)
    assert places.areas == {"studio", "garden"} and "lanterns" in places.objects
    assert places.zone_near("studio", (0.5, 1.6, 0.2)) == "desk"
    assert places.zone_near("studio", (2.2, 1.6, 0.0)) == "sofa"
    assert places.zone_near("studio", (1.5, 1.6, 9.0)) is None  # no zone within 2 m
    assert places.zone_near("studio", (2.5, 1.6, 9.0), math.inf) == "sofa"  # the nearest at any distance
    assert places.zone_near("garden", (0.2, 1.6, -0.5)) is None  # the desk is close, but in another area
    assert places.zone_pos("pond") == (3.0, 0.0, -5.0) and places.zone_pos("moon") is None
    single = pr.Places({"id": "studio", "zones": [{"id": "desk", "pos": [0, 0, 0]}]})
    assert single.areas == {"studio"} and single.zone_near("studio", (0, 0, 0)) == "desk"


@pytest.mark.spec("R-1")
def test_area_changes_are_reported_once_stable():
    t = pr.PresenceTracker(pr.Places(LAYOUT))
    ev = t.update(body("studio", 0.5), {}, 0.0)
    assert types(ev) == [("arrived", "studio")] and ev[0].zone == "desk" and t.body.zone == "desk"
    assert t.update(body("studio", 0.6), {}, 0.1) == []  # moving within the area is not news
    assert t.update(body("garden", 0.5, -4.0), {}, 1.0) == []
    assert t.update(body("studio", 0.5), {}, 1.5) == []  # back across the door before it counted: nothing
    assert t.tick({}, 3.0) == []
    t.update(body("garden", 0.5, -4.0), {}, 4.0)
    assert t.tick({}, 4.5) == []
    ev = t.tick({}, 5.0)
    assert types(ev) == [("area_changed", "garden")] and ev[0].zone == "engawa"
    assert t.tick({}, 9.0) == []
    assert types(t.end()) == [("left", None)] and t.end() == [] and t.tick({}, 10.0) == []


@pytest.mark.spec("R-1")
def test_near_and_far_have_hysteresis():
    t = pr.PresenceTracker(pr.Places(LAYOUT))
    yui = {"yui": pr.Spot("studio", (3, 0, 0))}
    assert types(t.update(body(x=0.0), yui, 0.0)) == [("arrived", "studio")]  # 3 m away
    assert types(t.update(body(x=1.25), yui, 1.0)) == [("near", "yui")]  # 1.75 m
    assert t.update(body(x=1.15), yui, 2.0) == [] and t.update(body(x=1.25), yui, 3.0) == []  # no flapping
    assert t.update(body(x=0.6), yui, 4.0) == []  # 2.4 m: still close
    assert types(t.update(body(x=0.3), yui, 5.0)) == [("far", "yui")]  # beyond 2.6 m
    assert t.update(body(x=1.15), yui, 6.0) == []  # 1.85 m: not yet close
    assert types(t.update(body(x=1.3), yui, 7.0)) == [("near", "yui")]
    # an agent walking away is noticed by the ticker, without a new sample
    assert types(t.tick({"yui": pr.Spot("garden", (3, 0, -5))}, 8.0)) == [("far", "yui")]
    t.tick(yui, 9.0)
    assert t.tick({}, 10.0) == []  # an agent that left the world just stops being close


@pytest.mark.spec("R-1")
def test_attention_once_per_dwell_and_at_most_every_30_s():
    t = pr.PresenceTracker(pr.Places(LAYOUT))
    t.update(body(x=0.0, facing="yui"), SPOTS, 0.0)
    assert t.tick(SPOTS, 1.9) == []
    assert types(t.tick(SPOTS, 2.0)) == [("attention", "yui")]
    assert t.tick(SPOTS, 10.0) == []  # one per dwell
    t.update(body(x=0.0, facing=None), SPOTS, 11.0)
    t.update(body(x=0.0, facing="yui"), SPOTS, 12.0)
    assert t.tick(SPOTS, 14.5) == [] and t.tick(SPOTS, 31.9) == []  # a new dwell, but within 30 s
    assert types(t.tick(SPOTS, 32.0)) == [("attention", "yui")]
    assert t.tick(SPOTS, 40.0) == []
    t.update(body(x=0.0, facing="sora"), SPOTS, 41.0)  # another agent has its own window
    assert types(t.tick(SPOTS, 43.0)) == [("attention", "sora")]
    t.update(body(x=0.0, facing="ghost"), SPOTS, 44.0)  # an agent that is not here never gets attention
    assert t.tick(SPOTS, 50.0) == []


@pytest.mark.spec("R-5")
def test_gestures_cool_down_per_agent():
    t = pr.PresenceTracker(pr.Places(LAYOUT))
    assert t.gesture("wave", "yui", 0.0) is None  # no body
    t.update(body(), SPOTS, 0.0)
    assert t.gesture("wave", "yui", 0.0) == pr.PresenceEvent("gesture", agent="yui", kind="wave")
    assert t.gesture("wave", "yui", 19.9) is None
    assert t.gesture("wave", "sora", 10.0) is not None  # per agent
    assert t.gesture("wave", "yui", 20.0) is not None
    assert t.gesture("salute", "nana", 30.0) is None and t.gesture("wave", None, 30.0) is None
    t.end()
    t.update(body(), SPOTS, 31.0)
    assert t.gesture("wave", "yui", 31.0) is None  # re-entering does not reset the cooldown


@pytest.mark.spec("R-2")
def test_validation_never_raises_and_refuses_anything_odd():
    areas, agents = {"studio", "garden"}, {"sora", "yui"}
    ok = pr.parse_presence(sample(facing="yui"), areas, agents)
    assert ok == pr.OwnerBody("studio", (1.5, 1.6, 0.0), 0.0, "yui")
    assert pr.parse_presence(sample(facing="ghost"), areas, agents).facing is None
    bad = [
        sample(area="moon"), sample(area="x" * 100_000), sample(area=["studio"]), {**sample(), "xr": 1},
        {**sample(), "pos": [math.nan, 0, 0]}, {**sample(), "pos": [math.inf, 0, 0]},
        {**sample(), "pos": [10**400, 0, 0]}, {**sample(), "pos": [101, 0, 0]}, {**sample(), "pos": ["1", 0, 0]},
        {**sample(), "pos": [True, 0, 0]}, {**sample(), "pos": [0, 0]}, {**sample(), "pos": {"x": 0}},
        {**sample(), "yaw": None}, {**sample(), "yaw": -1e9},
        {"type": "presence"},
    ]  # fmt: skip
    assert all(pr.parse_presence(m, areas, agents) is None for m in bad)
    assert pr.number(-100) == -100.0 and pr.number(100.5) is None and pr.number(False) is None
    assert pr.parse_hint({"to": "yui", "by": "pinch"}, agents) == ("yui", "pinch")
    for hint in (
        {"to": "yui"},
        {"to": "yui", "by": "glare"},
        {"to": "ghost", "by": "pinch"},
        {"to": ["yui"], "by": "facing"},
    ):
        assert pr.parse_hint(hint, agents) == (None, None)
    strongest = pr.strongest_hint
    assert strongest([("sora", "facing"), ("yui", "pinch"), ("nana", "facing"), (None, None)]) == ("yui", "pinch")
    assert strongest([("sora", "facing"), ("nana", "facing")]) == ("nana", "facing")
    assert strongest([("yui", "pinch"), ("sora", "pinch")]) == ("sora", "pinch")
    assert strongest([(None, None)]) == (None, None)


@pytest.mark.spec("R-2")
def test_token_buckets_allow_a_burst_then_the_rate():
    c = pr.Connection("abc")
    assert sum(c.allow("presence", 0.0) for _ in range(40)) == 16
    assert sum(c.allow("presence", 0.5) for _ in range(10)) == 4  # 8 per second
    assert sum(c.allow("point", 0.0) for _ in range(10)) == 4 and sum(c.allow("gesture", 0.0) for _ in range(9)) == 4
    assert sum(c.allow("xr_debug", 0.0) for _ in range(99)) == 30
    assert sum(c.allow("point", 100.0) for _ in range(10)) == 4  # refills up to the burst, not beyond
    assert not c.allow("unknown", 0.0)


@pytest.mark.spec("R-3")
def test_addressing_order():
    choose = pr.choose_addressees
    b = body(x=1.0, facing="yui")
    assert choose([], "yui", "pinch", b, SPOTS, "sora") == {"yui": pr.PINCH}
    assert choose(["nana", "yui"], "yui", "pinch", b, SPOTS, "sora") == {"yui": pr.PINCH, "nana": pr.NAMED}
    assert choose(["sora"], "yui", "facing", b, SPOTS, "sora") == {"sora": pr.NAMED}  # a name beats facing
    assert choose([], "yui", "facing", b, SPOTS, "sora") == {"yui": pr.FACING}
    assert choose([], "ghost", "pinch", b, SPOTS, "nana") == {"sora": pr.NEAREST}  # invalid hint: next step
    assert choose([], None, None, body(x=1.5), SPOTS, "nana") == {"sora": pr.NEAREST}  # a tie: by id
    assert choose([], None, None, body(x=2.0), SPOTS, "nana") == {"yui": pr.NEAREST}
    assert choose([], None, None, body("garden", 9.0, -9.0), SPOTS, "sora") == {"nana": pr.NEAREST}  # in the area
    assert choose([], None, None, body("garden"), {"sora": SPOTS["sora"]}, "sora") == {"sora": pr.HOST}
    # without a body the hints mean nothing: names, else the host (R-6)
    assert choose([], "yui", "pinch", None, SPOTS, "sora") == {"sora": pr.HOST}
    assert choose(["yui", "yui"], "nana", "facing", None, SPOTS, "sora") == {"yui": pr.NAMED}
    assert choose([], None, None, None, {}, None) == {}
    assert "pinched" in pr.reason_note(pr.PINCH, "Yingte") and "facing you" in pr.reason_note(pr.FACING, "Yingte")
    assert "no name was mentioned" in pr.reason_note(pr.NEAREST, "Yingte", heard=False)
    assert pr.reason_note(pr.NAMED, "Yingte") is None and pr.reason_note(pr.HOST, "Yingte") is None


# ---- the presence module -------------------------------------------------------------------------


@pytest.mark.spec("R-1")
async def test_streams_trust_and_text_without_coordinates(world, tmp_path):
    sora, yui, nana = await three(world, tmp_path)
    specs = {s.name: s for s in sora.presence.streams()}
    assert specs["near"].overflow == "latest" and not specs["near"].wake
    assert specs["attention"].overflow == "latest" and not specs["attention"].wake
    g = specs["gesture"]
    assert g.wake and g.interactive and g.overflow == "keep_all:5"
    await enter(world, x=0.4, facing="yui")
    world.clock.t += 2.5
    await until(lambda: yui.on("presence", "attention"))  # the dwell ticker notices the attention
    await enter(world, x=1.3, facing="yui")  # close to yui
    await world.xr.message(OWNER, "gesture", {"type": "gesture", "kind": "wave", "to": "yui"})
    world.xr.end()
    for m in (sora, yui, nana):
        assert all(p.trust == Trust.OWNER and p.payload["sender"] == "owner" for p in m.on("presence"))
        assert all(p.modality == Modality.EVENT and not re.search(r"\d", p.text) for p in m.on("presence"))
    assert [p.text for p in nana.on("presence")] == [
        "Yingte stepped into the world in person (VR headset), in the studio, near desk (Computer desk).",
        "Yingte took off the headset and is no longer here in person.",
    ]
    assert [(p.stream, p.text) for p in yui.on("presence")][1:] == [
        ("attention", "Yingte has been looking at you for a few seconds."),
        ("near", "Yingte came up close to you (in person)."),
        ("gesture", "Yingte waved at you."),
        ("near", "Yingte took off the headset and is no longer here in person."),
    ]
    assert not sora.on("presence", "attention") and not sora.on("presence", "gesture")
    assert not any(p.source == "presence" for m in (sora, yui, nana) for p in m.got if p.stream not in specs)


async def test_observation_names_area_place_distance_and_facing(world, tmp_path):
    sora, yui, nana = await three(world, tmp_path)
    assert sora.presence.observe() is None
    await enter(world, x=1.4, z=0.1, facing="yui")
    assert sora.presence.observe() == (
        "Your owner Yingte is here in person (VR headset), in the studio, near desk (Computer desk), "
        "about 1.5 m from you, facing 白石结衣."
    )
    assert yui.presence.observe().endswith("about 1.5 m from you, facing you.")
    assert "not in your area" in nana.presence.observe()
    await enter(world, x=1.4, z=0.1, facing=None)
    assert sora.presence.observe().endswith("from you.")
    await world.xr.message(OWNER, "presence", {"type": "presence", "xr": False})
    assert sora.presence.observe() is None


@pytest.mark.spec("R-1")
async def test_the_nearest_place_is_named_even_far_from_every_place(tmp_path):
    world = World.load(REPO_ROOT / "world" / "studio.json", clock=StepClock(), port=0, owner="Yingte",
                       static_dir=tmp_path / "nodist")  # fmt: skip
    try:
        sora = await mind(world, tmp_path, "sora")
        await enter(world, area="garden", x=0.4, z=-11.55)  # the stepping stones of the south bank
        assert world.xr.body.zone is None and world.xr.body.nearest == "bridge"  # 3.2 m away: not "near" it
        where = "in the spring garden, a few metres from bridge (On the arched bridge)"
        assert sora.on("presence")[-1].text == f"Yingte stepped into the world in person (VR headset), {where}."
        seen = sora.presence.observe()
        assert seen == f"Your owner Yingte is here in person (VR headset), {where}, not in your area."
        await enter(world, area="garden", x=-1.5, z=-9.3)
        assert ", near bridge (On the arched bridge), not in your area." in sora.presence.observe()
    finally:
        await world.stop()


async def test_instructions_are_identical_whatever_the_body_state(world, tmp_path):
    sora = await mind(world, tmp_path, "sora")
    before = sora.presence.instructions()
    await enter(world, facing="sora")
    during = sora.presence.instructions()
    world.xr.end()
    assert before == during == sora.presence.instructions() == PresenceEnv(world, "x").instructions()
    assert "VR headset" in before and "'viewer'" in before and "pointed" in before


# ---- addressing through the world ----------------------------------------------------------------


def addressed(m: Mind):
    return [p for p in m.got if p.source == "voice" or (p.source == "world" and p.stream == "speech")]


def overheard(m: Mind):
    return [p for p in m.got if p.source == "world" and p.stream == "overheard"]


@pytest.mark.spec("R-3")
async def test_facing_names_and_pinches_choose_who_is_meant(world, tmp_path):
    sora, yui, nana = await three(world, tmp_path)
    await enter(world, x=0.4, facing="yui")  # nearest to sora, facing yui
    await speak(world, "今天天气真好", "yui", "facing")
    [u] = addressed(yui)
    assert u.source == "voice" and u.payload["note_for_mind"] == (
        "Yingte was facing you while saying this (no name was heard)."
    )
    assert not addressed(sora) and overheard(sora)[-1].text == "今天天气真好"
    assert "note_for_mind" not in overheard(sora)[-1].payload
    assert "— Yingte was facing you" in render_perception(u, Clock())
    await speak(world, "未来，你好", "yui", "facing")  # a spoken name beats facing
    assert addressed(sora)[-1].text == "未来，你好" and "note_for_mind" not in addressed(sora)[-1].payload
    assert len(addressed(yui)) == 1
    await speak(world, "奈奈也听一下", "yui", "pinch")  # pinch: the pinched one and everyone named
    assert addressed(yui)[-1].payload["note_for_mind"].startswith("Yingte looked at you and pinched")
    assert addressed(nana)[-1].text == "奈奈也听一下" and "note_for_mind" not in addressed(nana)[-1].payload
    await speak(world, "嗯")  # no hint, no name: the nearest in the owner's area
    assert addressed(sora)[-1].payload["note_for_mind"] == (
        "Yingte is here in person and you were the nearest (no name was heard)."
    )
    await world.user_say("我打字说的")  # typed: the same order, without hints
    assert addressed(sora)[-1].stream == "speech" and "no name was mentioned" in addressed(sora)[-1].payload[
        "note_for_mind"]  # fmt: skip
    # the strongest hint of an utterance's segments wins: a pinch over facing, the latest of a kind
    world._ear = Coalescer(world._utterance, quiet_s=0.05, max_wait_s=1.0)
    await world.voice("那个", "yui", "pinch")
    await world.voice("这个", "sora", "facing")
    await until(lambda: world.transcript[-1]["text"] == "那个，这个")  # dispatched (and delivered)
    assert addressed(yui)[-1].text == "那个，这个" and addressed(yui)[-1].payload["note_for_mind"].startswith(
        "Yingte looked at you")  # fmt: skip


@pytest.mark.spec("R-6")
async def test_without_a_body_or_presence_module_addressing_is_unchanged(world, tmp_path):
    sora, yui, nana = await three(world, tmp_path)
    await speak(world, "今天天气真好", "yui", "pinch")  # hints without a body mean nothing
    assert [p.text for p in addressed(sora)] == ["今天天气真好"] and not addressed(yui)
    assert "note_for_mind" not in addressed(sora)[0].payload
    assert world.xr.hint(OTHER, {"to": "yui", "by": "pinch"}) == (None, None)  # only the body owner gives hints
    await enter(world, x=2.9, facing="yui")
    assert world.xr.hint(OWNER, {"to": "yui", "by": "pinch"}) == ("yui", "pinch")
    assert world.xr.hint(OTHER, {"to": "yui", "by": "pinch"}) == (None, None)  # nor while another viewer owns it
    for m in (sora, yui, nana):  # the presence modules go away: the body no longer counts
        await m.presence.stop()
    await speak(world, "再说一遍", "yui", "pinch")
    assert addressed(sora)[-1].text == "再说一遍" and "note_for_mind" not in addressed(sora)[-1].payload
    assert not addressed(yui)


@pytest.mark.spec("R-6")
async def test_without_voice_modules_speech_reaches_the_room_with_the_notes(world, tmp_path):
    sora, yui, _ = await three(world, tmp_path, voice=False)
    await speak(world, "你好")  # no body: the host, exactly as before
    assert [(p.stream, p.text) for p in addressed(sora)] == [("speech", "你好")]
    assert "note_for_mind" not in addressed(sora)[0].payload and overheard(yui)
    await enter(world, x=2.9)
    await speak(world, "你好呀")
    assert addressed(yui)[-1].payload["note_for_mind"].endswith("you were the nearest (no name was heard).")


@pytest.mark.spec("R-4")
async def test_a_pointed_referent_travels_with_the_next_speech_and_stays_in_history(world, tmp_path):
    sora, yui, _ = await three(world, tmp_path)
    await enter(world, x=0.4)
    await world.xr.message(OTHER, "point", {"type": "point", "target": "computer"})  # not the body owner
    await world.xr.message(OWNER, "point", {"type": "point", "target": "nonsense"})
    await world.xr.message(OWNER, "point", {"type": "point", "target": "lanterns"})
    await speak(world, "把这个点亮")
    [u] = addressed(sora)
    note = "Yingte is here in person and you were the nearest (no name was heard). " + (
        "While saying this, Yingte pointed at the stone lanterns (lanterns)."
    )
    assert u.payload["note_for_mind"] == note
    ep = {"started": u.ts, "route": "interactive", "perceptions": [u.to_json()], "actions": []}
    assert "pointed at the stone lanterns (lanterns)" in render_episode(ep, Clock())
    await speak(world, "还有呢")
    assert "pointed" not in addressed(sora)[-1].payload["note_for_mind"]  # used once
    await world.xr.message(OWNER, "point", {"type": "point", "target": "yui"})
    await speak(world, "小铃，看她", "sora", "facing")
    assert addressed(yui)[-1].payload["note_for_mind"] == "While saying this, Yingte pointed at 白石结衣 (yui)."
    await world.xr.message(OWNER, "point", {"type": "point", "target": "computer"})
    world.clock.t += 10.5  # too long before the speech
    await speak(world, "这个呢")
    assert "pointed" not in addressed(sora)[-1].payload["note_for_mind"]
    await enter(world, x=0.4)  # a keep-alive (a body without a sample for 15 s ends)
    await point(world, "lanterns")
    world.clock.t += 9.5  # within the window
    await speak(world, "点亮它")
    assert addressed(sora)[-1].payload["note_for_mind"].endswith("pointed at the stone lanterns (lanterns).")
    await enter(world, x=0.4)
    await point(world, "nonsense")  # only known ids, and only from the viewer owning the body
    await point(world, "x" * 100_000)
    await point(world, "computer", ws=OTHER)
    await speak(world, "这是什么")
    assert "pointed" not in addressed(sora)[-1].payload["note_for_mind"]
    await point(world, "lanterns")  # a point ends with the body: re-entering at once does not bring it back
    await world.xr.message(OWNER, "presence", {"type": "presence", "xr": False})
    await enter(world, x=0.4)
    await speak(world, "那个呢")
    assert "pointed" not in addressed(sora)[-1].payload["note_for_mind"]


@pytest.mark.spec("R-5")
async def test_only_gestures_wake_and_at_most_every_20_s(world, tmp_path):
    sora, yui, nana = await three(world, tmp_path)
    for m in (sora, yui, nana):
        wakes = {s.name for s in m.presence.streams() if s.wake}
        assert wakes == {"gesture"}
    await send(world, "gesture", kind="wave", to="yui")  # no body yet
    assert not yui.on("presence", "gesture")
    await enter(world, x=0.4, facing="yui")
    await send(world, "gesture", kind="wave", to="nana")
    await send(world, "gesture", kind="wave", to="nana")
    assert len(nana.on("presence", "gesture")) == 1
    await send(world, "gesture", kind="wave", to=None)  # nobody named: the one faced
    await send(world, "gesture", ws=OTHER, kind="wave", to="sora")  # not the body owner
    await send(world, "gesture", kind="salute", to="sora")
    assert len(yui.on("presence", "gesture")) == 1 and not sora.on("presence", "gesture")
    await enter(world, x=0.4, facing=None)
    await send(world, "gesture", kind="wave", to="ghost")  # no valid target, nobody faced: the nearest
    assert len(sora.on("presence", "gesture")) == 1
    world.clock.t += 20.0
    await enter(world, x=0.4, facing=None)  # a keep-alive (a body without a sample for 15 s ends)
    await send(world, "gesture", kind="wave", to="nana")
    assert len(nana.on("presence", "gesture")) == 2


@pytest.mark.spec("R-2")
async def test_rate_limits_hold_per_connection_and_per_kind(world, tmp_path):
    await three(world, tmp_path)
    calls = []

    def spy(name):  # counts what got past the rate limits
        real = getattr(world.xr, name)
        return lambda ws, msg, now: (calls.append((name, ws)), real(ws, msg, now))

    for name in ("_presence", "_point_at", "_gesture"):
        setattr(world.xr, name, spy(name))
    for ws in (OWNER, OTHER):  # the clock stands still: each connection gets exactly its own bursts
        for i in range(40):
            await enter(world, ws=ws, x=0.01 * i)
        for _ in range(10):
            await point(world, "lanterns", ws=ws)
            await world.xr.message(ws, "gesture", {"type": "gesture", "kind": "wave", "to": "yui"})
    assert Counter(calls) == {(name, ws): n for ws in (OWNER, OTHER)
                              for name, n in (("_presence", 16), ("_point_at", 4), ("_gesture", 4))}  # fmt: skip
    assert world.xr.owner_ws is OWNER and world.xr._point is not None


@pytest.mark.spec("R-2")
async def test_a_silent_body_ends_and_another_viewer_may_take_it(world, tmp_path):
    sora, yui, _ = await three(world, tmp_path)
    pinch_yui = {"to": "yui", "by": "pinch"}
    await enter(world, x=0.2)  # next to sora; then the page loses its network, its socket left half-open
    world.clock.t += xr_mod.STALE_S - 1
    await enter(world, ws=OTHER, x=2.9, facing="yui")  # the page reconnected, next to yui: too early to take over
    assert world.xr.owner_ws is OWNER and world.xr.hint(OTHER, pinch_yui) == (None, None)
    world.clock.t += 1.5
    await enter(world, ws=OTHER, x=2.9, facing="yui")  # no sample from the owner for more than 15 s
    assert world.xr.owner_ws is OTHER and world.xr.body.facing == "yui"
    assert world.xr.hint(OTHER, pinch_yui) == ("yui", "pinch") and world.xr.hint(OWNER, pinch_yui) == (None, None)
    assert [p.text.split(",")[0] for p in sora.on("presence")] == [
        "Yingte stepped into the world in person (VR headset)",
        "Yingte came up close to you (in person).",
        "Yingte took off the headset and is no longer here in person.",
        "Yingte stepped into the world in person (VR headset)",
    ]
    await world.xr.message(OWNER, "presence", {"type": "presence", "xr": False})  # the old page cannot end it
    await speak(world, "你好")
    assert addressed(yui)[-1].payload["note_for_mind"].endswith("you were the nearest (no name was heard).")
    assert not addressed(sora)
    world.clock.t += xr_mod.STALE_S + 1  # silence ends the body without any message
    await until(lambda: world.xr.body is None)
    assert world.xr.owner_ws is None and sora.on("presence")[-1].text.startswith("Yingte took off the headset")
    assert len(sora.on("presence")) == 5


# ---- the WebSocket ----------------------------------------------------------------------------------


@pytest.mark.spec("R-2")
async def test_one_viewer_owns_the_body_until_it_leaves(served, tmp_path):
    world = served
    minds = await three(world, tmp_path)
    sora = minds[0]
    async with aiohttp.ClientSession() as s:
        a = await s.ws_connect(ws_url(world))
        b = await s.ws_connect(ws_url(world))
        await recv_until(a, "snapshot")
        await recv_until(b, "snapshot")
        await a.send_json(sample(x=1.5, z=2.5))  # in the studio, not close to anyone
        await barrier(world, a, "a1")
        owner = world.xr.owner_ws
        await b.send_json(sample(area="garden", x=3.0, z=-5.0))  # a second immersive viewer only watches
        await b.send_json({"type": "point", "target": "lanterns"})
        await b.send_json({"type": "presence", "xr": False})  # ... and cannot end the body either
        await barrier(world, b, "b1")  # (typed speech: a point accepted from b would travel with it)
        assert world.xr.owner_ws is owner and world.xr.body.area == "studio" and world.xr._point is None
        assert not any("pointed" in (p.payload.get("note_for_mind") or "") for m in minds for p in m.got)
        assert [p.text.split(",")[0] for p in sora.on("presence")] == [
            "Yingte stepped into the world in person (VR headset)"
        ]
        await a.send_json({"type": "presence", "xr": False})  # leaving immersion ends it
        await barrier(world, a, "a2")
        assert world.xr.body is None and sora.on("presence")[-1].text.startswith("Yingte took off the headset")
        await b.send_json(sample(area="garden", x=3.0, z=-5.0))  # now b may have it
        await barrier(world, b, "b2")
        owner = world.xr.owner_ws
        assert world.xr.body.area == "garden" and owner is not None
        await a.send_json(sample(x=0.4))
        await barrier(world, a, "a3")
        assert world.xr.owner_ws is owner and world.xr.body.area == "garden"
        await a.close()  # a viewer that does not own the body disconnects: the body stays
        await until(lambda: len(world.viewers) == 1)
        assert world.xr.owner_ws is owner and len(sora.on("presence")) == 3
        await b.close()  # disconnecting ends it
        await until(lambda: not world.viewers)
        assert world.xr.body is None and world.xr.owner_ws is None
        assert sora.on("presence")[-1].text.startswith("Yingte took off the headset")


@pytest.mark.spec("R-2")
async def test_garbage_never_closes_the_connection_and_input_is_rate_limited(served, tmp_path):
    world = served
    sora = await mind(world, tmp_path, "sora")
    seen = []
    real = world.xr._presence
    world.xr._presence = lambda ws, msg, now: (seen.append(msg), real(ws, msg, now))
    async with aiohttp.ClientSession() as s, s.ws_connect(ws_url(world)) as ws:
        await recv_until(ws, "snapshot")
        junk = [
            "not json", "[" * 100_000, "[1, 2]", "null", '{"type": 5}', '{"type": ["presence"]}',
            '{"type": "presence", "xr": true, "area": "studio", "pos": [NaN, 0, 0], "yaw": 0}',
            '{"type": "presence", "xr": true, "area": "studio", "pos": [1e999, 0, 0], "yaw": 0}',
            '{"type": "presence", "xr": true, "area": "studio", "pos": [' + "9" * 5000 + ', 0, 0], "yaw": 0}',
            json.dumps(sample(area="s" * 500_000)), json.dumps({**sample(), "pos": "here"}),
            json.dumps({"type": "point", "target": {"id": "lanterns"}}),
            json.dumps({"type": "gesture", "kind": ["wave"]}),
            json.dumps({"type": "xr_debug", "event": 7}), json.dumps({"type": "xr_debug", "event": "x" * 65}),
            json.dumps({"type": "voice", "text": "x", "to": {"a": 1}, "by": 3}),
            json.dumps({"type": "presence", "xr": "false"}),
        ]  # fmt: skip
        for raw in junk:
            await ws.send_str(raw)
        await ws.send_bytes(b"\x00\xff")
        await ws.send_json({"type": "user_say", "text": "还在吗"})
        assert (await recv_until(ws, "user_said"))["text"] == "还在吗"  # the connection survived all of it
        assert world.xr.body is None and not sora.on("presence")
        seen.clear()
        world.clock.t += 10.0  # the junk above used up some presence tokens
        for i in range(40):  # the clock stands still: exactly the burst gets through
            await ws.send_json(sample(x=0.01 * i))
        await ws.send_json({"type": "user_say", "text": "限速"})
        await recv_until(ws, "user_said")
        assert len(seen) == 16 and world.xr.body is not None
        await ws.send_json({"type": "presence", "xr": False})  # leaving is never rate-limited
        await ws.send_json({"type": "user_say", "text": "走了"})
        await recv_until(ws, "user_said")
        assert world.xr.body is None


@pytest.mark.spec("R-3")
async def test_heard_names_the_addressees_after_addressing(served, tmp_path):
    world = served
    await three(world, tmp_path)
    world._ear = Coalescer(world._utterance, quiet_s=0.05, max_wait_s=1.0)
    async with aiohttp.ClientSession() as s, s.ws_connect(ws_url(world)) as ws:
        await recv_until(ws, "snapshot")
        await ws.send_json({"type": "voice", "text": "大家好", "final": True})
        assert (await recv_until(ws, "heard")) == {"type": "heard", "text": "大家好", "from": "Yingte", "to": ["sora"]}
        await ws.send_json(sample(x=2.9, facing="yui"))
        await ws.send_json({"type": "voice", "text": "你好", "final": True, "to": "nana", "by": "pinch"})
        heard = await recv_until(ws, "heard")
        assert heard["to"] == ["nana"]
        await ws.send_json({"type": "voice", "text": "未来呢", "final": True, "to": "nana", "by": "pinch"})
        assert (await recv_until(ws, "heard"))["to"] == ["nana", "sora"]
        async with s.ws_connect(ws_url(world)) as other:  # hints from a viewer that does not own the body
            await recv_until(other, "snapshot")
            await other.send_json({"type": "voice", "text": "你们呢", "final": True, "to": "nana", "by": "pinch"})
            assert (await recv_until(other, "heard"))["to"] == ["yui"]  # the nearest to the owner's body


async def test_the_body_ends_when_the_world_stops(tmp_path):
    world = make_world(tmp_path)
    sora = await mind(world, tmp_path, "sora")
    await enter(world)
    assert world.xr._ticker is not None
    await world.stop()
    assert world.xr.body is None and sora.on("presence")[-1].text.startswith("Yingte took off the headset")


# ---- hot-plug ------------------------------------------------------------------------------------------


async def test_presence_is_hot_plugged_and_needs_a_body_in_the_world(home, journal, ledger, tmp_path):
    from mindform.assembly import build_mind
    from mindform.clock import ScaledClock
    from mindform.llm.fake import FakeBackend
    from tests.test_redesign import BASE, make, set_envs

    mind_, _ = make(home, journal, ledger)  # no shared world in this run
    await mind_.start()
    try:
        set_envs(home, [*BASE, "presence"])
        notes = await mind_.replan()
        assert notes == ["environment presence is not available in this run"]
    finally:
        await mind_.stop()
    world = make_world(tmp_path)
    be = FakeBackend()
    set_envs(home, [*BASE, "world"])
    m = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                   heartbeat_seconds=0, journal=journal, ledger=ledger, world=world)  # fmt: skip
    await m.start()
    try:
        set_envs(home, [*BASE, "world", "presence"])
        notes = await m.replan()
        assert notes[0].startswith("environment presence attached: Your owner Yingte can also visit the world")
        assert "presence.gesture" in m.inbox.buffers and world.presences[home.name] is m.env.get("presence")
        set_envs(home, [*BASE, "presence"])  # without its body in the world it cannot stay
        notes = await m.replan()
        assert "refused" in notes[-1] and "requires world v1" in notes[-1]
        assert {"world", "presence"} <= {e.name for e in m.env.modules}
    finally:
        await m.stop()
        await world.stop()
    assert home.name not in world.presences


async def test_the_design_environment_cannot_add_presence_without_a_body(home, journal, ledger, tmp_path):
    from mindform.assembly import build_mind
    from mindform.clock import ScaledClock
    from mindform.llm.fake import FakeBackend
    from tests.test_redesign import BASE, set_envs

    world = make_world(tmp_path)
    be = FakeBackend()
    set_envs(home, [*BASE, "design"], ["presence", "world"])
    m = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                   heartbeat_seconds=0, journal=journal, ledger=ledger, world=world)  # fmt: skip
    await m.start()
    try:
        design = m.env.get("design")
        out = await design.act("propose", {"add_envs": ["presence"], "reason": "see my owner in VR"})
        assert out.is_error and "do not compose" in out.content and "requires world v1" in out.content
        out = await design.act("propose", {"add_envs": ["world", "presence"], "reason": "with a body"})
        assert not out.is_error and "adding world, presence" in out.content
    finally:
        await m.stop()
        await world.stop()


# ---- telemetry and reload ------------------------------------------------------------------------------


@pytest.mark.spec("R-7")
async def test_telemetry_is_written_bounded_and_redacted_under_runs_xr(served, tmp_path, monkeypatch):
    world = served
    secret = "sk-test-only-0123456789abcdef"
    monkeypatch.setenv("ANTHROPIC_API_KEY_MAIN", secret)
    sora = await mind(world, tmp_path, "sora")
    async with aiohttp.ClientSession() as s:
        a = await s.ws_connect(ws_url(world))
        b = await s.ws_connect(ws_url(world))
        await recv_until(a, "snapshot")
        await recv_until(b, "snapshot")
        await a.send_json({"type": "xr_debug", "event": "hello", "data": {"ua": "AVP-like", "key": secret}})
        await a.send_json({"type": "xr_debug", "event": "frame", "data": {"fps": 90, "blob": "x" * 20_000}})
        batch = [{"msg": f"short {i}"} if i % 2 else {"msg": "m" * 500, "stack": "s" * 1500} for i in range(20)]
        await a.send_json({"type": "xr_debug", "event": "log", "data": batch})
        await a.send_json({"type": "xr_debug", "event": "numbers", "data": list(range(5000))})
        await a.send_json({"type": "xr_debug", "event": "error", "data": [1, {"msg": f"Bearer {secret}"}]})
        for i in range(40):
            await a.send_json({"type": "xr_debug", "event": "spam", "data": i})
        await a.send_json({"type": "user_say", "text": "好了"})
        await recv_until(a, "user_said")
        others = []
        with pytest.raises(asyncio.TimeoutError):
            while True:
                others.append(await asyncio.wait_for(b.receive_json(), 0.2))
        await a.close()
        await b.close()
    assert all(m["type"] in ("user_said", "say", "status") for m in others)  # no telemetry for other viewers
    files = list((tmp_path / "runs" / "xr").glob("*.jsonl"))
    assert [f.name for f in files] == [world.clock.local().strftime("%Y-%m-%d") + ".jsonl"]
    raw = files[0].read_text(encoding="utf-8")
    assert secret not in raw and "[REDACTED]" in raw
    lines = [json.loads(x) for x in raw.splitlines()]
    assert [x["event"] for x in lines[:5]] == ["hello", "frame", "log", "numbers", "error"]
    # oversized data keeps its shape: long strings are clipped (as little as needed), short entries stay whole
    assert lines[1]["data"] == {"fps": 90, "blob": "x" * 4096 + "…(clipped, 20000 chars)"}
    logged = lines[2]["data"]
    assert len(json.dumps(logged, ensure_ascii=False).encode()) <= 16384 and len(logged) == 20
    assert [e["msg"] for e in logged[1::2]] == [f"short {i}" for i in range(1, 20, 2)]
    assert all(e["msg"] == "m" * 500 and e["stack"] == "s" * 1024 + "…(clipped, 1500 chars)" for e in logged[::2])
    numbers = lines[3]["data"]  # nothing to clip: a truncation marker
    assert numbers == {"truncated": True, "bytes": numbers["bytes"]} and numbers["bytes"] > 16384
    assert len(lines) == 30 and len({x["viewer"] for x in lines}) == 1 and len(lines[0]["viewer"]) == 6
    assert set(lines[0]) == {"ts", "viewer", "event", "data"}
    assert not sora.got or all("hello" not in p.text and "spam" not in p.text for p in sora.got)
    monkeypatch.setattr(xr_mod, "MAX_DAY_BYTES", len(raw.encode()) + 10)
    assert not world.xr.telemetry.write(world.clock.now(), files[0].stem, "abc", "late", {"x": 1})
    assert files[0].read_text(encoding="utf-8") == raw  # the day's file is full


@pytest.mark.spec("R-7")
def test_telemetry_shares_a_day_between_viewers_warns_once_and_keeps_two_weeks(tmp_path, monkeypatch, caplog):
    root = tmp_path / "xr"
    (root / "shots").mkdir(parents=True)
    for name in ("2026-10-11", "2026-10-12", "2026-10-25", "notes"):
        (root / f"{name}.jsonl").write_text("{}\n", encoding="utf-8")
    line = len(json.dumps({"data": "x" * 180, "event": "log", "ts": 0.0, "viewer": "aaaaaa"}).encode()) + 1
    monkeypatch.setattr(xr_mod, "MAX_VIEWER_BYTES", 4 * line + 10)
    monkeypatch.setattr(xr_mod, "MAX_DAY_BYTES", 10 * line + 10)
    t = xr_mod.XRTelemetry(root)

    def burst(viewer, day="2026-10-26"):
        return sum(t.write(0.0, day, viewer, "log", "x" * 180) for _ in range(20))

    with caplog.at_level(logging.WARNING, logger="mindform.xr"):
        assert burst("aaaaaa") == 4 and burst("bbbbbb") == 4  # a runaway page cannot starve the others
        assert burst("cccccc") == 2 and burst("dddddd") == 0  # the day's file is full
    warned = [r.getMessage() for r in caplog.records if r.name == "mindform.xr"]
    assert len(warned) == 3 and "aaaaaa" in warned[0] and "bbbbbb" in warned[1] and "is full" in warned[2]
    # the first write of a day deletes the day files older than 14 days
    assert sorted(f.name for f in root.iterdir()) == [
        "2026-10-12.jsonl", "2026-10-25.jsonl", "2026-10-26.jsonl", "notes.jsonl", "shots"]  # fmt: skip
    assert burst("aaaaaa", day="2026-10-27") == 4  # a new day, new shares
    assert not (root / "2026-10-12.jsonl").exists() and (root / "2026-10-25.jsonl").exists()


@pytest.mark.spec("R-7")
async def test_debug_pages_are_told_about_a_new_build(served, monkeypatch):
    world = served
    monkeypatch.setattr(xr_mod, "RELOAD_POLL_S", 0.03)
    index = world.static_dir / "index.html"
    async with aiohttp.ClientSession() as s:
        debug = await s.ws_connect(ws_url(world))
        plain = await s.ws_connect(ws_url(world))
        await recv_until(debug, "snapshot")
        await recv_until(plain, "snapshot")
        await debug.send_json({"type": "xr_debug", "event": "hello", "data": {}})
        await plain.send_json(sample(x=0.4))  # an immersed page that is not a debug page
        await barrier(world, debug, "debug")  # the poller has started and read the current build
        await barrier(world, plain, "plain")
        assert sorted(c.debug for c in world.xr.conns.values()) == [False, True]
        assert world.xr._reloader is not None and not world.xr._reloader.done()
        st = index.stat()
        os.utime(index, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        assert (await recv_until(debug, "reload", timeout=2.0)) == {"type": "reload"}
        with pytest.raises(asyncio.TimeoutError):
            await recv_until(plain, "reload", timeout=0.3)
        await debug.close()
        await until(lambda: world.xr._reloader.done())  # no debug page: no polling
        await plain.close()
