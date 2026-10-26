import asyncio

import aiohttp
import pytest

from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.compose import Composite
from mindform.env.world import WorldEnv
from mindform.perception import Trust
from mindform.world import World, daylight_at
from tests.test_kernel import StubKernel


@pytest.fixture
async def world(tmp_path):
    w = World.load(clock=Clock(), port=0, owner="Yingte", static_dir=tmp_path / "nodist")
    await w.start()
    yield w
    await w.stop()


async def body(world, agent_id, name, aliases, tmp_path):
    got = []
    env = WorldEnv(world, agent_id, name, aliases)
    d = tmp_path / agent_id
    d.mkdir()
    await env.start(EnvContext(mind=agent_id, emit=got.append, clock=Clock(), state_dir=d))
    return env, got


async def recv_until(ws, kind, timeout=3.0):
    while True:
        msg = await asyncio.wait_for(ws.receive_json(), timeout)
        if msg["type"] == kind:
            return msg


def url(world, path="/ws"):
    return f"http://127.0.0.1:{world.port}{path}"


def test_daylight_curve():
    assert daylight_at(3) == 0 and daylight_at(12) == 1 and daylight_at(22) == 0
    assert 0 < daylight_at(6.5) < 1 and 0 < daylight_at(17.5) < 1


@pytest.mark.spec("W-1")
async def test_viewer_gets_snapshot_and_sees_actions(world, tmp_path):
    sora, _ = await body(world, "sora", "天野空", ("空",), tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        snap = await recv_until(ws, "snapshot")
        assert snap["agents"][0]["id"] == "sora" and snap["layout"]["zones"]
        assert (await sora.act("move_to", {"zone": "window"})).content.startswith("walked")
        assert (await recv_until(ws, "move")) == {"type": "move", "agent": "sora", "to": "window"}
        await sora.act("say", {"text": "夕阳好漂亮"})
        say = await recv_until(ws, "say")
        assert say["agent"] == "sora" and say["text"] == "夕阳好漂亮"
        await sora.act("emote", {"expression": "happy", "gesture": "wave"})
        emote = await recv_until(ws, "emote")
        assert emote["expression"] == "happy" and emote["gesture"] == "wave"
        assert (await sora.act("move_to", {"zone": "moon"})).is_error


@pytest.mark.spec("W-2")
async def test_owner_speech_wakes_the_addressee_and_others_overhear(world, tmp_path):
    sora, mg = await body(world, "sora", "天野空", ("空", "小空"), tmp_path)
    yui, rg = await body(world, "yui", "白石结衣", ("结衣", "小衣"), tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        await ws.send_json({"type": "user_say", "text": "大家好呀"})
        await recv_until(ws, "user_said")
        await asyncio.sleep(0.05)
        speech = [p for p in mg if p.stream == "speech"]
        assert speech and speech[0].trust == Trust.OWNER and speech[0].text == "大家好呀"  # the host by default
        assert [p.stream for p in rg if p.payload.get("sender") == "owner"] == ["overheard"]
        await ws.send_json({"type": "user_say", "text": "小铃，你在做什么？"})
        await recv_until(ws, "user_said")
        await asyncio.sleep(0.05)
        assert rg[-1].stream == "speech" and rg[-1].text == "小铃，你在做什么？"
        assert mg[-1].stream == "overheard"


async def test_agents_hear_each_other_and_owner_presence(world, tmp_path):
    sora, mg = await body(world, "sora", "天野空", ("空",), tmp_path)
    yui, rg = await body(world, "yui", "白石结衣", ("结衣",), tmp_path)
    await sora.act("say", {"text": "铃，帮我拿一下乐谱"})
    assert rg[-1].stream == "speech" and rg[-1].trust == Trust.KNOWN and rg[-1].payload["sender"] == "sora"
    assert "not watching" in sora.observe()
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        assert "is watching" in sora.observe()
        await asyncio.sleep(0.05)
        # the host is greeted with a waking arrival (by day) or told on the presence stream (at night)
        assert any("opened the window" in p.text for p in mg if p.stream in ("presence", "arrival"))
        assert any("opened the window" in p.text for p in rg if p.stream == "presence")


@pytest.mark.spec("W-3")
@pytest.mark.spec("S-5")
async def test_mind_activity_is_mirrored_into_the_world(world, tmp_path):
    sora, _ = await body(world, "sora", "天野空", (), tmp_path)
    kernel = StubKernel()
    assert Composite([sora]).bindings == {("world", "kernel.events"): None}  # a body without a mind: nothing to mirror
    Composite([sora, kernel])  # bound to a kernel, the world follows its events
    events = kernel.events
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        await sora.act("move_to", {"zone": "sofa"})
        events.publish({"type": "status", "mind": "sora", "status": "thinking"})
        assert (await recv_until(ws, "status"))["status"] == "thinking"
        events.publish(
            {"type": "action", "mind": "sora", "data": {"name": "computer.run", "args": {"command": "python3 fib.py"}}}
        )
        assert (await recv_until(ws, "move"))["to"] == "desk"
        obj = await recv_until(ws, "object")
        assert obj["id"] == "computer" and "python3 fib.py" in obj["state"]["text"]
    assert "computer screen shows" in sora.observe()


async def test_models_are_served_safely(world, tmp_path):
    world.models_dir = tmp_path / "models"
    world.models_dir.mkdir()
    (world.models_dir / "sora.vrm").write_bytes(b"glTF")
    async with aiohttp.ClientSession() as s:
        r = await s.get(url(world, "/models/sora.vrm"))
        assert r.status == 200 and await r.read() == b"glTF"
        for bad in ("..%2Fsecret.vrm", "x.txt", "nothere.vrm"):
            assert (await s.get(url(world, f"/models/{bad}"))).status == 404


@pytest.mark.spec("W-4")
async def test_minds_run_without_the_world(home, journal, ledger):
    from mindform.house import House
    from mindform.llm.fake import FakeBackend

    cfg = home.config_path.read_text().replace('"self",', '"self", "world",')
    home.config_path.write_text(cfg)
    be = FakeBackend()
    house = House(
        [home],
        relay_port=0,
        heartbeat_seconds=0,
        ledger=ledger,
        backends={home.name: {"interactive": be, "background": be}},
    )  # world_port=None: no world
    await house.start()
    try:
        names = [m.name for m in house.minds[home.name].env.modules]
        assert "world" not in names and "user" in names and house.world is None
    finally:
        await house.stop()


async def test_cross_origin_viewers_are_rejected(world):
    async with aiohttp.ClientSession() as s:
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await s.ws_connect(url(world), headers={"Origin": "https://evil.example"})
        r = await s.get(url(world, "/voice/config"), headers={"Origin": "https://evil.example"})
        assert r.status == 403
        ok = await s.ws_connect(url(world), headers={"Origin": f"http://127.0.0.1:{world.port}"})
        assert (await ok.receive_json())["type"] == "snapshot"
        await ok.close()


async def test_a_token_is_required_beyond_localhost(tmp_path):
    w = World.load(clock=Clock(), host="127.0.0.2", port=0, static_dir=tmp_path / "nodist")
    await w.start()
    try:
        assert w.access_token
        base = f"http://127.0.0.2:{w.port}"
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:  # like a browser
            assert (await s.get(base + "/")).status == 403
            with pytest.raises(aiohttp.WSServerHandshakeError):
                await s.ws_connect(base + "/ws")
            r = await s.get(base + f"/?token={w.access_token}")
            assert r.status == 200
            ws = await s.ws_connect(base + "/ws")  # the cookie set by the first page load is enough now
            assert (await ws.receive_json())["type"] == "snapshot"
            await ws.close()
    finally:
        await w.stop()


async def test_model_symlinks_out_of_the_models_dir_are_not_served(world, tmp_path):
    world.models_dir = tmp_path / "models"
    world.models_dir.mkdir()
    secret = tmp_path / "secret.vrm"
    secret.write_bytes(b"SECRET")
    (world.models_dir / "evil.vrm").symlink_to(secret)
    async with aiohttp.ClientSession() as s:
        assert (await s.get(url(world, "/models/evil.vrm"))).status == 404


async def test_addressed_mind_without_voice_module_still_hears_it(world, tmp_path):
    from mindform.env.voice import VoiceEnv
    from mindform.rx import Coalescer

    _, mg = await body(world, "sora", "天野空", ("空",), tmp_path)
    _, rg = await body(world, "yui", "白石结衣", ("小衣",), tmp_path)
    mv = []
    voice = VoiceEnv(world, "sora")
    d = tmp_path / "mv"
    d.mkdir()
    await voice.start(EnvContext(mind="sora", emit=mv.append, clock=Clock(), state_dir=d))
    world._ear = Coalescer(world._utterance, quiet_s=0.05, max_wait_s=1.0)
    await world.voice("小铃，帮我开灯")
    await asyncio.sleep(0.15)
    assert rg and rg[-1].stream == "speech" and rg[-1].trust == Trust.OWNER  # yui has no voice module
    assert mv == [] and mg[-1].stream == "overheard"


@pytest.mark.spec("W-5")
async def test_one_speaker_at_a_time(world, tmp_path):
    sora, _ = await body(world, "sora", "天野空", (), tmp_path)
    yui, _ = await body(world, "yui", "白石结衣", (), tmp_path)
    async with aiohttp.ClientSession() as s, s.ws_connect(url(world)) as ws:
        await recv_until(ws, "snapshot")
        t0 = asyncio.get_running_loop().time()
        # both speak at once; the second line waits until the first one has been said
        await asyncio.gather(sora.act("say", {"text": "一二三四五六七"}), yui.act("say", {"text": "好"}))
        first = await recv_until(ws, "say")
        second = await recv_until(ws, "say")
        dt = asyncio.get_running_loop().time() - t0
        assert {first["agent"], second["agent"]} == {"sora", "yui"}
        assert dt >= first["duration_ms"] / 1000  # the second line came after the first one ended


@pytest.mark.spec("W-5")
async def test_minds_talking_to_each_other_cool_down(world, tmp_path, monkeypatch):
    import mindform.world as world_mod

    monkeypatch.setattr(world_mod, "FLOOR_GAP_S", 0.0)
    monkeypatch.setattr(world, "_floor_free_at", 0.0)
    sora, _ = await body(world, "sora", "天野空", ("空",), tmp_path)
    yui, rg = await body(world, "yui", "白石结衣", ("小衣",), tmp_path)
    for i in range(6):
        world._floor_free_at = 0.0
        await world.say("sora", f"小铃{i}", duration_ms=1)
    streams = [p.stream for p in rg if p.payload.get("sender") == "sora"]
    assert streams == ["speech"] * 4 + ["overheard"] * 2
    await world.user_say("大家继续聊吧")  # the owner joins: the minds may answer each other again
    world._floor_free_at = 0.0
    await world.say("sora", "小铃，再来", duration_ms=1)
    assert rg[-1].stream == "speech"
