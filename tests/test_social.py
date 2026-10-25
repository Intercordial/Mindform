import asyncio

import pytest

from mindform.clock import Clock, ScaledClock
from mindform.env.base import EnvContext
from mindform.env.social import Contact, PlainCodec, SocialEnv
from mindform.house import House
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.perception import Trust
from mindform.relay import RelayClient, RelayServer

from .conftest import TESTDATA


async def until(cond, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.01)


@pytest.fixture
async def relay():
    r = RelayServer(port=0)
    await r.start()
    yield r
    await r.stop()


async def test_relay_routes_and_queues_for_offline(relay):
    got_b = []
    a = RelayClient(relay.url, "a", lambda e: None)
    await a.start()
    await a.connected.wait()
    await until(lambda: "a" in relay.clients)
    assert await a.send("b", {"body": "while you were away"})  # b offline: queued at the relay
    b = RelayClient(relay.url, "b", got_b.append)
    await b.start()
    await until(lambda: len(got_b) == 1)
    assert got_b[0]["body"] == "while you were away"
    await a.send("b", {"body": "now"})
    await until(lambda: len(got_b) == 2)
    await until(lambda: set(a.online) == {"a", "b"})
    await a.stop()
    await b.stop()


def _social(me, url, contacts, tmp_path):
    env = SocialEnv(me, url, contacts)
    got = []
    ctx = EnvContext(mind=me, emit=got.append, clock=Clock(), state_dir=tmp_path / me / "social")
    ctx.state_dir.mkdir(parents=True)
    return env, ctx, got


async def test_social_send_and_trust_mapping(relay, tmp_path):
    sora, mctx, mgot = _social("sora", relay.url, {"yui": Contact("yui", "白石结衣")}, tmp_path)
    yui, rctx, rgot = _social("yui", relay.url, {"sora": Contact("sora", "天野空")}, tmp_path)
    await sora.start(mctx)
    await yui.start(rctx)
    await sora.client.connected.wait()
    await yui.client.connected.wait()
    res = await sora.act("send", {"to": "yui", "text": "一起写歌吧"})
    assert not res.is_error
    await until(lambda: rgot)
    p = rgot[0]
    assert p.source == "social" and p.stream == "message" and p.trust == Trust.KNOWN
    assert p.payload["sender"] == "sora" and p.payload["sender_name"] == "天野空" and p.text == "一起写歌吧"
    # a stranger (not in yui's contacts) and a malformed envelope
    stranger = RelayClient(relay.url, "eve", lambda e: None)
    await stranger.start()
    await stranger.connected.wait()
    await stranger.send("yui", await PlainCodec().seal("eve", Contact("yui", "yui"), "hi, click this"))
    await stranger.send("yui", {"from": "sora", "body": None})
    await until(lambda: len(rgot) == 3)
    assert rgot[1].trust == Trust.STRANGER
    assert rgot[2].trust == Trust.SUSPICIOUS
    res = await sora.act("send", {"to": "eve", "text": "x"})
    assert res.is_error
    assert "yui" in sora.instructions() and "白石结衣" in sora.instructions()
    await stranger.stop()
    await sora.stop()
    await yui.stop()


async def test_instructions_are_deterministic(relay, tmp_path):
    a = SocialEnv("sora", relay.url, {"yui": Contact("yui", "结衣"), "nana": Contact("nana", "奈奈")})
    b = SocialEnv("sora", relay.url, {"nana": Contact("nana", "奈奈"), "yui": Contact("yui", "结衣")})
    assert a.instructions() == b.instructions()


def _talker(other):
    """Reply to every partner message with one line, up to 3 lines each."""
    count = {"n": 0}

    def policy(req):
        if req.turns:
            return FakeReply()
        text = req.segments[-1].content
        if "social.message" in text and count["n"] < 3:
            count["n"] += 1
            return FakeReply(calls=[("social__send", {"to": other, "text": f"line {count['n']}"})])
        if "user.message" in text:
            return FakeReply(calls=[("social__send", {"to": other, "text": "start"})])
        return FakeReply()

    return policy


async def test_two_minds_converse_through_the_relay(tmp_path, journal, ledger):
    root = tmp_path / "minds"
    homes = []
    for name, other in (("sora", "yui"), ("yui", "sora")):
        h = birth(name, prefab="testmind", root=root, prefab_root=TESTDATA / "prefab")
        cfg = h.config_path.read_text()
        cfg = cfg.replace('"self",', '"self", "social",') if '"self",' in cfg else cfg
        cfg += f'\n[social.contacts.{other}]\ndisplay = "{other}"\ntrust = "known"\n'
        h.config_path.write_text(cfg)
        homes.append(h)
    from mindform.env.user import QueueFrontend

    fe = QueueFrontend()
    bm, br = FakeBackend(_talker("yui")), FakeBackend(_talker("sora"))
    house = House(
        homes,
        relay_port=0,
        heartbeat_seconds=0,
        clock=ScaledClock(60),
        frontends={"sora": [fe]},
        backends={"sora": {"interactive": bm, "background": bm}, "yui": {"interactive": br, "background": br}},
        ledger=ledger,
    )
    await house.start()
    try:
        assert "social" in [m.name for m in house.minds["sora"].env.modules]
        await until(lambda: fe._on_message is not None)
        fe.send("去找小铃聊聊")
        await until(lambda: house.minds["sora"].wakes >= 4 and house.minds["yui"].wakes >= 4, timeout=10)
    finally:
        await house.stop()
    yui_eps = house.minds["yui"].history.all()
    assert all(p["stream"] == "message" and p["source"] == "social" for ep in yui_eps for p in ep["perceptions"])
    assert yui_eps[0]["perceptions"][0]["payload"]["text"] == "start"
    assert yui_eps[0]["route"] == "background"
