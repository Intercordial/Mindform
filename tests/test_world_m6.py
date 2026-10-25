"""M6 world features: areas, object uses, instruments, tones, arrival and ambient events."""

import asyncio
import json

import aiohttp
import pytest

from mindform import music
from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.world import WorldEnv
from mindform.speech import ssml, voice_params
from mindform.world import World

LAYOUT = {
    "id": "house",
    "title": "Test house",
    "areas": [
        {"id": "studio", "label": "Studio", "kind": "room"},
        {"id": "garden", "label": "Spring garden", "kind": "garden", "note": "always in bloom"},
    ],
    "zones": [
        {"id": "desk", "area": "studio", "label": "Computer desk", "pos": [0, 0, 0], "face": [0, 1, 0]},
        {"id": "keyboard", "area": "studio", "label": "Keyboard", "pos": [1, 0, 0], "face": [1, 1, 0],
         "instrument": "piano"},
        {"id": "cherry", "area": "garden", "label": "Under the weeping cherry", "pos": [9, 0, 0], "face": [9, 1, 0]},
        {"id": "lantern", "area": "garden", "label": "Stone lanterns", "pos": [8, 0, 3], "face": [8, 1, 3]},
        {"id": "pond", "area": "garden", "label": "Pond side", "pos": [10, 0, 3], "face": [10, 1, 3]},
    ],
    "objects": [
        {"id": "computer", "area": "studio", "zone": "desk", "label": "Computer", "kind": "computer", "state": {}},
        {"id": "lanterns", "area": "garden", "zone": "lantern", "label": "Stone lanterns", "kind": "stone_lantern",
         "state": {"lit": False},
         "uses": [{"id": "light", "label": "Light the stone lanterns", "set": {"lit": True}},
                  {"id": "douse", "label": "Put out the stone lanterns", "set": {"lit": False}}]},
        {"id": "pond", "area": "garden", "zone": "pond", "label": "Pond", "kind": "pond",
         "uses": [{"id": "feed", "label": "Feed the koi", "event": "feed"}]},
    ],
    "spawn": {"sora": "desk", "yui": "desk", "nana": "cherry"},
}  # fmt: skip

AMBIENT = [
    {"id": "petals", "area": "garden", "times": ["dawn", "day", "dusk", "night"], "text": "花瓣落在池面上。",
     "effect": "petal_gust", "weight": 1},
    {"id": "unlit", "area": "garden", "times": ["dawn", "day", "dusk", "night"], "text": "石灯笼还没有点亮。",
     "effect": "none", "requires": {"lanterns.lit": False}},
    {"id": "nowhere", "area": "attic", "text": "不存在的区域。"},
]  # fmt: skip


@pytest.fixture
async def world(tmp_path):
    (tmp_path / "house.json").write_text(json.dumps(LAYOUT), encoding="utf-8")
    (tmp_path / "ambient.json").write_text(json.dumps(AMBIENT, ensure_ascii=False), encoding="utf-8")
    w = World.load(tmp_path / "house.json", clock=Clock(), port=0, owner="Yingte", static_dir=tmp_path / "nodist")
    await w.start()
    yield w
    await w.stop()


async def body(world, agent_id, name, tmp_path, voice=None):
    got = []
    env = WorldEnv(world, agent_id, name, (name,), voice)
    d = tmp_path / agent_id
    d.mkdir()
    await env.start(EnvContext(mind=agent_id, emit=got.append, clock=Clock(), state_dir=d))
    return env, got


async def recv_until(ws, kind, timeout=3.0):
    while True:
        msg = await asyncio.wait_for(ws.receive_json(), timeout)
        if msg["type"] == kind:
            return msg


def url(world):
    return f"http://127.0.0.1:{world.port}/ws"


# ---- notation ------------------------------------------------------------------


@pytest.mark.spec("W-8")
def test_melody_notation():
    notes, ms = music.parse("C4 E4 G4:2 | R:1/2 C4+E4+G4:1.5", bpm=120)
    assert [n.midi for n in notes] == [(60,), (64,), (67,), (), (60, 64, 67)]
    assert [n.t for n in notes] == [0, 1, 2, 4, 4.5] and notes[-1].d == 1.5
    assert ms == 3000  # 6 beats at 120 bpm
    assert music.pitch_to_midi("A0") == 21 and music.pitch_to_midi("C8") == 108
    assert music.pitch_to_midi("F#5") == 78 and music.pitch_to_midi("Bb3") == 58
    for bad in ["", "H4", "C9", "C4:0", "C4:9", "R R", " ".join(["C4"] * 65), "C4:x"]:
        with pytest.raises(music.NotationError):
            music.parse(bad)
    with pytest.raises(music.NotationError, match="30 s"):
        music.parse(" ".join(["C4:8"] * 8), bpm=60)  # 64 beats = 64 s
    with pytest.raises(music.NotationError, match="bpm"):
        music.parse("C4", bpm=300)


# ---- areas ---------------------------------------------------------------------------


@pytest.mark.spec("W-6")
async def test_speech_is_heard_within_the_area_and_the_owner_by_everyone(world, tmp_path):
    sora, mg = await body(world, "sora", "天野空", tmp_path)
    yui, rg = await body(world, "yui", "白石结衣", tmp_path)
    nana, lg = await body(world, "nana", "水濑奈奈", tmp_path)
    out = await sora.act("say", {"text": "白石结衣，水濑奈奈，你们好"})
    assert "白石结衣" in out.content and "水濑奈奈" not in out.content.split("addressed")[0]
    assert rg[-1].stream == "speech"  # same area (studio), addressed
    assert not [p for p in lg if p.payload.get("sender") == "sora"]  # in the garden: did not hear it
    assert "garden" in sora.observe().lower() and "spring garden" in sora.instructions().lower()
    await sora.act("move_to", {"zone": "cherry"})
    assert any("spring garden" in p.text for p in rg if p.stream == "presence")
    await sora.act("say", {"text": "水濑奈奈，樱花好美"})
    assert lg[-1].stream == "speech" and lg[-1].payload["sender"] == "sora"
    assert not [p for p in rg if p.payload.get("sender") == "sora" and "樱花" in p.text]
    await world.user_say("大家好")  # the owner is heard everywhere
    assert any(p.payload.get("sender") == "owner" for p in lg) and any(p.payload.get("sender") == "owner" for p in rg)


# ---- uses ---------------------------------------------------------------------------------


@pytest.mark.spec("W-7")
async def test_objects_are_used_through_their_declared_uses(world, tmp_path):
    sora, _ = await body(world, "sora", "天野空", tmp_path)
    nana, lg = await body(world, "nana", "水濑奈奈", tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        out = await sora.act("use", {"object": "lanterns", "use": "light"})
        assert out.content == "done: Light the stone lanterns"
        assert (await recv_until(ws, "move"))["to"] == "lantern"  # walked there first
        obj = await recv_until(ws, "object")
        assert obj["id"] == "lanterns" and obj["state"] == {"lit": True} and "event" not in obj
        assert world.objects["lanterns"]["lit"] is True and "Stone lanterns: lit: yes" in nana.observe()
        assert any("light the stone lanterns" in p.text for p in lg if p.stream == "presence")
        await sora.act("use", {"object": "pond", "use": "feed"})
        assert (await recv_until(ws, "object"))["event"] == "feed"
    assert (await sora.act("use", {"object": "pond", "use": "light"})).is_error
    assert (await sora.act("use", {"object": "computer", "use": "feed"})).is_error


# ---- instruments --------------------------------------------------------------------------------


@pytest.mark.spec("W-8")
async def test_playing_an_instrument(world, tmp_path):
    sora, _ = await body(world, "sora", "天野空", tmp_path)
    yui, rg = await body(world, "yui", "白石结衣", tmp_path)
    nana, lg = await body(world, "nana", "水濑奈奈", tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        out = await sora.act("play", {"instrument": "piano", "notes": "E4 G4 A4:2", "bpm": 120, "title": "春"})
        assert "played «春» at keyboard (2.0 s" in out.content
        assert (await recv_until(ws, "move"))["to"] == "keyboard"
        play = await recv_until(ws, "play")
        assert play["instrument"] == "piano" and play["duration_ms"] == 2000 and play["bpm"] == 120
        assert [n["midi"] for n in play["notes"]] == [[64], [67], [69]]
    assert any("played «春» on the piano" in p.text for p in rg if p.stream == "overheard")
    assert not [p for p in lg if "played" in p.text]  # nana is in the garden
    assert world._floor_free_at > 0  # the piece holds the floor like speech
    assert (await sora.act("play", {"instrument": "koto", "notes": "C4"})).is_error
    bad = await sora.act("play", {"instrument": "piano", "notes": "C4 H4"})
    assert bad.is_error and "note 2" in bad.content


# ---- tone -----------------------------------------------------------------------------------------


@pytest.mark.spec("V-4")
def test_tones_map_to_voice_styles_or_prosody():
    xiaoyi = {"azure": "zh-CN-XiaoyiNeural", "style": "cheerful"}
    assert voice_params(xiaoyi, None) == ("cheerful", None, {})
    assert voice_params(xiaoyi, "sad") == ("sad", None, {})
    assert voice_params(xiaoyi, "shy") == ("embarrassed", None, {})
    assert voice_params(xiaoyi, "excited") == ("cheerful", 1.5, {})
    meng = {"azure": "zh-CN-XiaomengNeural", "style": "chat", "rate": "+4%"}
    style, degree, prosody = voice_params(meng, "excited")  # no style for it: rate and pitch suggest the tone
    assert style == "chat" and degree is None and prosody == {"rate": "+16%", "pitch": "+8%"}
    assert voice_params(meng, "bogus") == ("chat", None, {"rate": "+4%"})
    doc = ssml('<b>"hi"</b>', "zh-CN-XiaoyiNeural", "sad", degree=1.5, prosody={"rate": "-6%"})
    assert "&lt;b&gt;" in doc and 'style="sad" styledegree="1.50"' in doc and '<prosody rate="-6%">' in doc


@pytest.mark.spec("V-4")
async def test_say_carries_a_tone_derived_from_the_expression(world, tmp_path, monkeypatch):
    calls = []

    async def fake_synth(text, voice, style=None, lang="zh-CN", **kw):
        calls.append((style, kw.get("prosody")))
        return b"\x00" * 6000

    monkeypatch.setattr(world.speech, "synthesize", fake_synth)
    monkeypatch.setattr(type(world.speech), "available", property(lambda self: True))
    sora, _ = await body(world, "sora", "天野空", tmp_path, {"azure": "zh-CN-XiaoyiNeural", "style": "cheerful"})
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        await ws.send_json({"type": "audio_on", "enabled": True})
        await asyncio.sleep(0.05)
        await sora.act("emote", {"expression": "sad"})
        await sora.act("say", {"text": "有点难过"})
        say = await recv_until(ws, "say")
        assert say["tone"] == "sad" and calls[-1][0] == "sad"
        await sora.act("say", {"text": "不过没关系！", "tone": "excited"})
        assert (await recv_until(ws, "say"))["tone"] == "excited"
    assert (await sora.act("say", {"text": "x", "tone": "whisper"})).is_error


# ---- initiative ------------------------------------------------------------------------------------


@pytest.mark.spec("W-9")
async def test_owner_arrival_wakes_the_host_once(world, tmp_path, monkeypatch):
    monkeypatch.setattr(world, "is_night", lambda: False)
    sora, mg = await body(world, "sora", "天野空", tmp_path)
    yui, rg = await body(world, "yui", "白石结衣", tmp_path)
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(url(world)) as ws:
            await recv_until(ws, "snapshot")
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.05)
        assert [p.stream for p in mg].count("arrival") == 1
        assert not [p for p in rg if p.stream == "arrival"]  # only the host is woken
        sora_spec = {s.name: s for s in sora.streams()}["arrival"]
        assert sora_spec.wake
        async with s.ws_connect(url(world)) as ws:  # back right away: not an arrival
            await recv_until(ws, "snapshot")
            await asyncio.sleep(0.05)
        assert [p.stream for p in mg].count("arrival") == 1
        world._viewers_left_at -= 1300
        world._last_arrival -= 1300
        async with s.ws_connect(url(world)) as ws:
            await recv_until(ws, "snapshot")
            await asyncio.sleep(0.05)
        arrivals = [p for p in mg if p.stream == "arrival"]
        assert len(arrivals) == 2 and "21 minutes away" in arrivals[-1].text
        monkeypatch.setattr(world, "is_night", lambda: True)
        world._viewers_left_at -= 1300
        world._last_arrival -= 1300
        async with s.ws_connect(url(world)) as ws:  # at night: no waking greeting
            await recv_until(ws, "snapshot")
            await asyncio.sleep(0.05)
        assert len([p for p in mg if p.stream == "arrival"]) == 2


@pytest.mark.spec("W-9")
async def test_ambient_events(world, tmp_path):
    assert {e["id"] for e in world.ambient} == {"petals", "unlit"}  # an unknown area is ignored
    sora, mg = await body(world, "sora", "天野空", tmp_path)
    nana, lg = await body(world, "nana", "水濑奈奈", tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        ev = await world.ambient_event(AMBIENT[0])
        msg = await recv_until(ws, "ambient")
        assert msg == {"type": "ambient", "area": "garden", "effect": "petal_gust", "text": ev["text"]}
    assert [p.text for p in lg if p.stream == "ambient"] == ["花瓣落在池面上。"]
    assert not [p for p in mg if p.stream == "ambient"]  # sora is in the studio
    assert not {s.name: s for s in nana.streams()}["ambient"].wake
    world.objects["lanterns"]["lit"] = True  # the "unlit" event no longer applies
    for _ in range(20):
        assert (await world.ambient_event())["id"] == "petals"
