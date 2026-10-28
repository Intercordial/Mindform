"""Owner presence in XR (spec/presence.md) through the owner's window: the pure tracker and addressing, the presence
module, the Gateway's XR hub (the body only in the window, the focus plot, ownership, validation, rate limits,
pointing, gestures), the notes on both paths of owner speech (voice module and plot), the presence functor and
viewer telemetry. Real plot server and real Xirang bodies (tests/xirang/fixtures.py), on a ManualClock."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import aiohttp
import pytest

from house_tests.bodies import Body, bodies
from house_tests.test_gateway import OWNER, Window, claimed, recv, started, until, window
from house_tests.test_world import viewer
from mindform import presence as pr
from mindform import xr as xr_mod
from mindform.env.presence import PresenceEnv
from mindform.env.voice import VoiceEnv
from mindform.gateway import _Viewer
from mindform.keys import fingerprint
from mindform.organizer import render_episode, render_perception
from mindform.paths import REPO_ROOT
from mindform.perception import Modality, Perception, Trust
from mindform.rx import Coalescer
from xirang import seed
from xirang.env import OWNER_NOTE_S
from xirang.vocab import Denied
from xirang_tests.fixtures import HOUSE, MEADOW, PLOTS, participant

HOUSE_INFO = json.loads((REPO_ROOT / "world" / "plots" / "house.json").read_text(encoding="utf-8"))
CAST = (  # name, display, aliases, zone (desk and sofa: the studio; pond: the spring garden)
    ("sora", "天野空", ("空", "小空"), "desk"),
    ("yui", "白石结衣", ("小衣",), "sofa"),
    ("nana", "水濑奈奈", ("奈奈",), "pond"),
)
DESK, SOFA, POND = (62.15, 0.0, 62.75), (61.95, 0.0, 65.15), (63.45, 0.0, 57.05)  # the zones' positions (plot-local)
SPOTS = {"sora": pr.Spot("studio", DESK), "yui": pr.Spot("studio", SOFA), "nana": pr.Spot("garden", POND)}
BY_SORA = (62.6, 63.0)  # 0.5 m from Sora at the desk, 2.2 m from Yui
BY_YUI = (62.6, 65.0)  # 0.7 m from Yui on the sofa, 2.3 m from Sora
MIDDLE = (64.35, 64.55)  # the middle of the studio: more than 1.8 m from everyone
NEAREST_NOTE = "Yingte is here in person and you were the nearest (no name was heard)."
NEXT_DOOR = (0, 1)  # a plot `visit` gives to someone, laid out as the house


def body(area="studio", x=63.0, z=63.0, facing=None, where="in the studio"):
    return pr.OwnerBody(HOUSE, (x, 1.6, z), 0.0, facing, area, where=where)


def types(events):
    return [(e.type, e.agent or e.area) for e in events]


# ---- the owner's window with three minds ------------------------------------------------------------------------
@dataclass
class Mind:
    """A mind's body (a real XirangEnv), what its voice module and its presence module perceived."""

    body: Body
    voice: list[Perception]
    presence: list[Perception]
    module: PresenceEnv | None

    @property
    def fp(self) -> str:
        return fingerprint(self.body.key)

    def on(self, stream: str | None = None) -> list[Perception]:
        return [p for p in self.presence if stream is None or p.stream == stream]

    def texts(self, stream: str | None = None) -> list[str]:
        return [p.text for p in self.on(stream)]


@dataclass
class House:
    x: Window
    ws: aiohttp.ClientWebSocketResponse  # a browser on the window (the owner is present as a window)
    v: _Viewer  # that browser's connection in the Gateway
    minds: dict[str, Mind]

    def __getitem__(self, name: str) -> Mind:
        return self.minds[name]

    @property
    def gw(self):
        return self.x.gw

    @property
    def hub(self) -> xr_mod.XRHub:
        return self.x.gw.xr

    @property
    def clock(self):
        return self.x.w.clock

    async def send(self, msg: dict[str, Any], v: Any = None) -> None:
        """A message of a viewer (by default the browser's), as the window's socket loop hands it on."""
        await self.gw._viewer_message(self.v if v is None else v, msg)

    async def pose(self, at=BY_SORA, facing: str | None = None, *, y=1.6, v: Any = None, plot=HOUSE) -> None:
        fp = self[facing].fp if facing in self.minds else facing
        await self.send({"type": "xr_pose", "plot": list(plot), "xr": True, "pos": [at[0], y, at[1]], "yaw": 0.0,
                         "facing": fp}, v)  # fmt: skip
        await asyncio.sleep(0.01)  # a dwell ticker it started is asleep on the clock before time moves

    async def leave(self, v: Any = None) -> None:
        await self.send({"type": "xr_pose", "xr": False}, v)

    async def point(self, target: str, v: Any = None, plot=HOUSE) -> None:
        target = self[target].fp if target in self.minds else target
        await self.send({"type": "point", "plot": list(plot), "target": target}, v)

    async def wave(self, to: str | None = None, v: Any = None, kind: str = "wave") -> None:
        await self.send({"type": "gesture", "kind": kind, "to": self[to].fp if to in self.minds else to}, v)

    async def later(self, seconds: float, at=BY_SORA, facing: str | None = None) -> None:
        """Time passes (the rate limits refill, attention runs out); a keep-alive pose after it."""
        await self.clock.advance(seconds)
        await self.pose(at, facing)


async def visit(h: House, holder: Any, **at: str) -> Any:
    """The window's focus moves to NEXT_DOOR, claimed by `holder` (a participant) and laid out as the house, with
    the minds `at` their zones there (they went first); -> its view in the Gateway."""
    await claimed(h.x.w, holder, NEXT_DOOR)
    assert await h.x.w.server.seed(NEXT_DOOR, seed.load_template("house", PLOTS), holder.holder)
    for name, zone in at.items():
        await h[name].body.act("travel", plot="0,1")
        await h[name].body.act("move_to", zone=zone)
    assert await h.gw.set_focus(NEXT_DOOR) is None
    await until(lambda: h.gw._present is not None and h.gw._present[1] == NEXT_DOOR)
    v = h.gw._views[NEXT_DOOR]
    zones = {h[name].body.key: zone for name, zone in at.items()}
    await until(lambda: v.info is not None and all(v.presences.get(k, {}).get("zone") == z for k, z in zones.items()))
    return v


def last_heard(h: House, text: str) -> list[str]:
    """The `to` of the last `heard` of `text` (fingerprints)."""
    return [t for t in h.gw.transcript if t["type"] == "heard" and t["text"] == text][-1]["to"]


def heard_by(m: Mind, text: str) -> list[tuple[str, Perception]]:
    """How a mind got the owner's `text`: by its voice module ('voice'), or through the plot ('speech' wakes it,
    'overheard' does not)."""
    out = [("voice", p) for p in m.voice if p.text == text]
    return out + [(p.stream, p) for p in m.body.on(trust=Trust.OWNER) if p.kind == "speech" and p.text == text]


async def said(h: House, text: str, to: str | None = None, by: str | None = None, mode: str | None = None,
               v: Any = None) -> dict[str, tuple[str, dict[str, Any]]]:  # fmt: skip
    """The owner says `text` by voice (a hint `to`/`by` as the page sends it); -> per mind (how it got it, payload)."""
    before = {n: len(heard_by(m, text)) for n, m in h.minds.items()}
    msg: dict[str, Any] = {"type": "voice", "text": text, "final": True}
    if mode:
        msg["mode"] = mode
    if to is not None:
        msg |= {"to": h[to].fp if to in h.minds else to, "by": by}
    await h.send(msg, v)

    def new() -> dict[str, tuple[str, dict[str, Any]]] | None:
        now = {n: heard_by(m, text) for n, m in h.minds.items()}
        if all(len(now[n]) > before[n] for n in now):
            return {n: (now[n][-1][0], now[n][-1][1].payload) for n in now}
        return None

    return await until(new)


async def typed(h: House, text: str) -> dict[str, tuple[str, dict[str, Any]]]:
    await h.gw.user_say(text)

    def new():
        got = {n: [x for x in heard_by(m, text) if x[0] != "voice"] for n, m in h.minds.items()}
        return {n: (g[-1][0], g[-1][1].payload) for n, g in got.items()} if all(got.values()) else None

    return await until(new)


def addressed(got: dict[str, tuple[str, dict[str, Any]]]) -> dict[str, str | None]:
    """The minds an utterance was addressed to (woken) -> their note (None: none)."""
    return {n: p.get("note_for_mind") for n, (how, p) in got.items() if how != "overheard"}


@contextlib.asynccontextmanager
async def house(tmp_path, *, voices: bool = True, presences: bool = True, **kw: Any) -> AsyncIterator[House]:
    async with window(tmp_path, minds=("sora", "yui", "nana"), **kw) as x, bodies(x.w, tmp_path / "b", x.gw) as body:
        minds: dict[str, Mind] = {}
        for name, display, aliases, zone in CAST:
            b = await body(name, display, aliases=aliases, zone=zone)
            vo = await started(VoiceEnv(x.gw, name), tmp_path, name) if voices else []
            module = PresenceEnv(x.gw, name) if presences else None
            pe = await started(module, tmp_path, name) if module is not None else []
            minds[name] = Mind(b, vo, pe, module)
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.03, max_wait_s=1.0)
        async with viewer(x) as ws:
            keys = {m.body.key for m in minds.values()}
            await until(lambda: keys <= set(x.gw._views[HOUSE].presences))
            await until(lambda: all(p.get("pos") for k, p in x.gw._views[HOUSE].presences.items() if k in keys))
            yield House(x, ws, next(iter(x.gw._viewers.values())), minds)


async def barrier(ws) -> None:
    """A round trip on one connection: everything it sent before has been handled (a `watch` off is answered)."""
    await ws.send_json({"type": "watch", "enabled": False})
    await recv(ws, "watching")


# ---- the pure part ------------------------------------------------------------------------------------------------
@pytest.mark.spec("R-1")
def test_places_come_from_the_plots_floors_and_zones():
    places = pr.Places(HOUSE_INFO)
    assert places.area_at((62.0, 1.6, 63.0)) == "studio" and places.area_at((62.0, 1.1, 57.0)) == "garden"
    assert places.area_at((10.0, 1.6, 10.0)) == "grounds"  # the first floor polygon that contains it
    assert places.area_at((64.0, 1.6, 61.4)) == "studio"  # on the edge of two: the first in order
    assert places.zone_near("studio", (62.6, 1.6, 63.0)) == "desk"
    assert places.zone_near("garden", (58.0, 1.1, 52.0)) is None  # no zone of the area within 2 m
    assert places.zone_near("garden", (58.0, 1.1, 52.0), math.inf) == "bridge"
    assert places.zone_near("studio", (62.1, 1.1, 60.9)) == "desk"  # the engawa is closer, but in another area
    assert places.zone_near(None, (62.0, 1.6, 63.0)) is None
    assert places.where("studio", "desk") == "in the studio, near desk (Computer desk)"
    far = "in the spring garden, a few metres from bridge (On the arched bridge)"
    assert places.where("garden", None, "bridge") == far
    assert places.where(None, None) == "in the plot"
    # another holder's plot: the ids only, never its words
    foreign = pr.Places(HOUSE_INFO, labels=False)
    assert foreign.where("garden", "pond") == "in the garden area, near pond"
    written = {**HOUSE_INFO, "zones": [{**z, "by": "someone"} if z["id"] == "pond" else z for z in HOUSE_INFO["zones"]]}
    assert pr.Places(written).where("garden", "pond") == "in the spring garden, near pond"  # someone else wrote it
    assert pr.Places({}).area_at((1, 1, 1)) is None and pr.Places({"floors": [{"area": "x", "polygon": "no"}]})


@pytest.mark.spec("R-1")
def test_area_changes_are_reported_once_stable():
    t = pr.PresenceTracker()
    ev = t.update(body("studio", where="in the studio"), {}, 0.0)
    assert types(ev) == [("arrived", "studio")] and ev[0].where == "in the studio"
    assert t.update(body("studio", x=63.1), {}, 0.1) == []  # moving within the area is not news
    assert t.update(body("garden", z=57.0), {}, 1.0) == []
    assert t.update(body("studio"), {}, 1.5) == []  # back through the window before it counted: nothing
    assert t.tick({}, 3.0) == []
    t.update(body("garden", z=57.0, where="in the spring garden"), {}, 4.0)
    assert t.tick({}, 4.5) == []
    ev = t.tick({}, 5.0)
    assert types(ev) == [("area_changed", "garden")] and ev[0].where == "in the spring garden"
    assert t.tick({}, 9.0) == []
    assert types(t.end()) == [("left", None)] and t.end() == [] and t.tick({}, 10.0) == []


@pytest.mark.spec("R-1")
def test_near_and_far_have_hysteresis():
    t = pr.PresenceTracker()
    yui = {"yui": pr.Spot("studio", (3, 0, 0))}
    assert types(t.update(body(x=0.0, z=0.0), yui, 0.0)) == [("arrived", "studio")]  # 3 m away
    assert types(t.update(body(x=1.25, z=0.0), yui, 1.0)) == [("near", "yui")]  # 1.75 m
    assert t.update(body(x=1.15, z=0.0), yui, 2.0) == [] and t.update(body(x=1.25, z=0.0), yui, 3.0) == []
    assert t.update(body(x=0.6, z=0.0), yui, 4.0) == []  # 2.4 m: still close
    assert types(t.update(body(x=0.3, z=0.0), yui, 5.0)) == [("far", "yui")]  # beyond 2.6 m
    assert t.update(body(x=1.15, z=0.0), yui, 6.0) == []  # 1.85 m: not yet close
    assert types(t.update(body(x=1.3, z=0.0), yui, 7.0)) == [("near", "yui")]
    # a mind walking into another area is noticed by the ticker, without a new sample
    assert types(t.tick({"yui": pr.Spot("garden", (3, 0, 0))}, 8.0)) == [("far", "yui")]
    t.tick(yui, 9.0)
    assert t.tick({}, 10.0) == []  # a mind that left the plot just stops being close
    assert t.tick({"yui": pr.Spot(None, None)}, 11.0) == []


@pytest.mark.spec("R-1")
def test_attention_once_per_dwell_and_at_most_every_30_s():
    t = pr.PresenceTracker()
    t.update(body(facing="yui"), SPOTS, 0.0)
    assert t.tick(SPOTS, 1.9) == []
    assert types(t.tick(SPOTS, 2.0)) == [("attention", "yui")]
    assert t.tick(SPOTS, 10.0) == []  # one per dwell
    t.update(body(facing=None), SPOTS, 11.0)
    t.update(body(facing="yui"), SPOTS, 12.0)
    assert t.tick(SPOTS, 14.5) == [] and t.tick(SPOTS, 31.9) == []  # a new dwell, but within 30 s
    assert types(t.tick(SPOTS, 32.0)) == [("attention", "yui")]
    t.update(body(facing="sora"), SPOTS, 41.0)  # another mind has its own window
    assert types(t.tick(SPOTS, 43.0)) == [("attention", "sora")]
    t.update(body(facing="ghost"), SPOTS, 44.0)  # a mind that is not in the plot never gets attention
    assert t.tick(SPOTS, 50.0) == []


@pytest.mark.spec("R-5")
def test_gestures_cool_down_per_mind_and_survive_a_reentry():
    t = pr.PresenceTracker()
    assert t.gesture("wave", "yui", 0.0) is None  # no body
    t.update(body(), SPOTS, 0.0)
    assert t.gesture("wave", "yui", 0.0) == pr.PresenceEvent("gesture", agent="yui", kind="wave")
    assert t.gesture("wave", "yui", 19.9) is None
    assert t.gesture("wave", "sora", 10.0) is not None  # per mind
    assert t.gesture("wave", "yui", 20.0) is not None
    assert t.gesture("salute", "nana", 30.0) is None and t.gesture("wave", None, 30.0) is None
    t.end()
    t.update(body(), SPOTS, 31.0)
    assert t.gesture("wave", "yui", 31.0) is None  # re-entering does not reset the cooldown
    b = body(x=62.0, z=63.0, facing="yui")
    assert pr.gesture_target("nana", b, SPOTS) == "nana" and pr.gesture_target(None, b, SPOTS) == "yui"
    assert pr.gesture_target("ghost", body(x=62.0, z=63.0), SPOTS) == "sora"  # nobody valid, nobody faced: nearest


@pytest.mark.spec("R-2")
def test_validation_never_raises_and_refuses_anything_odd():
    ids = {"fp-yui": "yui", "fp-sora": "sora"}

    def pose(**kw):
        return {"type": "xr_pose", "plot": [0, 0], "xr": True, "pos": [62.0, 1.6, 63.0], "yaw": 0.5, "facing": None,
                **kw}  # fmt: skip

    assert pr.parse_pose(pose(facing="fp-yui"), ids) == ((0, 0), (62.0, 1.6, 63.0), 0.5, "yui")
    assert pr.parse_pose(pose(facing="ghost"), ids)[3] is None  # an unknown face is facing nobody
    assert pr.parse_pose(pose(facing=["fp-yui"]), ids)[3] is None and pr.parse_pose(pose(pos=[0, 0, 128]), ids)
    bad = [
        pose(xr=1), pose(xr="true"), pose(plot=[0, 0, 0]), pose(plot="0,0"), pose(plot=[True, 0]), pose(plot=[0.5, 0]),
        pose(pos=[math.nan, 0, 0]), pose(pos=[math.inf, 0, 0]), pose(pos=[10**400, 0, 0]), pose(pos=[-0.1, 0, 0]),
        pose(pos=[0, 0, 128.5]), pose(pos=[0, 101, 0]), pose(pos=["1", 0, 0]), pose(pos=[True, 0, 0]),
        pose(pos=[0, 0]), pose(pos={"x": 0}), pose(yaw=None), pose(yaw=-1e9), {"type": "xr_pose"},
    ]  # fmt: skip
    assert all(pr.parse_pose(m, ids) is None for m in bad)
    assert pr.number(-100) == -100.0 and pr.number(100.5) is None and pr.number(False) is None
    assert pr.parse_hint({"to": "fp-yui", "by": "pinch"}, ids) == ("yui", "pinch")
    odd = [{"to": "fp-yui"}, {"to": "fp-yui", "by": "glare"}, {"to": "ghost", "by": "pinch"},
           {"to": ["fp-yui"], "by": "facing"}, {"to": {"a": 1}, "by": 3},
           {"to": "x" * 100_000, "by": "pinch"}]  # fmt: skip
    assert all(pr.parse_hint(hint, ids) == (None, None) for hint in odd)
    strongest = pr.strongest_hint
    assert strongest([("sora", "facing"), ("yui", "pinch"), ("nana", "facing"), (None, None)]) == ("yui", "pinch")
    assert strongest([("sora", "facing"), ("nana", "facing")]) == ("nana", "facing")
    assert strongest([("yui", "pinch"), ("sora", "pinch")]) == ("sora", "pinch")
    assert strongest([(None, None)]) == (None, None)


@pytest.mark.spec("R-2")
def test_token_buckets_allow_a_burst_then_the_rate():
    c = pr.Connection("abc")
    assert sum(c.allow("xr_pose", 0.0) for _ in range(40)) == 16
    assert sum(c.allow("xr_pose", 0.5) for _ in range(10)) == 4  # 8 per second
    assert sum(c.allow("point", 0.0) for _ in range(10)) == 4 and sum(c.allow("gesture", 0.0) for _ in range(9)) == 4
    assert sum(c.allow("xr_debug", 0.0) for _ in range(99)) == 30
    assert sum(c.allow("point", 100.0) for _ in range(10)) == 4  # refills up to the burst, not beyond
    assert not c.allow("unknown", 0.0)


@pytest.mark.spec("R-3")
@pytest.mark.spec("R-6")
def test_addressing_order():
    def choose(named, to, by, b, *, engaged=None, host="sora", hands_free=False, typed=False):
        return pr.choose_addressees(named, to, by, b, SPOTS, engaged=engaged, host=host, hands_free=hands_free,
                                    typed=typed)  # fmt: skip

    b = body(x=62.6, z=63.0, facing="yui")  # nearest to sora
    assert choose([], "yui", "pinch", b) == {"yui": pr.PINCH}
    assert choose(["nana", "yui"], "yui", "pinch", b) == {"yui": pr.PINCH, "nana": pr.NAMED}
    assert choose([], "yui", "pinch", b, hands_free=True, engaged="nana") == {"yui": pr.PINCH}
    assert choose(["sora"], "yui", "facing", b) == {"sora": pr.NAMED}  # a name beats facing
    assert choose([], "yui", "facing", b, engaged="nana") == {"yui": pr.FACING}  # facing beats the conversation
    assert choose([], "yui", "facing", b, hands_free=True) == {"yui": pr.FACING}
    assert choose([], None, None, b, engaged="nana") == {"nana": pr.ENGAGED}  # the conversation beats the nearest
    assert choose([], None, None, b) == {"sora": pr.NEAREST}
    assert choose([], "ghost", "pinch", b, host="nana") == {"sora": pr.NEAREST}  # an invalid hint: the next step
    assert choose([], None, None, b, hands_free=True) == {}  # hands-free: nobody, body or not
    tie = {"yui": pr.Spot("studio", (10.0, 0, 11.0)), "sora": pr.Spot("studio", (10.0, 0, 9.0))}
    assert pr.choose_addressees([], None, None, body(x=10.0, z=10.0), tie, engaged=None, host="nana") == {
        "sora": pr.NEAREST}  # a tie: by name  # fmt: skip
    assert choose([], None, None, body("garden", 58.0, 52.0), host="sora") == {"nana": pr.NEAREST}  # in the area
    assert choose([], None, None, body("grounds", 10.0, 10.0), host="yui") == {"yui": pr.HOST}  # nobody in it
    # typed: no hints, no conversation; the nearest, else the host
    assert choose([], "yui", "pinch", b, typed=True, engaged="nana") == {"sora": pr.NEAREST}
    assert choose([], None, None, None, typed=True, engaged="nana") == {"sora": pr.HOST}
    # without a body the hints mean nothing: [V-5] as it is (R-6)
    assert choose([], "yui", "pinch", None) == {"sora": pr.HOST}
    assert choose(["yui", "yui"], "nana", "facing", None) == {"yui": pr.NAMED}
    assert choose([], "yui", "facing", None, engaged="nana") == {"nana": pr.ENGAGED}
    assert choose([], "yui", "facing", None, hands_free=True) == {} and choose([], None, None, None, host=None) == {}
    assert "pinched" in pr.reason_note(pr.PINCH, "Yingte") and "facing you" in pr.reason_note(pr.FACING, "Yingte")
    assert "no name was mentioned" in pr.reason_note(pr.NEAREST, "Yingte", heard=False)
    assert all(pr.reason_note(r, "Yingte") is None for r in (pr.NAMED, pr.ENGAGED, pr.HOST, None))


# ---- the presence module --------------------------------------------------------------------------------------------
@pytest.mark.spec("R-1")
@pytest.mark.spec("R-5")
async def test_perceptions_are_semantic_owner_text_without_coordinates(tmp_path):
    async with house(tmp_path) as h:
        sora, yui, nana = h["sora"], h["yui"], h["nana"]
        specs = {s.name: s for s in yui.module.streams()}
        assert specs["near"].overflow == "latest" and not specs["near"].wake
        assert specs["attention"].overflow == "latest" and not specs["attention"].wake
        assert specs["gesture"].wake and specs["gesture"].interactive and specs["gesture"].overflow == "keep_all:5"
        assert {s.name for s in yui.module.streams() if s.wake} == {"gesture"}  # only gestures wake (R-5)
        await h.pose(MIDDLE, facing="yui")
        await h.clock.advance(2.5)
        await until(lambda: yui.on("attention"))  # the dwell ticker notices it, without a new sample
        await h.pose(BY_YUI, facing="yui")  # close to yui
        await h.wave("yui")
        await h.leave()
        for m in (sora, yui, nana):
            assert all(p.trust == Trust.OWNER and p.payload["sender"] == "owner" for p in m.presence)
            assert all(p.payload["sender_name"] == OWNER and p.modality == Modality.EVENT for p in m.presence)
            assert all(not re.search(r"\d", p.text) for p in m.presence)  # no coordinates (nor any number)
        assert nana.texts() == [
            "Yingte stepped into the world in person (VR headset), in the studio, near center (Middle of the room).",
            "Yingte took off the headset and is no longer here in person.",
        ]
        assert [(p.stream, p.text) for p in yui.presence][1:] == [
            ("attention", "Yingte has been looking at you for a few seconds."),
            ("near", "Yingte came up close to you (in person)."),
            ("gesture", "Yingte waved at you."),
            ("near", "Yingte took off the headset and is no longer here in person."),
        ]
        assert not sora.on("attention") and not sora.on("gesture") and len(sora.presence) == 2


@pytest.mark.spec("R-1")
async def test_observation_names_area_place_distance_and_facing(tmp_path):
    async with house(tmp_path) as h:
        sora, yui, nana = h["sora"], h["yui"], h["nana"]
        assert sora.module.observe() is None
        await h.pose((62.15, 64.25), facing="yui")  # 1.5 m from Sora, 0.9 m from Yui, nearest the sofa
        assert sora.module.observe() == (
            "Your owner Yingte is here in person (VR headset), in the studio, near sofa (Sofa), about 1.5 m from you, "
            "facing 白石结衣."
        )
        assert yui.module.observe().endswith("near sofa (Sofa), about 1 m from you, facing you.")
        assert nana.module.observe().endswith(", not in your area, facing 白石结衣.")
        await h.pose((62.15, 64.25))
        assert sora.module.observe().endswith("about 1.5 m from you.")
        await h.leave()
        assert sora.module.observe() is None


@pytest.mark.spec("R-1")
async def test_the_nearest_place_is_named_even_far_from_every_place(tmp_path):
    async with house(tmp_path) as h:
        sora, nana = h["sora"], h["nana"]
        await h.pose((58.0, 52.0), y=1.15)  # the far corner of the spring garden
        where = "in the spring garden, a few metres from bridge (On the arched bridge)"
        assert h.hub.body.zone is None and h.hub.body.nearest == "bridge" and h.hub.body.area == "garden"
        assert sora.texts()[-1] == f"Yingte stepped into the world in person (VR headset), {where}."
        assert sora.module.observe() == f"Your owner Yingte is here in person (VR headset), {where}, not in your area."
        await h.pose((62.0, 55.5), y=1.15)
        assert nana.module.observe().endswith(", near bridge (On the arched bridge), about 2 m from you.")


@pytest.mark.spec("R-1")
@pytest.mark.spec("X-42")
async def test_on_a_minds_plot_places_are_named_by_their_ids(tmp_path):
    async with house(tmp_path) as h:
        sora, yui = h["sora"], h["yui"]
        await visit(h, h.x.w.minds["sora"], sora="desk")  # her plot: the owner (her operator) is a window there
        assert h.gw._present_window
        await h.pose(BY_SORA, plot=NEXT_DOOR)
        where = "in the studio area, near desk"  # her words are not the owner's: never at owner trust
        assert h.hub.body.where == where
        assert sora.texts() == [f"Yingte stepped into the world in person (VR headset), {where}.",
                                "Yingte came up close to you (in person)."]  # fmt: skip
        observed = f"Your owner Yingte is here in person (VR headset), {where}, about 0.5 m from you."
        assert sora.module.observe() == observed
        assert yui.texts()[-1].endswith("in a plot other than yours.")
        await h.point("lanterns", plot=NEXT_DOOR)  # what is pointed at is named from trusted data there (R-4)
        assert h.hub._point is not None and h.hub._point[0] == "the stone lantern (lanterns)"


async def test_instructions_are_identical_whatever_the_body_state(tmp_path):
    async with house(tmp_path) as h:
        sora = h["sora"].module
        before = sora.instructions()
        await h.pose(facing="sora")
        during = sora.instructions()
        await h.leave()
        assert before == during == sora.instructions() == PresenceEnv(h.gw, "someone").instructions()
        assert "VR headset" in before and "xirang.look" in before and "'viewer'" in before and "pointed" in before


# ---- the body: only in the window, only in the focus plot, one owner -------------------------------------------------
@pytest.mark.spec("R-2")
async def test_the_body_lives_only_in_the_window(tmp_path):
    async with house(tmp_path) as h:
        guest = await h.x.w.connect(participant("guest"), name="Guest")
        await guest.client.enter(HOUSE)
        owner = h.x.w.owner.key
        ep = h.gw._endpoints[h.x.w.server.endpoint]
        calls: list[str] = []
        for name in ("act", "move", "look", "emote", "enter", "leave", "status"):
            real = getattr(ep.client, name)

            def spy(*a, _name=name, _real=real, **kw):
                calls.append(_name)
                return _real(*a, **kw)

            setattr(ep.client, name, spy)
        seen = {n: len(m.body.got) for n, m in h.minds.items()}
        guest.inbox.clear()
        await h.pose(BY_SORA, facing="sora")
        await h.point("lanterns")
        await h.wave("sora")
        await h.clock.advance(2.5)  # attention
        await h.pose(BY_YUI, facing="yui")
        await until(lambda: h["sora"].on("attention"))
        await asyncio.sleep(0.2)
        assert calls == []  # nothing of the body goes to the plot server
        p = h.x.w.server.served[HOUSE].presences[owner]
        assert p.window and p.pos is None and p.zone is None  # the owner's presence there is the window, as before
        assert not [m for m in guest.inbox.messages if owner in json.dumps(m)]  # a visitor perceives nothing of it
        assert {n: len(m.body.got) for n, m in h.minds.items()} == seen  # nor do the minds' bodies


@pytest.mark.spec("R-2")
async def test_the_body_is_limited_to_the_focus_plot(tmp_path):
    async with house(tmp_path) as h:
        sora = h["sora"]
        await h.pose(plot=MEADOW)  # another plot of the window: ignored
        assert h.hub.body is None and not sora.presence
        await h.pose(BY_SORA)
        assert h.hub.body is not None and h.hub.body.plot == HOUSE
        await h.ws.send_json({"type": "focus", "plot": [1, 0]})  # a viewer's focus request is refused meanwhile
        assert "in person" in (await recv(h.ws, "error"))["error"] and h.gw.focus == HOUSE
        await h.pose((60.0, 60.0), plot=MEADOW)
        assert h.hub.body.plot == HOUSE and h.hub.body.pos[0] == BY_SORA[0]
        # the window does not follow the primary mind meanwhile
        moved: list[Any] = []

        async def set_focus(plot):
            moved.append(plot)

        real, h.gw.set_focus = h.gw.set_focus, set_focus
        h.gw._following, h.gw._following_at = "sora", HOUSE
        env = sora.body.env
        where, env.plot = env.plot, (5, 5)  # as if she travelled out of the window
        try:
            await h.gw._check_follow()
            assert moved == []
        finally:
            env.plot, h.gw.set_focus = where, real
        # if the focus moves anyway, the body ends
        assert await h.gw.set_focus(MEADOW) is None
        assert h.hub.body is None and sora.texts()[-1].startswith("Yingte took off the headset")
        await h.pose(BY_SORA)  # the old focus plot
        assert h.hub.body is None


@pytest.mark.spec("R-2")
async def test_one_viewer_owns_the_body_until_it_leaves(tmp_path):
    async with house(tmp_path) as h, aiohttp.ClientSession() as s:
        sora = h["sora"]
        a, b = h.ws, await s.ws_connect(h.x.url(), origin=h.x.origin)
        await recv(b, "world")

        def pose(at, y=1.6):
            return {"type": "xr_pose", "plot": [0, 0], "xr": True, "pos": [at[0], y, at[1]], "yaw": 0.0}

        await a.send_json(pose(MIDDLE))
        await barrier(a)
        owner = h.hub.owner
        assert owner is h.v and h.hub.body.area == "studio"
        await b.send_json(pose((63.0, 57.5), 1.15))  # a second immersive viewer only watches
        await b.send_json({"type": "point", "plot": [0, 0], "target": "lanterns"})
        await b.send_json({"type": "gesture", "kind": "wave", "to": sora.fp})
        await b.send_json({"type": "xr_pose", "xr": False})  # ... and cannot end the body either
        await barrier(b)
        assert h.hub.owner is owner and h.hub.body.area == "studio" and h.hub._point is None
        assert sora.texts() == [
            "Yingte stepped into the world in person (VR headset), in the studio, near center (Middle of the room)."
        ]
        await a.send_json({"type": "xr_pose", "xr": False})  # leaving immersion ends it
        await barrier(a)
        assert h.hub.body is None and sora.texts()[-1].startswith("Yingte took off the headset")
        await b.send_json(pose((63.0, 57.5), 1.15))  # now b may have it
        await barrier(b)
        assert h.hub.body.area == "garden" and h.hub.owner is not h.v
        await a.send_json(pose(BY_SORA))
        await barrier(a)
        assert h.hub.body.area == "garden"
        await b.close()  # disconnecting ends it
        await until(lambda: h.hub.body is None)
        assert sora.texts()[-1].startswith("Yingte took off the headset") and len(sora.texts()) == 4
        await a.send_json(pose(BY_SORA))  # a viewer that does not own the body disconnects: the body stays
        await barrier(a)
        async with s.ws_connect(h.x.url(), origin=h.x.origin) as c:
            await recv(c, "world")
        await asyncio.sleep(0.1)
        assert h.hub.owner is h.v


@pytest.mark.spec("R-2")
async def test_a_silent_body_ends_and_another_viewer_may_take_it(tmp_path):
    async with house(tmp_path) as h:
        sora, yui = h["sora"], h["yui"]
        other = _Viewer(None)  # the page reconnected: a new connection, the old socket left half-open
        await h.pose(BY_SORA)
        await h.clock.advance(xr_mod.STALE_S - 1)
        await h.pose(BY_YUI, facing="yui", v=other)  # too early to take over
        assert h.hub.owner is h.v
        assert h.hub.hint(other, {"to": yui.fp, "by": "pinch"}) == (None, None)
        h.clock.t += 1.5  # more than 15 s without a sample from the owner (before the ticker looks)
        await h.pose(BY_YUI, facing="yui", v=other)
        assert h.hub.owner is other and h.hub.body.facing == "yui"
        assert h.hub.hint(other, {"to": yui.fp, "by": "pinch"}) == ("yui", "pinch")
        assert h.hub.hint(h.v, {"to": yui.fp, "by": "pinch"}) == (None, None)
        assert [t.split(",")[0] for t in sora.texts()] == [
            "Yingte stepped into the world in person (VR headset)",
            "Yingte came up close to you (in person).",
            "Yingte took off the headset and is no longer here in person.",
            "Yingte stepped into the world in person (VR headset)",
        ]
        await h.leave()  # the old page cannot end it
        assert h.hub.owner is other
        got = await said(h, "你好")
        assert addressed(got) == {"yui": NEAREST_NOTE}
        await h.clock.advance(xr_mod.STALE_S + 1)  # silence ends the body without any message
        await until(lambda: h.hub.body is None)
        assert h.hub.owner is None and sora.texts()[-1].startswith("Yingte took off the headset")


@pytest.mark.spec("R-2")
async def test_garbage_never_closes_the_connection_and_input_is_rate_limited(tmp_path):
    async with house(tmp_path) as h:
        ws, sora = h.ws, h["sora"]
        seen = []
        real = h.hub._pose
        h.hub._pose = lambda v, msg, now: (seen.append(msg), real(v, msg, now))
        pose = {"type": "xr_pose", "plot": [0, 0], "xr": True, "pos": [62.0, 1.6, 63.0], "yaw": 0}
        junk = [
            "not json", "[" * 100_000, "[1, 2]", "null", '{"type": 5}', '{"type": ["xr_pose"]}', '{"type": {}}',
            '{"type": "xr_pose", "xr": true, "plot": [0, 0], "pos": [NaN, 0, 0], "yaw": 0}',
            '{"type": "xr_pose", "xr": true, "plot": [0, 0], "pos": [1e999, 0, 0], "yaw": 0}',
            '{"type": "xr_pose", "xr": true, "plot": [0, 0], "pos": [' + "9" * 5000 + ', 0, 0], "yaw": 0}',
            json.dumps({**pose, "plot": "s" * 500_000}), json.dumps({**pose, "pos": "here"}),
            json.dumps({**pose, "facing": {"id": 1}, "yaw": "north"}), json.dumps({**pose, "plot": [2**40, 0]}),
            json.dumps({"type": "point", "plot": [0, 0], "target": {"id": "lanterns"}}),
            json.dumps({"type": "point", "plot": None, "target": "lanterns"}),
            json.dumps({"type": "gesture", "kind": ["wave"], "to": {"x": 1}}),
            json.dumps({"type": "xr_debug", "event": 7}), json.dumps({"type": "xr_debug", "event": "x" * 65}),
            json.dumps({"type": "voice", "text": "x", "to": {"a": 1}, "by": 3}),
            json.dumps({"type": "barge_in", "agent": ["x"]}), json.dumps({"type": "focus", "plot": {"x": 1}}),
            json.dumps({"type": "xr_pose", "xr": "false"}),
        ]  # fmt: skip
        for raw in junk:
            await ws.send_str(raw)
        await ws.send_bytes(b"\x00\xff")
        await ws.send_json({"type": "user_say", "text": "还在吗"})
        assert (await recv(ws, "user_said"))["text"] == "还在吗"  # the connection survived all of it
        assert h.hub.body is None and not sora.presence
        seen.clear()
        await h.clock.advance(10.0)  # the junk above used up some tokens
        for i in range(40):  # the clock stands still: exactly the burst gets through
            await ws.send_json({**pose, "pos": [62.0 + 0.01 * i, 1.6, 63.0]})
        await barrier(ws)
        assert len(seen) == 16 and h.hub.body is not None
        await ws.send_json({"type": "xr_pose", "xr": False})  # leaving is never rate-limited
        await barrier(ws)
        assert h.hub.body is None


@pytest.mark.spec("R-2")
async def test_rate_limits_hold_per_connection_and_per_kind(tmp_path):
    async with house(tmp_path) as h:
        other = _Viewer(None)
        calls = []

        def spy(name):  # counts what got past the rate limits
            real = getattr(h.hub, name)
            return lambda v, msg, now: (calls.append((name, v)), real(v, msg, now))

        for name in ("_pose", "_point_at", "_gesture"):
            setattr(h.hub, name, spy(name))
        for v in (h.v, other):  # the clock stands still: each connection gets exactly its own bursts
            for i in range(40):
                await h.pose((62.0 + 0.01 * i, 63.0), v=v)
            for _ in range(10):
                await h.point("lanterns", v=v)
                await h.wave("yui", v=v)
        assert Counter(calls) == {(name, v): n for v in (h.v, other)
                                  for name, n in (("_pose", 16), ("_point_at", 4), ("_gesture", 4))}  # fmt: skip
        assert h.hub.owner is h.v and h.hub._point is not None


@pytest.mark.spec("R-2")
async def test_the_body_ends_when_the_window_stops(tmp_path):
    async with house(tmp_path) as h:
        sora = h["sora"]
        await h.pose(BY_SORA)
        ticker = h.hub._ticker
        assert ticker is not None
        h.hub.stop()  # what the window's stop does first, while its viewers are still connected
        assert h.hub.body is None and h.hub.owner is None and h.hub.conns == {}
        assert sora.texts()[-1].startswith("Yingte took off the headset")
        await until(ticker.done)
        await h.pose(BY_SORA)
        assert h.hub.body is not None
        await h.gw.stop()
        assert h.hub.body is None and sora.texts()[-1].startswith("Yingte took off the headset")


# ---- addressing through the window (R-3 with [V-5]) ------------------------------------------------------------------
@pytest.mark.spec("R-3")
async def test_facing_names_and_pinches_choose_who_is_meant(tmp_path):
    async with house(tmp_path) as h:
        yui = h["yui"]
        await h.pose(BY_SORA, facing="yui")  # nearest to Sora, facing Yui
        got = await said(h, "今天天气真好", "yui", "facing")
        assert addressed(got) == {"yui": "Yingte was facing you while saying this (no name was heard)."}
        assert got["yui"][0] == "voice" and got["sora"][0] == "overheard" and "note_for_mind" not in got["sora"][1]
        assert "— Yingte was facing you" in render_perception(yui.voice[-1], h.clock)
        got = await said(h, "未来，你好", "yui", "facing")  # a name beats facing
        assert addressed(got) == {"sora": None}
        got = await said(h, "奈奈也听一下", "yui", "pinch")  # a pinch: the one pinched and everyone named
        notes = addressed(got)
        assert set(notes) == {"yui", "nana"} and notes["nana"] is None
        assert notes["yui"] == "Yingte looked at you and pinched while saying this, so it is meant for you."
        assert addressed(await said(h, "嗯")) == {"yui": None}  # no hint, no name: the conversation goes on
        await h.later(80, BY_SORA, facing="yui")  # it ran out
        assert addressed(await said(h, "嗯嗯")) == {"sora": NEAREST_NOTE}  # the nearest in the owner's area
        assert addressed(await said(h, "那就这样吧", mode="handsfree")) == {"sora": None}  # and she is engaged now
        await h.later(80, BY_SORA)
        got = await typed(h, "我打字说的")  # typed: no hints, the nearest, through the plot
        assert got["sora"][0] == "speech" and addressed(got) == {
            "sora": "Yingte is here in person and you were the nearest (no name was mentioned)."}  # fmt: skip
        # the strongest hint of an utterance's segments wins: a pinch over facing, the latest of a kind
        await h.send({"type": "voice", "text": "那个", "final": True, "to": yui.fp, "by": "pinch"})
        await h.send({"type": "voice", "text": "这个", "final": True, "to": h["sora"].fp, "by": "facing"})
        await until(lambda: any(p.text == "那个，这个" for p in yui.voice))
        assert yui.voice[-1].payload["note_for_mind"].startswith("Yingte looked at you")
        heard = [t for t in h.gw.transcript if t["type"] == "heard"]
        assert heard[-1]["to"] == [yui.fp] and heard[2]["to"] == [yui.fp, h["nana"].fp]


@pytest.mark.spec("R-3")
async def test_the_conversation_facing_and_hands_free(tmp_path):
    async with house(tmp_path) as h:
        sora = h["sora"]
        await h.pose(BY_SORA, facing="sora")
        await typed(h, "小铃，在吗")  # typed and named: Yui is engaged
        got = await said(h, "帮我看看", "sora", "facing")  # facing beats the conversation
        assert addressed(got) == {"sora": "Yingte was facing you while saying this (no name was heard)."}
        assert addressed(await said(h, "然后呢")) == {"sora": None}  # the one faced is engaged now
        await h.later(80, BY_SORA, facing="yui")
        assert addressed(await said(h, "自言自语", mode="handsfree")) == {}  # hands-free, no hint: nobody, body or not
        got = await said(h, "你看这个", "yui", "facing", mode="handsfree")  # hands-free facing her: her
        assert addressed(got) == {"yui": "Yingte was facing you while saying this (no name was heard)."}
        assert addressed(await said(h, "对吧", mode="handsfree")) == {"yui": None}  # in a conversation with her
        await h.later(80, BY_SORA, facing="yui")
        got = await said(h, "小铃你也来", "nana", "pinch", mode="handsfree")  # pinched, and Yui is called
        assert addressed(got) == {
            "yui": None,
            "nana": "Yingte looked at you and pinched while saying this, so it is meant for you.",
        }
        assert sora.voice == [p for p in sora.voice if p.text in ("帮我看看", "然后呢")]


@pytest.mark.spec("R-3")
async def test_heard_names_the_addressees(tmp_path):
    async with house(tmp_path) as h, aiohttp.ClientSession() as s:
        ws, sora, yui, nana = h.ws, h["sora"], h["yui"], h["nana"]
        await ws.send_json({"type": "voice", "text": "大家好", "final": True})
        assert (await recv(ws, "heard")) == {"type": "heard", "text": "大家好", "from": OWNER, "plot": [0, 0],
                                             "to": [sora.fp]}  # fmt: skip
        await h.later(80, BY_YUI, facing="yui")
        await ws.send_json({"type": "voice", "text": "你好", "final": True, "to": nana.fp, "by": "pinch"})
        assert (await recv(ws, "heard"))["to"] == [nana.fp]
        await ws.send_json({"type": "voice", "text": "未来呢", "final": True, "to": nana.fp, "by": "pinch"})
        assert (await recv(ws, "heard"))["to"] == [nana.fp, sora.fp]
        await ws.send_json({"type": "voice", "text": "随便说说", "final": True, "mode": "handsfree"})
        assert (await recv(ws, "heard", lambda m: m["text"] == "随便说说"))["to"] == [nana.fp]  # the conversation
        await h.later(80, BY_YUI, facing="yui")
        async with s.ws_connect(h.x.url(), origin=h.x.origin) as other:  # hints from a viewer without the body
            await recv(other, "world")
            await other.send_json({"type": "voice", "text": "你们呢", "final": True, "to": nana.fp, "by": "pinch"})
            assert (await recv(other, "heard", lambda m: m["text"] == "你们呢"))["to"] == [yui.fp]  # the nearest
        async with s.ws_connect(h.x.url(), origin=h.x.origin) as late:
            world = await recv(late, "world")
            assert [t["to"] for t in world["transcript"] if t["type"] == "heard"][-1] == [yui.fp]


@pytest.mark.spec("R-3")
async def test_heard_names_the_minds_the_say_is_addressed_to_as_well(tmp_path):
    async with house(tmp_path) as h:
        sora, yui = h["sora"], h["yui"]
        await yui.body.act("travel", plot="1,0")
        await until(lambda: yui.body.key not in h.gw._views[HOUSE].presences)
        got = await said(h, "小铃，你在哪")  # Yui, elsewhere, by voice; the say in the house is for the primary mind
        assert addressed(got) == {"yui": None, "sora": None} and got["yui"][0] == got["sora"][0] == "voice"
        assert last_heard(h, "小铃，你在哪") == [yui.fp, sora.fp]


@pytest.mark.spec("R-3")
async def test_as_a_guest_only_the_minds_in_the_owners_area_count(tmp_path):
    async with house(tmp_path) as h:
        sora, yui = h["sora"], h["yui"]
        v = await visit(h, participant("guest"), sora="desk", yui="pond")  # Sora in the studio, Yui in the garden
        owner = h.x.w.owner.key
        await until(lambda: v.presences.get(owner, {}).get("area") == "studio")  # a guest, entered by the primary mind
        assert not h.gw._present_window

        async def says(text: str, **hint: str) -> dict[str, list[tuple[str, str | None]]]:
            """The owner says `text` by voice; -> how each mind got it (heard in the guest's area only)."""
            await h.clock.advance(5)  # a guest's line waits for the floor of its area: the last one is over
            if "to" in hint:
                hint["to"] = h[hint["to"]].fp
            await h.send({"type": "voice", "text": text, "final": True, **hint})
            await until(lambda: heard_by(sora, text))
            await asyncio.sleep(0.2)
            return {n: [(how, p.payload.get("note_for_mind")) for how, p in heard_by(m, text)]
                    for n, m in h.minds.items()}  # fmt: skip

        nobody = {"yui": [], "nana": []}
        assert await says("早上好") == {"sora": [("speech", None)], **nobody}  # no body: the primary mind
        await h.clock.advance(80)  # the conversation runs out
        await h.pose(POND[::2], plot=NEXT_DOOR)  # in VR the owner walks over to Yui by the pond
        assert h.hub.body.area == "garden" and h.hub.body.where == "in the garden area, near pond"
        # Yui is the nearest in the owner's area but cannot hear the guest: the primary mind, as without a body
        assert await says("你好呀") == {"sora": [("speech", None)], **nobody}
        assert last_heard(h, "你好呀") == [sora.fp] and not yui.body.env._owner_notes
        # a pinch at a mind that cannot hear it is ignored (Sora: the conversation)
        assert await says("看这边", to="yui", by="pinch") == {"sora": [("speech", None)], **nobody}
        assert not yui.body.env._owner_notes
        await h.clock.advance(80)
        await h.pose(BY_SORA, plot=NEXT_DOOR)  # back in the studio, by Sora
        assert await says("嗯嗯") == {"sora": [("speech", NEAREST_NOTE)], **nobody}
        pinched = "Yingte looked at you and pinched while saying this, so it is meant for you."
        assert await says("这首歌", to="sora", by="pinch") == {"sora": [("speech", pinched)], **nobody}


@pytest.mark.spec("R-6")
async def test_without_a_body_or_presence_module_addressing_is_unchanged(tmp_path):
    async with house(tmp_path) as h:
        yui = h["yui"]
        assert addressed(await said(h, "今天天气真好", "yui", "pinch")) == {"sora": None}  # hints without a body
        assert h.hub.hint(h.v, {"to": yui.fp, "by": "pinch"}) == (None, None)
        await h.later(80, BY_YUI, facing="yui")
        assert h.hub.hint(h.v, {"to": yui.fp, "by": "pinch"}) == ("yui", "pinch")
        for m in h.minds.values():  # the presence modules go away: the body no longer counts
            await m.module.stop()
        assert addressed(await said(h, "再说一遍", "yui", "pinch")) == {"sora": None}  # the primary mind, no note
        await h.point("lanterns")
        assert addressed(await said(h, "这个呢", "yui", "facing")) == {"sora": None}  # the conversation, no note
        assert not any(p.payload.get("note_for_mind") for m in h.minds.values() for p in m.voice)


@pytest.mark.spec("R-3")
@pytest.mark.spec("R-6")
async def test_without_voice_modules_the_notes_come_through_the_plot(tmp_path):
    async with house(tmp_path, voices=False) as h:
        got = await said(h, "你好")  # no body: the primary mind, exactly as before
        assert got["sora"][0] == "speech" and addressed(got) == {"sora": None}
        await h.later(80, BY_YUI)
        got = await said(h, "你好呀")
        assert got["yui"][0] == "speech" and addressed(got) == {"yui": NEAREST_NOTE}
        got = await said(h, "奈奈，你也听听", "yui", "pinch")  # the one pinched is in the say's `to` too
        assert addressed(got) == {
            "yui": "Yingte looked at you and pinched while saying this, so it is meant for you.",
            "nana": None,
        }
        sora, yui = h["sora"], h["yui"]
        await yui.body.act("travel", plot="1,0")
        await until(lambda: yui.body.key not in h.gw._views[HOUSE].presences)
        await h.send({"type": "voice", "text": "小铃，你在哪", "final": True})
        await until(lambda: heard_by(sora, "小铃，你在哪"))
        assert heard_by(sora, "小铃，你在哪")[0][0] == "speech"  # the say is for the primary mind
        assert last_heard(h, "小铃，你在哪") == [yui.fp, sora.fp]  # named, and the one the say is addressed to


# ---- pointing (R-4) -------------------------------------------------------------------------------------------------
@pytest.mark.spec("R-4")
async def test_a_pointed_referent_travels_with_the_next_speech_and_stays_in_history(tmp_path):
    async with house(tmp_path) as h:
        sora = h["sora"]
        other = _Viewer(None)
        await h.pose(BY_SORA)
        await h.point("computer", v=other)  # not the body owner
        await h.point("nonsense")
        await h.point("lanterns")
        got = await said(h, "把这个点亮")
        lantern = "While saying this, Yingte pointed at the stone lantern (lanterns)."
        assert addressed(got) == {"sora": f"{NEAREST_NOTE} {lantern}"}
        p = next(p for p in sora.voice if p.text == "把这个点亮")
        ep = {"started": p.ts, "route": "interactive", "perceptions": [p.to_json()], "actions": []}
        assert "pointed at the stone lantern (lanterns)" in render_episode(ep, h.clock)  # it stays in the history
        assert addressed(await said(h, "还有呢")) == {"sora": None}  # used once (and she is engaged: no reason)
        await h.point("yui")
        got = await said(h, "小铃，看她", "sora", "facing")
        assert addressed(got) == {"yui": "While saying this, Yingte pointed at 白石结衣 (yui)."}
        await h.later(0.5)
        await h.point("computer")
        await h.later(10.5)  # too long before the speech
        assert addressed(await said(h, "这个呢")) == {"yui": None}
        await h.point("lanterns")
        await h.later(9.5)  # within the window
        assert addressed(await said(h, "点亮它")) == {"yui": lantern}
        await h.later(2)
        for bad in ("nonsense", "x" * 100_000, "studio"):  # only an element or someone of the plot
            await h.point(bad)
        await h.point("computer", plot=MEADOW)  # another plot
        assert h.hub._point is None
        await h.later(2)
        await h.point("lanterns")  # a point ends with the body: re-entering at once does not bring it back
        await h.leave()
        await h.pose(BY_SORA)
        assert addressed(await said(h, "那个呢")) == {"yui": None}


@pytest.mark.spec("R-4")
async def test_pointing_names_nothing_outside_the_houses_plots(tmp_path):
    async with house(tmp_path) as h:
        sora = h["sora"]
        guest = participant("guest")
        await claimed(h.x.w, guest, (0, 1))  # a stranger's plot next door
        stranger = await h.x.w.connect(guest, name="Guest")
        await stranger.client.enter((0, 1), at="center")
        assert await h.gw.set_focus((0, 1)) is None
        await until(lambda: h.gw._present is not None and h.gw._present[1] == (0, 1))
        await until(lambda: guest.key in h.gw._views[(0, 1)].presences)
        await h.pose((63.0, 64.0), plot=(0, 1))
        assert h.hub.body is not None and h.hub.body.where == "in the land area, near center"  # ids, not its words
        assert sora.texts()[-1] == "Yingte stepped into the world in person (VR headset), in a plot other than yours."
        await h.point(fingerprint(guest.key), plot=(0, 1))  # on a house plot this would name a visitor
        assert h.hub._point is None
        assert h.hub.referent(h.gw._views[HOUSE], fingerprint(guest.key)) is None  # (not present there)
        house_view = h.gw._views[HOUSE]
        assert h.hub.referent(house_view, sora.fp) == "天野空 (sora)"


@pytest.mark.spec("R-4")
async def test_a_visitor_pointed_at_is_named_by_its_fingerprint_only(tmp_path):
    async with house(tmp_path) as h:
        guest = participant("guest")
        conn = await h.x.w.connect(guest, name="天野空")  # claims the name of a house mind
        await conn.client.enter(HOUSE)
        v = h.gw._views[HOUSE]
        await until(lambda: guest.key in v.presences)
        fp = fingerprint(guest.key)
        await h.pose(BY_SORA)
        await h.point(fp)
        got = await said(h, "那是谁")
        assert addressed(got) == {"sora": f"{NEAREST_NOTE} While saying this, Yingte pointed at a visitor ({fp[:8]})."}
        # someone the window no longer shows or hears (denylisted, suspended) is not named, even before the view
        # leaves it out
        h.gw._denied = Denied(keys=frozenset({guest.key}))
        assert guest.key in v.presences
        await h.point(fp)
        assert h.hub._point is None and h.hub.referent(v, fp) is None


@pytest.mark.spec("R-4")
async def test_a_note_whose_words_never_came_does_not_ride_on_the_same_words_later(tmp_path):
    async with house(tmp_path) as h:
        await h.pose(BY_SORA)
        await h.point("lanterns")
        assert h.hub.route("把这个点亮", [], "sora") == ["sora"]  # a note is left for her; the words never come
        await h.later(30)  # the point is long past; she is in a conversation with the owner now
        assert addressed(await said(h, "把这个点亮")) == {"sora": None}  # the same words: no reason, nothing pointed at


@pytest.mark.spec("R-4")
async def test_a_note_rides_only_on_its_utterance(tmp_path):
    async with house(tmp_path) as h:
        env = h["sora"].body.env
        env.note_for("那个", "note A")
        assert env.take_note("别的") is None and env.take_note() is None  # another utterance does not take it
        assert env.take_note("那个") == "note A" and env.take_note("那个") is None  # once
        env.note_for("这个", "note B")
        env.cut_off("我在唱歌")
        cut = "I was interrupted while saying «我在唱歌»; they may not have heard the rest."
        assert env.take_note("这个") == f"note B {cut}"  # the window's note first, then the cut
        env.note_for("后来", "note C")
        await h.clock.advance(OWNER_NOTE_S + 1)
        assert env.take_note("后来") is None  # its utterance never came
        env.note_for("这个", "note D")  # its utterance never came either...
        await h.clock.advance(OWNER_NOTE_S / 2)
        env.note_for("这个", "note E")  # ...and the same words are said again: only their note rides on them
        assert env.take_note("这个") == "note E" and env.take_note("这个") is None
        env.note_for("那个", "note F")
        env.note_for("那个", None)  # the same words again, with nothing for this mind
        assert env.take_note("那个") is None


# ---- gestures (R-5) ---------------------------------------------------------------------------------------------
@pytest.mark.spec("R-5")
async def test_gestures_wake_at_most_every_20_s(tmp_path):
    async with house(tmp_path) as h:
        sora, yui, nana = h["sora"], h["yui"], h["nana"]
        await h.wave("yui")  # no body yet
        assert not yui.on("gesture")
        await h.pose(BY_SORA, facing="yui")
        await h.wave("nana")
        await h.wave("nana")
        assert len(nana.on("gesture")) == 1
        await h.later(0.5, BY_SORA, facing="yui")
        await h.wave(None)  # nobody named: the one faced
        await h.wave("sora", v=_Viewer(None))  # not the body owner
        await h.wave("sora", kind="salute")
        assert len(yui.on("gesture")) == 1 and not sora.on("gesture")
        await h.later(0.5, BY_SORA)
        await h.wave("ghost")  # no valid target, nobody faced: the nearest
        assert len(sora.on("gesture")) == 1
        await h.later(20.0, BY_SORA)
        await h.wave("nana")
        assert len(nana.on("gesture")) == 2
        assert all(p.stream == "gesture" and p.text == "Yingte waved at you." for p in nana.on("gesture"))


# ---- the functor and hot-plug ------------------------------------------------------------------------------------
async def test_presence_is_hot_plugged_and_needs_a_body_and_the_window(home, journal, ledger, tmp_path):
    from mind_tests.test_redesign import BASE, set_envs
    from mindform.house_catalog import build_mind
    from mindform.llm.fake import FakeBackend
    from xirang.deps import XirangDeps

    def built(deps):
        be = FakeBackend()
        return build_mind(
            home,
            backends={"interactive": be, "background": be},
            heartbeat_seconds=0,
            journal=journal,
            ledger=ledger,
            xirang=deps,
            clock=deps.gateway.clock if deps else None,
        )

    set_envs(home, [*BASE, "presence"])
    assert built(None).composition.get("presence") is None  # no window in this run (no Xirang)
    async with window(tmp_path / "w") as x:
        deps = XirangDeps(x.w.node.url, x.w.world, x.w.owner.key, OWNER, host=x.w.server, gateway=x.gw)
        mind = built(deps)
        assert "presence" in mind.plan() and mind.composition.get("presence") is None  # no body in the plan
        set_envs(home, [*BASE, "identity", "xirang"], available=["presence"])
        mind = built(deps)
        await mind.start()
        try:
            d = mind.designer
            dry = d.dry_run(d.check("def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[presence()])"))
            assert "presence" in dry.added and not any("not available" in n for n in dry.notes)
            set_envs(home, [*BASE, "identity", "xirang", "presence"])
            notes = await mind.replan()
            module = mind.composition.get("presence")
            assert isinstance(module, PresenceEnv) and x.gw.presences[home.name] is module
            assert any(n.startswith("environment presence attached: Your owner") for n in notes)
            assert "presence.gesture" in mind.inbox.buffers
            set_envs(home, [*BASE, "identity", "xirang"])
            await mind.replan()
            assert mind.composition.get("presence") is None and home.name not in x.gw.presences
        finally:
            await mind.stop()
        set_envs(home, [*BASE, "design"], available=["presence"])
        mind = built(deps)
        d = mind.designer
        dry = d.dry_run(d.check("def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[presence()])"))
        assert "presence is not available in this run (skipped)" in dry.notes  # no body in that design


async def test_a_presence_module_without_its_body_attached_perceives_nothing(tmp_path):
    async with window(tmp_path) as x:
        got = await started(PresenceEnv(x.gw, "nobody"), tmp_path, "nobody")
        v = _Viewer(None)
        await x.gw._viewer_message(v, {"type": "xr_pose", "plot": [0, 0], "xr": True, "pos": [62.0, 1.6, 63.0],
                                       "yaw": 0.0})  # fmt: skip
        assert x.gw.xr.body is not None and got == [] and x.gw.presences["nobody"].observe() is None


# ---- telemetry and reload (R-7) -------------------------------------------------------------------------------------
TOKEN = "xr-access-token-0123456789_test_only"


@pytest.mark.spec("R-7")
async def test_telemetry_is_written_bounded_and_redacted_under_runs_xr(tmp_path, monkeypatch):
    secret = "sk-test-only-0123456789abcdef"
    monkeypatch.setenv("ANTHROPIC_API_KEY_MAIN", secret)
    async with window(tmp_path, access_token=TOKEN) as x, aiohttp.ClientSession() as s:
        a = await s.ws_connect(x.url(), origin=x.origin)
        b = await s.ws_connect(x.url(), origin=x.origin)
        await recv(a, "world")
        await recv(b, "world")
        await a.send_json({"type": "xr_debug", "event": "hello", "data": {"ua": "AVP-like", "key": secret}})
        await a.send_json({"type": "xr_debug", "event": "frame", "data": {"fps": 90, "blob": "x" * 20_000}})
        batch = [{"msg": f"short {i}"} if i % 2 else {"msg": "m" * 500, "stack": "s" * 1500} for i in range(20)]
        await a.send_json({"type": "xr_debug", "event": "log", "data": batch})
        await a.send_json({"type": "xr_debug", "event": "numbers", "data": list(range(5000))})
        leak = {"msg": f"Bearer {secret} ?token={TOKEN}"}
        await a.send_json({"type": "xr_debug", "event": "error", "data": [1, leak]})
        for i in range(40):
            await a.send_json({"type": "xr_debug", "event": "spam", "data": i})
        await barrier(a)
        others = []
        with pytest.raises(TimeoutError):
            while True:
                others.append(await asyncio.wait_for(b.receive_json(), 0.3))
        await a.close()
        await b.close()
    assert not [m for m in others if m["type"] in ("reload", "xr_debug") or "spam" in json.dumps(m)]  # nobody else's
    files = list((tmp_path / "runs" / "xr").glob("*.jsonl"))
    assert [f.name for f in files] == [x.w.clock.local().strftime("%Y-%m-%d") + ".jsonl"]
    raw = files[0].read_text(encoding="utf-8")
    assert secret not in raw and TOKEN not in raw and raw.count("[REDACTED]") == 3
    lines = [json.loads(line) for line in raw.splitlines()]
    assert [e["event"] for e in lines[:5]] == ["hello", "frame", "log", "numbers", "error"]
    # oversized data keeps its shape: long strings are clipped (as little as needed), short entries stay whole
    assert lines[1]["data"] == {"fps": 90, "blob": "x" * 4096 + "…(clipped, 20000 chars)"}
    logged = lines[2]["data"]
    assert len(json.dumps(logged, ensure_ascii=False).encode()) <= 16384 and len(logged) == 20
    assert [e["msg"] for e in logged[1::2]] == [f"short {i}" for i in range(1, 20, 2)]
    assert all(e["msg"] == "m" * 500 and e["stack"] == "s" * 1024 + "…(clipped, 1500 chars)" for e in logged[::2])
    numbers = lines[3]["data"]  # nothing to clip: a truncation marker
    assert numbers == {"truncated": True, "bytes": numbers["bytes"]} and numbers["bytes"] > 16384
    assert len(lines) == 30 and len({e["viewer"] for e in lines}) == 1 and len(lines[0]["viewer"]) == 6
    assert set(lines[0]) == {"ts", "viewer", "event", "data"}
    monkeypatch.setattr(xr_mod, "MAX_DAY_BYTES", len(raw.encode()) + 10)
    assert not x.gw.xr.telemetry.write(x.w.clock.now(), files[0].stem, "abc", "late", {"x": 1})
    assert files[0].read_text(encoding="utf-8") == raw  # the day's file is full


@pytest.mark.spec("R-7")
def test_telemetry_is_redacted_before_it_is_clipped(tmp_path):
    t = xr_mod.XRTelemetry(tmp_path / "xr", hidden=lambda: (TOKEN,))
    at = xr_mod.CLIP_CHARS[0] - len("?token=") - len(TOKEN) // 2  # the token straddles the first clip
    url = "x" * at + f"?token={TOKEN}&debug=1 " + "y" * 20_000  # over 16 KB: its long strings are clipped
    assert t.write(0.0, "2026-10-27", "aaaaaa", "console", {"logs": [url], "page": f"/?token={TOKEN}"})
    raw = (tmp_path / "xr" / "2026-10-27.jsonl").read_text(encoding="utf-8")
    assert TOKEN[:6] not in raw and raw.count("[REDACTED]") == 2
    logged = json.loads(raw)["data"]
    assert logged["logs"][0].startswith("x" * at + "?token=[REDACTED]&debug") and "(clipped" in logged["logs"][0]
    deep: list[Any] = []
    for _ in range(5000):  # deeper than anything can walk
        deep = [deep]
    assert t.write(0.0, "2026-10-27", "aaaaaa", "deep", deep)
    lines = (tmp_path / "xr" / "2026-10-27.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["data"] == {"truncated": True, "bytes": None}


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
async def test_only_debug_pages_are_told_about_a_new_build(tmp_path, monkeypatch):
    monkeypatch.setattr(xr_mod, "RELOAD_POLL_S", 0.03)
    dist = tmp_path / "nodist"  # the window fixture's static directory
    dist.mkdir()
    index = dist / "index.html"
    index.write_text("<!doctype html><title>v1</title>", encoding="utf-8")
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        debug = await s.ws_connect(x.url(), origin=x.origin)
        plain = await s.ws_connect(x.url(), origin=x.origin)
        await recv(debug, "world")
        await recv(plain, "world")
        await debug.send_json({"type": "xr_debug", "event": "hello", "data": {}})
        await plain.send_json({"type": "xr_pose", "plot": [0, 0], "xr": True, "pos": [62.0, 1.6, 63.0], "yaw": 0})
        await barrier(debug)  # the poller has started and read the current build
        await barrier(plain)
        assert sorted(c.debug for c in x.gw.xr.conns.values()) == [False, True]
        assert x.gw.xr._reloader is not None and not x.gw.xr._reloader.done()
        st = index.stat()
        os.utime(index, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        assert (await recv(debug, "reload", timeout=2.0)) == {"type": "reload"}
        with pytest.raises(TimeoutError):
            await recv(plain, "reload", timeout=0.3)
        await debug.close()
        await until(lambda: x.gw.xr._reloader.done())  # no debug page: no polling
        await plain.close()
