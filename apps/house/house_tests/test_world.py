"""The interaction layer on Xirang (M7): [W-1]..[W-5] per plot, through the owner's window (the Gateway) and the
minds' Xirang environments over a local deployment (registry, plot server seeded with Sora's house).

What the M6 studio did in one process now spans the plot server (the world model, the speaking floor per area),
the Gateway (the viewers' snapshot and stream, the owner's window presence, the [W-10] guard) and each mind's
XirangEnv (perception, the cooldown between minds, mirroring)."""

import asyncio
import contextlib
from collections.abc import AsyncIterator

import aiohttp
import pytest

from house_tests.bodies import bodies
from house_tests.test_gateway import OWNER, Window, first, present, recv, started, until, window
from house_tests.test_kernel import StubKernel
from mindform.env.compose import Composite
from mindform.keys import fingerprint
from mindform.perception import Trust
from mindform.rx import Coalescer
from xirang.plotserver import FLOOR_GAP_S
from xirang.sky import daylight_at
from xirang_tests.fixtures import HOUSE
from xirang_tests.test_plotserver import refill


@contextlib.asynccontextmanager
async def viewer(x: Window) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
    """A browser on the owner's window, past its first messages, with the owner's window presence open."""
    async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
        await first(ws)
        await until(lambda: x.gw._present is not None)
        yield ws


async def silent(ws, kind: str, wait: float = 0.3) -> bool:
    """True if no `kind` message reaches the viewer within `wait` seconds (real time)."""
    try:
        await recv(ws, kind, timeout=wait)
    except TimeoutError:
        return True
    return False


def test_daylight_curve():
    assert daylight_at(3) == 0 and daylight_at(12) == 1 and daylight_at(22) == 0
    assert 0 < daylight_at(6.5) < 1 and 0 < daylight_at(17.5) < 1


@pytest.mark.spec("W-1")
async def test_viewer_gets_snapshot_and_sees_actions(tmp_path):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", aliases=("空",))
        fp = fingerprint(sora.key)
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)  # the snapshot: the window's nine plots, the house with its people
            house = plots[HOUSE]
            assert house["presences"][0]["id"] == fp and house["presences"][0]["zone"] == "desk"
            assert {z["id"] for z in house["info"]["zones"]} >= {"desk", "sofa", "window", "cherry"}
            assert (await sora.act("move_to", zone="window")).startswith("walked")
            assert (await recv(ws, "move")) == {"type": "move", "plot": [0, 0], "agent": fp, "to": "window"}
            await sora.act("say", text="夕阳好漂亮")
            say = await recv(ws, "say")
            assert say["agent"] == fp and say["text"] == "夕阳好漂亮" and say["plot"] == [0, 0]
            line = x.gw.transcript[-1]  # replayed to later viewers with her avatar (her colour before her plot came)
            assert line["agent"] == fp and line["avatar"] == "char/sora"
            await sora.act("emote", expression="happy", gesture="wave")
            emote = await recv(ws, "emote")
            assert emote["expression"] == "happy" and emote["gesture"] == "wave"
            assert "moon" in await sora.fails("move_to", zone="moon")


@pytest.mark.spec("W-2")
async def test_owner_speech_wakes_the_addressee_and_others_overhear(tmp_path):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", aliases=("空", "小空"))
        yui = await body("yui", "白石结衣", aliases=("结衣", "小衣"), zone="sofa")
        async with viewer(x) as ws:
            await ws.send_json({"type": "user_say", "text": "大家好呀"})  # through the owner's window presence
            await recv(ws, "user_said")
            speech = (await until(lambda: sora.on("speech", Trust.OWNER)))[0]
            assert speech.text == "大家好呀" and speech.payload["sender_name"] == OWNER  # the primary mind by default
            await until(lambda: yui.on("overheard", Trust.OWNER))
            assert [p.stream for p in yui.got if p.trust == Trust.OWNER and p.kind == "speech"] == ["overheard"]
            await ws.send_json({"type": "user_say", "text": "小铃，你在做什么？"})
            await recv(ws, "user_said", lambda m: m["text"] == "小铃，你在做什么？")
            line = (await until(lambda: yui.on("speech", Trust.OWNER)))[-1]
            assert line.text == "小铃，你在做什么？"
            await until(lambda: len(sora.on("overheard", Trust.OWNER)) == 1)
            assert sora.on("overheard", Trust.OWNER)[0].text == "小铃，你在做什么？"
            # spoken utterances follow attention [V-5]: the typed line engaged yui, so a hands-free follow-up that
            # names nobody is for her; once the conversation is over, it is for nobody and both overhear it; with
            # push-to-talk it is for the primary mind
            await x.gw.dispatch_utterance("我也想去", hands_free=True)
            assert (await until(lambda: yui.on("speech", Trust.OWNER)))[-1].text == "我也想去"
            await x.w.clock.advance(100)
            await x.gw.dispatch_utterance("今天好累啊", hands_free=True)
            await until(lambda: len(sora.on("overheard", Trust.OWNER)) == 3)
            await until(lambda: [p.text for p in yui.on("overheard", Trust.OWNER)][-1:] == ["今天好累啊"])
            await x.w.clock.advance(100)
            await x.gw.dispatch_utterance("在吗")
            assert (await until(lambda: sora.on("speech", Trust.OWNER)))[-1].text == "在吗"
            assert [p.text for p in yui.on("speech", Trust.OWNER)] == ["小铃，你在做什么？", "我也想去"]


async def test_agents_hear_each_other_and_owner_presence(tmp_path):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", aliases=("空",))
        yui = await body("yui", "白石结衣", aliases=("结衣",), zone="sofa")
        await sora.act("say", text="铃，帮我拿一下乐谱")
        heard = (await until(lambda: yui.on("speech")))[-1]
        assert heard.trust == Trust.KNOWN and heard.payload["sender_name"] == "Sora"  # her contact's name for her
        assert heard.payload["sender"] == f"key:{fingerprint(sora.key)}"
        assert "is not watching" in sora.env.observe()
        async with viewer(x):
            await until(lambda: "is watching" in sora.env.observe())
            # the primary mind is greeted with a waking arrival (by day); both see the window open
            await until(lambda: any("opened the window" in p.text for p in sora.on("presence")))
            await until(lambda: any("opened the window" in p.text for p in yui.on("presence")))
            assert [p.stream for p in sora.got].count("arrival") == 1 and not yui.on("arrival")


@pytest.mark.spec("W-3")
@pytest.mark.spec("S-5")
async def test_mind_activity_is_mirrored_into_the_world(tmp_path):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", kernel=False)
        alone = Composite([sora.env, sora.identity])  # a body without a mind: nothing to mirror
        assert alone.bindings == {("xirang", "identity"): sora.identity, ("xirang", "kernel.events"): None}
        kernel = StubKernel()
        Composite([sora.env, sora.identity, kernel])  # bound to a kernel, the body follows its events
        events = kernel.events
        async with viewer(x) as ws:
            await sora.act("move_to", zone="sofa")
            events.publish({"type": "status", "mind": "sora", "status": "thinking"})
            assert (await recv(ws, "status", lambda m: m["status"] == "thinking"))["agent"] == fingerprint(sora.key)
            run = {"name": "computer.run", "args": {"command": "python3 fib.py"}}
            events.publish({"type": "action", "mind": "sora", "data": run})
            assert (await recv(ws, "move", lambda m: m["to"] == "desk"))["agent"] == fingerprint(sora.key)
            screen = await recv(ws, "element", lambda m: m["id"] == "computer")
            assert "python3 fib.py" in screen["state"]["text"]  # the std computer's own use, `show`
        await until(lambda: "computer screen shows" in sora.env.observe())


async def test_models_are_served_safely(tmp_path):
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        x.gw.models_dir.mkdir()
        (x.gw.models_dir / "sora.vrm").write_bytes(b"glTF")
        r = await s.get(x.url("/models/sora.vrm"))
        assert r.status == 200 and await r.read() == b"glTF"
        for bad in ("..%2Fsecret.vrm", "x.txt", "nothere.vrm"):
            assert (await s.get(x.url(f"/models/{bad}"))).status == 404


@pytest.mark.spec("W-4")
async def test_minds_run_without_the_world(home, journal, ledger):
    from mindform.house import House
    from mindform.llm.fake import FakeBackend

    cfg = home.config_path.read_text().replace('"self",', '"self", "xirang",')
    home.config_path.write_text(cfg)
    be = FakeBackend()
    house = House(
        [home],
        relay_port=0,
        heartbeat_seconds=0,
        ledger=ledger,
        registry_port=0,
        plot_port=0,
        backends={home.name: {"interactive": be, "background": be}},
    )  # world_port=None: no Xirang, no window
    await house.start()
    try:
        names = [m.name for m in house.minds[home.name].env.modules]
        assert "xirang" not in names and "user" in names and house.gateway is None and house.node is None
    finally:
        await house.stop()


async def test_cross_origin_viewers_are_rejected(tmp_path):
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await s.ws_connect(x.url(), headers={"Origin": "https://evil.example"})
        r = await s.get(x.url("/voice/config"), headers={"Origin": "https://evil.example"})
        assert r.status == 403
        ok = await s.ws_connect(x.url(), headers={"Origin": f"http://127.0.0.1:{x.gw.port}"})
        assert (await ok.receive_json())["type"] == "world"
        await ok.close()


async def test_a_token_is_required_beyond_localhost(tmp_path):
    async with window(tmp_path, host="127.0.0.2") as x:
        assert x.gw.access_token
        base = f"http://127.0.0.2:{x.gw.port}"
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:  # like a browser
            assert (await s.get(base + "/")).status == 403
            with pytest.raises(aiohttp.WSServerHandshakeError):
                await s.ws_connect(base + "/ws", origin=base)
            r = await s.get(base + f"/?token={x.gw.access_token}")
            assert r.status == 200
            ws = await s.ws_connect(base + "/ws", origin=base)  # the cookie set by the first page load is enough now
            assert (await ws.receive_json())["type"] == "world"
            await ws.close()


async def test_model_symlinks_out_of_the_models_dir_are_not_served(tmp_path):
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        x.gw.models_dir.mkdir()
        secret = tmp_path / "secret.vrm"
        secret.write_bytes(b"SECRET")
        (x.gw.models_dir / "evil.vrm").symlink_to(secret)
        assert (await s.get(x.url("/models/evil.vrm"))).status == 404


async def test_addressed_mind_without_voice_module_still_hears_it(tmp_path):
    from mindform.env.voice import VoiceEnv

    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", aliases=("空",))
        yui = await body("yui", "白石结衣", aliases=("小衣",), zone="sofa")
        mv = await started(VoiceEnv(x.gw, "sora"), tmp_path, "sora")  # only sora has a voice module
        x.gw._ear = Coalescer(x.gw._utterance, quiet_s=0.05, max_wait_s=1.0)
        async with viewer(x):
            await x.gw.voice("小铃，帮我开灯")
            line = (await until(lambda: yui.on("speech", Trust.OWNER)))[0]  # yui has none: the say reaches her
            assert line.text == "小铃，帮我开灯"
            await until(lambda: sora.on("overheard", Trust.OWNER))
            assert mv == []  # not addressed to sora


@pytest.mark.spec("W-5")
@pytest.mark.spec("W-6")
async def test_one_speaker_at_a_time(tmp_path):
    async with window(tmp_path, minds=("sora", "yui", "nana")) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空")
        yui = await body("yui", "白石结衣", zone="sofa")
        nana = await body("nana", "水濑奈奈", zone="cherry")  # in the garden: another area, another floor
        async with viewer(x) as ws:
            # both speak at once in the studio; the second line waits until the first one has been said
            lines = [asyncio.create_task(m.act("say", text=t)) for m, t in ((sora, "一二三四五六七"), (yui, "好"))]
            one = await recv(ws, "say")
            assert await silent(ws, "say")  # nobody else in the studio while it is being said ...
            await nana.act("say", text="樱花开了")  # ... but the garden has a floor of its own
            assert (await recv(ws, "say"))["area"] == "garden"
            await x.w.clock.advance(one["duration_ms"] / 1000 + FLOOR_GAP_S)
            two = await recv(ws, "say", lambda m: m["area"] == "studio")
            await asyncio.gather(*lines)
            assert {one["agent"], two["agent"]} == {fingerprint(sora.key), fingerprint(yui.key)}
            assert one["area"] == two["area"] == "studio"


@pytest.mark.spec("W-5")
async def test_minds_talking_to_each_other_cool_down(tmp_path):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", aliases=("空",))
        yui = await body("yui", "白石结衣", aliases=("小衣",), zone="sofa")
        for i in range(6):
            await sora.act("say", text=f"小铃{i}")
            await until(lambda n=i + 1: len(yui.on(trust=Trust.KNOWN)) == n)
            await refill(x.w, 12)  # the floor is free again, the plot server's rate limit refilled
        assert [p.stream for p in yui.on(trust=Trust.KNOWN)] == ["speech"] * 4 + ["overheard"] * 2
        async with viewer(x):
            await x.gw.user_say("大家继续聊吧")  # the owner joins: the minds may answer each other again
            await until(lambda: [p for p in yui.on(trust=Trust.OWNER) if p.kind == "speech"])
            await refill(x.w, 12)
            await sora.act("say", text="小铃，再来")
            await until(lambda: len(yui.on(trust=Trust.KNOWN)) == 7)
            assert yui.on(trust=Trust.KNOWN)[-1].stream == "speech"
            assert present(x.w, HOUSE, x.w.owner.key) is not None
