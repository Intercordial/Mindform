"""The owner's window (design M7 8, 20): viewer protocol v2 from real plot servers through real sockets, with
aiohttp as the browser. [W-1]..[W-10] and [V-1]..[V-3] in spirit, per plot; [X-7][X-8][X-17][X-19][X-27][X-31][X-39]."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import struct
import zlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from mindform import gateway as gateway_module
from mindform.env.base import EnvContext
from mindform.env.vision import GlanceEnv, WatchEnv
from mindform.env.voice import VoiceEnv
from mindform.gateway import MAX_FRAME, MAX_PRESENCES, Gateway
from mindform.identity import fingerprint
from mindform.perception import Perception
from mindform.xirang import assets, plotinfo
from mindform.xirang.plotclient import PlotClient, PlotRefused
from mindform.xirang.vocab import Denied
from tests.xirang.fixtures import HOUSE, MEADOW, Participant, XirangWorld, participant, xirang_world
from tests.xirang.test_assets import glb
from tests.xirang.test_plotserver import build, element, entered, refill

OWNER = "Yingte"


@dataclass
class FakeMind:
    """What the Gateway reads of a mind's Xirang environment (design 20)."""

    me: str
    display: str
    key: str
    plot: tuple[int, int] | None = HOUSE
    zone: str | None = None
    aliases: tuple[str, ...] = ()
    voice: dict[str, Any] = field(default_factory=dict)
    arrivals: list[tuple[str, float | None]] = field(default_factory=list)

    def arrival(self, owner: str, away_s: float | None) -> None:
        self.arrivals.append((owner, away_s))


@dataclass
class Window:
    w: XirangWorld
    gw: Gateway
    tmp: Path

    def url(self, path: str = "/ws") -> str:
        return f"http://127.0.0.1:{self.gw.port}{path}"

    @property
    def origin(self) -> str:
        """What a browser that loaded the page from the Gateway sends with its WebSocket handshake."""
        return f"http://127.0.0.1:{self.gw.port}"

    def mind(self, name: str, display: str, plot=HOUSE, zone=None, aliases=()) -> FakeMind:
        m = FakeMind(name, display, self.w.minds[name].key, plot, zone, tuple(aliases))
        self.gw.attach_mind(name, m)
        return m

    async def body(self, name: str, display: str, plot=HOUSE, at: str | None = None, **kw):
        """A mind's session in a plot (its PlotClient) and what the Gateway reads of its environment."""
        conn = await entered(self.w, self.w.minds[name], plot, at=at, name=display, avatar=f"char/{name}")
        return conn, self.mind(name, display, plot, at, **kw)


@contextlib.asynccontextmanager
async def window(
    tmp_path: Path, *, minds: tuple[str, ...] = ("sora", "yui"), params: dict[str, int] | None = None, **kw: Any
) -> AsyncIterator[Window]:
    """The owner's window (port 0) over a local deployment with `minds` (certified; house order)."""
    async with xirang_world(tmp_path, minds=minds, params=params) as w:
        gw = Gateway(owner=w.owner.scoped("action", "session"), owner_key=w.owner.key, owner_name=OWNER,
                     registry_url=w.node.url, world=w.world, clock=w.clock, port=0, static_dir=tmp_path / "nodist",
                     models_dir=tmp_path / "models", **kw)  # fmt: skip
        gw.order = list(minds)
        await gw.start()
        try:
            yield Window(w, gw, tmp_path)
        finally:
            await gw.stop()


async def recv(ws, kind: str, pred=lambda m: True, timeout: float = 5.0) -> dict:
    async with asyncio.timeout(timeout):
        while True:
            msg = await ws.receive_json()
            if msg["type"] == kind and pred(msg):
                return msg


async def first(ws) -> tuple[dict, dict[tuple[int, int], dict]]:
    """The `world` message and the nine `plot` messages a viewer gets on connect."""
    world = await asyncio.wait_for(ws.receive_json(), 5)
    plots = [await asyncio.wait_for(ws.receive_json(), 5) for _ in range(9)]
    assert world["type"] == "world" and all(p["type"] == "plot" for p in plots)
    return world, {tuple(p["plot"]): p for p in plots}


async def until(cond, timeout: float = 5.0) -> Any:
    """Wait (real time) until `cond()` is truthy; returns its value."""
    async with asyncio.timeout(timeout):
        while not (value := cond()):
            await asyncio.sleep(0.02)
    return value


def present(w: XirangWorld, plot, key: str):
    rt = w.server.served.get(plot)
    return rt.presences.get(key) if rt is not None else None


async def claimed(w: XirangWorld, who: Participant, plot, *, served: bool = True) -> None:
    """`who` claims `plot` (next to the house's land), served by the fixture's plot server."""
    endpoint = w.server.endpoint if served else "ws://127.0.0.1:1/xirang"
    if served:
        w.server.host(who.hosting)
    await w.submit(who.land, "claim", plot=list(plot), endpoint=endpoint)
    await w.server.sync()


def png_url(w: int = 4, h: int = 4) -> str:
    def chunk(t: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data))

    raw = b"".join(b"\x00" + b"\xff" * (3 * w) for _ in range(h))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))  # fmt: skip
    return "data:image/png;base64," + base64.b64encode(png).decode()


async def started(env, tmp: Path, name: str) -> list[Perception]:
    got: list[Perception] = []
    d = tmp / f"state-{name}-{env.name}"
    d.mkdir()
    await env.start(EnvContext(mind=name, emit=got.append, clock=env.gateway.clock, state_dir=d))
    return got


# ---- the window [W-1] [X-8] [X-17] [X-27] ------------------------------------------------------------------------
@pytest.mark.spec("W-1")
async def test_a_viewer_gets_the_world_and_the_nine_plots(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            world, plots = await first(ws)
            assert world["you"] == {"key": x.w.owner.key, "name": OWNER}
            assert world["home"] == [0, 0] and world["focus"] == [0, 0] and world["watching"] is False
            assert world["time"]["iso"].endswith("+08:00")  # the house plot's UTC offset (480 minutes)
            assert list(plots) == [(i, j) for j in (-1, 0, 1) for i in (-1, 0, 1)]  # row by row, free ones too
            house = plots[HOUSE]
            assert house["status"] == "live" and house["readonly"] is False
            assert house["holder"] == {"key": x.w.owner.key, "name": OWNER}
            info = house["info"]
            assert info["title"] == "Sora's house" and "grants" not in info
            assert all("sig" not in el and el["attributed"] and el["author_name"] == OWNER for el in info["elements"])
            assert "computer" in house["states"] and house["version"] >= 1
            me = house["presences"][0]  # the house's minds first
            assert me == {"id": fingerprint(sora.key), "key": sora.key, "name": "天野空", "avatar": "char/sora",
                          "window": False, "mine": True, "agent": {"operator": x.w.owner.key, "operator_name": OWNER},
                          "zone": "desk", "area": "studio", "expression": "neutral", "status": "idle"}  # fmt: skip
            assert plots[MEADOW]["status"] == "live" and plots[MEADOW]["info"]["title"]
            assert all(plots[p] == {"type": "plot", "plot": list(p), "status": "free", "readonly": True}
                       for p in plots if p not in (HOUSE, MEADOW))  # fmt: skip
            # the owner's window opens in the house: a presence without a place [X-8]
            joined = await sora.inbox.wait_for(lambda m: m["t"] == "joined" and m["presence"]["key"] == x.w.owner.key)
            assert joined["presence"]["window"] is True and joined["presence"]["zone"] is None
            seen = await recv(ws, "joined")
            assert seen["agent"]["window"] is True and seen["agent"]["id"] == fingerprint(x.w.owner.key)
            # what minds do reaches the viewer
            await sora.client.move(HOUSE, zone="window")
            assert (await recv(ws, "move")) == {"type": "move", "plot": [0, 0], "agent": fingerprint(sora.key),
                                                "to": "window"}  # fmt: skip
            await sora.client.emote(HOUSE, expression="happy", gesture="wave")
            emote = await recv(ws, "emote")
            assert emote["expression"] == "happy" and emote["gesture"] == "wave"
            await sora.client.status(HOUSE, "thinking")
            assert (await recv(ws, "status"))["status"] == "thinking"
            await sora.client.look(HOUSE, x.w.owner.key)
            assert (await recv(ws, "look"))["target"] == fingerprint(x.w.owner.key)  # keys become browser ids
        async with aiohttp.ClientSession() as s:
            r = await s.get(x.url("/world/plot/0,0.json"))
            assert r.status == 200 and (await r.json())["title"] == "Sora's house"
            assert (await s.get(x.url("/world/plot/7,7.json"))).status == 404  # not in the window


async def test_the_window_closes_when_the_last_viewer_leaves(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk")
        owner = x.w.owner.key
        async with aiohttp.ClientSession() as s:
            a = await s.ws_connect(x.url(), origin=x.origin)
            b = await s.ws_connect(x.url(), origin=x.origin)
            await first(a)
            await until(lambda: present(x.w, HOUSE, owner) is not None)
            await b.close()
            await asyncio.sleep(0.2)
            assert present(x.w, HOUSE, owner) is not None  # another viewer still looks
            await a.close()
            left = await sora.inbox.wait_for(lambda m: m["t"] == "left" and m["key"] == owner)
            assert left["action"]["type"] == "leave"  # a signed leave: the owner closed the window
            assert x.gw._viewers_left_at is not None


@pytest.mark.spec("W-2")
@pytest.mark.spec("X-8")
async def test_owner_speech_is_signed_and_addressed(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk", aliases=("空",))
        yui, _ = await x.body("yui", "白石结衣", at="sofa", aliases=("小衣",))
        heard: list[str] = []
        x.gw.on_user_say.append(heard.append)
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: x.gw._present is not None)
            await ws.send_json({"type": "user_say", "text": "小铃，帮我看看这个"})
            said = await yui.inbox.wait_for("said")
            action = said["action"]
            assert action["key"] == x.w.owner.key and action["to"] == [yui.key]  # signed by the owner's viewer
            assert said["area"] is None  # a window is heard in the whole plot at once [W-6]
            echo = await recv(ws, "user_said")
            assert echo == {"type": "user_said", "text": "小铃，帮我看看这个", "from": OWNER, "plot": [0, 0]}
            assert heard == ["小铃，帮我看看这个"]
            await ws.send_json({"type": "user_say", "text": "大家好"})  # nobody named: the primary mind
            said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["action"]["text"] == "大家好")
            assert said["action"]["to"] == [sora.key]
            await recv(ws, "user_said", lambda m: m["text"] == "大家好")
            await sora.client.act("say", HOUSE, text="好的！", duration_ms=1800)
            say = await recv(ws, "say")
            assert say["agent"] == fingerprint(sora.key) and say["text"] == "好的！"  # not the owner's own lines
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            world, _ = await first(ws)
            talk = [(t["type"], t["text"]) for t in world["transcript"]]
            assert talk == [("user_said", "小铃，帮我看看这个"), ("user_said", "大家好"), ("say", "好的！")]
            assert world["transcript"][-1]["name"] == "天野空" and world["transcript"][-1]["plot"] == [0, 0]


@pytest.mark.spec("V-3")
async def test_only_the_gateways_own_audio_is_played(tmp_path):
    class Speech:
        available = True
        region = "test"

        async def synthesize(self, text, voice, style, degree=None, prosody=None):
            return b"\xff\xfb" + bytes(12000)  # about 2 s at 48 kbit/s

    async with window(tmp_path, speech=Speech()) as x:
        sora, mind = await x.body("sora", "天野空", at="desk")
        mind.voice = {"azure": "zh-CN-XiaoyiNeural"}  # (her environment's [voice])
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            assert await x.gw.speak_audio("sora", "你好", None) is None  # nobody listens yet
            await ws.send_json({"type": "audio_on", "enabled": True})
            await until(x.gw.audio_on)
            url, ms = await x.gw.speak_audio("sora", "你好", "cheerful")
            assert url.startswith("/audio/sora-") and url.endswith(".mp3") and ms > 0
            assert (await (await s.get(x.url(url))).read()).startswith(b"\xff\xfb")
            await sora.client.act("say", HOUSE, text="你好", duration_ms=1800, tone="cheerful",
                                  extra={"audio": "/audio/elsewhere.mp3"})  # fmt: skip
            say = await recv(ws, "say")
            assert "audio" not in say and say["tone"] == "cheerful" and say["area"] == "studio"
            await refill(x.w)
            await sora.client.act("say", HOUSE, text="你好", duration_ms=ms, extra={"audio": url})
            say = await recv(ws, "say", lambda m: "audio" in m)
            assert say["audio"] == url and say["duration_ms"] == ms


@pytest.mark.spec("V-1")
async def test_voice_goes_to_the_addressed_minds_voice_module_and_is_said_once(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk", aliases=("空",))
        voice = VoiceEnv(x.gw, "sora")
        got = await started(voice, tmp_path, "sora")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: x.gw._present is not None)
            assert voice.observe() is None  # no audio on
            await x.gw.dispatch_utterance("未来，你听得到吗")
            assert [p.payload["text"] for p in got if p.stream == "utterance"] == ["未来，你听得到吗"]
            assert got[0].payload["sender_name"] == OWNER
            said = await sora.inbox.wait_for("said")
            assert said["extra"] == {"via": "voice"} and said["action"]["to"] == [sora.key]  # heard once [V-1]
            heard = await recv(ws, "heard")
            assert heard == {"type": "heard", "text": "未来，你听得到吗", "from": OWNER, "plot": [0, 0],
                             "to": [fingerprint(sora.key)]}  # fmt: skip
            await ws.send_json({"type": "voice", "text": "空", "final": True})  # segments said in one go
            await ws.send_json({"type": "voice", "text": "再说一遍", "final": True})
            await until(lambda: x.gw._ear is not None and len(x.gw._ear) == 2)
            x.gw._ear.flush()
            assert (await recv(ws, "heard"))["text"] == "未来，再说一遍"
            await until(lambda: len([p for p in got if p.stream == "utterance"]) == 2)
            await voice.stop()
            await refill(x.w)
            await x.gw.dispatch_utterance("还在吗")  # no voice module: still heard, as speech in the plot
            said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["action"]["text"] == "还在吗")
            assert "extra" not in said


# ---- focus [X-18] [X-19] -------------------------------------------------------------------------------------
async def test_focus_moves_the_window_and_the_owners_presence(tmp_path):
    async with window(tmp_path) as x:
        owner = x.w.owner.key
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: present(x.w, HOUSE, owner) is not None)
            await ws.send_json({"type": "focus", "plot": [1, 0]})
            world = await recv(ws, "world")
            assert world["focus"] == [1, 0]
            gone = [await recv(ws, "unplot") for _ in range(3)]
            assert sorted(tuple(m["plot"]) for m in gone) == [(-1, -1), (-1, 0), (-1, 1)]
            plots = [await recv(ws, "plot") for _ in range(9)]
            assert [tuple(m["plot"]) for m in plots] == [(i, j) for j in (-1, 0, 1) for i in (0, 1, 2)]
            assert world["time"]["iso"].endswith("+08:00")
            p = present(x.w, MEADOW, owner)
            assert p is not None and p.window and present(x.w, HOUSE, owner) is None  # the estate moved it [X-18]
            assert x.gw.focus == MEADOW and sorted(x.gw._views) == sorted(x.gw.window())
            await ws.send_json({"type": "focus", "plot": "no"})
            assert "plot" in (await recv(ws, "error"))["error"]


async def test_a_refused_focus_keeps_the_window_where_it_is(tmp_path):
    async with window(tmp_path) as x:
        owner = x.w.owner.key
        stranger, other = participant("stranger"), participant("other")
        await claimed(x.w, stranger, (-1, 0))
        await claimed(x.w, other, (0, 1))
        strange = await x.w.connect(stranger, signer=stranger.scoped("action", "session"))
        await build(strange, (-1, 0), {"op": "ban", "key": owner})
        await x.w.submit(x.w.owner.steward, "suspend", target={"plot": [0, 1]}, reason="spam")
        await x.w.server.sync()
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
            assert plots[(0, 1)] == {"type": "plot", "plot": [0, 1], "status": "unreachable", "readonly": True}
            assert plots[(-1, 0)]["status"] == "live" and plots[(-1, 0)]["holder"] == {"key": stranger.key}
            await until(lambda: present(x.w, HOUSE, owner) is not None)
            await ws.send_json({"type": "focus", "plot": [-1, 0]})
            assert "banned" in (await recv(ws, "error"))["error"]
            await ws.send_json({"type": "focus", "plot": [0, 1]})
            assert "suspended" in (await recv(ws, "error"))["error"]
            assert x.gw.focus == HOUSE and present(x.w, HOUSE, owner) is not None


@pytest.mark.spec("X-19")
async def test_on_someone_elses_plot_the_owner_stands_beside_the_primary_mind(tmp_path):
    async with window(tmp_path) as x:
        owner, stranger = x.w.owner.key, participant("stranger")
        await claimed(x.w, stranger, (-1, 0))
        sora, _ = await x.body("sora", "天野空", plot=(-1, 0), at="east_gate")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: present(x.w, HOUSE, owner) is not None)
            await ws.send_json({"type": "focus", "plot": [-1, 0]})
            await recv(ws, "world", lambda m: m["focus"] == [-1, 0])
            await until(lambda: getattr(present(x.w, (-1, 0), owner), "zone", None) == "east_gate")
            p = present(x.w, (-1, 0), owner)
            assert not p.window and p.avatar is None  # an ordinary guest, drawn as a generic figure
            await ws.send_json({"type": "user_say", "text": "这里真安静"})
            said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == owner)
            assert said["area"] == p.area and said["action"]["to"] == [sora.key]


async def test_the_window_follows_the_primary_mind_out_of_it(tmp_path):
    async with window(tmp_path) as x:
        sora = x.mind("sora", "天野空", plot=HOUSE, zone="desk")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await x.gw._check_follow()
            sora.plot = (1, 0)  # still in the window: the browser follows her itself
            await x.gw._check_follow()
            assert x.gw.focus == HOUSE
            sora.plot = (3, 0)
            await x.gw._check_follow()
            assert x.gw.focus == (3, 0) and (await recv(ws, "world"))["focus"] == [3, 0]
            assert await x.gw.set_focus(HOUSE) is None  # the owner looks home again, she walks on far away
            sora.plot = (4, 0)
            await x.gw._check_follow()
            assert x.gw.focus == HOUSE


async def test_the_window_follows_the_primary_mind_while_another_stays(tmp_path):
    async with window(tmp_path) as x:
        sora = x.mind("sora", "天野空", plot=HOUSE, zone="desk")
        x.mind("yui", "白石结衣", plot=HOUSE, zone="sofa")  # stays home: the first of the house's minds there now
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await x.gw._check_follow()
            sora.plot = None  # on her way
            await x.gw._check_follow()
            sora.plot = (3, 0)
            await x.gw._check_follow()
            assert x.gw.focus == (3, 0) and (await recv(ws, "world"))["focus"] == [3, 0]
            assert x.gw.main_mind() == "sora"


# ---- plots that cannot be had, the denylist, signatures [X-17] [X-27] [X-31] [X-39] -----------------------------
@pytest.mark.spec("X-13")
async def test_unreachable_and_ruined_plots_are_shown_read_only(tmp_path):
    async with window(tmp_path) as x:
        stranger = participant("stranger")
        await claimed(x.w, stranger, (0, 1))
        await claimed(x.w, stranger, (-1, 0))
        await x.w.node.probe_once()  # the node keeps the snapshots it probed
        released = await x.w.server.put_snapshot((-1, 0))
        await x.w.submit(stranger.land, "release", plot=[-1, 0], snapshot=released)
        x.w.server.unhost(stranger.key)
        await x.w.server.sync()
        await x.gw.refresh()
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
        ruin, gone = plots[(-1, 0)], plots[(0, 1)]
        assert ruin["status"] == "ruin" and ruin["readonly"] and ruin["holder"] == {"key": stranger.key}
        assert ruin["info"]["plot"] == [-1, 0] and "presences" not in ruin
        assert gone["status"] == "unreachable" and gone["readonly"] and gone["info"]["plot"] == [0, 1]
        assert x.gw.time_info()["iso"].endswith("+08:00")


@pytest.mark.spec("X-13")
async def test_a_ruin_is_shown_from_the_snapshot_it_keeps_whoever_signed_it(tmp_path):
    """A ruin whose kept snapshot is an earlier holder's: the stranger who claimed the open ruin never served it,
    so it lapsed keeping the snapshot it inherited."""
    async with window(tmp_path, params={"probe_s": 60, "lapse_s": 600, "grace_s": 600}) as x:
        first_holder, second = participant("first"), participant("second")
        await claimed(x.w, first_holder, (0, 1))
        released = await x.w.server.put_snapshot((0, 1))
        await x.w.submit(first_holder.land, "release", plot=[0, 1], snapshot=released)
        x.w.server.unhost(first_holder.key)
        await x.w.submit(second.land, "claim", plot=[0, 1], endpoint="ws://127.0.0.1:1/xirang")  # never served
        for _ in range(12):
            await x.w.clock.advance(60)
            await x.w.node.probe_once()
            if x.w.node.state.plots[(0, 1)].status == "ruin":
                break
        await x.w.registry.until_height(x.w.node.state.height, 5)
        entry = x.w.registry.state.plots[(0, 1)]
        assert (entry.status, entry.holder, entry.snapshot) == ("ruin", second.key, released)
        await x.gw.refresh()
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
        ruin = plots[(0, 1)]
        assert ruin["status"] == "ruin" and ruin["readonly"] and ruin["holder"] == {"key": second.key}
        assert ruin["info"]["plot"] == [0, 1] and ruin["info"]["holder"] == first_holder.key
        x.gw._reapply(x.gw._views[(0, 1)])  # (and again when the vocabulary or the denylist changes)
        assert x.gw._views[(0, 1)].info is not None


@pytest.mark.spec("X-39")
async def test_the_denylist_is_followed(tmp_path):
    async with window(tmp_path) as x:
        stranger = participant("stranger")
        owner_session = await x.w.connect(x.w.owner, signer=x.w.owner.scoped("action", "session"))
        gift = await element(stranger, "gift", "std/box@1", [60, 0.5, 60], "meadow")
        await build(owner_session, MEADOW, {"op": "place", "element": gift})
        await until(lambda: "gift" in {el["id"] for el in x.gw._views[MEADOW].info["elements"]})
        visitor = await entered(x.w, stranger, HOUSE, at="east_gate", name="陌生人")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
            assert any(el["id"] == "gift" and el["attributed"] for el in plots[MEADOW]["info"]["elements"])
            assert stranger.key in [p["key"] for p in plots[HOUSE]["presences"]]
            assert "author_name" not in next(el for el in plots[MEADOW]["info"]["elements"] if el["id"] == "gift")
            # the window filters by itself, whatever a plot server sends
            v = x.gw._views[MEADOW]
            x.gw._denied = Denied(authors=frozenset({stranger.key}), keys=frozenset({stranger.key}))
            x.gw._reapply(v)
            assert "gift" not in {el["id"] for el in x.gw._shown(v)["elements"]}
            assert stranger.key not in [p["key"] for p in x.gw._agents(x.gw._views[HOUSE])]
            await refill(x.w)
            await visitor.client.act("say", HOUSE, text="喂", duration_ms=1800)
            await visitor.inbox.wait_for("said")
            with pytest.raises(TimeoutError):
                await recv(ws, "say", timeout=0.5)  # the denylisted visitor's line is not passed on
            assert not any(t["text"] == "喂" for t in x.gw.transcript)
            await x.w.publish_denylist(2, plots=[list(MEADOW)], keys=[stranger.key])
            hidden = await recv(ws, "plot", lambda m: m["plot"] == [1, 0])
            assert hidden == {"type": "plot", "plot": [1, 0], "status": "unreachable", "readonly": True}
            await ws.send_json({"type": "focus", "plot": [1, 0]})
            assert "denylisted" in (await recv(ws, "error"))["error"]


@pytest.mark.spec("X-27")
async def test_elements_say_whether_their_signature_verified(tmp_path):
    async with window(tmp_path) as x:
        owner_session = await x.w.connect(x.w.owner, signer=x.w.owner.scoped("action", "session"))
        box = await element(x.w.owner, "claimed", "std/box@1", [60, 0.5, 60], "meadow")
        forged = {**box, "author": x.w.minds["sora"].key}  # presented as someone else's design
        await build(owner_session, MEADOW, {"op": "place", "element": forged})
        await until(lambda: "claimed" in {el["id"] for el in x.gw._views[MEADOW].info["elements"]})
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
            el = next(e for e in plots[MEADOW]["info"]["elements"] if e["id"] == "claimed")
            assert el["attributed"] is False and "author_name" not in el and el["author"] == x.w.minds["sora"].key
            assert sum(not e["attributed"] for e in plots[MEADOW]["info"]["elements"]) == 1


@pytest.mark.spec("X-17")
async def test_a_snapshot_that_does_not_verify_is_not_shown(tmp_path):
    async with window(tmp_path) as x:
        v = x.gw._views[MEADOW]
        title = v.info["title"]
        forged = {**v.snap, "info": {**v.snap["info"], "title": "Not yours"}}
        x.gw._take_snapshot(None, v, forged, [])
        assert v.info["title"] == title and v.source is None  # unreachable until a good one comes
        await x.gw.refresh()
        assert x.gw._views[MEADOW].source == "server" and x.gw._views[MEADOW].info["title"] == title


@pytest.mark.spec("X-30")
@pytest.mark.spec("X-31")
async def test_asset_packages_are_proxied_from_the_plot_server(tmp_path):
    async with window(tmp_path) as x:
        owner_session = await x.w.connect(x.w.owner, signer=x.w.owner.scoped("action", "session", "asset"))
        model = glb()
        manifest = await assets.sign_manifest(
            x.w.owner.scoped("asset"), [assets.file_entry("lamp.glb", "model/gltf-binary", model)], "CC0"
        )
        pid = assets.package_id(manifest)
        await owner_session.client.upload(pid, manifest, {"lamp.glb": model}, plot=MEADOW)
        await refill(x.w)
        lamp = await plotinfo.sign_element(x.w.owner.scoped("element"), {
            "id": "lamp", "kind": "std/box@1", "pos": [50, 0.5, 50], "yaw": 0, "params": {}, "area": "meadow",
            "asset": {"package": pid, "path": "lamp.glb"}})  # fmt: skip
        await build(owner_session, MEADOW, {"op": "asset", "manifest": manifest}, {"op": "place", "element": lamp})
        await until(lambda: any(m.get("files") for m in (x.gw._views[MEADOW].info or {}).get("assets", [])))
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(x.url(), origin=x.origin) as ws:
                _, plots = await first(ws)
            (shown,) = plots[MEADOW]["info"]["assets"]
            assert shown["package"] == pid and "sig" not in shown
            r = await s.get(x.url(f"/assets/1,0/{pid}/lamp.glb"))
            assert r.status == 200 and await r.read() == model
            assert r.headers["Content-Type"] == "model/gltf-binary" and "immutable" in r.headers["Cache-Control"]
            assert (await s.get(x.url(f"/assets/1,0/{pid}/other.glb"))).status == 404
            assert (await s.get(x.url(f"/assets/5,5/{pid}/lamp.glb"))).status == 404  # not in the window
            foreign = {"Origin": "https://x.example"}
            assert (await s.get(x.url(f"/assets/1,0/{pid}/lamp.glb"), headers=foreign)).status == 403
            await x.w.publish_denylist(2, assets=[pid])
            await until(lambda: not (x.gw._views[MEADOW].info or {}).get("assets"))
            assert (await s.get(x.url(f"/assets/1,0/{pid}/lamp.glb"))).status == 404


# ---- arrival, vision [W-9] [V-2] ---------------------------------------------------------------------------------
@pytest.mark.spec("W-9")
async def test_arrival_greets_the_primary_mind_once_per_absence(tmp_path, monkeypatch):
    async with window(tmp_path) as x:
        monkeypatch.setattr(x.gw, "is_night", lambda: False)
        sora = x.mind("sora", "天野空")
        yui = x.mind("yui", "白石结衣")

        async def visit() -> None:
            async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
                await first(ws)
            await until(lambda: not x.gw._viewers)

        await visit()
        assert sora.arrivals == [(OWNER, None)] and not yui.arrivals  # only the primary mind is woken
        await visit()  # back right away: not an arrival
        assert len(sora.arrivals) == 1
        await x.w.clock.advance(1300)
        await visit()
        assert len(sora.arrivals) == 2 and 1290 < sora.arrivals[-1][1] < 1310
        monkeypatch.setattr(x.gw, "is_night", lambda: True)
        await x.w.clock.advance(1300)
        await visit()  # at night: no waking greeting
        assert len(sora.arrivals) == 2


@pytest.mark.spec("V-2")
async def test_glances_and_continuous_observation(tmp_path):
    async with window(tmp_path) as x:
        x.mind("sora", "天野空")
        glance, watch = GlanceEnv(x.gw, "sora"), WatchEnv(x.gw, "sora")
        seen = await started(glance, tmp_path, "sora")
        frames = await started(watch, tmp_path, "sora")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await ws.send_json({"type": "glance", "source": "screen", "image": png_url()})
            await until(lambda: seen)
            assert seen[0].stream == "image" and "their screen" in seen[0].payload["text"]
            await ws.send_json({"type": "glance", "source": "camera", "image": png_url()})
            assert "delivered" in (await recv(ws, "error"))["error"]  # too soon after the last one
            await ws.send_json({"type": "watch_frame", "image": png_url()})
            await ws.send_json({"type": "watch", "enabled": True})
            assert (await recv(ws, "watching"))["enabled"] is True and watch.observe()
            await ws.send_json({"type": "watch_frame", "source": "camera", "image": png_url()})
            await until(lambda: frames)
            await ws.send_json({"type": "watch_frame", "source": "camera", "image": png_url()})
            await asyncio.sleep(0.1)
            assert len(frames) == 1  # rate limited on the clock
            await x.w.clock.advance(4)
            await ws.send_json({"type": "watch_frame", "source": "camera", "image": png_url()})
            await until(lambda: len(frames) == 2)
        await until(lambda: not x.gw.watching)  # observation ends with the page that started it


# ---- the guard [W-10] ---------------------------------------------------------------------------------------------
@pytest.mark.spec("W-10")
async def test_cross_origin_viewers_are_refused(tmp_path):
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await s.ws_connect(x.url(), headers={"Origin": "https://evil.example"})
        assert (await s.get(x.url("/voice/config"), headers={"Origin": "https://evil.example"})).status == 403
        ok = await s.ws_connect(x.url(), headers={"Origin": f"http://127.0.0.1:{x.gw.port}"})
        assert (await ok.receive_json())["type"] == "world"
        await ok.close()
        r = await s.get(x.url("/world/plot/0,0.json"), headers={"Host": f"evil.example:{x.gw.port}"})
        assert r.status == 403  # no DNS rebinding
        r = await s.get(x.url("/world/plot/0,0.json"), headers={"Host": f"localhost:{x.gw.port + 1}"})
        assert r.status == 200  # a forwarded port on localhost is fine
        for path in ("/", "/world/plot/0,0.json", "/nothing-here"):  # no other site frames the window's pages
            r = await s.get(x.url(path))
            assert r.headers["X-Frame-Options"] == "DENY"
            assert r.headers["Content-Security-Policy"] == "frame-ancestors 'none'"


@pytest.mark.spec("W-10")
async def test_a_token_is_required_beyond_localhost(tmp_path):
    async with window(tmp_path, host="127.0.0.2") as x:
        assert x.gw.access_token
        base = f"http://127.0.0.2:{x.gw.port}"
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:  # like a browser
            assert (await s.get(base + "/")).status == 403
            with pytest.raises(aiohttp.WSServerHandshakeError):
                await s.ws_connect(base + "/ws", origin=base)  # a browser on the page, without the token
            r = await s.get(base + f"/?token={x.gw.access_token}")
            assert r.status == 200
            ws = await s.ws_connect(base + "/ws", origin=base)  # the cookie set by the first page load is enough now
            assert (await ws.receive_json())["type"] == "world"
            await ws.close()


@pytest.mark.spec("W-10")
async def test_phone_access_through_a_local_https_proxy(tmp_path):
    name = "example-host.example.ts.net"
    async with window(tmp_path, allowed_hosts=(name,)) as x:
        token = x.gw.access_token
        assert token  # a proxy name means a token
        base = x.url("/world/plot/0,0.json")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
            assert (await s.get(base)).status == 200  # plain localhost (an SSH tunnel) needs no token
            assert (await s.get(base, headers={"Host": name})).status == 403
            r = await s.get(base + f"?token={token}", headers={"Host": name, "X-Forwarded-Proto": "https"})
            assert r.status == 200
            cookie = r.headers.get("Set-Cookie", "")
            assert "mindform_token=" in cookie and "Secure" in cookie and "HttpOnly" in cookie
            assert (await s.get(base, headers={"Host": "evil.example"})).status == 403
            bad = await s.get(base + f"?token={token}", headers={"Host": name, "Origin": "https://evil.example"})
            assert bad.status == 403
        async with aiohttp.ClientSession() as s2:
            assert (await s2.get(base, headers={"X-Forwarded-Host": name})).status == 403  # believed from loopback
            ws = await s2.ws_connect(x.url(f"/ws?token={token}"), headers={
                "Host": name, "Origin": f"https://{name}", "X-Forwarded-Proto": "https"})  # fmt: skip
            assert (await ws.receive_json())["type"] == "world"
            await ws.close()


async def test_models_are_served_safely(tmp_path):
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        x.gw.models_dir.mkdir()
        (x.gw.models_dir / "sora.vrm").write_bytes(b"VRM")
        secret = tmp_path / "secret.vrm"
        secret.write_bytes(b"SECRET")
        (x.gw.models_dir / "evil.vrm").symlink_to(secret)
        assert (await (await s.get(x.url("/models/index.json"))).json())["models"] == ["evil.vrm", "sora.vrm"]
        assert await (await s.get(x.url("/models/sora.vrm"))).read() == b"VRM"
        assert (await s.get(x.url("/models/evil.vrm"))).status == 404
        assert (await s.get(x.url("/voice/config"))).status == 200
        assert (await s.get(x.url("/audio/nothing.mp3"))).status == 404


# ---- bounds -------------------------------------------------------------------------------------------------------
async def test_what_is_forwarded_is_bounded(tmp_path):
    async with window(tmp_path) as x:
        v = x.gw._views[MEADOW]
        crowd = [participant(f"p{i}") for i in range(MAX_PRESENCES + 30)]
        for p in crowd:
            v.presences[p.key] = {"key": p.key, "name": p.name, "zone": "center", "area": "meadow"}
        assert len(x.gw._agents(v)) == MAX_PRESENCES
        late = participant("late")
        x.gw._on_joined(v, {"t": "joined", "plot": [1, 0], "presence": {"key": late.key, "name": "late"}})
        assert late.key not in v.presences  # beyond the bound: not remembered, not forwarded
        v.states = {f"s{i}": {"text": "x" * 4000} for i in range(3000)}  # far more than a frame
        frame = x.gw._plot_frame(v)
        assert len(frame.encode()) <= MAX_FRAME and '"states"' not in frame and '"info"' in frame


async def test_a_plot_server_going_away_makes_its_plots_unreachable(tmp_path):
    async with window(tmp_path) as x:
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await x.w.node.probe_once()
            await x.w.server.stop()
            gone = await recv(ws, "plot", lambda m: m["plot"] == [0, 0] and m["status"] == "unreachable")
            assert gone["readonly"] and gone["info"]["title"] == "Sora's house"  # the node's probed snapshot
            assert x.gw._present is None


# ---- review (M7 wave 3a) ----------------------------------------------------------------------------------------
async def test_large_asset_files_are_proxied_whole(tmp_path):
    async with window(tmp_path) as x:
        owner_session = await x.w.connect(x.w.owner, signer=x.w.owner.scoped("action", "session", "asset"))
        size = 1536 * 1024  # far more than one read of the socket
        model = glb({"asset": {"version": "2.0"}, "buffers": [{"byteLength": size}]}, b"\x07" * size)
        manifest = await assets.sign_manifest(
            x.w.owner.scoped("asset"), [assets.file_entry("big.glb", "model/gltf-binary", model)], "CC0"
        )
        pid = assets.package_id(manifest)
        await owner_session.client.upload(pid, manifest, {"big.glb": model}, plot=MEADOW)
        await refill(x.w)
        await build(owner_session, MEADOW, {"op": "asset", "manifest": manifest})
        await until(lambda: any(m.get("files") for m in (x.gw._views[MEADOW].info or {}).get("assets", [])))
        async with aiohttp.ClientSession() as s:
            r = await s.get(x.url(f"/assets/1,0/{pid}/big.glb"))
            assert r.status == 200 and await r.read() == model


@pytest.mark.spec("X-39")
async def test_a_hidden_plot_says_nothing_to_the_browser(tmp_path):
    async with window(tmp_path) as x:
        stranger = participant("stranger")
        visitor = await entered(x.w, stranger, MEADOW, name="visitor")
        owner_session = await x.w.connect(x.w.owner, signer=x.w.owner.scoped("action", "session"))
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            # the window's own denylist (a server that does not follow it keeps serving and pushing the plot)
            x.gw._denied = Denied(plots=frozenset({MEADOW}))
            await x.gw.refresh()
            assert (await recv(ws, "plot", lambda m: m["plot"] == [1, 0]))["status"] == "unreachable"
            box = await element(x.w.owner, "crate", "std/box@1", [70, 0.5, 70], "meadow")
            await build(owner_session, MEADOW, {"op": "place", "element": box})  # pushes a fresh snapshot
            await refill(x.w)
            await visitor.client.act("say", MEADOW, text="看不见我", duration_ms=1800)
            await visitor.inbox.wait_for("said")
            with pytest.raises(TimeoutError):
                await recv(ws, "say", timeout=0.5)
            assert not any(t["text"] == "看不见我" for t in x.gw.transcript)
            assert x.gw._views[MEADOW].info is None
            client = x.gw._endpoints[x.w.server.endpoint].client
            assert client is not None and MEADOW not in client.watching  # no longer subscribed


@pytest.mark.spec("V-1")
async def test_voice_reaches_the_mind_the_line_is_addressed_to(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk")
        x.mind("yui", "白石结衣", plot=(5, 5))  # named, but far away
        heard = {n: await started(VoiceEnv(x.gw, n), tmp_path, n) for n in ("sora", "yui")}
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: x.gw._present is not None)
            await x.gw.dispatch_utterance("白石结衣，回家吧")
            said = await sora.inbox.wait_for("said")
            # nobody here is named, so the line is said to the primary mind, marked as voice: she ignores the say,
            # so the voice must reach her too (and Yui, who was named)
            assert said["action"]["to"] == [sora.key] and said["extra"] == {"via": "voice"}
            assert [p.payload["text"] for p in heard["sora"]] == ["白石结衣，回家吧"]
            assert [p.payload["text"] for p in heard["yui"]] == ["白石结衣，回家吧"]


@pytest.mark.spec("V-3")
async def test_speech_is_synthesized_only_for_plots_the_window_shows(tmp_path):
    calls: list[str] = []

    class Speech:
        available = True
        region = "test"

        async def synthesize(self, text, voice, style, degree=None, prosody=None):
            calls.append(text)
            return b"\xff\xfb" + bytes(12000)

    async with window(tmp_path, speech=Speech()) as x:
        sora = x.mind("sora", "天野空", plot=(5, 5))
        sora.voice = {"azure": "zh-CN-XiaoyiNeural"}
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await ws.send_json({"type": "audio_on", "enabled": True})
            await until(x.gw.audio_on)
            assert await x.gw.speak_audio("sora", "远处的话", None) is None and calls == []
            sora.plot = MEADOW
            assert await x.gw.speak_audio("sora", "近处的话", None) is not None and calls == ["近处的话"]


async def test_a_hot_plugged_successor_keeps_its_place(tmp_path):
    async with window(tmp_path) as x:
        x.mind("sora", "天野空")
        (tmp_path / "old").mkdir()
        (tmp_path / "new").mkdir()
        for cls, table in ((VoiceEnv, x.gw.voices), (GlanceEnv, x.gw.eyes), (WatchEnv, x.gw.watchers)):
            old, new = cls(x.gw, "sora"), cls(x.gw, "sora")
            await started(old, tmp_path / "old", "sora")
            await started(new, tmp_path / "new", "sora")
            await old.stop()  # hot-plug starts the replacement first, then stops the old member
            assert table["sora"] is new
            await new.stop()
            assert "sora" not in table


async def test_look_alike_names_are_marked(tmp_path):
    async with window(tmp_path) as x:
        await x.body("sora", "天野空", at="desk", aliases=("空",))
        fake = participant("fake sora")
        await entered(x.w, fake, HOUSE, at="east_gate", name="天野空", avatar="char/sora")
        other = participant("guest")
        await entered(x.w, other, HOUSE, at="east_gate", name="小明")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
            names = {p["key"]: p for p in plots[HOUSE]["presences"]}
            assert names[x.w.minds["sora"].key]["name"] == "天野空" and names[x.w.minds["sora"].key]["mine"]
            assert names[fake.key]["name"] == f"天野空 · {fingerprint(fake.key)[:8]}" and not names[fake.key]["mine"]
            assert names[other.key]["name"] == "小明"


async def test_servers_the_window_left_are_forgotten(tmp_path):
    async with window(tmp_path) as x:
        await claimed(x.w, participant("stranger"), (0, 1), served=False)  # its server never answers
        await x.gw.refresh()
        assert "ws://127.0.0.1:1/xirang" in x.gw._endpoints
        assert await x.gw.set_focus((40, 40)) is None  # far away: free land only
        assert x.gw._endpoints == {} and not set(x.gw._fetched_at) - set(x.gw._views)
        assert await x.gw.set_focus(HOUSE) is None
        assert x.gw._views[HOUSE].status == "live"


# ---- decisions on the wave-3a reviews (M7 wave 3b) ---------------------------------------------------------------
@pytest.mark.spec("W-2")
async def test_a_visitor_named_in_the_line_does_not_take_it_from_the_primary_mind(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk")
        guest = await entered(x.w, participant("guest"), HOUSE, at="east_gate", name="大家")  # a common word
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: x.gw._present is not None)
            await ws.send_json({"type": "user_say", "text": "大家好"})  # names the visitor, none of the house's minds
            said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["action"]["text"] == "大家好")
            assert set(said["action"]["to"]) == {sora.key, guest.key}  # the primary mind is still addressed
            yui, _ = await x.body("yui", "白石结衣", at="sofa", aliases=("小衣",))
            await until(lambda: yui.key in x.gw._views[HOUSE].presences)
            await ws.send_json({"type": "user_say", "text": "小铃，大家都在等你"})  # a house mind is named
            said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["action"]["text"].startswith("小衣"))
            assert set(said["action"]["to"]) == {yui.key, guest.key}  # then the line is for who it names


@pytest.mark.spec("W-10")
async def test_only_a_browser_opens_the_owners_window(tmp_path):
    async with window(tmp_path) as x:
        sora = x.mind("sora", "天野空")
        async with aiohttp.ClientSession() as s:
            with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
                await s.ws_connect(x.url())  # same host, no Origin: not a browser
            assert refused.value.status == 403
        # a plot client (a mind's, the prober's) dialling an endpoint someone pointed at the owner's window
        dialer = PlotClient(x.url().replace("http://", "ws://"), signer=x.w.minds["yui"].world, world=x.w.world,
                            name="白石结衣", clock=x.w.clock)  # fmt: skip
        with pytest.raises(PlotRefused):
            await dialer.connect()
        await asyncio.sleep(0.1)
        assert not x.gw._viewers and x.gw._viewers_left_at is None and sora.arrivals == []  # no window, no greeting
        assert present(x.w, HOUSE, x.w.owner.key) is None
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:  # the page itself
            await first(ws)
            await until(lambda: present(x.w, HOUSE, x.w.owner.key) is not None)


# ---- decisions on the final review (M7 wave 5) -------------------------------------------------------------------
async def test_a_neighbour_server_that_never_answers_holds_up_nothing(tmp_path, monkeypatch):
    """The window talks to other plot servers outside its lock, with a short timeout: a neighbour whose server
    completes the handshake and then never answers delays neither the owner's speech nor a change of focus."""
    from tests.xirang.test_plotclient import fake_server

    monkeypatch.setattr(gateway_module, "PEER_TIMEOUT_S", 3.0)

    async def silent(ws, auth):
        async for _ in ws:  # every request goes unanswered
            pass

    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk")
        async with fake_server(silent, world=x.w.world) as url:
            stranger = participant("stranger")
            await x.w.submit(stranger.land, "claim", plot=[0, 1], endpoint=url)  # next to the house
            async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
                await first(ws)
                await until(lambda: x.gw._present is not None)
                refreshing = asyncio.create_task(x.gw.refresh())
                await until(lambda: (0, 1) in x.gw._subscribing)  # waiting for the silent server
                await asyncio.wait_for(x.gw.user_say("未来，在吗"), 1)  # not after the refresh gives up
                said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["action"]["text"] == "未来，在吗")
                assert said["action"]["key"] == x.w.owner.key
                focusing = asyncio.create_task(x.gw.set_focus(MEADOW))
                await until(lambda: x.gw.focus == MEADOW, 1)  # at once, not after the refresh
                # its own look at the silent neighbour (still in the window) is given up after the short timeout
                assert await asyncio.wait_for(focusing, 6) is None
                await asyncio.wait_for(refreshing, 6)
                assert x.gw._endpoints[x.w.server.endpoint].client.seen is x.gw._seen  # one replay memory [X-20]


async def test_neighbours_snapshots_are_taken_seldom(tmp_path):
    """Verifying a snapshot runs on the house's one event loop: the focus plot's new snapshots are taken soon, a
    neighbour's at most every NEIGHBOUR_FETCH_EVERY_S."""
    async with window(tmp_path) as x:
        owner = await x.w.connect(x.w.owner, signer=x.w.owner.scoped("action", "session"))

        def ids(plot) -> set[str]:
            return {el["id"] for el in (x.gw._views[plot].info or {}).get("elements", [])}

        async def place(plot, eid: str, area: str, pos) -> None:
            await build(owner, plot, {"op": "place", "element": await element(x.w.owner, eid, "std/box@1", pos, area)})
            await x.w.server.flush()  # signed now: a `version` push

        await place(MEADOW, "first", "meadow", [60, 0.5, 60])
        await until(lambda: "first" in ids(MEADOW))  # never fetched before: at once
        await place(MEADOW, "second", "meadow", [62, 0.5, 60])
        await place(HOUSE, "third", "grounds", [10, 0.5, 10])
        await x.w.clock.advance(gateway_module.FETCH_EVERY_S + 1)
        await until(lambda: "third" in ids(HOUSE))  # the focus plot
        await asyncio.sleep(0.2)
        assert "second" not in ids(MEADOW)
        await x.w.clock.advance(gateway_module.NEIGHBOUR_FETCH_EVERY_S)
        await until(lambda: "second" in ids(MEADOW))


@pytest.mark.spec("V-5")
async def test_hands_free_talk_to_nobody_stays_with_the_owner_when_others_could_hear_it(tmp_path):
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk", aliases=("空",))
        guest = await entered(x.w, participant("guest"), HOUSE, at="east_gate")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await until(lambda: x.gw._present is not None and guest.key in x.gw._views[HOUSE].presences)
            await x.gw.dispatch_utterance("喂，妈，我晚点回去", hands_free=True)  # a phone call: for nobody
            assert (await recv(ws, "heard"))["text"] == "喂，妈，我晚点回去"  # the owner's own transcript has it
            assert await guest.inbox.nothing(lambda m: m["t"] == "said" and m["key"] == x.w.owner.key)
            await x.gw.dispatch_utterance("未来，你听得到吗", hands_free=True)  # called by name: said
            said = await guest.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == x.w.owner.key)
            assert said["action"]["to"] == [sora.key]
            await guest.client.leave(HOUSE)
            await until(lambda: guest.key not in x.gw._views[HOUSE].presences)
            await x.w.clock.advance(100)  # the conversation with her is over
            await x.gw.dispatch_utterance("今天好累啊", hands_free=True)  # only the house hears it: said, overheard
            said = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["action"]["text"] == "今天好累啊")
            assert said["action"]["to"] == []


@pytest.mark.spec("X-19")
@pytest.mark.spec("X-18")
async def test_moving_inside_an_estate_is_told_as_entering_first_then_leaving(tmp_path):
    """Both plots on one server (the house's): the viewer hears her `joined` in the new plot before the old plot's
    `left`, as for a move between servers, so the browser follows her (an existing character walking on)."""
    async with window(tmp_path) as x:
        sora, _ = await x.body("sora", "天野空", at="desk")
        fp = fingerprint(sora.key)
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await sora.client.enter(MEADOW, at="west_gate")
            order = []
            async with asyncio.timeout(5):
                while len(order) < 2:
                    msg = await ws.receive_json()
                    agent = msg.get("agent")
                    who = agent.get("id") if isinstance(agent, dict) else agent
                    if msg["type"] in ("joined", "left") and who == fp:
                        order.append((msg["type"], msg["plot"]))
            assert order == [("joined", [1, 0]), ("left", [0, 0])]
        assert present(x.w, HOUSE, sora.key) is None and present(x.w, MEADOW, sora.key) is not None


async def test_free_land_keeps_the_time_of_the_plot_looked_at_before(tmp_path):
    async with window(tmp_path) as x:
        assert x.gw.time_info()["iso"].endswith("+08:00")  # the house's plot
        assert await x.gw.set_focus((1, 1)) is None  # free land: no UTC offset of its own
        assert x.gw.time_info()["iso"].endswith("+08:00")  # not the server's zone: the house next door stays lit
