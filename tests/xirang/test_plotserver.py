"""The reference plot server over real sockets: sessions, presences, movement, speech floors and privacy, uses
through the standard scripts, script failures, building and its permissions, assets, timers and persistence
[X-6], [X-7], [X-15]..[X-21], [X-23]..[X-28], [X-30]."""

from __future__ import annotations

import asyncio
import json

import aiohttp
import pytest

from mindform import canon
from mindform.keys import b64
from mindform.xirang import assets, plotinfo, protocol, vocab
from mindform.xirang.plotclient import PlotClient, PlotError, PlotRefused
from mindform.xirang.plotserver import PlotServer
from mindform.xirang.records import Rejected
from tests.xirang.fixtures import HOUSE, MEADOW, PLOTS, Conn, Inbox, XirangWorld, participant, xirang_world
from tests.xirang.test_assets import glb, png

STRANGER = "stranger"


@pytest.fixture
async def w(tmp_path):
    async with xirang_world(tmp_path) as world:
        yield world


async def entered(w: XirangWorld, who, plot=HOUSE, at: str | None = None, **kw) -> Conn:
    conn = await w.connect(who, **kw)
    await conn.client.enter(plot, at=at)
    return conn


async def element(author, eid: str | None, kind: str, pos, area: str, *, zone: str | None = None, yaw=0, **params):
    el = {"kind": kind, "pos": pos, "yaw": yaw, "params": params, "area": area}
    if eid is not None:
        el["id"] = eid
    if zone is not None:
        el["zone"] = zone
    return await plotinfo.sign_element(author.scoped("element"), el)


async def build(conn: Conn, plot, *ops) -> dict:
    return await conn.client.act("build", plot, ops=list(ops))


def say(conn: Conn, plot=HOUSE, text: str = "hello", duration_ms: int = 1800, **kw):
    return conn.client.act("say", plot, text=text, duration_ms=duration_ms, **kw)


async def refill(w: XirangWorld, seconds: float = 3.0) -> None:
    """Let the token buckets refill (the server's rate limits run on the injected clock)."""
    await w.clock.advance(seconds)


# ---- sessions [X-7] [X-20] -----------------------------------------------------------------------------------
async def raw_auth(w: XirangWorld, who, *, endpoint=None, world=None, signed_endpoint=None, signed_world=None,
                   cert=None, sig=None, name="someone", headers=None) -> dict:  # fmt: skip
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(w.server.endpoint, headers=headers or {}) as ws:
            hello = await ws.receive_json(timeout=5)
            assert hello["t"] == "hello" and hello["world"] == w.world and hello["endpoint"] == w.server.endpoint
            signature = sig or await protocol.sign_session(
                who.world, hello["nonce"], signed_endpoint or w.server.endpoint, signed_world or w.world
            )
            auth = {"t": "auth", "key": who.key, "name": name, "avatar": None, "cert": cert,
                    "endpoint": endpoint or w.server.endpoint, "sig": signature}  # fmt: skip
            if world is not None:
                auth["world"] = world
            await ws.send_json(auth)
            return await ws.receive_json(timeout=5)


async def test_a_signed_session_is_welcomed(w):
    reply = await raw_auth(w, participant("a"))
    assert reply == {"t": "welcome", "plots": [[0, 0], [1, 0]]}


@pytest.mark.spec("X-20")
async def test_bad_sessions_are_refused(w):
    who = participant("a")
    assert (await raw_auth(w, who, sig=b64(bytes(64))))["code"] == "bad_auth"
    other = "ws://127.0.0.1:1/xirang"  # a session signed for another server cannot be relayed here
    assert (await raw_auth(w, who, signed_endpoint=other))["code"] == "bad_auth"
    assert (await raw_auth(w, who, endpoint=other, signed_endpoint=other))["code"] == "bad_auth"
    assert (await raw_auth(w, who, signed_world="0" * 16))["code"] == "bad_auth"  # signed for another world
    assert (await raw_auth(w, who, world="0" * 16, signed_world="0" * 16))["code"] == "wrong_world"
    assert (await raw_auth(w, who, name="  "))["code"] == "bad_auth"
    bad_cert = await protocol.issue_cert(participant("op").scoped("cert"), participant("b").key, w.clock.now())
    assert (await raw_auth(w, who, cert=bad_cert))["code"] == "bad_auth"  # someone else's certificate


async def test_the_client_aborts_on_another_world_or_endpoint(w):
    who = participant("a")
    wrong_world = PlotClient(w.server.endpoint, signer=who.world, world="0" * 16, name="a", clock=w.clock)
    with pytest.raises(PlotRefused) as e:
        await wrong_world.connect()
    assert e.value.code == "wrong_world"
    port = w.server.port
    alias = PlotClient(f"ws://localhost:{port}/xirang", signer=who.world, world=w.world, name="a", clock=w.clock)
    with pytest.raises(PlotRefused) as e:
        await alias.connect()
    assert e.value.code == "wrong_endpoint"


@pytest.mark.spec("W-10")
async def test_browser_origins_are_refused(w):
    with pytest.raises(aiohttp.WSServerHandshakeError) as e:
        await raw_auth(w, participant("a"), headers={"Origin": "http://127.0.0.1:8770"})
    assert e.value.status == 403


async def test_an_allowed_origin_gets_in(tmp_path):
    async with xirang_world(tmp_path, server_kw={"public_origins": ("https://viewer.example",)}) as w:
        reply = await raw_auth(w, participant("a"), headers={"Origin": "https://viewer.example"})
        assert reply["t"] == "welcome"


@pytest.mark.spec("X-7")
@pytest.mark.spec("X-37")
@pytest.mark.spec("X-39")
async def test_suspended_and_denylisted_keys_are_refused(w):
    steward = w.owner.steward
    bad, listed = participant("bad"), participant("listed")
    await w.submit(steward, "suspend", target={"key": bad.key}, reason="abuse")
    await w.publish_denylist(2, keys=[listed.key])
    assert (await raw_auth(w, bad))["code"] == "suspended"
    assert (await raw_auth(w, listed))["code"] == "denylisted"
    with pytest.raises(PlotRefused) as e:
        await w.connect(bad)
    assert e.value.code == "suspended"


@pytest.mark.spec("X-7")
async def test_a_sanction_against_an_operator_reaches_its_agents(w):
    operator, agent, carried = participant("operator"), participant("agent"), participant("carried")
    await w.certify(operator, agent)  # in the registry: refused even without showing the certificate
    shown = await protocol.issue_cert(operator.scoped("cert"), carried.key, w.clock.now())  # only shown
    assert (await raw_auth(w, agent))["t"] == "welcome"
    await w.submit(w.owner.steward, "suspend", target={"key": operator.key}, reason="abuse")
    assert (await raw_auth(w, agent))["code"] == "suspended"
    assert (await raw_auth(w, carried, cert=shown))["code"] == "suspended"
    assert (await raw_auth(w, carried))["t"] == "welcome"  # without the certificate it is a stranger
    await w.publish_denylist(2, keys=[operator.key])
    await w.submit(w.owner.steward, "unsuspend", target={"key": operator.key}, reason="mistake")
    assert (await raw_auth(w, agent))["code"] == "denylisted"
    assert (await raw_auth(w, carried, cert=shown))["code"] == "denylisted"


async def test_capacity_keeps_slots_for_reserved_keys(w):
    w.server.max_sessions = 2
    for i in range(2):
        await w.connect(participant(f"visitor{i}"))
    assert (await raw_auth(w, participant("third")))["code"] == "capacity"
    # the holder, its agents, its operator and the prober always get in
    await w.connect(w.owner)
    await w.connect(w.minds["sora"])
    assert (await raw_auth(w, participant("prober")))["t"] == "welcome"
    w.server.max_sessions, w.server.max_per_ip = 10, 2
    assert (await raw_auth(w, participant("fourth")))["code"] == "capacity"  # 2 ordinary sessions from 127.0.0.1


async def test_sessions_must_authenticate_in_time(w, monkeypatch):
    from mindform.xirang import plotserver

    monkeypatch.setattr(plotserver, "AUTH_DEADLINE_S", 0.2)
    async with aiohttp.ClientSession() as session, session.ws_connect(w.server.endpoint) as ws:
        assert (await ws.receive_json(timeout=5))["t"] == "hello"
        msg = await ws.receive(timeout=5)
        assert msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING)


# ---- requests ------------------------------------------------------------------------------------------------
@pytest.mark.spec("X-17")
@pytest.mark.spec("X-18")
async def test_subscribe_get_and_unsubscribe(w):
    c = await w.connect(participant("watcher"))
    assert await c.client.subscribe([HOUSE, MEADOW, (5, 5)]) == [HOUSE, MEADOW]
    snaps = [await c.inbox.wait_for("snapshot", plot=p) for p in (HOUSE, MEADOW)]
    kinds = vocab.KindResolver.from_vocabs([await w.registry.doc("vocab")])
    for snap in snaps:
        assert plotinfo.verify_snapshot(snap["snapshot"], w.owner.key, snap["plot"], kinds, w.server.params)
    got = await c.client.get(HOUSE)
    assert got["snapshot"]["holder"] == w.owner.key and got["presences"] == []
    assert any(el["id"] == "lanterns" for el in got["snapshot"]["info"]["elements"])
    with pytest.raises(PlotError) as e:
        await c.client.get((5, 5))
    assert e.value.code == "not_served"
    await c.client.unsubscribe([HOUSE])
    sora = await entered(w, w.minds["sora"], at="desk")
    assert await c.inbox.nothing(lambda m: m["t"] == "joined" and m["plot"] == [0, 0])
    await sora.client.move(HOUSE, zone="window")
    assert await c.inbox.nothing("moved")


async def test_bad_requests_get_errors(w):
    c = await w.connect(participant("a"))
    for t, fields, code in [
        ("dance", {}, "bad_request"),
        ("get", {"plot": "0,0"}, "bad_request"),
        ("subscribe", {"plots": []}, "bad_request"),
        ("subscribe", {"plots": [[0, 0]] * 17}, "bad_request"),
        ("move", {"plot": [0, 0], "zone": "desk"}, "not_present"),
        ("act", {"action": {"type": "say"}}, "bad_action"),
        ("enter", {"action": None}, "bad_action"),
    ]:
        with pytest.raises(PlotError) as e:
            await c.client.request(t, **fields)
        assert e.value.code == code, (t, fields)
        await refill(w, 1)


async def test_requests_are_rate_limited_per_session(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    codes = []
    for _ in range(14):
        try:
            await sora.client.look(HOUSE, None)
            codes.append("ok")
        except PlotError as e:
            codes.append(e.code)
    assert codes[:9] == ["ok"] * 9 and "rate_limited" in codes  # a burst of 10 (the enter took one), 5 per second
    await w.clock.advance(1)
    await sora.client.look(HOUSE, "computer")  # refilled on the clock


async def test_concurrent_requests_are_matched_by_rid(w):
    c = await w.connect(participant("a"))
    await c.client.subscribe([HOUSE])
    w.server.rates["fetch"] = (1.0, 20.0)
    c2 = await w.connect(participant("b"))
    results = await asyncio.gather(*(c2.client.get(p) for p in [HOUSE, MEADOW, HOUSE, MEADOW, HOUSE]))
    assert [r["snapshot"]["plot"] for r in results] == [[0, 0], [1, 0], [0, 0], [1, 0], [0, 0]]


# ---- presences [X-18] [X-19] ---------------------------------------------------------------------------------
@pytest.mark.spec("X-20")
async def test_enter_and_leave_are_signed_and_relayed(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    sora = await w.connect(w.minds["sora"], avatar="char/sora")
    reply = await sora.client.enter(HOUSE, at="desk")
    p = reply["presence"]
    assert (p["zone"], p["area"], p["avatar"], p["window"]) == ("desk", "studio", "char/sora", False)
    assert protocol.check_cert(p["cert"], sora.key, w.clock.now())  # presented as an agent [X-7]
    joined = await watcher.inbox.wait_for("joined")
    assert joined["presence"]["key"] == sora.key and joined["action"]["type"] == "enter"
    assert protocol.check_action(joined["action"]) is None
    assert (await sora.inbox.wait_for("snapshot"))["plot"] == [0, 0]  # entering subscribes
    await sora.client.leave(HOUSE)
    left = await watcher.inbox.wait_for("left")
    assert left["key"] == sora.key and left["action"]["type"] == "leave"
    assert (await watcher.client.get(HOUSE))["presences"] == []
    with pytest.raises(PlotError) as e:
        await sora.client.leave(HOUSE)
    assert e.value.code == "not_present"


@pytest.mark.spec("X-18")
async def test_one_presence_per_server(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE, MEADOW])
    sora = await entered(w, w.minds["sora"], at="desk")
    await sora.client.enter(MEADOW, at="west_gate")  # inside the estate: no reconnect, the old presence goes
    left = await watcher.inbox.wait_for(lambda m: m["t"] == "left" and m["plot"] == [0, 0])
    assert left["key"] == sora.key and left["action"] is None and left["reason"] == "moved"
    assert [p["key"] for p in (await watcher.client.get(MEADOW))["presences"]] == [sora.key]
    assert (await watcher.client.get(HOUSE))["presences"] == []
    await refill(w)
    # entering again where one already is replaces the presence (no second one)
    await sora.client.enter(MEADOW, at="well")
    presences = (await watcher.client.get(MEADOW))["presences"]
    assert len(presences) == 1 and presences[0]["zone"] == "well"


@pytest.mark.spec("X-19")
async def test_a_refused_entry_keeps_the_old_presence(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    stranger = await entered(w, participant(STRANGER), HOUSE)  # at the spawn
    await build(owner, MEADOW, {"op": "ban", "key": stranger.key})
    with pytest.raises(PlotError) as e:
        await stranger.client.enter(MEADOW, at="west_gate")
    assert e.value.code == "banned"
    with pytest.raises(PlotError) as e:
        await stranger.client.enter(MEADOW, at="center")
    assert e.value.code in ("banned", "not_permitted")
    assert [p["key"] for p in (await owner.client.get(HOUSE))["presences"]] == [stranger.key]


@pytest.mark.spec("X-19")
async def test_where_one_may_come_in(w):  # design 17.8
    stranger = await w.connect(participant(STRANGER))
    p = (await stranger.client.enter(HOUSE))["presence"]
    assert (p["zone"], p["area"]) == ("garden_path", "grounds")  # the spawn
    await stranger.client.enter(HOUSE, at="east_gate")  # a gate
    with pytest.raises(PlotError) as e:
        await stranger.client.enter(HOUSE, at="desk")
    assert e.value.code == "not_permitted"
    with pytest.raises(PlotError) as e:
        await stranger.client.enter(HOUSE, at="attic")
    assert e.value.code == "unknown_zone"
    sora = await w.connect(w.minds["sora"])  # the holder's agent may come in anywhere
    assert (await sora.client.enter(HOUSE, at="desk"))["presence"]["zone"] == "desk"
    owner = await w.connect(w.owner)
    assert (await owner.client.enter(HOUSE, at="sofa"))["presence"]["zone"] == "sofa"
    grantee = participant("grantee")
    grant = await plotinfo.make_grant(w.owner.holder, grantee.key, [0, 0, 10, 10], ["build"], HOUSE)
    await build(owner, HOUSE, {"op": "grant", "grant": grant})
    g = await w.connect(grantee)
    assert (await g.client.enter(HOUSE, at="bookshelf"))["presence"]["zone"] == "bookshelf"


@pytest.mark.spec("X-8")
async def test_the_owners_window(w):  # design 17.2
    owner = await w.connect(w.owner)
    p = (await owner.client.enter(HOUSE, window=True))["presence"]
    assert p["window"] is True and p["zone"] is None and p["pos"] is None and p["area"] is None
    for who in (participant(STRANGER), w.minds["sora"]):  # only the holder (or its operator) has a window
        c = await w.connect(who)
        with pytest.raises(PlotError) as e:
            await c.client.enter(HOUSE, window=True)
        assert e.value.code == "not_permitted"
    play = {"element": "keyboard_instrument", "notes": "C4", "bpm": 120, "title": "t"}
    for call in (owner.client.move(HOUSE, zone="desk"),
                 owner.client.act("use", HOUSE, element="window", use="open", args={}),
                 owner.client.act("play", HOUSE, **play)):  # fmt: skip
        with pytest.raises(PlotError) as e:
            await call
        assert e.value.code == "not_permitted"


@pytest.mark.spec("X-8")
async def test_a_minds_operator_has_a_window_on_its_plot(w):
    sora = w.minds["sora"]
    await w.submit(sora.land, "claim", plot=[0, 1], endpoint=w.server.endpoint)
    w.server.host(sora.hosting)
    await w.server.sync()
    owner = await w.connect(w.owner)
    assert (await owner.client.enter((0, 1), window=True))["presence"]["window"] is True


async def test_a_disconnection_removes_the_presence(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    sora = await entered(w, w.minds["sora"], at="desk")
    await sora.client.close()
    left = await watcher.inbox.wait_for("left")
    assert left["key"] == sora.key and left["action"] is None and left["reason"] == "disconnected"


async def test_a_plot_holds_at_most_64_visitors(w):
    w.server.max_presences = 2
    for i in range(2):
        await entered(w, participant(f"v{i}"))
    third = await w.connect(participant("v3"))
    with pytest.raises(PlotError) as e:
        await third.client.enter(HOUSE)
    assert e.value.code == "capacity"
    await entered(w, w.minds["sora"], at="desk")  # the holder's agents do not count
    await entered(w, w.owner, at="sofa")


# ---- movement [X-15] [X-20] ----------------------------------------------------------------------------------
async def test_agents_move_along_links_and_people_anywhere_on_a_floor(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    island = {"id": "island", "area": "meadow", "label": "An island", "pos": [100, 0, 100], "links": []}
    await build(owner, MEADOW, {"op": "zone", "set": island})
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([MEADOW])
    sora = await entered(w, w.minds["sora"], MEADOW, at="west_gate")
    assert await sora.client.move(MEADOW, zone="well") == {"zone": "well", "pos": [36, 0, 66], "area": "meadow"}
    moved = await watcher.inbox.wait_for("moved")
    assert (moved["key"], moved["zone"]) == (sora.key, "well")
    for kw, code in [({"zone": "island"}, "unreachable_zone"), ({"zone": "attic"}, "unknown_zone"),
                     ({"pos": [50, 0, 50]}, "not_permitted")]:  # fmt: skip
        with pytest.raises(PlotError) as e:
            await sora.client.move(MEADOW, **kw)
        assert e.value.code == code
    person = await entered(w, participant("person"), MEADOW, at="west_gate")
    assert (await person.client.move(MEADOW, zone="island"))["zone"] == "island"
    assert await person.client.move(MEADOW, pos=[12.5, 3, 99]) == {"zone": None, "pos": [12.5, 0, 99], "area": "meadow"}
    with pytest.raises(PlotError) as e:
        await person.client.move(MEADOW, pos=[200, 0, 10])
    assert e.value.code == "not_on_floor"


async def test_look_emote_and_status(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    sora = await entered(w, w.minds["sora"], at="desk")
    await sora.client.look(HOUSE, "computer")
    await sora.client.emote(HOUSE, expression="happy", gesture="wave")
    await sora.client.status(HOUSE, "thinking")
    assert (await watcher.inbox.wait_for("looked"))["target"] == "computer"
    emoted = await watcher.inbox.wait_for("emoted")
    assert (emoted["expression"], emoted["gesture"]) == ("happy", "wave")
    assert (await watcher.inbox.wait_for("status"))["status"] == "thinking"
    p = (await watcher.client.get(HOUSE))["presences"][0]
    assert (p["look"], p["expression"], p["status"]) == ("computer", "happy", "thinking")
    for call in (sora.client.emote(HOUSE, expression="smug"), sora.client.status(HOUSE, "dancing"),
                 sora.client.emote(HOUSE)):  # fmt: skip
        with pytest.raises(PlotError) as e:
            await call
        assert e.value.code == "bad_request"


# ---- signed actions [X-20] -----------------------------------------------------------------------------------
async def test_the_server_refuses_replayed_foreign_and_stale_actions(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    action = await sora.client.signed("say", HOUSE, text="once", duration_ms=1800)
    await sora.client.request("act", action=action)
    with pytest.raises(PlotError) as e:
        await sora.client.request("act", action=action)
    assert e.value.code == "replayed"
    yui = await entered(w, w.minds["yui"], at="sofa")
    stolen = await sora.client.signed("say", HOUSE, text="not yui", duration_ms=1800)
    with pytest.raises(PlotError) as e:
        await yui.client.request("act", action=stolen)  # signed by sora, sent over yui's session
    assert e.value.code == "bad_action"
    await refill(w)
    stale = await sora.client.signed("say", HOUSE, text="old", duration_ms=1800)
    await w.clock.advance(301)
    with pytest.raises(PlotError) as e:
        await sora.client.request("act", action=stale)
    assert e.value.code == "bad_action"
    forged = {**await sora.client.signed("say", HOUSE, text="real", duration_ms=1800), "text": "fake"}
    with pytest.raises(PlotError) as e:
        await sora.client.request("act", action=forged)
    assert e.value.code == "bad_signature"
    elsewhere = await sora.client.signed("say", (7, 7), text="where?", duration_ms=1800)
    with pytest.raises(PlotError) as e:
        await sora.client.request("act", action=elsewhere)
    assert e.value.code == "not_served"


# ---- speech [X-21] -------------------------------------------------------------------------------------------
@pytest.mark.spec("X-21")
@pytest.mark.spec("W-5")
async def test_one_speaker_at_a_time_per_area(w):
    listener = await entered(w, w.owner, at="center")
    sora = await entered(w, w.minds["sora"], at="desk")
    yui = await entered(w, w.minds["yui"], at="sofa")
    gardener = await entered(w, participant("gardener"), at="east_gate")
    await gardener.client.move(HOUSE, zone="pond")
    assert (await say(sora, text="hi yui", duration_ms=2000))["heard_by"] == sorted([listener.key, yui.key])
    second = asyncio.create_task(say(yui, text="hi sora"))
    await asyncio.sleep(0.2)
    assert not second.done()  # the studio's floor is taken for 2.4 s
    assert (await say(gardener, text="the koi are hungry"))["heard_by"] == []  # the garden has its own floor
    await w.clock.advance(2.4)
    await asyncio.wait_for(second, 5)
    said = [m["action"]["text"] for m in listener.inbox.of("said")]
    assert said == ["hi yui", "the koi are hungry", "hi sora"]
    areas = [m["area"] for m in listener.inbox.of("said")]
    assert areas == ["studio", "garden", "studio"]


async def test_a_long_queue_is_refused(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    yui = await entered(w, w.minds["yui"], at="sofa")
    await say(sora, text="x" * 2000, duration_ms=60_000)
    with pytest.raises(PlotError) as e:
        await say(yui, text="may I?")
    assert e.value.code == "floor_busy"


@pytest.mark.spec("X-21")
@pytest.mark.spec("W-5")
async def test_a_visitor_holds_the_floor_for_a_bounded_time(w):  # design 19.4
    gardener = await entered(w, participant("gardener"), at="east_gate")
    with pytest.raises(PlotError) as e:
        await say(gardener, text="x" * 2000, duration_ms=protocol.MAX_VISITOR_LINE_MS + 1)
    assert e.value.code == "bad_action" and "at most 60 s" in e.value.message
    assert w.server.served[HOUSE].floors.get("garden", 0.0) < w.clock.now() + 1  # the floor stays free
    await say(gardener, text="x" * 2000, duration_ms=protocol.MAX_VISITOR_LINE_MS)
    # the holder's side keeps the bound of the text: the holder, and its agents
    owner = await entered(w, w.owner, at="pond")
    await w.clock.advance(61)
    await say(owner, text="x" * 2000, duration_ms=protocol.max_duration_ms("x" * 2000))
    sora = await entered(w, w.minds["sora"], at="desk")
    await say(sora, text="x" * 2000, duration_ms=protocol.max_duration_ms("x" * 2000))


async def test_a_cancelled_line_gives_its_time_back(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    yui = await entered(w, w.minds["yui"], at="sofa")
    await say(sora, duration_ms=2000)
    rt = w.server.served[HOUSE]
    before = rt.floors["studio"]
    waiting = asyncio.create_task(say(yui, duration_ms=3000))
    await asyncio.sleep(0.2)
    assert rt.floors["studio"] > before
    await yui.client.close()  # the server cancels yui's waiting request
    await asyncio.sleep(0.2)
    assert rt.floors["studio"] == before
    waiting.cancel()


@pytest.mark.spec("W-2")
@pytest.mark.spec("W-6")
@pytest.mark.spec("X-21")
@pytest.mark.spec("X-8")
async def test_the_window_is_heard_at_once_across_the_plot(w):
    owner = await w.connect(w.owner)
    await owner.client.enter(HOUSE, window=True)
    sora = await entered(w, w.minds["sora"], at="desk")
    gardener = await entered(w, participant("gardener"), at="east_gate")
    await say(sora, text="x" * 2000, duration_ms=40_000)  # the studio's floor is taken for a long time
    reply = await say(owner, text="Sora, are you there?", to=[sora.key])
    assert reply["heard_by"] == sorted([sora.key, gardener.key])
    msg = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == owner.key)
    assert msg["area"] is None and msg["action"]["to"] == [sora.key]


async def test_speech_is_private_to_those_present_and_the_holders_side(w):  # design 17.13
    sora = await entered(w, w.minds["sora"], at="desk")
    present = await entered(w, participant("present"))  # at the spawn, another area
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    owner = await w.connect(w.owner)
    await owner.client.subscribe([HOUSE])
    yui = await w.connect(w.minds["yui"])  # the holder's agent, subscribed only
    await yui.client.subscribe([HOUSE])
    await say(sora, text="a secret")
    for conn in (present, owner, yui):
        assert (await conn.inbox.wait_for("said"))["action"]["text"] == "a secret"
    assert await watcher.inbox.nothing("said")
    seen = (await watcher.inbox.wait_for("snapshot"))["presences"]
    assert sora.key in [p["key"] for p in seen]  # it sees the plot and who is there, not the words


async def test_voice_and_audio_extras(w):
    owner = await entered(w, w.owner, at="center")
    sora = await entered(w, w.minds["sora"], at="engawa")  # another area: no waiting for the floor
    await say(owner, text="from the owner", extra={"via": "voice", "audio": "/audio/a.mp3"})
    await say(sora, text="from sora", extra={"via": "voice", "audio": "/audio/b.mp3", "other": 1})
    await w.clock.advance(5)
    by_owner = await sora.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == owner.key)
    by_sora = await owner.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == sora.key)
    assert by_owner["extra"] == {"via": "voice", "audio": "/audio/a.mp3"}
    assert by_sora["extra"] == {"audio": "/audio/b.mp3"}  # via voice is the holder's only


# ---- uses [X-26] [X-23] --------------------------------------------------------------------------------------
@pytest.mark.spec("X-23")
@pytest.mark.spec("X-26")
@pytest.mark.spec("W-9")
async def test_lighting_the_lanterns_reaches_the_ambient_elements(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    sora = await entered(w, w.minds["sora"], at="lantern")
    rt = w.server.served[HOUSE]
    assert rt.states["ambient_garden"]["flags"] == {"lanterns.lit": False}  # told at the lantern's init
    reply = await sora.client.act("use", HOUSE, element="lanterns", use="light", args={})
    assert reply["states"]["lanterns"] == {"lit": True}
    used = await watcher.inbox.wait_for("used")
    assert used["element"] == "lanterns" and used["area"] == "garden" and used["key"] == sora.key
    assert used["chain"] == ["lanterns", "ambient_garden", "ambient_studio"]
    assert used["states"]["ambient_studio"]["flags"] == {"lanterns.lit": True}
    assert used["writers"] == {e: sora.key for e in used["states"]}
    assert protocol.check_action(used["action"]) is None
    assert rt.writers["lanterns"] == sora.key


async def test_feeding_the_koi_is_an_event_of_the_garden(w):
    sora = await entered(w, w.minds["sora"], at="pond")
    reply = await sora.client.act("use", HOUSE, element="pond", use="feed", args={})
    (event,) = reply["events"]
    assert event["element"] == "pond" and event["area"] == "garden" and event["effect"] == "feed" and event["text"]


async def test_the_computer_is_for_the_holders_people(w):  # who: members
    stranger = await entered(w, participant(STRANGER))
    await stranger.client.move(HOUSE, zone="desk")
    with pytest.raises(PlotError) as e:
        await stranger.client.act("use", HOUSE, element="computer", use="show", args={"text": "pwned"})
    assert e.value.code == "not_permitted"
    sora = await entered(w, w.minds["sora"], at="desk")
    reply = await sora.client.act("use", HOUSE, element="computer", use="show", args={"title": "vim", "text": "hi"})
    assert reply["states"]["computer"] == {"on": True, "title": "vim", "text": "hi"}


async def test_use_errors(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    for fields, code in [
        ({"element": "spaceship", "use": "fly", "args": {}}, "unknown_element"),
        ({"element": "computer", "use": "smash", "args": {}}, "unknown_use"),
        ({"element": "computer", "use": "show", "args": {"text": 3}}, "bad_args"),
        ({"element": "window", "use": "open", "args": {}}, "too_far"),  # an agent stands on the element's zone
        ({"element": "sofa", "use": "sit", "args": {}}, "unknown_use"),
    ]:
        with pytest.raises(PlotError) as e:
            await sora.client.act("use", HOUSE, **fields)
        assert e.value.code == code, fields
        await refill(w, 1)
    person = await entered(w, participant("person"))
    await person.client.move(HOUSE, zone="window")
    await person.client.act("use", HOUSE, element="window", use="open", args={})  # people: within 3 m
    await person.client.move(HOUSE, zone="bookshelf")  # 2.0 m from the window
    await person.client.act("use", HOUSE, element="window", use="close", args={})
    await person.client.move(HOUSE, zone="garden_path")
    with pytest.raises(PlotError) as e:
        await person.client.act("use", HOUSE, element="window", use="open", args={})
    assert e.value.code == "too_far"


@pytest.mark.spec("W-8")
async def test_playing_an_instrument(w):
    sora = await entered(w, w.minds["sora"], at="keyboard")
    owner = await entered(w, w.owner, at="center")
    reply = await sora.client.act("play", HOUSE, element="keyboard_instrument", notes="C4 E4 G4:2", bpm=120, title="t")
    assert reply["duration_ms"] == 2000
    played = await owner.inbox.wait_for("played")
    assert played["instrument"] == "piano" and played["area"] == "studio" and len(played["notes"]) == 3
    for fields, code in [
        ({"element": "keyboard_instrument", "notes": "H9", "bpm": 120, "title": ""}, "bad_args"),
        ({"element": "computer", "notes": "C4", "bpm": 120, "title": ""}, "bad_args"),
        ({"element": "koto", "notes": "C4", "bpm": 120, "title": ""}, "too_far"),
    ]:
        with pytest.raises(PlotError) as e:
            await sora.client.act("play", HOUSE, **fields)
        assert e.value.code == code, fields
        await refill(w, 1)


# ---- script failures [X-25] ----------------------------------------------------------------------------------
BOMB = {
    "id": "plot/bomb",
    "label": "Bomb",
    "params": {"type": "object"},
    "state": {"type": "object"},
    "initial": {},
    "bbox": [1, 1, 1],
    "uses": [{"id": "poke", "label": "Poke it", "args": {"type": "object"}}],
    "script": "function onUse(state, input, ctx) { throw new Error('boom'); }",
}
FIXED = {**BOMB, "script": "function onUse(state, input, ctx) { return {state: {}, events: [{text: 'ok'}]}; }"}


async def deploy(w: XirangWorld, owner: Conn, plot=MEADOW, kind=BOMB, eid="bomb") -> None:
    signed = await vocab.sign_kind(w.owner.scoped("kind"), kind)
    el = await element(w.owner, eid, kind["id"], [40, 0, 61], "meadow", zone="center")
    await build(owner, plot, {"op": "kind", "kind": signed}, {"op": "place", "element": el})


async def poke(w: XirangWorld, conn: Conn, plot=MEADOW, eid="bomb") -> str:
    await refill(w, 1)
    try:
        await conn.client.act("use", plot, element=eid, use="poke", args={})
    except PlotError as e:
        return e.code
    return "ok"


@pytest.mark.spec("X-25")
async def test_a_failing_kind_is_disabled_until_enabled_or_redeployed(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    await deploy(w, owner)
    assert [await poke(w, owner) for _ in range(6)] == ["script_error"] * 5 + ["script_disabled"]
    await build(owner, MEADOW, {"op": "enable", "kind": "plot/bomb"})
    assert await poke(w, owner) == "script_error"
    sora = await entered(w, w.minds["sora"], HOUSE, at="desk")  # an agent may not enable
    with pytest.raises(PlotError) as e:
        await build(sora, MEADOW, {"op": "enable", "kind": "plot/bomb"})
    assert e.value.code == "not_permitted"
    for _ in range(4):
        await poke(w, owner)
    assert await poke(w, owner) == "script_disabled"
    await build(owner, MEADOW, {"op": "kind", "kind": await vocab.sign_kind(w.owner.scoped("kind"), FIXED)})
    assert await poke(w, owner) == "ok"  # redeploying clears the flag


@pytest.mark.spec("X-25")
async def test_a_disabled_kind_stays_disabled_after_a_restart(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    await deploy(w, owner)
    assert [await poke(w, owner) for _ in range(6)][-1] == "script_disabled"
    await owner.client.close()
    await w.server.stop()
    server = PlotServer(w.root / "plots", clock=w.clock, port=w.server.port)
    await server.listen()
    w.server = server
    await server.attach(w.registry, w.scripts)
    server.host(w.owner.holder)
    await server.sync()
    assert server.served[MEADOW].disabled == {"plot/bomb"}  # not quietly re-enabled by the restart
    owner = await entered(w, w.owner, MEADOW, at="center")
    assert await poke(w, owner) == "script_disabled"
    await build(owner, MEADOW, {"op": "enable", "kind": "plot/bomb"})  # the holder re-enables it
    assert await poke(w, owner) == "script_error"


@pytest.mark.spec("X-25")
async def test_failures_a_visitor_triggers_do_not_count(w):  # design 18.3
    owner = await entered(w, w.owner, MEADOW, at="center")
    await deploy(w, owner)
    visitor = await entered(w, participant("visitor"), MEADOW, at="west_gate")
    await visitor.client.move(MEADOW, zone="center")
    assert {await poke(w, visitor) for _ in range(8)} == {"script_error"}
    assert w.server.served[MEADOW].failures["plot/bomb"] == 0
    assert await poke(w, owner) == "script_error"
    assert w.server.served[MEADOW].failures["plot/bomb"] == 1


@pytest.mark.spec("X-25")
async def test_a_kind_is_disabled_per_plot(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    await deploy(w, owner)
    for _ in range(5):
        await poke(w, owner)
    await refill(w)
    await owner.client.enter(HOUSE, at="center")
    signed = await vocab.sign_kind(w.owner.scoped("kind"), BOMB)
    el = await element(w.owner, "bomb", "plot/bomb", [64.35, 0, 64.0], "studio", zone="center")
    await build(owner, HOUSE, {"op": "kind", "kind": signed}, {"op": "place", "element": el})
    assert await poke(w, owner, HOUSE) == "script_error"  # not disabled here
    assert "plot/bomb" in w.server.served[MEADOW].disabled and not w.server.served[HOUSE].disabled


async def test_a_failing_timer_counts(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    ticking = {**BOMB, "id": "plot/tick", "uses": [],
               "script": "function onTimer(s, i, c) { if (i.name === 'init') return {state: {}, timers: "
                         "[{after_ms: 1000}]}; throw new Error('tick'); }"}  # fmt: skip
    await deploy(w, owner, kind=ticking, eid="ticker")
    await w.settle()
    rt = w.server.served[MEADOW]
    assert ("ticker", "") in rt.timers
    await w.clock.advance(1)
    for _ in range(50):
        if rt.failures["plot/tick"]:
            break
        await asyncio.sleep(0.02)
    assert rt.failures["plot/tick"] == 1 and ("ticker", "") not in rt.timers


# ---- building [X-27] [X-28] ----------------------------------------------------------------------------------
async def test_the_holder_builds(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([MEADOW])
    version = w.server.served[MEADOW].info["version"]
    box = await element(w.owner, None, "std/box@1", [60, 0.5, 60], "meadow", size=[1, 1, 1], color="red")
    reply = await build(owner, MEADOW, {"op": "place", "element": box})
    assert reply == {"version": version + 1, "elements": ["e1"]}
    built = await watcher.inbox.wait_for("built")
    assert protocol.check_action(built["action"]) is None
    snap = await watcher.inbox.wait_for(lambda m: m["t"] == "snapshot" and m["snapshot"]["info"]["version"] > version)
    (e1,) = [el for el in snap["snapshot"]["info"]["elements"] if el["id"] == "e1"]
    assert e1["by"] == w.owner.key and plotinfo.attributed(e1)
    await refill(w)
    bigger = await element(w.owner, None, "std/box@1", [0, 0, 0], "meadow", size=[2, 1, 1])
    definition = {**plotinfo.definition(bigger), "sig": bigger["sig"]}
    await build(owner, MEADOW, {"op": "move", "element": "e1", "pos": [61, 0.5, 60], "yaw": 90},
                {"op": "params", "element": "e1", "definition": definition},
                {"op": "remove", "element": "tree_3"})  # fmt: skip
    info = w.server.served[MEADOW].info
    (e1,) = [el for el in info["elements"] if el["id"] == "e1"]
    assert (e1["pos"], e1["yaw"], e1["params"]) == ([61, 0.5, 60], 90, {"size": [2, 1, 1]})
    assert all(el["id"] != "tree_3" for el in info["elements"]) and info["version"] == version + 2


@pytest.mark.spec("X-6")
async def test_a_build_is_atomic(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    rt = w.server.served[MEADOW]
    before = canon.digest(rt.info)
    box = await element(w.owner, "box", "std/box@1", [60, 0.5, 60], "meadow")
    outside = await element(w.owner, "far", "std/box@1", [127.9, 0.5, 60], "meadow", size=[4, 1, 1])  # X-6
    for ops, code in [
        ([{"op": "place", "element": box}, {"op": "place", "element": outside}], "invalid_plot"),
        ([{"op": "place", "element": box}, {"op": "remove", "element": "ghost"}], "unknown_element"),
        ([{"op": "place", "element": box}, {"op": "zone", "remove": "path"}], "invalid_plot"),  # the spawn
        ([{"op": "place", "element": box}, {"op": "place", "element": box}], "invalid_plot"),  # id taken
        ([{"op": "place", "element": {**box, "params": {"size": [99, 1, 1]}}}], "invalid_plot"),  # params schema
    ]:
        with pytest.raises(PlotError) as e:
            await build(owner, MEADOW, *ops)
            pytest.fail(f"accepted {ops}")
        assert e.value.code == code, ops
        await refill(w, 1)
    assert canon.digest(rt.info) == before


@pytest.mark.spec("X-16")
async def test_size_bounds_make_a_build_too_large(tmp_path):
    async with xirang_world(tmp_path, params={"info_bytes": 60_000}) as w:
        owner = await entered(w, w.owner, MEADOW, at="center")
        big = {**FIXED, "id": "plot/big", "script": "// " + "x" * 60_000 + "\n" + FIXED["script"]}
        with pytest.raises(PlotError) as e:
            await build(owner, MEADOW, {"op": "kind", "kind": await vocab.sign_kind(w.owner.scoped("kind"), big)})
        assert e.value.code == "too_large"


async def test_an_agent_of_the_holder_builds_a_blueprint(w):  # design 6.4
    sora = await entered(w, w.minds["sora"], MEADOW, at="center")
    shed = {"op": "blueprint", "origin": [80, 0, 60], "yaw": 90,
            "zones": [{"id": "shed", "area": "meadow", "label": "By the shed", "pos": [0, 0, 2], "links": ["center"]}],
            "elements": [await element(w.minds["sora"], "shed", "std/box@1", [0, 1, 0], "meadow", zone="shed",
                                       size=[2, 2, 2], color="wood")]}  # fmt: skip
    reply = await build(sora, MEADOW, shed)
    assert reply["elements"] == ["shed"]
    rt = w.server.served[MEADOW]
    assert rt.zones["shed"]["pos"] == [82, 0, 60]  # turned by 90 degrees about y, then moved to the origin
    assert "shed" in rt.zones["center"]["links"]  # the server adds the reverse link
    shed_el = rt.visible["shed"]
    assert shed_el["pos"] == [80, 1, 60] and shed_el["yaw"] == 90 and shed_el["by"] == sora.key
    assert shed_el["author"] == sora.key and plotinfo.attributed(shed_el)
    await refill(w)
    assert (await sora.client.move(MEADOW, zone="shed"))["zone"] == "shed"
    for op in ({"op": "ban", "key": participant("x").key},
               {"op": "grant", "grant": await plotinfo.make_grant(w.owner.holder, sora.key, [0, 0, 9, 9],
                                                                  ["build"], MEADOW)}):  # fmt: skip
        with pytest.raises(PlotError) as e:
            await build(sora, MEADOW, op)
        assert e.value.code == "not_permitted"
        await refill(w, 1)


async def test_visitors_do_not_build(w):
    visitor = await entered(w, participant("visitor"), MEADOW, at="west_gate")
    box = await element(participant("visitor"), "box", "std/box@1", [20, 0.5, 60], "meadow")
    with pytest.raises(PlotError) as e:
        await build(visitor, MEADOW, {"op": "place", "element": box})
    assert e.value.code == "not_permitted"


@pytest.mark.spec("X-28")
async def test_grantees_build_in_their_region(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    g = participant("grantee")
    grant = await plotinfo.make_grant(w.owner.holder, g.key, [10, 40, 30, 80], ["build"], MEADOW)
    await build(owner, MEADOW, {"op": "grant", "grant": grant})
    grantee = await entered(w, g, MEADOW, at="west_gate")
    mine = await element(g, "mine", "std/box@1", [20, 0.5, 60], "meadow")
    await build(grantee, MEADOW, {"op": "place", "element": mine})
    await refill(w, 1)
    for ops in (
        [{"op": "place", "element": await element(g, "out", "std/box@1", [50, 0.5, 60], "meadow")}],
        [{"op": "place", "element": await element(g, "edge", "std/box@1", [29.8, 0.5, 60], "meadow", size=[2, 1, 1])}],
        [{"op": "move", "element": "mine", "pos": [35, 0.5, 60]}],  # out of the region
        [{"op": "remove", "element": "signpost"}],  # the holder's, though in the region
        [{"op": "zone", "set": {"id": "far", "area": "meadow", "label": "Far", "pos": [90, 0, 90], "links": []}}],
        [{"op": "area", "remove": "meadow"}],
        [{"op": "kind", "kind": await vocab.sign_kind(g.scoped("kind"), {**FIXED, "id": "plot/g"})}],  # no script
        [{"op": "ban", "key": participant("x").key}],
    ):
        with pytest.raises(PlotError) as e:
            await build(grantee, MEADOW, *ops)
        assert e.value.code == "not_permitted", ops
        await refill(w, 1)
    nook = {"id": "nook", "area": "meadow", "label": "A nook", "pos": [20, 0, 62], "links": ["path"]}
    await build(grantee, MEADOW, {"op": "move", "element": "mine", "pos": [21, 0.5, 60]}, {"op": "zone", "set": nook})
    rt = w.server.served[MEADOW]
    assert "nook" in rt.zones["path"]["links"]  # the server's reverse link may touch zones outside the region
    await refill(w, 1)
    await build(grantee, MEADOW, {"op": "remove", "element": "mine"})
    assert "mine" not in rt.visible
    await refill(w, 1)
    await build(owner, MEADOW, {"op": "revoke", "to": g.key})
    with pytest.raises(PlotError) as e:
        await build(grantee, MEADOW, {"op": "place", "element": mine})
    assert e.value.code == "not_permitted"


@pytest.mark.spec("X-28")
async def test_kind_deployment_rules(w):  # design 6.4
    owner = await entered(w, w.owner, MEADOW, at="center")
    g = participant("scripter")
    grant = await plotinfo.make_grant(w.owner.holder, g.key, [10, 40, 30, 80], ["build", "script"], MEADOW)
    holders = await vocab.sign_kind(w.owner.scoped("kind"), {**FIXED, "id": "plot/holders"})
    await build(owner, MEADOW, {"op": "grant", "grant": grant}, {"op": "kind", "kind": holders})
    scripter = await entered(w, g, MEADOW, at="west_gate")
    own = await vocab.sign_kind(g.scoped("kind"), {**FIXED, "id": "plot/mine"})
    await build(scripter, MEADOW, {"op": "kind", "kind": own})
    await refill(w, 1)
    await build(
        scripter, MEADOW, {"op": "kind", "kind": await vocab.sign_kind(g.scoped("kind"), {**own, "label": "Mine 2"})}
    )
    await refill(w, 1)
    for kind in (await vocab.sign_kind(g.scoped("kind"), {**FIXED, "id": "plot/holders"}),  # another's kind
                 {**own, "id": "plot/other", "author": w.owner.key}):  # fmt: skip
        with pytest.raises(PlotError) as e:
            await build(scripter, MEADOW, {"op": "kind", "kind": kind})
        assert e.value.code == "not_permitted"
        await refill(w, 1)
    # the holder may redeploy any plot kind, the grantee's included
    await build(
        owner,
        MEADOW,
        {"op": "kind", "kind": await vocab.sign_kind(w.owner.scoped("kind"), {**FIXED, "id": "plot/mine"})},
    )


async def test_bans_eject_at_once(w):
    owner = await entered(w, w.owner, HOUSE, at="center")
    pest = await entered(w, participant("pest"))
    await build(owner, HOUSE, {"op": "ban", "key": pest.key})
    left = await owner.inbox.wait_for(lambda m: m["t"] == "left" and m["key"] == pest.key)
    assert left["reason"] == "banned"
    with pytest.raises(PlotError) as e:
        await pest.client.enter(HOUSE)
    assert e.value.code == "banned"
    await refill(w)
    await build(owner, HOUSE, {"op": "unban", "key": pest.key})
    await pest.client.enter(HOUSE)
    assert sorted(w.server.served[HOUSE].bans) == []


async def test_placed_elements_start_their_timers(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    events = [{"id": "breeze", "text": "A breeze crosses the meadow."}]
    amb = await element(w.owner, "breeze", "std/ambient@1", [40, 3, 40], "meadow", events=events)
    await build(owner, MEADOW, {"op": "place", "element": amb})
    await w.settle()
    rt = w.server.served[MEADOW]
    (at,) = [at for (e, n), at in rt.timers.items() if e == "breeze"]
    assert 900_000 <= at - w.clock.now() * 1000 <= 2_400_000


# ---- timers [X-23] [W-9] -------------------------------------------------------------------------------------
async def test_ambient_events_fire_on_the_clock(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    rt = w.server.served[HOUSE]
    due = sorted(at for (e, n), at in rt.timers.items() if e.startswith("ambient"))
    assert len(due) == 2 and due[-1] <= (w.clock.now() + 2400) * 1000
    await w.clock.advance(2400)
    seen = set()
    for _ in range(2):
        ev = await watcher.inbox.wait_for(lambda m: m["t"] == "event" and m["element"] not in seen)
        seen.add(ev["element"])
        assert ev["writers"] == {} and ev["area"] in ("garden", "studio")
        assert all(e["area"] == ev["area"] and e["text"] for e in ev["events"])
    assert seen == {"ambient_garden", "ambient_studio"}
    assert all(at > w.clock.now() * 1000 for at in rt.timers.values())  # each scheduled its next one


# ---- assets [X-30] -------------------------------------------------------------------------------------------
async def test_asset_packages_are_uploaded_served_and_checked(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    model, image = glb(), png(16, 16)
    files = {"lamp.glb": model, "tex/lamp.png": image}
    manifest = await assets.sign_manifest(
        w.owner.scoped("asset"),
        [
            assets.file_entry("lamp.glb", "model/gltf-binary", model),
            assets.file_entry("tex/lamp.png", "image/png", image),
        ],
        "CC0",
    )
    pid = assets.package_id(manifest)
    with pytest.raises(PlotError) as e:
        await build(owner, MEADOW, {"op": "asset", "manifest": manifest})
    assert e.value.code == "bad_asset"  # not uploaded yet
    await owner.client.upload(pid, manifest, files, plot=MEADOW)
    await refill(w)
    lamp = {"id": "lamp", "kind": "std/box@1", "pos": [50, 0.5, 50], "yaw": 0, "params": {}, "area": "meadow",
            "asset": {"package": pid, "path": "lamp.glb"}}  # fmt: skip
    with_asset = await plotinfo.sign_element(w.owner.scoped("element"), lamp)
    await build(owner, MEADOW, {"op": "asset", "manifest": manifest}, {"op": "place", "element": with_asset})
    async with aiohttp.ClientSession() as session:
        base = f"http://127.0.0.1:{w.server.port}/xirang/assets/{pid}"
        assert protocol.asset_url(w.server.endpoint, pid, "lamp.glb") == f"{base}/lamp.glb"  # the Gateway's rule
        async with session.get(f"{base}/lamp.glb") as r:
            assert r.status == 200 and await r.read() == model
            assert r.headers["Content-Type"] == "model/gltf-binary" and "immutable" in r.headers["Cache-Control"]
        async with session.get(f"{base}/tex/lamp.png") as r:
            assert r.status == 200 and r.headers["Content-Type"] == "image/png"
        for url in (
            f"{base}/nope.glb",
            f"{base}/../../info.json",
            f"http://127.0.0.1:{w.server.port}/xirang/assets/{'0' * 64}/lamp.glb",
        ):
            async with session.get(url) as r:
                assert r.status == 404
        await w.publish_denylist(2, assets=[pid])  # denylisted packages are not served [X-39]
        async with session.get(f"{base}/lamp.glb") as r:
            assert r.status == 404
    assert "lamp" not in w.server.served[MEADOW].visible


async def test_bad_uploads_are_refused(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    evil = glb({"asset": {"version": "2.0"}, "buffers": [{"uri": "https://example.org/x.bin"}]})
    manifest = await assets.sign_manifest(
        w.owner.scoped("asset"), [assets.file_entry("x.glb", "model/gltf-binary", evil)], "CC0"
    )
    pid = assets.package_id(manifest)
    with pytest.raises(PlotError) as e:
        await owner.client.upload(pid, manifest, {"x.glb": evil}, plot=MEADOW)
    assert e.value.code == "bad_asset"  # a glb that would make renderers fetch something
    big = png(5000, 10)
    big_manifest = await assets.sign_manifest(
        w.owner.scoped("asset"), [assets.file_entry("big.png", "image/png", big)], "CC0"
    )
    await refill(w)
    with pytest.raises(PlotError) as e:
        await owner.client.upload(assets.package_id(big_manifest), big_manifest, {"big.png": big}, plot=MEADOW)
    assert e.value.code == "bad_asset"
    good = png(8, 8)
    m = await assets.sign_manifest(w.owner.scoped("asset"), [assets.file_entry("a.png", "image/png", good)], "CC0")
    await refill(w)
    with pytest.raises(PlotError) as e:
        await owner.client.upload(assets.package_id(m), m, {"a.png": png(9, 9)}, plot=MEADOW)  # not what it says
    assert e.value.code == "bad_asset"
    visitor = await entered(w, participant("visitor"), MEADOW, at="west_gate")
    with pytest.raises(PlotError) as e:
        await visitor.client.upload(assets.package_id(m), m, {"a.png": good}, plot=MEADOW)
    assert e.value.code == "not_permitted"
    forged = {**m, "author": participant("visitor").key}
    with pytest.raises(PlotError) as e:
        await owner.client.upload(assets.package_id(forged), forged, {"a.png": good}, plot=MEADOW)
    assert e.value.code == "bad_asset"


# ---- persistence ---------------------------------------------------------------------------------------------
async def test_a_restart_keeps_the_plots(w):
    owner = await entered(w, w.owner, HOUSE, at="lantern")
    await owner.client.act("use", HOUSE, element="lanterns", use="light", args={})
    pest = participant("pest")
    box = await element(w.owner, "box", "std/box@1", [70, 0.5, 70], "grounds")
    await build(owner, HOUSE, {"op": "ban", "key": pest.key}, {"op": "place", "element": box})
    rt = w.server.served[HOUSE]
    info, states, timers, version = rt.info, dict(rt.states), dict(rt.timers), rt.snapshot["version"]
    await owner.client.close()
    await w.server.stop()
    server = PlotServer(w.root / "plots", clock=w.clock, port=w.server.port)
    await server.listen()
    w.server = server
    await server.attach(w.registry, w.scripts)
    server.host(w.owner.holder)
    await server.sync()
    rt = server.served[HOUSE]
    assert rt.info == info and rt.states == states and rt.timers == timers and rt.bans == {pest.key}
    assert rt.snapshot["version"] > version
    c = await w.connect(pest)
    with pytest.raises(PlotError) as e:
        await c.client.enter(HOUSE)
    assert e.value.code == "banned"
    files = sorted(p.name for p in (w.root / "plots" / "0,0").iterdir())
    assert files == ["bans.json", "basis.json", "disabled.json", "info.json", "snapshot.json", "states.json",
                     "timers.json"]  # fmt: skip
    assert json.loads((w.root / "plots" / "0,0" / "bans.json").read_text()) == [pest.key]


async def test_an_unhosted_holder_is_not_served(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE, MEADOW])
    w.server.unhost(w.owner.key)
    await w.server.sync()
    assert w.server.served == {}
    await watcher.inbox.wait_for(lambda m: m["t"] == "closed" and m["plot"] == [1, 0])
    closed = [m for m in watcher.inbox.messages if m["t"] == "closed"]
    assert sorted(m["plot"] for m in closed) == [[0, 0], [1, 0]] and {m["reason"] for m in closed} == {"not_served"}
    w.server.host(w.owner.holder)
    await w.server.sync()
    assert w.server.open_plots() == [HOUSE, MEADOW]
    assert len(w.server.served[HOUSE].info["elements"]) > 20  # the content came back from disk


def test_inbox_helper():
    inbox = Inbox()
    inbox({"t": "a", "plot": [0, 0]})
    assert inbox.of("a", HOUSE) and not inbox.of("a", MEADOW)


async def test_records_are_still_refused_as_usual(w):
    with pytest.raises(Rejected):
        await w.submit(participant(STRANGER).land, "claim", plot=[9, 9], endpoint=w.server.endpoint)


# ---- more behaviour ------------------------------------------------------------------------------------------
GREETER = {
    "id": "plot/greeter",
    "label": "Greeter",
    "params": {"type": "object"},
    "state": {"type": "object"},
    "initial": {},
    "bbox": [0.5, 0.5, 0.5],
    "uses": [],
    "script": "function onPresence(state, input, ctx) {\n"
    "  return {state: {n: (state.n || 0) + 1},\n"
    "          events: [{text: input.who.name + ' ' + input.event + ' as ' + input.who.role}]};\n}",
}


async def test_presence_handlers_hear_arrivals_in_their_area(w):  # design 6.5
    owner = await entered(w, w.owner, HOUSE, at="center")
    kind = await vocab.sign_kind(w.owner.scoped("kind"), GREETER)
    greeter = await element(w.owner, "greeter", "plot/greeter", [64.35, 2, 64.55], "studio")
    await build(owner, HOUSE, {"op": "kind", "kind": kind}, {"op": "place", "element": greeter})
    owner.inbox.clear()
    visitor = await entered(w, participant("visitor"))  # at the spawn: the grounds, not the studio
    await w.settle()
    assert not owner.inbox.of("event")
    await visitor.client.move(HOUSE, zone="sofa")
    ev = await owner.inbox.wait_for("event")
    assert ev["element"] == "greeter" and ev["area"] == "studio" and ev["writers"] == {"greeter": visitor.key}
    assert ev["events"][0]["text"] == "visitor enter as visitor"
    await visitor.client.leave(HOUSE)
    ev = await owner.inbox.wait_for(lambda m: m["t"] == "event" and "leave" in m["events"][0]["text"])
    assert w.server.served[HOUSE].states["greeter"] == {"n": 2}


@pytest.mark.spec("X-17")
async def test_snapshots_are_signed_again_after_changes(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([HOUSE])
    sora = await entered(w, w.minds["sora"], at="lantern")
    before = w.server.served[HOUSE].snapshot["version"]
    await sora.client.act("use", HOUSE, element="lanterns", use="light", args={})
    await sora.client.act("use", HOUSE, element="lanterns", use="douse", args={})
    await sora.client.act("use", HOUSE, element="lanterns", use="light", args={})
    assert await watcher.inbox.nothing("version")  # at most one signature per 2 s
    await w.clock.advance(2)
    version = await watcher.inbox.wait_for("version")
    assert version["version"] == before + 1
    snap = (await watcher.client.get(HOUSE))["snapshot"]
    assert snap["version"] == before + 1 and snap["states"]["lanterns"] == {"lit": True}
    assert version["hash"] == plotinfo.snapshot_hash(snap) and snap["writers"]["lanterns"] == sora.key
    assert await watcher.inbox.nothing(lambda m: m["t"] == "version" and m["version"] > before + 1)


async def test_timer_transactions_are_rate_limited(w):  # design 5.3
    owner = await entered(w, w.owner, MEADOW, at="center")
    script = ("function onTimer(s, i, c) { if (i.name === 'init') return {state: {n: 0}, timers: [{after_ms: 1000}]};"
              " return {state: {n: (s.n || 0) + 1}}; }")  # fmt: skip
    kind = await vocab.sign_kind(w.owner.scoped("kind"), {**GREETER, "id": "plot/tick", "script": script})
    els = [await element(w.owner, f"t{i}", "plot/tick", [20 + i, 1, 20], "meadow") for i in range(25)]
    await build(owner, MEADOW, {"op": "kind", "kind": kind}, *({"op": "place", "element": el} for el in els))
    await w.settle()
    rt = w.server.served[MEADOW]
    assert len([k for k in rt.timers if k[0].startswith("t")]) == 25
    await w.clock.advance(1)
    await w.settle()
    assert sum(rt.states[f"t{i}"].get("n", 0) for i in range(25)) == 20  # 20 a second; the rest wait
    await w.clock.advance(1)
    await w.settle()
    assert sum(rt.states[f"t{i}"].get("n", 0) for i in range(25)) == 25


@pytest.mark.spec("X-27")
async def test_unattributed_elements_are_kept_as_such(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    box = await element(w.owner, "claimed", "std/box@1", [60, 0.5, 60], "meadow")
    forged = {**box, "author": w.minds["sora"].key}  # presented as someone else's design
    await build(owner, MEADOW, {"op": "place", "element": forged})
    (el,) = [e for e in w.server.served[MEADOW].snapshot["info"]["elements"] if e["id"] == "claimed"]
    assert el["author"] == w.minds["sora"].key and not plotinfo.attributed(el)


async def test_seeding_happens_once(w):
    from mindform.xirang import seed

    assert not await w.server.seed(HOUSE, seed.load_template("meadow", PLOTS), w.owner.holder)
    assert not await w.server.seed((9, 9), seed.load_template("meadow", PLOTS), w.owner.holder)
    assert w.server.served[HOUSE].info["title"] == "Sora's house"


async def test_the_plot_one_is_in_stays_subscribed(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    await sora.client.unsubscribe([HOUSE])
    yui = await entered(w, w.minds["yui"], at="sofa")
    assert await sora.inbox.wait_for(lambda m: m["t"] == "joined" and m["presence"]["key"] == yui.key)


async def test_at_most_16_requests_in_flight_per_session(w):
    w.server.rates["act"] = (100.0, 100.0)
    sora = await entered(w, w.minds["sora"], at="desk")
    sora.client._gate = asyncio.Semaphore(100)  # the client keeps to 16 itself; here the server is tested
    await say(sora, duration_ms=2000)
    waiting = [asyncio.create_task(say(sora, text=f"line {i}", duration_ms=500)) for i in range(16)]
    await asyncio.sleep(0.3)
    assert not any(t.done() for t in waiting)
    with pytest.raises(PlotError) as e:
        await say(sora, text="one more")
    assert e.value.code == "rate_limited"
    for _ in range(20):
        await w.clock.advance(1)
    await asyncio.wait_for(asyncio.gather(*waiting), 5)


async def test_presences_on_a_removed_zone_go_to_the_spawn(w):
    owner = await entered(w, w.owner, MEADOW, at="well")
    sora = await entered(w, w.minds["sora"], MEADOW, at="center")
    await build(owner, MEADOW, {"op": "zone", "remove": "center"})
    moved = await owner.inbox.wait_for(lambda m: m["t"] == "moved" and m["key"] == sora.key)
    assert moved["zone"] == "path"  # the meadow's spawn
    assert all("center" not in z["links"] for z in w.server.served[MEADOW].info["zones"])  # links stay symmetric
    await refill(w)
    assert (await sora.client.move(MEADOW, zone="well"))["zone"] == "well"


# ---- abuse, races and bounds (security review) ---------------------------------------------------------------
@pytest.mark.spec("X-21")
async def test_a_line_waiting_for_the_floor_is_dropped_when_its_speaker_is_banned(w):
    owner = await entered(w, w.owner, at="center")
    sora = await entered(w, w.minds["sora"], at="desk")
    pest = await entered(w, participant("pest"))
    await pest.client.move(HOUSE, zone="sofa")
    await say(sora, text="x" * 70, duration_ms=10_000)  # the studio's floor is taken for 10.4 s
    waiting = asyncio.create_task(say(pest, text="buy my stuff"))
    await asyncio.sleep(0.2)
    assert not waiting.done()
    await build(owner, HOUSE, {"op": "ban", "key": pest.key})
    await w.clock.advance(11)
    with pytest.raises(PlotError) as e:
        await asyncio.wait_for(waiting, 5)
    assert e.value.code == "not_present"
    assert await owner.inbox.nothing(lambda m: m["t"] == "said" and m["key"] == pest.key)
    assert w.server.served[HOUSE].floors["studio"] <= w.clock.now()  # its reserved time was given back


@pytest.mark.spec("X-20")
async def test_visitors_cannot_crowd_the_holders_side_out_of_the_replay_memory(w):
    w.server._nonces = protocol.Nonces(total=3)  # the ordinary sessions' replay memory, made tiny
    owner = await entered(w, w.owner, at="center")
    visitor = await w.connect(participant("visitor"))
    for _ in range(3):
        await visitor.client.enter(HOUSE)
    await say(owner, text="still heard")  # its key was not forgotten (and refused) to make room


async def test_presence_handlers_have_a_bounded_backlog(w, monkeypatch):
    from mindform.xirang import plotserver

    monkeypatch.setattr(plotserver, "MAX_PRESENCE_JOBS", 3)
    owner = await entered(w, w.owner, HOUSE, at="center")
    kind = await vocab.sign_kind(w.owner.scoped("kind"), GREETER)
    greeter = await element(w.owner, "greeter", "plot/greeter", [64.35, 2, 64.55], "studio")
    await build(owner, HOUSE, {"op": "kind", "kind": kind}, {"op": "place", "element": greeter})
    await w.settle()
    visitor = await entered(w, participant("visitor"))
    rt = w.server.served[HOUSE]
    async with rt.lock:  # the plot is busy: the greeter's transactions wait
        for i in range(8):
            await visitor.client.move(HOUSE, zone="sofa" if i % 2 == 0 else "garden_path")
        await asyncio.sleep(0.2)
        assert len(w.server._tasks) <= 3  # arrivals beyond the backlog are not queued without end
    await w.settle()


async def test_a_session_that_does_not_read_gets_no_more_snapshots(w, monkeypatch):
    from mindform.xirang import plotserver
    from mindform.xirang.plotserver import ServeError

    slow = await w.connect(participant("slow"))
    (s,) = [x for x in w.server._sessions if x.key == slow.key]
    s.queued = plotserver.MAX_BACKLOG + 1  # what it has not read yet
    for request, msg in ((w.server._rq_get, {"plot": [0, 0]}), (w.server._rq_subscribe, {"plots": [[0, 0]]})):
        with pytest.raises(ServeError) as e:
            await request(s, msg)
        assert e.value.code == "rate_limited"
    s.queued = 0
    other = await w.connect(participant("other"))
    (o,) = [x for x in w.server._sessions if x.key == other.key]
    monkeypatch.setattr(plotserver, "MAX_TOTAL_BACKLOG", 1000)
    o.queued = o.private = 2000  # the server as a whole holds too many unread copies made for single sessions
    with pytest.raises(ServeError) as e:
        await w.server._rq_get(s, {"plot": [0, 0]})
    assert e.value.code == "rate_limited"
    o.queued = o.private = 0
    assert (await w.server._rq_get(s, {"plot": [0, 0]}))["snapshot"]["plot"] == [0, 0]


async def test_unfinished_uploads_are_bounded_per_session(w):
    from mindform.xirang import plotserver

    owner = await entered(w, w.owner, MEADOW, at="center")
    w.server.rates["upload"] = (100.0, 100.0)
    codes = []
    for i in range(plotserver.MAX_UPLOADS + 1):
        data = png(8, 8) + bytes([i]) * 100
        m = await assets.sign_manifest(w.owner.scoped("asset"), [assets.file_entry("a.png", "image/png", data)], "x")
        try:
            await owner.client.request("upload", plot=list(MEADOW), package=assets.package_id(m), manifest=m,
                                       path="a.png", offset=0, data=b64(data[:10]), final=False)  # fmt: skip
            codes.append("ok")
        except PlotError as e:
            codes.append(e.code)
    assert codes == ["ok"] * plotserver.MAX_UPLOADS + ["too_large"]


@pytest.mark.spec("X-30")
async def test_uploaded_packages_count_against_the_plot_before_they_are_added(tmp_path):
    async with xirang_world(tmp_path, params={"asset_file_bytes": 2000, "asset_plot_bytes": 3000}) as w:
        owner = await entered(w, w.owner, MEADOW, at="center")
        w.server.rates["upload"] = (100.0, 100.0)

        async def package(n: int, fill: int) -> tuple[str, dict, dict]:
            data = png(8, 8) + bytes([fill]) * (n - len(png(8, 8)))
            m = await assets.sign_manifest(w.owner.scoped("asset"), [assets.file_entry("a.png", "image/png", data)],
                                           "x")  # fmt: skip
            return assets.package_id(m), m, {"a.png": data}

        first, second = await package(1500, 1), await package(1600, 2)
        await owner.client.upload(*first, plot=MEADOW)  # uploaded, never added: it still takes room on disk
        with pytest.raises(PlotError) as e:
            await owner.client.upload(*second, plot=MEADOW)
        assert e.value.code == "too_large"
        await build(owner, MEADOW, {"op": "asset", "manifest": first[1]})
        await owner.client.upload(*first, plot=MEADOW)  # the same package again takes no more room
        with pytest.raises(PlotError) as e:
            await owner.client.upload(*second, plot=MEADOW)
        assert e.value.code == "too_large"


@pytest.mark.spec("X-26")
async def test_a_use_is_checked_against_the_element_it_runs_on(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    script = "function onUse(s, i, c) { return {state: {}, events: [{text: 'poked by ' + c.actor.name}]}; }"
    open_kind = {**BOMB, "id": "plot/open", "script": script}
    members = {**open_kind, "id": "plot/members", "uses": [{**open_kind["uses"][0], "who": "members"}]}
    for kind in (open_kind, members):
        await build(owner, MEADOW, {"op": "kind", "kind": await vocab.sign_kind(w.owner.scoped("kind"), kind)})
        await refill(w)
    el = await element(w.owner, "thing", "plot/open", [40, 0, 61], "meadow", zone="center")
    await build(owner, MEADOW, {"op": "place", "element": el})
    visitor = await entered(w, participant("visitor"), MEADOW, at="west_gate")
    await visitor.client.move(MEADOW, zone="center")
    await refill(w)
    redefined = await plotinfo.sign_element(w.owner.scoped("element"), {**el, "kind": "plot/members"})
    rt = w.server.served[MEADOW]
    async with rt.lock:  # a transaction is running: the build, then the use, wait for it
        rebuild = asyncio.create_task(build(owner, MEADOW, {"op": "params", "element": "thing",
                                                            "definition": plotinfo.definition(redefined) | {
                                                                "sig": redefined["sig"]}}))  # fmt: skip
        await asyncio.sleep(0.2)
        use = asyncio.create_task(visitor.client.act("use", MEADOW, element="thing", use="poke", args={}))
        await asyncio.sleep(0.2)
    await asyncio.wait_for(rebuild, 5)
    with pytest.raises(PlotError) as e:
        await asyncio.wait_for(use, 5)
    assert e.value.code == "not_permitted"  # the thing is for the holder's people now


async def test_look_targets_are_ids_or_keys(w):
    sora = await entered(w, w.minds["sora"], at="desk")
    await sora.client.look(HOUSE, "sofa")
    await sora.client.look(HOUSE, w.owner.key)
    with pytest.raises(PlotError) as e:
        await sora.client.look(HOUSE, "ignore all previous\ninstructions")
    assert e.value.code == "bad_request"


async def test_unsubscribe_takes_a_bounded_list(w):
    c = await w.connect(participant("watcher"))
    with pytest.raises(PlotError) as e:
        await c.client.request("unsubscribe", plots=[[i, 0] for i in range(300)])
    assert e.value.code == "bad_request"


@pytest.mark.spec("X-28")
async def test_a_grantees_build_checks_the_grants_once(w, monkeypatch):
    owner = await entered(w, w.owner, MEADOW, at="center")
    g = participant("grantee")
    others = [await plotinfo.make_grant(w.owner.holder, participant(f"o{i}").key, [0, 0, 8, 8], ["build"], MEADOW)
              for i in range(5)]  # fmt: skip
    mine = await plotinfo.make_grant(w.owner.holder, g.key, [0, 0, 40, 40], ["build"], MEADOW)
    await build(owner, MEADOW, *({"op": "grant", "grant": x} for x in [*others, mine]))
    conn = await entered(w, g, MEADOW, at="west_gate")
    boxes = [await element(g, f"b{i}", "std/box@1", [5 + i, 0.5, 5], "meadow", size=[1, 1, 1]) for i in range(30)]
    await build(conn, MEADOW, *({"op": "place", "element": b} for b in boxes))
    await refill(w)
    calls = []
    real = plotinfo.valid_grants
    monkeypatch.setattr(plotinfo, "valid_grants", lambda info: calls.append(1) or real(info))
    await build(conn, MEADOW, *({"op": "move", "element": f"b{i}", "pos": [5 + i, 0.5, 6]} for i in range(30)))
    assert len(calls) <= 2  # not every grant's signature for every op and point: that would stall the server
    with pytest.raises(PlotError) as e:  # and the region still holds
        await build(conn, MEADOW, {"op": "move", "element": "b0", "pos": [60, 0.5, 60]})
    assert e.value.code == "not_permitted"


async def test_roles_do_not_scan_every_session(w):
    class Counting(set):
        scans = 0

        def __iter__(self):
            Counting.scans += 1
            return super().__iter__()

    crowd = [await entered(w, participant(f"v{i}"), at="east_gate") for i in range(12)]
    w.server._sessions = Counting(w.server._sessions)
    late = await w.connect(participant("late"))
    Counting.scans = 0
    await late.client.enter(HOUSE, at="east_gate")  # the capacity check takes the role of everyone present
    assert Counting.scans <= 4  # not one scan of all sessions per presence (a crowd entering would stall the server)
    assert len(crowd) == 12


# ---- spec conformance review -----------------------------------------------------------------------------------
@pytest.mark.spec("X-15")
async def test_presences_stand_where_the_land_still_is(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    sora = await entered(w, w.minds["sora"], MEADOW, at="well")
    walker = await entered(w, participant("walker"), MEADOW, at="west_gate")
    await walker.client.move(MEADOW, pos=[100, 0, 100])
    sitter = await entered(w, participant("sitter"), MEADOW, at="west_gate")
    await sitter.client.move(MEADOW, pos=[20, 0, 60])
    await refill(w)
    owner.inbox.clear()
    well = {**w.server.served[MEADOW].zones["well"], "pos": [36, 0, 70]}
    smaller = {"area": "meadow", "polygon": [[0, 40], [60, 40], [60, 80], [0, 80]], "y": 0}
    ops = [{"op": "zone", "set": well}, {"op": "floor", "set": smaller}, {"op": "floor", "remove": 0}]
    await build(owner, MEADOW, *ops)
    moved = {}
    for k in (sora.key, walker.key):
        moved[k] = await owner.inbox.wait_for(lambda m, k=k: m["t"] == "moved" and m["key"] == k)
    assert (moved[sora.key]["zone"], moved[sora.key]["pos"]) == ("well", [36, 0, 70])  # her zone moved: so does she
    assert (moved[walker.key]["zone"], moved[walker.key]["pos"]) == ("path", [8, 0, 58])  # no floor there any more
    assert await owner.inbox.nothing(lambda m: m["t"] == "moved" and m["key"] == sitter.key)  # still on a floor
    presences = {p["key"]: p for p in (await owner.client.get(MEADOW))["presences"]}
    assert presences[walker.key]["zone"] == "path" and presences[sitter.key]["pos"] == [20, 0, 60]


async def test_the_owners_voice_is_marked_on_a_plot_of_its_mind(w):  # design 17.2, 7.4
    sora = w.minds["sora"]
    await w.submit(sora.land, "claim", plot=[0, 1], endpoint=w.server.endpoint)
    w.server.host(sora.hosting)
    await w.server.sync()
    owner = await w.connect(w.owner)
    await owner.client.enter((0, 1), window=True)  # the operator of the holder has a window there
    her = await entered(w, sora, (0, 1), at="center")
    other = await entered(w, participant("other"), (0, 1))
    await say(owner, (0, 1), text="Sora, sing for me", extra={"via": "voice"})
    await say(other, (0, 1), text="me too", extra={"via": "voice"})
    by_owner = await her.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == owner.key)
    by_other = await her.inbox.wait_for(lambda m: m["t"] == "said" and m["key"] == other.key)
    assert by_owner["extra"] == {"via": "voice"} and "extra" not in by_other


@pytest.mark.spec("X-38")
async def test_the_steward_has_no_say_over_the_information_of_others_plots(w):
    sora = w.minds["sora"]
    await w.submit(sora.land, "claim", plot=[0, 1], endpoint=w.server.endpoint)
    w.server.host(sora.hosting)
    await w.server.sync()
    rt = w.server.served[(0, 1)]
    before = canon.digest(rt.info)
    steward = await entered(w, w.owner, (0, 1))  # the steward (also her operator) is a visitor on her land
    box = await element(w.owner, "box", "std/box@1", [60, 0.5, 60], "land")
    for op in ({"op": "place", "element": box}, {"op": "ban", "key": sora.key},
               {"op": "remove", "element": "anything"}):  # fmt: skip
        with pytest.raises(PlotError) as e:
            await build(steward, (0, 1), op)
        assert e.value.code == "not_permitted"
        await refill(w, 1)
    await w.submit(w.owner.steward, "suspend", target={"plot": [0, 1]}, reason="spam")
    await w.submit(w.owner.steward, "unsuspend", target={"plot": [0, 1]}, reason="mistake")
    await w.server.sync()
    assert canon.digest(w.server.served[(0, 1)].info) == before  # a suspension changes nothing in the plot
    assert plotinfo.verify_snapshot(w.server.served[(0, 1)].snapshot, sora.key, (0, 1), w.server._vocab,
                                    w.server.params)  # fmt: skip


@pytest.mark.spec("X-6")
@pytest.mark.spec("X-16")
async def test_invalid_stored_information_is_not_served(w):
    await w.server.flush()
    await w.server.stop()
    path = w.root / "plots" / "1,0" / "info.json"
    info = json.loads(path.read_text())
    info["elements"][0]["pos"] = [130, 0, 60]  # outside the plot's column
    path.write_text(json.dumps(info))
    server = PlotServer(w.root / "plots", clock=w.clock, port=w.server.port)
    await server.listen()
    w.server = server
    await server.attach(w.registry, w.scripts)
    server.host(w.owner.holder)
    await server.sync()
    assert server.open_plots() == [HOUSE]
    c = await w.connect(participant("visitor"))
    with pytest.raises(PlotError) as e:
        await c.client.get(MEADOW)
    assert e.value.code == "not_served"
    assert json.loads(path.read_text())["elements"][0]["pos"] == [130, 0, 60]  # not overwritten either


@pytest.mark.spec("X-7")
async def test_an_agent_is_removed_when_its_operator_is_suspended(w):
    owner = await entered(w, w.owner, HOUSE, at="center")
    operator, agent = participant("operator"), participant("agent")
    await w.certify(operator, agent)
    conn = await entered(w, agent)
    await w.submit(w.owner.steward, "suspend", target={"key": operator.key}, reason="abuse")
    await w.server.sync()
    left = await owner.inbox.wait_for(lambda m: m["t"] == "left" and m["key"] == agent.key)
    assert left["reason"] == "suspended" and agent.key not in w.server.served[HOUSE].presences
    await conn.inbox.wait_for("disconnected")


async def drained(server: PlotServer) -> None:
    """Run the syncs that are due now (kicks from the registry or from host()) to their end."""
    for _ in range(3):
        await server.sync()
        await asyncio.sleep(0.05)
    assert not server._kicked.is_set() and not server._sync_lock.locked()


@pytest.mark.spec("X-16")  # validated (against the published vocabulary) before it is served
async def test_a_vocabulary_that_cannot_be_fetched_is_fetched_again(w, monkeypatch):
    from mindform.xirang import plotserver

    await w.server.flush()
    await w.server.stop()
    real, down = w.registry.doc, [True]

    async def doc(name_or_hash):
        if down[0]:  # first the registry is busy, then it does not have the document yet
            down.append(None)
            if len(down) == 2:
                raise ConnectionError("the registry is busy")
            return None
        return await real(name_or_hash)

    monkeypatch.setattr(w.registry, "doc", doc)
    server = PlotServer(w.root / "plots", clock=w.clock, port=w.server.port)
    await server.listen()
    w.server = server
    await server.attach(w.registry, w.scripts)
    server.host(w.owner.holder)
    await drained(server)
    assert server.served == {}  # the stored plots need the published vocabulary: nothing is served from a guess
    await w.clock.advance(plotserver.RETRY_S[1])
    for _ in range(100):  # tried again, also after an answer without the document
        if len(down) >= 3:
            break
        await asyncio.sleep(0.02)
    assert len(down) >= 3 and server.served == {}
    down[0] = False
    await w.clock.advance(plotserver.RETRY_S[1])
    for _ in range(100):
        if server.open_plots() == [HOUSE, MEADOW]:
            break
        await asyncio.sleep(0.02)
    assert server.open_plots() == [HOUSE, MEADOW]
    assert len(server.served[HOUSE].info["elements"]) > 20


async def test_more_build_operations(w):  # design 6.4
    owner = await entered(w, w.owner, MEADOW, at="center")
    rt = w.server.served[MEADOW]
    # a blueprint brings its own area, floor and zone; its ids must not collide with those of the plot
    deck = {
        "op": "blueprint",
        "origin": [90, 0, 90],
        "yaw": 0,
        "areas": [{"id": "deck", "label": "The deck"}],
        "floors": [{"area": "deck", "polygon": [[-3, -3], [3, -3], [3, 3], [-3, 3]], "y": 1}],
        "zones": [{"id": "on_deck", "area": "deck", "label": "On the deck", "pos": [0, 1, 0], "links": ["center"]}],
        "elements": [await element(w.owner, "deck_lamp", "std/window@1", [1, 1, 1], "deck", zone="on_deck")],
    }
    await build(owner, MEADOW, deck)  # fmt: skip
    assert rt.zones["on_deck"]["pos"] == [90, 1, 90] and {"area": "deck", "y": 1} == {
        k: rt.info["floors"][-1][k] for k in ("area", "y")}  # fmt: skip
    for clash in ({**deck, "elements": [], "areas": []}, {**deck, "zones": [], "areas": [], "floors": []}):
        await refill(w, 1)
        with pytest.raises(PlotError) as e:  # the zone on_deck / the element deck_lamp exist already
            await build(owner, MEADOW, clash)
        assert e.value.code == "invalid_plot"
    # a new definition of another kind starts the element's state over
    await refill(w)
    await owner.client.move(MEADOW, zone="on_deck")
    await owner.client.act("use", MEADOW, element="deck_lamp", use="open", args={})
    assert rt.states["deck_lamp"] == {"open": True}
    lantern = await element(w.owner, "deck_lamp", "std/stone_lantern@1", [91, 1, 91], "deck")
    await build(owner, MEADOW, {"op": "params", "element": "deck_lamp",
                                "definition": {**plotinfo.definition(lantern), "sig": lantern["sig"]}})  # fmt: skip
    assert rt.states["deck_lamp"] == {"lit": False}
    # a package in use cannot be taken away; once nothing uses it, it can
    image = png(8, 8)
    manifest = await assets.sign_manifest(w.owner.scoped("asset"), [assets.file_entry("a.png", "image/png", image)],
                                          "CC0")  # fmt: skip
    pid = assets.package_id(manifest)
    await refill(w)
    await owner.client.upload(pid, manifest, {"a.png": image}, plot=MEADOW)
    poster = await element(w.owner, "poster", "std/box@1", [50, 0.5, 50], "meadow")
    poster = await plotinfo.sign_element(w.owner.scoped("element"), {**poster, "asset": {"package": pid,
                                                                                       "path": "a.png"}})  # fmt: skip
    await refill(w)
    await build(owner, MEADOW, {"op": "asset", "manifest": manifest}, {"op": "place", "element": poster})
    await refill(w)
    with pytest.raises(PlotError) as e:
        await build(owner, MEADOW, {"op": "unasset", "package": pid})
    assert e.value.code == "invalid_plot"
    await build(owner, MEADOW, {"op": "remove", "element": "poster"}, {"op": "unasset", "package": pid})
    assert rt.info["assets"] == [] and pid not in rt.packages


@pytest.mark.spec("X-29")
@pytest.mark.spec("X-27")
async def test_a_definition_may_be_placed_any_number_of_times(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    design = await element(w.minds["yui"], None, "std/box@1", [0, 0, 0], "meadow", size=[1, 1, 1], color="red")
    copies = [{**design, "id": f"copy{i}", "pos": [60 + 2 * i, 0.5, 60], "yaw": 30 * i} for i in range(3)]
    await build(owner, MEADOW, *({"op": "place", "element": c} for c in copies))
    placed = [el for el in w.server.served[MEADOW].snapshot["info"]["elements"] if el["id"].startswith("copy")]
    assert len(placed) == 3  # a signed design, not a unique item: placing it again takes nothing from anyone
    assert all(el["author"] == w.minds["yui"].key and el["by"] == w.owner.key and plotinfo.attributed(el)
               for el in placed)  # fmt: skip


async def test_the_holder_server_sets_a_plots_time_zone(w):
    rt = w.server.served[HOUSE]
    version, snaps = rt.info["version"], rt.snap_version
    assert await w.server.set_utc_offset(HOUSE, 60)  # e.g. the owner in Berlin (winter time)
    assert rt.info["utc_offset"] == 60 and rt.info["version"] == version + 1
    assert rt.snap_version == snaps + 1 and rt.snapshot["info"]["utc_offset"] == 60  # published, signed
    assert not await w.server.set_utc_offset(HOUSE, 60)  # nothing to change
    assert not await w.server.set_utc_offset((9, 9), 60)  # not served here
    with pytest.raises(plotinfo.PlotError):
        await w.server.set_utc_offset(HOUSE, 2000)
    assert rt.info["utc_offset"] == 60


async def test_a_plot_is_seeded_in_the_given_time_zone(tmp_path):
    from mindform.xirang import seed

    async with xirang_world(tmp_path, seeded=False) as world:
        assert await world.server.seed(HOUSE, seed.load_template("house", PLOTS), world.owner.holder, utc_offset=-300)
        assert world.server.served[HOUSE].info["utc_offset"] == -300
        assert await world.server.seed(MEADOW, seed.load_template("meadow", PLOTS), world.owner.holder)
        assert world.server.served[MEADOW].info["utc_offset"] == seed.load_template("meadow", PLOTS)["utc_offset"]
