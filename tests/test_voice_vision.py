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


# ---- attention and barge-in (R1) -------------------------------------------------


class Ticks:
    """A fake monotonic clock for the world's talk mechanics (floor, attention, barge-in)."""

    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
async def ticked(tmp_path):
    ticks = Ticks()
    w = World.load(clock=Clock(), port=0, owner="Yingte", static_dir=tmp_path / "nodist", monotonic=ticks)
    await w.start()
    w._ear = Coalescer(w._utterance, quiet_s=0.03, max_wait_s=1.0)
    yield w, ticks
    await w.stop()


async def two_minds(world, tmp_path):
    """sora (the host) and yui, each with a body and a voice module; returns (body, voice) perception lists."""
    _, mw = await attach(world, WorldEnv, "sora", tmp_path, "天野空", ("空",))
    _, rw = await attach(world, WorldEnv, "yui", tmp_path, "白石结衣", ("小衣",))
    _, mv = await attach(world, VoiceEnv, "sora", tmp_path)
    _, rv = await attach(world, VoiceEnv, "yui", tmp_path)
    return mw, mv, rw, rv


async def said(world, text, mode=None):
    await world.voice(text, **({"mode": mode} if mode else {}))
    await asyncio.sleep(0.1)


def owner_speech(got):
    return [(p.stream, p.text) for p in got if p.payload.get("sender") == "owner"]


@pytest.mark.spec("V-5")
async def test_hands_free_wakes_only_whom_it_is_for(ticked, tmp_path):
    world, ticks = ticked
    mw, mv, rw, rv = await two_minds(world, tmp_path)
    await said(world, "今天好累啊", "handsfree")  # talking in the room, to nobody: overheard, nobody wakes
    assert mv == [] and rv == []
    assert owner_speech(mw) == owner_speech(rw) == [("overheard", "今天好累啊")]
    await said(world, "小铃，你在干嘛", "handsfree")  # named: yui, who is engaged now
    assert [p.text for p in rv] == ["小铃，你在干嘛"] and mv == []
    ticks.t += 30
    await said(world, "我也想去", "handsfree")  # a follow-up inside the window
    assert [p.text for p in rv][-1] == "我也想去" and mv == []
    ticks.t += 30
    await world.say("yui", "那一起去吧", duration_ms=1000)  # her answer keeps the conversation going
    ticks.t += 60  # 120 s after she was named, 60 s after she spoke
    await said(world, "好呀", "handsfree")
    assert [p.text for p in rv][-1] == "好呀"
    ticks.t += 30  # the owner's follow-up did not extend the window: 90 s after she spoke, it is over
    await said(world, "唉，作业还没写", "handsfree")
    assert rv[-1].text == "好呀" and mv == [] and owner_speech(rw)[-1] == ("overheard", "唉，作业还没写")


@pytest.mark.spec("V-5")
async def test_hands_free_names_count_only_as_calls(ticked, tmp_path):
    world, ticks = ticked
    mw, mv, rw, rv = await two_minds(world, tmp_path)
    await said(world, "未来几天天气怎么样", "handsfree")  # "the next few days", not Sora
    await said(world, "门口的小铃铛响了", "handsfree")  # a little bell, not Yui
    assert mv == [] and rv == []
    await said(world, "门口的小铃铛响了")  # push-to-talk is deliberate: names match anywhere, as before
    assert [p.text for p in rv] == ["门口的小铃铛响了"] and mv == []
    ticks.t += 1000
    await said(world, "未来，几点了", "handsfree")
    await said(world, "天野空的歌真好听", "handsfree")  # the full name counts anywhere
    assert [p.text for p in mv] == ["未来，几点了", "天野空的歌真好听"] and len(rv) == 1


@pytest.mark.spec("V-5")
async def test_push_to_talk_goes_to_the_host_and_typed_speech_engages(ticked, tmp_path):
    world, ticks = ticked
    mw, mv, rw, rv = await two_minds(world, tmp_path)
    await said(world, "在吗")  # push-to-talk (the default): unaddressed means the host
    assert [p.text for p in mv] == ["在吗"] and rv == []
    await said(world, "刚才说到哪了", "handsfree")  # the host is engaged by it: a hands-free follow-up reaches her
    assert [p.text for p in mv][-1] == "刚才说到哪了"
    await world.user_say("小铃，帮我看看这个")  # typed: yui is engaged now, sora no longer
    await said(world, "怎么样", "handsfree")
    assert [p.text for p in rv] == ["怎么样"] and mv[-1].text == "刚才说到哪了"
    ticks.t += 1000
    await world.user_say("有人吗")  # typed and unaddressed: the host, as before, and she is engaged
    await said(world, "你听到了吗", "handsfree")
    assert mv[-1].text == "你听到了吗"
    ticks.t += 1000
    await world.voice("我说", mode="handsfree")
    await world.voice("今天天气", mode="ptt")  # one push-to-talk segment makes the whole utterance deliberate
    await asyncio.sleep(0.1)
    assert mv[-1].text == "我说，今天天气" and len(rv) == 1


@pytest.mark.spec("V-5")
async def test_the_voice_message_carries_its_mode(ticked, tmp_path):
    world, _ = ticked
    _, mv, _, rv = await two_minds(world, tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{world.port}/ws") as ws:
        await ws.receive_json()
        await ws.send_json({"type": "voice", "text": "随便说说", "final": True, "mode": "handsfree"})
        await asyncio.sleep(0.15)
        assert mv == [] and rv == []
        await ws.send_json({"type": "voice", "text": "你好", "final": True})  # an old client: push-to-talk
        await asyncio.sleep(0.15)
        assert [p.text for p in mv] == ["你好"]


async def test_a_flood_of_segments_is_bounded(ticked, tmp_path):
    world, _ = ticked
    _, mv, _, _ = await two_minds(world, tmp_path)
    world._ear = Coalescer(world._utterance, quiet_s=0.2, max_wait_s=1.0)
    for i in range(100):
        await world.voice(f"段{i}")
    assert len(world._ear) == 40  # the rest is dropped
    await asyncio.sleep(0.4)
    assert len(mv) == 1 and mv[0].text.split("，") == [f"段{i}" for i in range(40)]


async def test_hands_free_without_voice_modules_is_overheard_room_speech(ticked, tmp_path):
    world, _ = ticked
    _, mw = await attach(world, WorldEnv, "sora", tmp_path, "天野空", ("空",))
    await said(world, "自言自语", "handsfree")
    await said(world, "未来，听得到吗", "handsfree")
    assert owner_speech(mw) == [("overheard", "自言自语"), ("speech", "未来，听得到吗")]


async def recv_type(ws, kind, timeout=3.0):
    while True:
        msg = await asyncio.wait_for(ws.receive_json(), timeout)
        if msg["type"] == kind:
            return msg


@pytest.mark.spec("V-6")
async def test_barge_in_cuts_the_line_for_every_viewer_and_tells_the_mind(ticked, tmp_path):
    from mindform.organizer import render_perception

    world, ticks = ticked
    mw, mv, rw, rv = await two_minds(world, tmp_path)
    base = f"http://127.0.0.1:{world.port}/ws"
    async with aiohttp.ClientSession() as s, s.ws_connect(base) as studio, s.ws_connect(base) as pet:
        await studio.receive_json()
        await pet.receive_json()
        await said(world, "未来，讲个故事吧")
        line = "从前有一座山，山里有一座庙，庙里有一个老和尚在给小和尚讲故事。" * 3
        await world.say("sora", line, duration_ms=10_000)
        assert (await recv_type(pet, "say"))["text"] == line
        ticks.t += 3  # the owner starts talking 3 s into her line
        await studio.send_json({"type": "barge_in"})
        assert await recv_type(studio, "speech_cut") == {"type": "speech_cut", "agent": "sora"}
        assert await recv_type(pet, "speech_cut") == {"type": "speech_cut", "agent": "sora"}
        assert (await recv_type(pet, "status"))["status"] != "speaking"
        assert world._floor_free_at == ticks.t  # the rest of her floor is free: yui need not wait
        await asyncio.wait_for(world.say("yui", "我也想听", duration_ms=1000), 0.5)
        await said(world, "等一下，换一个吧", "handsfree")  # the conversation with sora goes on
        note = mv[-1].payload["note_for_mind"]
        assert mv[-1].text == "等一下，换一个吧" and note.startswith("I was interrupted while saying «从前有一座山")
        assert note.endswith("…»; they may not have heard the rest.") and len(note) < 140  # the line is clipped
        assert "interrupted" in render_perception(mv[-1], world.clock)
        assert not any("note_for_mind" in p.payload for p in rw + rv)  # only the mind that was cut off
        await said(world, "就讲小猫吧", "handsfree")
        assert mv[-1].text == "就讲小猫吧" and "note_for_mind" not in mv[-1].payload  # one-shot


async def test_barge_in_needs_a_line_on_the_air(ticked, tmp_path):
    world, ticks = ticked
    mw, mv, rw, rv = await two_minds(world, tmp_path)
    assert await world.barge_in() is None  # nothing said yet
    await world.say("sora", "好的", duration_ms=1000)
    ticks.t += 5  # her line is over
    assert await world.barge_in() is None
    await world.say("yui", "我来唱", duration_ms=2000)
    ticks.t += 1
    assert await world.barge_in() == "yui"
    assert await world.barge_in() is None  # already cut
    ticks.t += 600  # much later the owner speaks again: the old cut is not mentioned any more
    await world.user_say("小铃，在吗")
    assert rw[-1].stream == "speech" and "note_for_mind" not in rw[-1].payload
    # a line queued behind the cut one keeps its turn
    await world.say("sora", "第一句", duration_ms=4000)
    reserved = world._floor_free_at
    world._floor_free_at = reserved + 3  # someone else already queued behind it
    ticks.t += 1
    assert await world.barge_in() == "sora" and world._floor_free_at == reserved + 3
    await world.user_say("你好")  # typed speech to the host carries the note too
    assert "第一句" in mw[-1].payload["note_for_mind"]


@pytest.mark.spec("V-6")
async def test_a_line_waiting_behind_the_cut_one_is_not_said(ticked, tmp_path, monkeypatch):
    import mindform.world as world_mod

    monkeypatch.setattr(world_mod, "FLOOR_GAP_S", 0.0)
    world, ticks = ticked
    sora, mw = await attach(world, WorldEnv, "sora", tmp_path, "天野空", ("空",))
    await world.say("sora", "第一句话", duration_ms=300)
    second = asyncio.create_task(sora.act("say", {"text": "第二句话"}))  # waits for the floor (0.3 s)
    await asyncio.sleep(0.05)
    ticks.t += 0.1
    assert await world.barge_in() == "sora"
    result = await asyncio.wait_for(second, 2.0)
    assert result.is_error and "not said" in str(result.content)
    assert [t["text"] for t in world.transcript if t["type"] == "say"] == ["第一句话"]
    third = await sora.act("say", {"text": "好的，你说"})  # asked after the cut: said as usual
    assert not third.is_error and world.transcript[-1]["text"] == "好的，你说"


@pytest.mark.spec("V-6")
async def test_a_viewer_behind_the_server_names_the_character_it_plays(ticked, tmp_path):
    world, ticks = ticked
    mw, mv, rw, rv = await two_minds(world, tmp_path)
    await world.say("sora", "我唱一首歌给你听", duration_ms=1000)
    ticks.t += 3  # the server's floor window is over, but the viewer still plays her (fetch + decode lag)
    assert await world.barge_in() is None
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{world.port}/ws") as ws:
        await ws.receive_json()
        for bad in ("nobody", 5):  # an unknown or malformed agent falls back to the floor window: nothing
            await ws.send_json({"type": "barge_in", "agent": bad})
        await ws.send_json({"type": "barge_in", "agent": "sora"})
        assert await recv_type(ws, "speech_cut") == {"type": "speech_cut", "agent": "sora"}
    await world.user_say("等一下")
    assert "我唱一首歌给你听" in mw[-1].payload["note_for_mind"]
    # beyond the slack the line is long over
    await world.say("yui", "我也唱", duration_ms=1000)
    ticks.t += 4
    assert await world.barge_in("yui") is None
    # the character named is cut even when another one holds the floor now (which keeps it)
    await world.say("sora", "第一句", duration_ms=1000)
    ticks.t += 1.5
    await world.say("yui", "轮到我了", duration_ms=1000)
    floor = world._floor_free_at
    assert await world.barge_in("sora") == "sora" and world._floor_free_at == floor
    assert await world.barge_in() == "yui"


@pytest.mark.spec("V-6")
@pytest.mark.parametrize("agent", [None, "sora"])
async def test_a_cut_never_overtakes_its_line(ticked, tmp_path, agent):
    world, _ = ticked
    await two_minds(world, tmp_path)
    sent = []
    broadcast = world.broadcast

    async def owner_talks_at_every_step(msg):
        sent.append(msg)
        await broadcast(msg)
        if msg.get("agent") == "sora" and not any(m["type"] == "speech_cut" for m in sent):
            await world.barge_in(agent)  # the owner starts talking at every point where say yields

    world.broadcast = owner_talks_at_every_step
    await world.say("sora", "一句很长的话", duration_ms=5000)
    kinds = [m["type"] for m in sent]
    assert "speech_cut" in kinds and kinds.index("say") < kinds.index("speech_cut")
    assert world.agents["sora"].status != "speaking" and sent[-1] == {"type": "status", "agent": "sora",
                                                                       "status": "idle"}  # fmt: skip
