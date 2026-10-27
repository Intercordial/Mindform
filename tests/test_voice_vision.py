"""Voice and vision through the owner's window (M7: the Gateway takes over the M6 studio's viewer half): [V-1]..[V-3]
with the voice, glance and watch modules registered at the Gateway, and the minds' Xirang environments where speech
reaches the plot."""

import asyncio
import base64

import aiohttp
import pytest

from mindform.env.vision import GlanceEnv, WatchEnv, decode_data_url
from mindform.env.voice import VoiceEnv
from mindform.llm.base import Tier
from mindform.organizer import WakeInput
from mindform.perception import Modality, Trust
from mindform.rx import Coalescer
from tests.test_world import viewer
from tests.test_world_m6 import FakeSpeech
from tests.xirang.fixtures import bodies
from tests.xirang.test_gateway import OWNER, first, recv, started, until, window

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
    from tests.test_organizer import _org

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
