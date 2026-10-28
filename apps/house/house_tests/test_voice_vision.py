"""Voice and vision through the owner's window (M7: the Gateway takes over the M6 studio's viewer half): [V-1]..[V-3]
with the voice, glance and watch modules registered at the Gateway, and the minds' Xirang environments where speech
reaches the plot; attention [V-5] and barge-in [V-6] (R1) on the Gateway and the plot server's floor."""

import asyncio
import base64
import contextlib
from collections import Counter
from dataclasses import dataclass

import aiohttp
import pytest

from house_tests.bodies import Body, bodies
from house_tests.test_gateway import OWNER, Window, first, recv, started, until, window
from house_tests.test_world import viewer
from house_tests.test_world_m6 import FakeSpeech
from mindform.env.base import Tier
from mindform.env.vision import GlanceEnv, WatchEnv, decode_data_url
from mindform.env.voice import VoiceEnv
from mindform.keys import fingerprint
from mindform.organizer import WakeInput
from mindform.perception import Modality, Perception, Trust
from mindform.rx import Coalescer
from xirang.plotclient import PlotError
from xirang_tests.fixtures import HOUSE, participant, xirang_world
from xirang_tests.test_plotserver import entered

# a real 1x1 JPEG (progressive)
JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP////////////////////////////////////////////////////////////////////////////"
    "//////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA="
)
JPEG = "data:image/jpeg;base64," + JPEG_B64


async def test_coalescer_merges_by_pauses_and_caps_waiting():
    got = []
    c = Coalescer(got.append, quiet_s=0.05, max_wait_s=0.2)
    c.push("我想")
    await asyncio.sleep(0.02)
    c.push("问你一件事")
    await asyncio.sleep(0.1)
    assert got == [["我想", "问你一件事"]]
    for i in range(8):  # continuous talk is cut at max_wait
        c.push(str(i))
        await asyncio.sleep(0.04)
    await asyncio.sleep(0.1)
    assert len(got) >= 3 and sum(len(b) for b in got[1:]) == 8


@pytest.mark.spec("V-1")
async def test_voice_segments_become_one_utterance_for_the_addressee(tmp_path):
    async with window(tmp_path) as x:
        x.mind("sora", "天野空", aliases=("空",))
        x.mind("yui", "白石结衣", aliases=("小衣",))
        mv = await started(VoiceEnv(x.gw, "sora"), tmp_path, "sora")
        rv = await started(VoiceEnv(x.gw, "yui"), tmp_path, "yui")
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.05, max_wait_s=1.0)
        await x.gw.voice("今天的天气")
        await x.gw.voice("真不错")
        await until(lambda: mv)
        await asyncio.sleep(0.1)
        assert [p.text for p in mv] == ["今天的天气，真不错"] and rv == []  # the primary mind by default
        assert mv[0].stream == "utterance" and mv[0].trust == Trust.OWNER and mv[0].modality == Modality.AUDIO
        assert mv[0].payload["sender_name"] == OWNER
        await x.gw.voice("小铃你好")
        await until(lambda: rv)
        assert [p.text for p in rv] == ["小铃你好"] and len(mv) == 1


@pytest.mark.spec("V-1")
async def test_without_a_voice_module_speech_still_reaches_the_room(tmp_path):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空")
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.05, max_wait_s=1.0)
        async with viewer(x) as ws:
            await x.gw.voice("你听得到吗")
            assert (await recv(ws, "heard"))["text"] == "你听得到吗"
            lines = await until(lambda: [(p.stream, p.text) for p in sora.on(trust=Trust.OWNER) if p.kind == "speech"])
        assert lines == [("speech", "你听得到吗")]


@pytest.mark.spec("V-2")
async def test_glance_wakes_with_the_picture_and_watch_only_keeps_the_latest(tmp_path, home):
    async with window(tmp_path) as x:
        x.mind("sora", "天野空")
        glanced = await started(GlanceEnv(x.gw, "sora"), tmp_path, "sora")
        watched = await started(WatchEnv(x.gw, "sora"), tmp_path, "sora")
        assert x.gw.frame("glance", "camera", JPEG)
        p = glanced[0]
        assert p.stream == "image" and p.modality == Modality.IMAGE and p.trust == Trust.OWNER
        assert open(p.payload["image_path"], "rb").read().startswith(b"\xff\xd8")
        assert not x.gw.frame("glance", "camera", JPEG)  # rate-limited: at most one glance every few seconds
        assert not x.gw.frame("watch", "screen", JPEG)  # observation is off
        await x.gw.set_watching(True)
        assert x.gw.frame("watch", "screen", JPEG)
        assert watched[0].stream == "frame"
        assert GlanceEnv(x.gw, "x").streams()[0].wake is True
        w = WatchEnv(x.gw, "x").streams()[0]
        assert w.wake is False and w.overflow == "latest"
    # the organizer attaches the picture to this wake's perceptions, as an image block
    from mind_tests.test_organizer import _org

    segs = _org(home).organize(WakeInput("w", [p]))
    seg = next(s for s in segs if s.key == "perceptions")
    assert seg.tier == Tier.DYNAMIC and seg.images and seg.images[0]["media_type"] == "image/jpeg"
    assert not decode_data_url("data:text/plain;base64,aGk=") and not decode_data_url("nonsense")
    fake = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0not really a jpeg").decode()
    assert decode_data_url(fake) is None  # header checked, not just the declared type
    from mindform.env.vision import image_size

    big_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (9000).to_bytes(4, "big") + (10).to_bytes(4, "big")
    assert image_size("image/png", big_png) == (9000, 10)
    assert decode_data_url("data:image/png;base64," + base64.b64encode(big_png).decode()) is None


async def test_watching_stops_when_the_last_viewer_leaves(tmp_path):
    async with window(tmp_path) as x:
        await started(WatchEnv(x.gw, "sora"), tmp_path, "sora")
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await ws.send_json({"type": "watch", "enabled": True})
            msg = await recv(ws, "watching")
            assert msg == {"type": "watching", "enabled": True} and x.gw.watching
        await until(lambda: x.gw.watching is False)


@pytest.mark.spec("V-3")
async def test_tts_only_when_someone_listens(tmp_path):
    speech = FakeSpeech()
    async with window(tmp_path, speech=speech) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", voice={"azure": "zh-CN-XiaoyiNeural"})
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await sora.act("say", text="没人听的时候不合成")
            assert speech.calls == []
            await ws.send_json({"type": "audio_on", "enabled": True})
            await until(x.gw.audio_on)
            await x.w.clock.advance(12)  # the floor is free again
            await sora.act("say", text="现在有声音了")
            say = await recv(ws, "say", lambda m: m["text"] == "现在有声音了")
            assert [c[:2] for c in speech.calls] == [("现在有声音了", "zh-CN-XiaoyiNeural")]
            assert say["duration_ms"] == 1000  # the clip's length
            r = await s.get(x.url(say["audio"]))
            assert r.status == 200 and len(await r.read()) == 6000


async def test_voice_config_without_azure_is_disabled(tmp_path, monkeypatch):
    async with window(tmp_path) as x:
        monkeypatch.setattr(x.gw.speech, "_key", "")
        async with aiohttp.ClientSession() as s:
            r = await s.get(x.url("/voice/config"))
            assert (await r.json()) == {"enabled": False}


async def test_watching_belongs_to_the_viewer_that_started_it(tmp_path):
    async with window(tmp_path) as x:
        await started(WatchEnv(x.gw, "sora"), tmp_path, "sora")
        async with aiohttp.ClientSession() as s:
            pet = await s.ws_connect(x.url(), origin=x.origin)
            assert (await pet.receive_json())["watching"] is False
            studio = await s.ws_connect(x.url(), origin=x.origin)
            await studio.receive_json()
            await studio.send_json({"type": "watch", "enabled": True})
            assert (await recv(pet, "watching")) == {"type": "watching", "enabled": True}
            late = await s.ws_connect(x.url(), origin=x.origin)
            assert (await late.receive_json())["watching"] is True  # late joiners learn it from the world message
            await studio.close()  # the viewer that turned it on leaves: observation stops for everyone
            assert (await recv(pet, "watching")) == {"type": "watching", "enabled": False}
            await pet.close()
            await late.close()


async def test_watch_request_without_a_watch_module_is_answered(tmp_path):
    async with window(tmp_path) as x:
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            await first(ws)
            await ws.send_json({"type": "watch", "enabled": True})
            assert (await recv(ws, "watching")) == {"type": "watching", "enabled": False}


async def test_reconnecting_viewer_gets_watching_confirmed(tmp_path):
    async with window(tmp_path) as x:
        await started(WatchEnv(x.gw, "sora"), tmp_path, "sora")
        async with aiohttp.ClientSession() as s:
            a = await s.ws_connect(x.url(), origin=x.origin)
            await first(a)
            await a.send_json({"type": "watch", "enabled": True})
            assert (await recv(a, "watching")) == {"type": "watching", "enabled": True}
            b = await s.ws_connect(x.url(), origin=x.origin)
            await first(b)
            await b.send_json({"type": "watch", "enabled": True})  # e.g. b reconnected and resumes its observation
            assert (await recv(b, "watching")) == {"type": "watching", "enabled": True}
            await a.close()  # ownership moved to b, so observation continues
            await asyncio.sleep(0.1)
            assert x.gw.watching
            await b.close()


# ---- attention and barge-in (R1, [V-5] [V-6]) through the owner's window --------------------------------------------
@dataclass
class Two:
    """The owner's window with Sora (the primary mind) and Yui as bodies in the house, each with a voice module, and
    a viewer connected (the owner is present as a window)."""

    x: Window
    ws: aiohttp.ClientWebSocketResponse
    sora: Body
    mv: list[Perception]  # Sora's voice perceptions
    yui: Body
    rv: list[Perception]

    def minds(self) -> list[tuple[str, Body, list[Perception]]]:
        return [("sora", self.sora, self.mv), ("yui", self.yui, self.rv)]

    def fp(self, body: Body) -> str:
        return fingerprint(body.key)

    async def line(self, body: Body, text: str) -> None:
        """`body` says `text` (its tool call); returns once the window heard it."""
        fp = self.fp(body)
        before = self.x.gw._lines.get(fp)
        await body.act("say", text=text)
        await until(lambda: (line := self.x.gw._lines.get(fp)) is not None and line is not before)


@contextlib.asynccontextmanager
async def two_minds(tmp_path, voices: bool = True):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", aliases=("空",), zone="desk")
        yui = await body("yui", "白石结衣", aliases=("小衣",), zone="sofa")
        mv = await started(VoiceEnv(x.gw, "sora"), tmp_path, "sora") if voices else []
        rv = await started(VoiceEnv(x.gw, "yui"), tmp_path, "yui") if voices else []
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.03, max_wait_s=1.0)
        async with viewer(x) as ws:
            await until(lambda: {sora.key, yui.key} <= set(x.gw._views[HOUSE].presences))
            yield Two(x, ws, sora, mv, yui, rv)


def owner_speech(body: Body) -> list[tuple[str, str]]:
    return [(p.stream, p.text) for p in body.on(trust=Trust.OWNER) if p.kind == "speech"]


def _got(t: Two, text: str) -> dict[str, Counter]:
    return {n: Counter(["voice"] * sum(p.text == text for p in v) + [s for s, x in owner_speech(b) if x == text])
            for n, b, v in t.minds()}  # fmt: skip


async def said(t: Two, text: str, mode: str | None = None) -> dict[str, str]:
    """The owner says `text` by voice; -> how each mind got it: by its voice module (woken), as speech (woken) or
    overheard."""
    before = _got(t, text)
    await t.x.gw.voice(text, **({"mode": mode} if mode else {}))

    def new() -> dict[str, str] | None:
        now = _got(t, text)
        fresh = {n: now[n] - before[n] for n in now}
        return {n: next(iter(c)) for n, c in fresh.items()} if all(fresh.values()) else None

    return await until(new)


async def typed(t: Two, text: str, to: Body) -> None:
    """The owner types `text`; returns once `to` perceived it."""
    await t.x.gw.user_say(text)
    await until(lambda: any(x == text for _, x in owner_speech(to)))


@pytest.mark.spec("V-5")
async def test_hands_free_wakes_only_whom_it_is_for(tmp_path):
    async with two_minds(tmp_path) as t:
        clock = t.x.w.clock
        # talking in the room, to nobody: overheard, nobody wakes
        assert await said(t, "今天好累啊", "handsfree") == {"sora": "overheard", "yui": "overheard"}
        assert t.mv == [] and t.rv == []
        said_to = await said(t, "小铃，你在干嘛", "handsfree")  # named: yui, who is engaged now
        assert said_to == {"sora": "overheard", "yui": "voice"}
        await clock.advance(30)
        assert (await said(t, "我也想去", "handsfree"))["yui"] == "voice"  # a follow-up inside the window
        await clock.advance(30)
        await t.line(t.yui, "那一起去吧")  # her answer keeps the conversation going
        await clock.advance(60)  # 120 s after she was named, 60 s after she spoke
        assert (await said(t, "好呀", "handsfree"))["yui"] == "voice"
        await clock.advance(30)  # the owner's follow-up did not extend the window: 90 s after she spoke, it is over
        assert await said(t, "唉，作业还没写", "handsfree") == {"sora": "overheard", "yui": "overheard"}
        assert [p.text for p in t.rv] == ["小铃，你在干嘛", "我也想去", "好呀"] and t.mv == []


@pytest.mark.spec("V-5")
async def test_hands_free_names_count_only_as_calls(tmp_path):
    async with two_minds(tmp_path) as t:
        # "the next few days", not Sora; a little bell, not Yui
        assert set((await said(t, "未来几天天气怎么样", "handsfree")).values()) == {"overheard"}
        assert set((await said(t, "门口的小铃铛响了", "handsfree")).values()) == {"overheard"}
        assert t.mv == [] and t.rv == []
        # push-to-talk is deliberate: names match anywhere, as before
        assert await said(t, "门口的小铃铛响了") == {"sora": "overheard", "yui": "voice"}
        await t.x.w.clock.advance(1000)
        assert (await said(t, "未来，几点了", "handsfree"))["sora"] == "voice"
        assert (await said(t, "天野空的歌真好听", "handsfree"))["sora"] == "voice"  # the full name counts anywhere
        assert [p.text for p in t.mv] == ["未来，几点了", "天野空的歌真好听"] and len(t.rv) == 1


@pytest.mark.spec("V-5")
@pytest.mark.spec("W-2")
async def test_push_to_talk_goes_to_the_primary_mind_and_typed_speech_engages(tmp_path):
    async with two_minds(tmp_path) as t:
        clock = t.x.w.clock
        assert (await said(t, "在吗"))["sora"] == "voice"  # push-to-talk (the default): unaddressed means the primary
        # she is engaged by it: a hands-free follow-up reaches her
        assert (await said(t, "刚才说到哪了", "handsfree"))["sora"] == "voice"
        await typed(t, "小铃，帮我看看这个", t.yui)  # typed: yui is engaged now, sora no longer
        assert (await said(t, "怎么样", "handsfree")) == {"sora": "overheard", "yui": "voice"}
        assert t.mv[-1].text == "刚才说到哪了"
        await clock.advance(1000)
        await typed(t, "有人吗", t.sora)  # typed and unaddressed: the primary mind, as before, and she is engaged
        assert (await said(t, "你听到了吗", "handsfree"))["sora"] == "voice"
        await clock.advance(1000)
        await t.x.gw.voice("我说", mode="handsfree")
        await t.x.gw.voice("今天天气", mode="ptt")  # one push-to-talk segment makes the whole utterance deliberate
        await until(lambda: t.mv[-1].text == "我说，今天天气")
        assert [p.text for p in t.rv] == ["怎么样"]


@pytest.mark.spec("V-5")
async def test_the_voice_message_carries_its_mode(tmp_path):
    async with window(tmp_path) as x:
        x.mind("sora", "天野空", aliases=("空",))
        x.mind("yui", "白石结衣", aliases=("小衣",))
        mv = await started(VoiceEnv(x.gw, "sora"), tmp_path, "sora")
        rv = await started(VoiceEnv(x.gw, "yui"), tmp_path, "yui")
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.03, max_wait_s=1.0)
        async with viewer(x) as ws:
            await ws.send_json({"type": "voice", "text": "随便说说", "final": True, "mode": "handsfree"})
            await recv(ws, "heard")
            await asyncio.sleep(0.2)
            assert mv == [] and rv == []
            await ws.send_json({"type": "voice", "text": "你好", "final": True})  # an old client: push-to-talk
            await until(lambda: [p.text for p in mv] == ["你好"])
            assert rv == []


async def test_a_flood_of_segments_is_bounded(tmp_path):
    async with window(tmp_path) as x:
        x.mind("sora", "天野空")
        mv = await started(VoiceEnv(x.gw, "sora"), tmp_path, "sora")
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.2, max_wait_s=1.0)
        for i in range(100):
            await x.gw.voice(f"段{i}")
        assert len(x.gw._ear) == 40  # the rest is dropped
        await until(lambda: mv)
        await asyncio.sleep(0.3)
        assert len(mv) == 1 and mv[0].text.split("，") == [f"段{i}" for i in range(40)]


@pytest.mark.spec("W-2")
async def test_hands_free_without_voice_modules_is_overheard_plot_speech(tmp_path):
    async with two_minds(tmp_path, voices=False) as t:
        assert await said(t, "自言自语", "handsfree") == {"sora": "overheard", "yui": "overheard"}
        assert await said(t, "未来，听得到吗", "handsfree") == {"sora": "speech", "yui": "overheard"}
        assert [a["text"] for a in t.x.gw.transcript if a["type"] == "heard"] == ["自言自语", "未来，听得到吗"]


LONG = "从前有一座山，山里有一座庙，庙里有一个老和尚在给小和尚讲故事。" * 3


@pytest.mark.spec("V-6")
async def test_barge_in_cuts_the_line_for_every_viewer_and_tells_the_mind(tmp_path):
    from mindform.organizer import render_perception

    async with two_minds(tmp_path) as t, aiohttp.ClientSession() as s:
        x, fp = t.x, t.fp(t.sora)
        pet = await s.ws_connect(x.url(), origin=x.origin)
        await first(pet)
        await said(t, "未来，讲个故事吧")
        await t.line(t.sora, LONG)
        assert (await recv(pet, "say", lambda m: m["agent"] == fp))["text"] == LONG
        rt, area = x.w.server.served[HOUSE], t.sora.env.area
        await until(lambda: rt.presences[t.sora.key].status == "speaking")
        await x.w.clock.advance(3)  # the owner starts talking 3 s into her line
        await t.ws.send_json({"type": "barge_in"})
        cut = {"type": "speech_cut", "plot": [0, 0], "agent": fp}
        assert await recv(t.ws, "speech_cut") == cut and await recv(pet, "speech_cut") == cut
        # her line is not over yet, but she stopped speaking
        assert (await recv(pet, "status", lambda m: m["agent"] == fp))["status"] == "idle"
        assert rt.presences[t.sora.key].status == "idle"
        # the rest of her floor is free: yui need not wait
        await until(lambda: rt.floors.get(area) == x.w.clock.now())
        await asyncio.wait_for(t.line(t.yui, "我也想听"), 3)
        assert (await said(t, "等一下，换一个吧", "handsfree"))["sora"] == "voice"  # the conversation goes on
        note = t.mv[-1].payload["note_for_mind"]
        assert note.startswith("I was interrupted while saying «从前有一座山")
        assert note.endswith("…»; they may not have heard the rest.") and len(note) < 140  # the line is clipped
        assert "interrupted" in render_perception(t.mv[-1], x.w.clock)
        assert not any("note_for_mind" in p.payload for p in t.rv + t.yui.got)  # only the mind that was cut off
        assert (await said(t, "就讲小猫吧", "handsfree"))["sora"] == "voice"
        assert "note_for_mind" not in t.mv[-1].payload  # one-shot
        await pet.close()


async def test_barge_in_needs_a_line_on_the_air(tmp_path):
    async with two_minds(tmp_path) as t:
        x, clock = t.x, t.x.w.clock
        assert await x.gw.barge_in() is None  # nothing said yet
        await t.line(t.sora, "好的")
        await clock.advance(5)  # her line is over
        assert await x.gw.barge_in() is None
        await t.line(t.yui, "我来唱")
        await clock.advance(1)
        assert await x.gw.barge_in() == "yui"
        assert await x.gw.barge_in() is None  # already cut
        await clock.advance(600)  # much later the owner speaks again: the old cut is not mentioned any more
        await typed(t, "小铃，在吗", t.yui)
        assert owner_speech(t.yui)[-1][0] == "speech" and "note_for_mind" not in t.yui.got[-1].payload
        # a line queued behind the cut one keeps its turn
        rt, area = x.w.server.served[HOUSE], t.sora.env.area
        await t.line(t.sora, "第一句")
        queued = asyncio.create_task(t.yui.act("say", text="我也说一句"))  # waits for the floor
        await until(lambda: rt.floors[area] > x.gw._on_air.until)
        reserved = rt.floors[area]
        await clock.advance(1)
        assert await x.gw.barge_in() == "sora" and rt.floors[area] == reserved
        await typed(t, "你好", t.sora)  # typed speech to the primary mind carries the note too
        p = next(p for p in reversed(t.sora.got) if p.text == "你好")
        assert "第一句" in p.payload["note_for_mind"]
        await clock.advance(5)
        await asyncio.wait_for(queued, 3)  # said in its turn


@pytest.mark.spec("V-6")
async def test_a_line_waiting_behind_the_cut_one_is_not_said(tmp_path):
    async with two_minds(tmp_path) as t:
        x, clock = t.x, t.x.w.clock
        await t.line(t.sora, "第一句话")
        second = asyncio.create_task(t.sora.env.act("say", {"text": "第二句话"}))  # waits for the floor
        await until(lambda: x.w.server.served[HOUSE].floors[t.sora.env.area] > x.gw._on_air.until)
        await clock.advance(0.1)
        assert await x.gw.barge_in() == "sora"
        await clock.advance(3)  # its turn comes
        result = await asyncio.wait_for(second, 3)
        assert result.is_error and "not said" in str(result.content)
        assert [a["text"] for a in x.gw.transcript if a["type"] == "say"] == ["第一句话"]
        await t.line(t.sora, "好的，你说")  # asked after the cut: said as usual
        assert x.gw.transcript[-1]["text"] == "好的，你说"


@pytest.mark.spec("V-6")
async def test_a_viewer_behind_the_server_names_the_character_it_plays(tmp_path):
    async with two_minds(tmp_path) as t:
        x, clock, ws = t.x, t.x.w.clock, t.ws
        await t.line(t.sora, "我唱一首歌给你听")
        await clock.advance(3)  # her floor window is over, but the viewer still plays her (fetch + decode lag)
        assert await x.gw.barge_in() is None
        for bad in ("nobody", 5):  # an unknown or malformed agent falls back to the floor window: nothing
            await ws.send_json({"type": "barge_in", "agent": bad})
        await ws.send_json({"type": "barge_in", "agent": t.fp(t.sora)})
        assert await recv(ws, "speech_cut") == {"type": "speech_cut", "plot": [0, 0], "agent": t.fp(t.sora)}
        await typed(t, "等一下", t.sora)
        p = next(p for p in reversed(t.sora.got) if p.text == "等一下")
        assert "我唱一首歌给你听" in p.payload["note_for_mind"]
        # beyond the slack the line is long over
        await t.line(t.yui, "我也唱")
        await clock.advance(5)
        assert await x.gw.barge_in(t.fp(t.yui)) is None
        # the character named is cut even when another one holds the floor now (which keeps it)
        rt, area = x.w.server.served[HOUSE], t.sora.env.area
        await t.line(t.sora, "第一句")
        await clock.advance(2.5)
        await t.line(t.yui, "轮到我了")
        floor = rt.floors[area]
        assert await x.gw.barge_in(t.fp(t.sora)) == "sora"
        await asyncio.sleep(0.1)
        assert rt.floors[area] == floor
        assert await x.gw.barge_in() == "yui"


@pytest.mark.spec("V-6")
@pytest.mark.parametrize("named", [False, True])
async def test_a_cut_never_overtakes_its_line(tmp_path, named):
    async with two_minds(tmp_path) as t:
        x, fp = t.x, t.fp(t.sora)
        sent: list[tuple[dict, bool]] = []
        broadcast = x.gw._broadcast

        def spy(msg):  # and whether the line could be cut at the moment each message goes out
            sent.append((msg, fp in x.gw._lines))
            broadcast(msg)

        x.gw._broadcast = spy
        await t.line(t.sora, "一句很长的话，" * 4)
        await until(lambda: t.sora.env._speech_end is not None)
        assert await x.gw.barge_in(fp if named else None) == "sora"
        kinds = [m["type"] for m, _ in sent]
        assert [cuttable for m, cuttable in sent if m["type"] == "say"] == [False]
        assert kinds.index("say") < kinds.index("speech_cut")

        def statuses() -> list[str]:
            return [m["status"] for m, _ in sent if m["type"] == "status" and m["agent"] == fp]

        await until(lambda: statuses()[-1:] == ["idle"])
        await asyncio.sleep(0.1)
        # the status of the cut line is followed by her own
        assert statuses()[-1] == "idle" and x.w.server.served[HOUSE].presences[t.sora.key].status == "idle"


@pytest.mark.spec("V-6")
async def test_only_the_operator_cuts_an_agents_line_on_the_plot_server(tmp_path):
    async with xirang_world(tmp_path) as w:
        sora = await entered(w, w.minds["sora"], HOUSE, at="desk")
        guest = await entered(w, participant("guest"), HOUSE, at="east_gate")
        owner = await w.connect(w.owner)
        rt = w.server.served[HOUSE]
        area = rt.presences[sora.key].area
        assert await owner.client.cut(HOUSE, sora.key) is False  # nothing said yet
        await sora.client.act("say", HOUSE, text="你好呀", duration_ms=1800)
        for who in (guest, sora):  # not a visitor, not even the agent itself
            with pytest.raises(PlotError) as refused:
                await who.client.cut(HOUSE, sora.key)
            assert refused.value.code == "not_permitted"
        await w.clock.advance(0.5)
        assert await owner.client.cut(HOUSE, sora.key) is True and rt.floors[area] == w.clock.now()
        assert await owner.client.cut(HOUSE, sora.key) is False  # once
        await w.clock.advance(10)
        await sora.client.act("say", HOUSE, text="再说一句", duration_ms=1800)
        await w.clock.advance(4.3)  # beyond the line, its pause and the slack
        assert await owner.client.cut(HOUSE, sora.key) is False
