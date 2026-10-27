"""RegistryClient: the replica follows the node (catch-up, live entries, reconnection), verifies every entry
itself, and keeps seq numbers straight [X-9]."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random

import pytest
from aiohttp import web

from mindform.clock import ManualClock
from mindform.xirang import canon
from mindform.xirang.node import RegistryNode
from mindform.xirang.records import Rejected, make, sign_record
from mindform.xirang.regclient import RegistryClient, RegistryError
from mindform.xirang.registry import RegistryState
from tests.xirang.fixtures import weak_snapshot_check
from tests.xirang.test_node import BOX, vocab_doc
from tests.xirang.test_records import (
    ALICE,
    BOB,
    ENDPOINT,
    OTHER_ENDPOINT,
    PROBER,
    STEWARD,
    T0,
    WORLD,
    evidence,
    genesis_doc,
    signed,
    snapshot_of,
)
from tests.xirang.test_registry import H, random_record

A = (1, 0)


def node_at(tmp_path, clock, port: int = 0, genesis: dict | None = None) -> RegistryNode:
    return RegistryNode(tmp_path / "registry", genesis or genesis_doc(), port=port, clock=clock, prober=PROBER,
                        verify_snapshot=weak_snapshot_check, probe_loop=False)  # fmt: skip


async def settle(client: RegistryClient, record: dict) -> dict:
    """Submit, then wait until the replica has applied the entry (the usage convention)."""
    entry = await client.submit(record)
    await client.until_height(entry["height"], 5)
    return entry


@contextlib.asynccontextmanager
async def following(tmp_path, clock, node: RegistryNode | None = None):
    node = node or node_at(tmp_path, clock)
    if node._runner is None:
        await node.start()
    client = RegistryClient(node.url, clock)
    await client.start()
    try:
        await client.ready(5)
        yield node, client
    finally:
        await client.stop()
        await node.stop()


@pytest.mark.spec("X-9")
async def test_replica_follows_submissions(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with following(tmp_path, clock) as (node, client):
        seen = []
        client.on_entry.append(seen.append)
        assert client.world == node.world and client.state.height == 0 and client.next_seq(ALICE.public_key) == 1
        entry = await client.submit(await signed(ALICE, "claim", client.next_seq(ALICE.public_key), plot=list(A),
                                                 endpoint=ENDPOINT))  # fmt: skip
        assert entry == node.entries[0]
        assert client.next_seq(ALICE.public_key) == 2  # even before the replica has applied it
        await client.until_height(entry["height"], 5)
        assert client.state.plots[A].holder == ALICE.public_key and seen == [entry]
        update = await signed(ALICE, "update", client.next_seq(ALICE.public_key), plot=list(A),
                              endpoint=OTHER_ENDPOINT)  # fmt: skip
        await settle(client, update)
        assert client.state.dump() == node.state.dump() and client.next_seq(ALICE.public_key) == 3
        with pytest.raises(Rejected) as e:
            await client.submit(update)
        assert e.value.code == "stale_seq"
        with pytest.raises(Rejected) as e:
            await client.submit({"type": "claim"})
        assert e.value.code == "malformed"
        with pytest.raises(TimeoutError):
            await client.until_height(99, 0.05)


@pytest.mark.spec("X-9")
async def test_catch_up_on_start(tmp_path):
    clock = ManualClock(start=T0 + 5)
    node = node_at(tmp_path, clock)
    node.open()
    for n, plot in enumerate([(1, 0), (2, 0), (3, 0)], 1):
        node.submit(await signed(ALICE, "claim", n, plot=list(plot), endpoint=ENDPOINT))
    await node.start()
    async with following(tmp_path, clock, node) as (node, client):
        assert client.state.height == 3 and client.state.dump() == node.state.dump()
        assert client.next_seq(ALICE.public_key) == 4  # from the replica


async def test_queries(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with following(tmp_path, clock) as (node, client):
        await settle(client, await signed(ALICE, "claim", 1, plot=list(A), endpoint=ENDPOINT))
        views = await client.plots((-1, -1), (1, 1))
        assert [v["plot"] for v in views] == [[0, 0], [1, 0]]
        assert (await client.plot(A))["holder"] == ALICE.public_key and await client.plot((5, 5)) is None
        assert (await client.log(2)) == [] and (await client.log(1, 1)) == node.entries[:1]
        v1 = await vocab_doc(1, [BOX])
        h = await client.put_doc(v1)
        await client.submit(await signed(STEWARD, "publish", 1, doc="vocab", version=1, hash=h))
        assert await client.doc("vocab") == v1 == await client.doc(h)
        snap = await snapshot_of(ALICE, A)
        sh = await client.put_snapshot(snap)
        assert await client.snapshot(hash=sh) == snap and await client.snapshot(A) is None
        assert await client.probes(A) == [] and await client.probes(hash="0" * 64) is None
        with pytest.raises(RegistryError) as e:
            await client.put_snapshot(await snapshot_of(BOB, A))
        assert e.value.code == "not_entitled"
        with pytest.raises(RegistryError) as e:
            await client.request("mint")
        assert e.value.code == "bad_request"


@pytest.mark.spec("X-9")
async def test_reconnects_and_resubscribes(tmp_path):
    clock = ManualClock(start=T0 + 5)
    node = node_at(tmp_path, clock)
    await node.start()
    port = node.port
    client = RegistryClient(node.url, clock)
    await client.start()
    try:
        await client.ready(5)
        await settle(client, await signed(ALICE, "claim", 1, plot=list(A), endpoint=ENDPOINT))
        await node.stop()
        for _ in range(200):
            if not client.connected:
                break
            await asyncio.sleep(0.01)
        assert not client.connected
        with pytest.raises(RegistryError) as e:
            await client.plot(A)
        assert e.value.code == "unavailable"
        restarted = node_at(tmp_path, clock, port=port)
        restarted.open()
        restarted.submit(await signed(ALICE, "update", 2, plot=list(A), endpoint=OTHER_ENDPOINT))  # while away
        await restarted.start()
        for _ in range(200):  # the client sleeps on the (manual) clock between attempts
            if client.connected and client.state.height == 2:
                break
            await clock.advance(1)
            await asyncio.sleep(0.01)
        await client.ready(5)
        assert client.state.dump() == restarted.state.dump()
        await settle(client, await signed(ALICE, "update", client.next_seq(ALICE.public_key), plot=list(A),
                                          endpoint=ENDPOINT))  # fmt: skip
        assert client.state.dump() == restarted.state.dump() and client.state.height == 3
        await restarted.stop()
    finally:
        await client.stop()


@pytest.mark.parametrize("seed", [11, 12])
@pytest.mark.spec("X-9")
async def test_live_replay_and_replica_agree(tmp_path, seed):
    """Random mixed valid and invalid records: the node's live state, its replayed log and a replica are equal."""
    rng = random.Random(seed)
    clock = ManualClock(start=T0)
    doc = genesis_doc(lapse_s=6 * H, grace_s=12 * H, offer_s=12 * H, records_per_hour=6)
    node = node_at(tmp_path, clock, genesis=doc)
    async with following(tmp_path, clock, node) as (node, client):
        seqs: dict[str, int] = {}
        accepted = rejected = 0
        for _ in range(400):
            await clock.advance(rng.choice([0, 0, 60, 600, 1800, 3 * H, 8 * H]))
            record = await random_record(rng, node.state, node.log_time(), seqs)
            try:
                node.submit(record)
            except Rejected:
                rejected += 1
                continue
            seqs[record["signer"]] = record["seq"]
            accepted += 1
        assert accepted > 40 and rejected > 40
        await client.until_height(node.state.height, 10)
        live = node.state.dump()
        assert RegistryState.replay(doc, node.entries).dump() == live
        assert client.state.dump() == live
    reopened = node_at(tmp_path, clock, genesis=doc)
    reopened.open()
    assert reopened.state.dump() == live
    await reopened.stop()


@pytest.mark.spec("X-9")
@pytest.mark.spec("X-14")
async def test_the_replica_verifies_what_the_node_sends(tmp_path):
    """A node that pushes a forged lapse (signed by the steward) is not followed."""
    clock = ManualClock(start=T0 + 5)
    good = await signed(ALICE, "claim", 1, plot=list(A), endpoint=ENDPOINT)
    now = T0 + 8 * 86400
    forged = await sign_record(
        STEWARD, make("lapse", world=WORLD, plot=list(A), evidence=evidence(now - 7 * 86400, now, 169)), 1
    )
    entries = [{"height": 1, "time": T0 + 5, "record": good}, {"height": 2, "time": now, "record": forged}]

    async def handle(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"t": "hello", "world": WORLD, "height": 2})
        async for msg in ws:
            req = json.loads(msg.data)
            if req["t"] == "genesis":
                await ws.send_json({"t": "ok", "rid": req["rid"], "genesis": genesis_doc()})
            elif req["t"] == "subscribe":
                await ws.send_json({"t": "ok", "rid": req["rid"], "height": 2})
                for entry in entries:
                    await ws.send_json({"t": "entry", "entry": entry})
        return ws

    app = web.Application()
    app.router.add_get("/registry", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    client = RegistryClient(f"ws://127.0.0.1:{port}/registry", clock)
    await client.start()
    try:
        with pytest.raises(RegistryError):
            await client.ready(5)
        assert client.state.height == 1 and client.state.plots[A].status == "live"
        assert "refuses entry 2" in (client.error or "")
    finally:
        await client.stop()
        await runner.cleanup()


async def test_digest_of_put_documents_matches(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with following(tmp_path, clock) as (_node, client):
        v1 = await vocab_doc(1, [BOX])
        assert await client.put_doc(v1) == canon.digest(canon.unsigned(v1))


@pytest.mark.spec("X-9")
async def test_a_node_whose_log_went_back_is_not_followed(tmp_path):
    """An acknowledged entry is never lost, so a node behind the replica keeps another log: stop following it."""
    clock = ManualClock(start=T0 + 5)
    node = node_at(tmp_path / "a", clock)
    await node.start()
    port = node.port
    client = RegistryClient(node.url, clock)
    await client.start()
    try:
        await client.ready(5)
        await settle(client, await signed(ALICE, "claim", 1, plot=list(A), endpoint=ENDPOINT))
        await node.stop()
        other = node_at(tmp_path / "b", clock, port=port)  # same genesis, empty log
        await other.start()
        try:
            for _ in range(200):
                if client.error:
                    break
                await clock.advance(1)
                await asyncio.sleep(0.01)
            assert "behind the replica" in (client.error or "")
            with pytest.raises(RegistryError):
                await client.ready(1)
            assert client.state.height == 1 and client.state.plots[A].holder == ALICE.public_key
        finally:
            await other.stop()
    finally:
        await client.stop()
