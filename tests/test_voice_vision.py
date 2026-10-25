import asyncio
import base64

import aiohttp
import pytest

from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.vision import GlanceEnv, WatchEnv, decode_data_url
from mindform.env.voice import VoiceEnv
from mindform.env.world import WorldEnv
from mindform.llm.base import Tier
from mindform.organizer import WakeInput
from mindform.perception import Modality, Trust
from mindform.rx import Coalescer
from mindform.world import World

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


@pytest.fixture
async def world(tmp_path, monkeypatch):
    w = World.load(clock=Clock(), port=0, owner="Yingte", static_dir=tmp_path / "nodist")
    await w.start()
    yield w
    await w.stop()


async def attach(world, cls, agent_id, tmp_path, *args):
    got = []
    env = cls(world, agent_id, *args)
    d = tmp_path / f"{agent_id}-{cls.__name__}"
    d.mkdir()
    await env.start(EnvContext(mind=agent_id, emit=got.append, clock=Clock(), state_dir=d))
    return env, got


@pytest.mark.spec("V-1")
async def test_voice_segments_become_one_utterance_for_the_addressee(world, tmp_path):
    await attach(world, WorldEnv, "sora", tmp_path, "天野空", ("空",))
    await attach(world, WorldEnv, "yui", tmp_path, "白石结衣", ("小衣",))
    _, mv = await attach(world, VoiceEnv, "sora", tmp_path)
    _, rv = await attach(world, VoiceEnv, "yui", tmp_path)
    world._ear = Coalescer(world._utterance, quiet_s=0.05, max_wait_s=1.0)
    await world.voice("今天的天气")
    await world.voice("真不错")
    await asyncio.sleep(0.15)
    assert [p.text for p in mv] == ["今天的天气，真不错"] and rv == []  # host by default
    assert mv[0].stream == "utterance" and mv[0].trust == Trust.OWNER and mv[0].modality == Modality.AUDIO
    await world.voice("小铃你好")
    await asyncio.sleep(0.15)
    assert [p.text for p in rv] == ["小铃你好"] and len(mv) == 1


async def test_without_a_voice_module_speech_still_reaches_the_room(world, tmp_path):
    _, mw = await attach(world, WorldEnv, "sora", tmp_path, "天野空", ())
    world._ear = Coalescer(world._utterance, quiet_s=0.05, max_wait_s=1.0)
    await world.voice("你听得到吗")
    await asyncio.sleep(0.15)
    assert [(p.stream, p.text) for p in mw if p.payload.get("sender") == "owner"] == [("speech", "你听得到吗")]


@pytest.mark.spec("V-2")
async def test_glance_wakes_with_the_picture_and_watch_only_keeps_the_latest(world, tmp_path, home):
    _, glanced = await attach(world, GlanceEnv, "sora", tmp_path)
    _, watched = await attach(world, WatchEnv, "sora", tmp_path)
    assert world.frame("glance", "camera", JPEG)
    p = glanced[0]
    assert p.stream == "image" and p.modality == Modality.IMAGE and p.trust == Trust.OWNER
    assert open(p.payload["image_path"], "rb").read().startswith(b"\xff\xd8")
    assert not world.frame("glance", "camera", JPEG)  # rate-limited: at most one glance every few seconds
    assert not world.frame("watch", "screen", JPEG)  # observation is off
    await world.set_watching(True)
    assert world.frame("watch", "screen", JPEG)
    assert watched[0].stream == "frame"
    assert GlanceEnv(world, "x").streams()[0].wake is True
    w = WatchEnv(world, "x").streams()[0]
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


async def test_watching_stops_when_the_last_viewer_leaves(world, tmp_path):
    await attach(world, WatchEnv, "sora", tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{world.port}/ws") as ws:
        await ws.receive_json()
        await ws.send_json({"type": "watch", "enabled": True})
        msg = await ws.receive_json()
        assert msg == {"type": "watching", "enabled": True} and world.watching
    await asyncio.sleep(0.1)
    assert world.watching is False


@pytest.mark.spec("V-3")
async def test_tts_only_when_someone_listens(world, tmp_path, monkeypatch):
    sora, _ = await attach(world, WorldEnv, "sora", tmp_path, "天野空", (), {"azure": "zh-CN-XiaoyiNeural"})
    monkeypatch.setattr(world.speech, "_key", "k")
    monkeypatch.setattr(world.speech, "region", "test")
    calls = []

    async def fake_synth(text, voice, style=None, lang="zh-CN", **kw):
        calls.append((text, voice))
        return b"\x00" * 6000  # 1 s at 48 kbit/s

    monkeypatch.setattr(world.speech, "synthesize", fake_synth)
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{world.port}/ws") as ws:
        await ws.receive_json()
        await sora.act("say", {"text": "没人听的时候不合成"})
        assert calls == []
        await ws.send_json({"type": "audio_on", "enabled": True})
        await asyncio.sleep(0.05)
        await sora.act("say", {"text": "现在有声音了"})
        say = None
        while say is None or say.get("text") != "现在有声音了":
            say = await ws.receive_json()
        assert calls == [("现在有声音了", "zh-CN-XiaoyiNeural")] and say["duration_ms"] == 1000
        r = await s.get(f"http://127.0.0.1:{world.port}{say['audio']}")
        assert r.status == 200 and len(await r.read()) == 6000


async def test_voice_config_without_azure_is_disabled(world, monkeypatch):
    monkeypatch.setattr(world.speech, "_key", "")
    async with aiohttp.ClientSession() as s:
        r = await s.get(f"http://127.0.0.1:{world.port}/voice/config")
        assert (await r.json()) == {"enabled": False}


async def test_watching_belongs_to_the_viewer_that_started_it(world, tmp_path):
    await attach(world, WatchEnv, "sora", tmp_path)
    base = f"http://127.0.0.1:{world.port}/ws"
    async with aiohttp.ClientSession() as s:
        pet = await s.ws_connect(base)
        assert (await pet.receive_json())["watching"] is False
        studio = await s.ws_connect(base)
        await studio.receive_json()
        await studio.send_json({"type": "watch", "enabled": True})
        assert (await pet.receive_json()) == {"type": "watching", "enabled": True}
        late = await s.ws_connect(base)
        assert (await late.receive_json())["watching"] is True  # late joiners learn the state from the snapshot
        await studio.close()  # the viewer that turned it on leaves: observation stops for everyone
        assert (await pet.receive_json()) == {"type": "watching", "enabled": False}
        await pet.close()
        await late.close()


async def test_watch_request_without_a_watch_module_is_answered(world):
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{world.port}/ws") as ws:
        await ws.receive_json()
        await ws.send_json({"type": "watch", "enabled": True})
        assert (await ws.receive_json()) == {"type": "watching", "enabled": False}


async def test_reconnecting_viewer_gets_watching_confirmed(world, tmp_path):
    await attach(world, WatchEnv, "sora", tmp_path)
    base = f"http://127.0.0.1:{world.port}/ws"
    async with aiohttp.ClientSession() as s:
        a = await s.ws_connect(base)
        await a.receive_json()
        await a.send_json({"type": "watch", "enabled": True})
        assert (await a.receive_json()) == {"type": "watching", "enabled": True}
        b = await s.ws_connect(base)
        await b.receive_json()
        await b.send_json({"type": "watch", "enabled": True})  # e.g. b reconnected and resumes its observation
        assert (await b.receive_json()) == {"type": "watching", "enabled": True}
        await a.close()  # ownership moved to b, so observation continues
        await asyncio.sleep(0.1)
        assert world.watching
        await b.close()
