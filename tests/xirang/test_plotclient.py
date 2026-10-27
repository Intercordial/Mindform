"""PlotClient against real and hostile plot servers: the handshake checks, requests matched by rid, verification of
every relayed action (forged, replayed, cross-plot, misattributed ones are dropped), and `probe` [X-20], [X-32]."""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from aiohttp import web
from aiohttp.resolver import ThreadedResolver

from mindform.clock import ManualClock
from mindform.xirang import plotclient, plotinfo, protocol
from mindform.xirang.node import ProbeFailed
from mindform.xirang.plotclient import NonPublicAddress, PlotClient, PlotError, PlotRefused, PublicResolver, probe
from tests.xirang.fixtures import HOUSE, MEADOW, T0, participant, xirang_world

WORLD = "ab" * 8
ALICE, BOB = participant("alice"), participant("bob")


@contextlib.asynccontextmanager
async def fake_server(script: Callable[[web.WebSocketResponse, dict], Awaitable[Any]], *, world: str = WORLD,
                      endpoint: str | None = None, welcome: dict | None = None):  # fmt: skip
    """A plot server that says hello, welcomes anyone, then runs `script(ws, auth)`."""
    where: dict[str, str] = {}

    async def handler(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        hello = {"t": "hello", "v": 1, "server": "fake", "nonce": "n", "world": world,
                 "endpoint": endpoint or where["url"]}  # fmt: skip
        await ws.send_json(hello)
        auth = await ws.receive_json()
        await ws.send_json(welcome or {"t": "welcome", "plots": [[0, 0]]})
        await script(ws, auth)
        return ws

    app = web.Application()
    app.router.add_get("/xirang", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    where["url"] = f"ws://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/xirang"  # type: ignore[union-attr]
    try:
        yield where["url"]
    finally:
        await runner.cleanup()


def client(url: str, inbox: list | None = None, clock=None, world: str = WORLD) -> PlotClient:
    return PlotClient(url, signer=ALICE.world, world=world, name="alice", clock=clock or ManualClock(T0),
                      on_message=inbox.append if inbox is not None else None)  # fmt: skip


async def requests(ws: web.WebSocketResponse) -> Any:
    async for msg in ws:
        yield msg.json()


# ---- the handshake --------------------------------------------------------------------------------------------
async def test_the_session_is_signed_for_the_dialed_endpoint_and_world():
    got: dict = {}

    async def script(ws, auth):
        got.update(auth)
        async for _ in requests(ws):
            pass

    async with fake_server(script) as url:
        c = client(url)
        assert await c.connect() == [(0, 0)]
        await c.close()
    assert got["endpoint"] == url and got["world"] == WORLD and got["key"] == ALICE.key
    assert protocol.check_session(ALICE.key, "n", url, WORLD, got["sig"])


async def test_the_client_refuses_a_server_of_another_world_or_endpoint():
    async def idle(ws, auth):
        await ws.receive()

    async with fake_server(idle, world="cd" * 8) as url:
        with pytest.raises(PlotRefused) as e:
            await client(url).connect()
        assert e.value.code == "wrong_world"
    async with fake_server(idle, endpoint="ws://127.0.0.1:1/xirang") as url:
        with pytest.raises(PlotRefused) as e:
            await client(url).connect()
        assert e.value.code == "wrong_endpoint"
    async with fake_server(idle, welcome={"t": "refused", "code": "capacity", "error": "full"}) as url:
        with pytest.raises(PlotRefused) as e:
            await client(url).connect()
        assert (e.value.code, e.value.message) == ("capacity", "full")


async def test_unreachable_and_malformed_endpoints():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(PlotRefused) as e:
        await client(f"ws://127.0.0.1:{port}/xirang").connect(timeout=2)
    assert e.value.code == "unreachable"
    with pytest.raises(ValueError):
        client("http://example.org/xirang")
    with pytest.raises(ValueError):  # a public world's client does not dial local addresses
        PlotClient("ws://127.0.0.1:8773/xirang", signer=ALICE.world, world=WORLD, name="a", clock=ManualClock(),
                   local=False)  # fmt: skip


# ---- requests -------------------------------------------------------------------------------------------------
async def test_concurrent_requests_are_matched_by_rid():
    async def script(ws, auth):
        held = []
        async for req in requests(ws):
            held.append(req)
            if len(held) == 3:  # answer in reverse order
                for r in reversed(held):
                    await ws.send_json({"t": "ok", "rid": r["rid"], "echo": r["plot"]})

    async with fake_server(script) as url:
        c = client(url)
        await c.connect()
        replies = await asyncio.gather(*(c.get(p) for p in [(0, 0), (1, 0), (2, 0)]))
        assert [r["echo"] for r in replies] == [[0, 0], [1, 0], [2, 0]]
        await c.close()


async def test_errors_timeouts_and_disconnections():
    async def script(ws, auth):
        async for req in requests(ws):
            if req["t"] == "get":
                await ws.send_json({"t": "err", "rid": req["rid"], "code": "not_served", "error": "no"})
            elif req["t"] == "look":
                await ws.close()
                return
            # anything else: never answered

    inbox: list = []
    async with fake_server(script) as url:
        c = client(url, inbox)
        await c.connect()
        with pytest.raises(PlotError) as e:
            await c.get((0, 0))
        assert e.value.code == "not_served"
        with pytest.raises(PlotError) as e:
            await c.request("status", timeout=0.2, plot=[0, 0], status="idle")
        assert e.value.code == "timeout"
        with pytest.raises(PlotError) as e:
            await c.look((0, 0), None)
        assert e.value.code == "unavailable"
        await asyncio.sleep(0.1)
        assert inbox[-1] == {"t": "disconnected"} and not c.connected
        with pytest.raises(PlotError) as e:
            await c.get((0, 0))
        assert e.value.code == "unavailable"


# ---- relayed actions [X-20] -----------------------------------------------------------------------------------
async def test_relayed_actions_are_verified_before_anyone_sees_them():
    clock = ManualClock(T0)
    ts = T0 * 1000
    say = await protocol.sign_action(BOB.world, protocol.make_action("say", (0, 0), ts=ts, text="hi",
                                                                     duration_ms=1800))  # fmt: skip
    elsewhere = await protocol.sign_action(BOB.world, protocol.make_action("say", (1, 0), ts=ts, text="hi",
                                                                           duration_ms=1800))  # fmt: skip
    old = await protocol.sign_action(BOB.world, protocol.make_action("say", (0, 0), ts=ts - 400_000, text="hi",
                                                                     duration_ms=1800))  # fmt: skip
    enter = await protocol.sign_action(BOB.world, protocol.make_action("enter", (0, 0), ts=ts))
    pushes = [
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": say},  # good
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": say},  # replayed
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": {**say, "text": "forged"}},
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": elsewhere},  # signed for (1,0)
        {"t": "said", "plot": [1, 0], "key": BOB.key, "area": "studio", "action": elsewhere},  # good, in (1,0)
        {"t": "said", "plot": [0, 0], "key": ALICE.key, "area": "studio", "action": say},  # misattributed
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": old},  # stale
        {"t": "joined", "plot": [0, 0], "presence": {"key": BOB.key}, "action": say},  # a say relayed as an enter
        {"t": "joined", "plot": [0, 0], "presence": {"key": BOB.key}, "action": enter},  # good
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": None},  # unsigned
        {"t": "left", "plot": [0, 0], "key": BOB.key, "action": None, "reason": "disconnected"},  # server news
        {"t": "moved", "plot": [0, 0], "key": BOB.key, "zone": "desk", "pos": [1, 0, 1], "area": "studio"},
    ]

    async def script(ws, auth):
        req = await ws.receive_json()
        await ws.send_json({"t": "ok", "rid": req["rid"], "plots": req["plots"]})
        for m in pushes:
            await ws.send_json(m)
        await ws.receive()

    inbox: list = []
    async with fake_server(script) as url:
        c = client(url, inbox, clock)
        await c.connect()
        await c.subscribe([(0, 0), (1, 0)])
        for _ in range(50):
            if len(inbox) >= 5:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        await c.close()
    assert [(m["t"], m["plot"]) for m in inbox] == [
        ("said", [0, 0]),
        ("said", [1, 0]),
        ("joined", [0, 0]),
        ("left", [0, 0]),
        ("moved", [0, 0]),
    ]
    assert c.dropped == 7


@pytest.mark.spec("X-20")
async def test_a_reconnected_session_does_not_take_an_action_again():
    """The replay memory is the receiver's, not the session's: a server that drops the session and hands the same
    signed action to the new one gets it dropped (a fresh memory would take it)."""
    clock = ManualClock(T0)
    say = await protocol.sign_action(BOB.world, protocol.make_action("say", (0, 0), ts=T0 * 1000, text="transfer it",
                                                                     duration_ms=1800))  # fmt: skip
    push = {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": say}

    async def script(ws, auth):
        req = await ws.receive_json()
        await ws.send_json({"t": "ok", "rid": req["rid"], "plots": req["plots"]})
        await ws.send_json(push)
        await ws.receive()

    memory = protocol.Nonces()
    got: list[list] = []
    async with fake_server(script) as url:
        for seen in (memory, memory, None):
            inbox: list = []
            c = PlotClient(url, signer=ALICE.world, world=WORLD, name="alice", clock=clock, on_message=inbox.append,
                           seen=seen)  # fmt: skip
            await c.connect()
            await c.subscribe([(0, 0)])
            await asyncio.sleep(0.1)
            await c.close()
            got.append([m["t"] for m in inbox if m["t"] == "said"])
    assert got == [["said"], [], ["said"]]


async def test_relayed_actions_from_the_real_server_verify(tmp_path):
    async with xirang_world(tmp_path) as w:
        owner = await w.connect(w.owner)
        await owner.client.enter(HOUSE, at="center")
        sora = await w.connect(w.minds["sora"])
        await sora.client.enter(HOUSE, at="desk")
        await sora.client.act("say", HOUSE, text="hello", duration_ms=1800)
        assert (await owner.inbox.wait_for("said"))["action"]["text"] == "hello"
        assert owner.client.dropped == 0 and sora.client.dropped == 0


async def test_a_plot_subscribed_again_while_unsubscribing_stays_subscribed(tmp_path):
    """The owner's window unsubscribes in the background (a server that does not answer holds up nothing): a plot
    that comes back into the window before that answer came stays subscribed, on the server and in the client."""
    async with xirang_world(tmp_path) as w:
        owner = await w.connect(w.owner)
        c = owner.client
        await c.subscribe([MEADOW])
        leaving = asyncio.create_task(c.unsubscribe([MEADOW]))
        await asyncio.sleep(0)  # sent; its answer not read yet
        assert MEADOW not in c.watching  # (from the moment it is asked for)
        await c.subscribe([MEADOW])
        await leaving
        assert MEADOW in c.watching
        guest = await w.connect(participant("guest"))
        await guest.client.enter(MEADOW, at="west_gate")
        joined = await owner.inbox.wait_for(lambda m: m["t"] == "joined" and m["plot"] == list(MEADOW))
        assert joined["presence"]["key"] == guest.key and c.dropped == 0


async def test_uploads_go_in_chunks(tmp_path, monkeypatch):
    from tests.xirang.test_assets import png

    monkeypatch.setattr(plotclient, "CHUNK", 64)
    async with xirang_world(tmp_path) as w:
        owner = await w.connect(w.owner)
        await owner.client.enter(MEADOW, at="center")
        data = png(8, 8) + b"\0" * 300
        from mindform.xirang import assets

        m = await assets.sign_manifest(w.owner.scoped("asset"), [assets.file_entry("a.png", "image/png", data)], "x")
        w.server.rates["upload"] = (100.0, 100.0)
        await owner.client.upload(assets.package_id(m), m, {"a.png": data}, plot=MEADOW)
        assert w.server._asset_path(assets.package_id(m), m["files"][0]["sha256"]).read_bytes() == data


# ---- probe [X-32] -----------------------------------------------------------------------------------------------
async def test_probe_against_the_plot_server(tmp_path):
    async with xirang_world(tmp_path) as w:
        snap = await probe(w.server.endpoint, HOUSE, w.prober, w.world, w.clock, local=True)
        assert plotinfo.verify_snapshot(snap, w.owner.key, HOUSE, w.server._vocab, w.server.params)
        with pytest.raises(ProbeFailed) as e:
            await probe(w.server.endpoint, (5, 5), w.prober, w.world, w.clock, local=True)
        assert e.value.code == "refused"  # not served there
        with pytest.raises(ProbeFailed) as e:
            await probe(w.server.endpoint, HOUSE, w.prober, "0" * 16, w.clock, local=True)
        assert e.value.code == "refused"  # another world
        with pytest.raises(ProbeFailed) as e:  # a public world never probes a local address
            await probe(w.server.endpoint, HOUSE, w.prober, w.world, w.clock, local=False)
        assert e.value.code == "refused"
        fn = plotclient.make_probe(w.genesis, w.clock)
        assert (await fn(w.server.endpoint, MEADOW, w.prober))["plot"] == [1, 0]


@pytest.mark.spec("X-17")
async def test_snapshots_are_verified_against_the_registry_holder_once(tmp_path, monkeypatch):
    async with xirang_world(tmp_path) as w:
        c = await w.connect(participant("watcher"))
        snap = (await c.client.get(HOUSE))["snapshot"]
        kinds, params = w.server._vocab, w.server.params
        calls = []
        real = plotinfo.verify_snapshot
        monkeypatch.setattr(plotinfo, "verify_snapshot", lambda *a: calls.append(a) or real(*a))
        assert c.client.verify_snapshot(snap, w.owner.key, HOUSE, kinds, params)
        assert c.client.verify_snapshot(snap, w.owner.key, HOUSE, kinds, params)
        assert len(calls) == 1
        assert not c.client.verify_snapshot(snap, w.minds["sora"].key, HOUSE, kinds, params)  # not the holder
        assert not c.client.verify_snapshot({**snap, "time": 1}, w.owner.key, HOUSE, kinds, params)
        assert not c.client.verify_snapshot("junk", w.owner.key, HOUSE)


async def test_probe_failures():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    clock = ManualClock(T0)
    with pytest.raises(ProbeFailed) as e:
        await probe(f"ws://127.0.0.1:{port}/xirang", (0, 0), ALICE.world, WORLD, clock, local=True)
    assert e.value.code == "unreachable"

    async def garbage(ws, auth):
        async for req in requests(ws):
            await ws.send_json({"t": "ok", "rid": req["rid"], "snapshot": "not a snapshot"})

    async with fake_server(garbage) as url:
        with pytest.raises(ProbeFailed) as e:
            await probe(url, (0, 0), ALICE.world, WORLD, clock, local=True)
        assert e.value.code == "bad_snapshot"

    async def refuse(ws, auth):
        await ws.receive()

    async with fake_server(refuse, welcome={"t": "refused", "code": "capacity", "error": "full"}) as url:
        with pytest.raises(ProbeFailed) as e:
            await probe(url, (0, 0), ALICE.world, WORLD, clock, local=True)
        assert e.value.code == "refused"


async def test_a_public_world_refuses_names_that_resolve_locally(monkeypatch):
    async def resolve(self, host, port=0, family=0):
        return [{"hostname": host, "host": "127.0.0.1", "port": port, "family": socket.AF_INET, "proto": 0,
                 "flags": 0}]  # fmt: skip

    monkeypatch.setattr(ThreadedResolver, "resolve", resolve)
    with pytest.raises(NonPublicAddress):
        await PublicResolver().resolve("plots.example.org", 8773)
    with pytest.raises(ProbeFailed) as e:
        await probe("ws://plots.example.org:8773/xirang", (0, 0), ALICE.world, WORLD, ManualClock(T0), local=False)
    assert e.value.code == "refused"

    async def public(self, host, port=0, family=0):
        return [{"hostname": host, "host": "93.184.215.14", "port": port, "family": socket.AF_INET, "proto": 0,
                 "flags": 0}]  # fmt: skip

    monkeypatch.setattr(ThreadedResolver, "resolve", public)
    assert (await PublicResolver().resolve("plots.example.org", 8773))[0]["host"] == "93.184.215.14"


# ---- a hostile server (security review) --------------------------------------------------------------------------
@pytest.mark.spec("X-20")
async def test_only_the_plots_asked_for_are_heard_from():
    clock = ManualClock(T0)
    ts = T0 * 1000
    here = await protocol.sign_action(BOB.world, protocol.make_action("say", (0, 0), ts=ts, text="hi",
                                                                      duration_ms=1800))  # fmt: skip
    there = await protocol.sign_action(BOB.world, protocol.make_action("say", (1, 0), ts=ts, text="hi",
                                                                       duration_ms=1800))  # fmt: skip
    enter = await protocol.sign_action(BOB.world, protocol.make_action("enter", (0, 0), ts=ts))
    someone_elses = await protocol.issue_cert(ALICE.scoped("cert"), participant("carol").key, T0)
    pushes = [
        # a genuine action of a plot this client never asked this server about (captured elsewhere)
        {"t": "said", "plot": [1, 0], "key": BOB.key, "area": "studio", "action": there},
        {"t": "version", "plot": [1, 0], "version": 9, "hash": "0" * 64},
        {"t": "disconnected"},  # only the client itself says that
        {"t": "said", "plot": [0, 0], "key": BOB.key, "area": "studio", "action": here},
        {"t": "joined", "plot": [0, 0], "presence": {"key": BOB.key, "cert": someone_elses}, "action": enter},
        {"t": "moved", "plot": [0, 0], "key": BOB.key, "zone": "desk", "pos": [1, 0, 1], "area": "studio"},
    ]

    async def script(ws, auth):
        req = await ws.receive_json()
        await ws.send_json({"t": "ok", "rid": req["rid"], "plots": [[0, 0]]})
        for m in pushes:
            await ws.send_json(m)
        await ws.receive()

    inbox: list = []
    async with fake_server(script) as url:
        c = client(url, inbox, clock)
        await c.connect()
        assert await c.subscribe([(0, 0)]) == [(0, 0)]
        for _ in range(50):
            if len(inbox) >= 3:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        await c.close()
    assert [(m["t"], m.get("plot")) for m in inbox] == [("said", [0, 0]), ("joined", [0, 0]), ("moved", [0, 0])]
    assert inbox[1]["presence"]["cert"] is None  # a certificate that is not this key's is not passed on
    assert c.dropped == 3


async def test_redirects_are_never_followed():
    hits: list[str] = []

    async def target(request: web.Request) -> web.StreamResponse:
        hits.append(request.path)
        return web.Response(text="an internal service")

    inner = web.Application()
    inner.router.add_get("/secret", target)
    inner_runner = web.AppRunner(inner)
    await inner_runner.setup()
    inner_site = web.TCPSite(inner_runner, "127.0.0.1", 0)
    await inner_site.start()
    inner_port = inner_site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    async def redirect(request: web.Request) -> web.StreamResponse:
        raise web.HTTPFound(f"http://127.0.0.1:{inner_port}/secret")

    outer = web.Application()
    outer.router.add_get("/xirang", redirect)
    outer_runner = web.AppRunner(outer)
    await outer_runner.setup()
    outer_site = web.TCPSite(outer_runner, "127.0.0.1", 0)
    await outer_site.start()
    url = f"ws://127.0.0.1:{outer_site._server.sockets[0].getsockname()[1]}/xirang"  # type: ignore[union-attr]
    try:
        with pytest.raises(PlotRefused):
            await client(url).connect(timeout=5)
        with pytest.raises(ProbeFailed):
            await probe(url, (0, 0), ALICE.world, WORLD, ManualClock(T0), local=True)
        assert hits == []  # a plot server cannot send a client (or the registry's prober) somewhere else
    finally:
        await outer_runner.cleanup()
        await inner_runner.cleanup()


@pytest.mark.spec("X-17")
async def test_a_verdict_on_a_snapshot_holds_for_its_own_plot_only(tmp_path):
    async with xirang_world(tmp_path) as w:  # the owner holds both plots
        c = await w.connect(participant("watcher"))
        snap = (await c.client.get(HOUSE))["snapshot"]
        kinds, params = w.server._vocab, w.server.params
        assert c.client.verify_snapshot(snap, w.owner.key, HOUSE, kinds, params)
        assert not c.client.verify_snapshot(snap, w.owner.key, MEADOW, kinds, params)  # the house is not the meadow


async def test_a_hello_too_deep_to_parse_is_refused():
    async def nested_hello(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str("[" * 100_000 + "]" * 100_000)  # too deep for json
        await ws.receive()
        return ws

    app = web.Application()
    app.router.add_get("/xirang", nested_hello)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"ws://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/xirang"  # type: ignore[union-attr]
    try:
        with pytest.raises(PlotRefused) as e:
            await client(url).connect(timeout=5)
        assert e.value.code == "bad_hello"
        with pytest.raises(ProbeFailed) as e2:
            await probe(url, (0, 0), ALICE.world, WORLD, ManualClock(T0), local=True)
        assert e2.value.code == "refused"
    finally:
        await runner.cleanup()
