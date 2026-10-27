"""The registry node: log durability and replay, documents, snapshots, the prober (lapses with the default
parameters on a ManualClock) and the WebSocket interface [X-9], [X-10], [X-13], [X-14], [X-32], [X-37], [X-38]."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

import aiohttp
import pytest

from mindform.clock import ManualClock
from mindform.xirang import canon
from mindform.xirang.canon import ScopedSigner
from mindform.xirang.node import ProbeFailed, RegistryLogError, RegistryNode
from mindform.xirang.records import Rejected
from mindform.xirang.registry import DEFAULT_PARAMS, RegistryState
from tests.xirang.fixtures import weak_snapshot_check
from tests.xirang.test_records import (
    ALICE,
    BOB,
    CAROL,
    ENDPOINT,
    OTHER_ENDPOINT,
    PROBER,
    STEWARD,
    T0,
    evidence,
    genesis_doc,
    signed,
    snapshot_of,
)

H = 3600
DAY = 86400
A = (1, 0)


class FakeProbe:
    """Answers probes with the snapshot a plot is 'served' with, else fails like an unreachable server."""

    def __init__(self) -> None:
        self.serving: dict[tuple[int, int], Any] = {}
        self.calls: list[tuple[str, tuple[int, int]]] = []

    async def __call__(self, endpoint: str, plot: tuple[int, int], prober: ScopedSigner) -> dict:
        assert prober.public_key == PROBER.public_key
        self.calls.append((endpoint, plot))
        served = self.serving.get(plot)
        if served is None:
            raise ProbeFailed("unreachable", "nobody answers")
        if isinstance(served, BaseException):
            raise served
        if callable(served):
            return await served()
        return served


def make_node(tmp_path, clock, probe=None, **kw) -> RegistryNode:
    kw.setdefault("verify_snapshot", weak_snapshot_check)
    kw.setdefault("probe_loop", False)
    return RegistryNode(tmp_path / "registry", kw.pop("genesis", genesis_doc()), port=0, clock=clock,
                        prober=PROBER, probe=probe, **kw)  # fmt: skip


@contextlib.asynccontextmanager
async def running(tmp_path, clock, probe=None, **kw):
    node = make_node(tmp_path, clock, probe, **kw)
    await node.start()
    try:
        yield node
    finally:
        await node.stop()


def nseq(node: RegistryNode, signer: ScopedSigner) -> int:
    return node.state.seq.get(signer.public_key, 0) + 1


async def put(node: RegistryNode, signer: ScopedSigner, type: str, **fields: Any) -> dict:
    return node.submit(await signed(signer, type, nseq(node, signer), world=node.world, **fields))


async def claim(node: RegistryNode, signer: ScopedSigner = ALICE, plot=A, endpoint: str = ENDPOINT) -> dict:
    return await put(node, signer, "claim", plot=list(plot), endpoint=endpoint)


class Raw:
    """A bare WebSocket client of the node."""

    def __init__(self, url: str, **headers: str) -> None:
        self.url, self.headers, self.rid, self.pushed = url, headers, 0, []

    async def __aenter__(self) -> Raw:
        self.session = aiohttp.ClientSession()
        try:
            self.ws = await self.session.ws_connect(self.url, headers=self.headers)
        except BaseException:
            await self.session.close()
            raise
        self.hello = await self.recv()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.ws.close()
        await self.session.close()

    async def recv(self) -> dict:
        return await self.ws.receive_json(timeout=5)

    async def ask(self, t: str, **fields: Any) -> dict:
        self.rid += 1
        rid = f"r{self.rid}"
        await self.ws.send_json({"t": t, "rid": rid, **fields})
        while True:
            msg = await self.recv()
            if msg.get("rid") == rid:
                return msg
            self.pushed.append(msg)


async def vocab_doc(version: int, kinds: list[dict], signer: ScopedSigner = STEWARD) -> dict:
    body = {"version": version, "author": signer.public_key, "kinds": kinds}
    return {**body, "sig": await canon.sign(signer, "vocab", body)}


async def denylist_doc(version: int, **lists: list) -> dict:
    body = {"version": version, "author": STEWARD.public_key, "plots": [], "keys": [], "authors": [], "assets": []}
    body = {**body, "scripts": [], **lists}
    return {**body, "sig": await canon.sign(STEWARD, "denylist", body)}


OBJ = {"type": "object"}
BOX = {"id": "std/box@1", "label": "Box", "params": OBJ, "state": OBJ, "initial": {}, "bbox": [1, 1, 1], "uses": []}
BENCH = {**BOX, "id": "std/bench@1", "label": "Bench"}


# ---- the log ---------------------------------------------------------------------------------------------
@pytest.mark.spec("X-9")
async def test_log_is_durable_and_replays(tmp_path):
    clock = ManualClock(start=T0 + 5)
    node = make_node(tmp_path, clock)
    node.open()
    await claim(node)
    await clock.advance(30)
    await put(node, ALICE, "transfer", plot=list(A), to=BOB.public_key, snapshot=None)
    await put(node, BOB, "accept", plot=list(A), endpoint=OTHER_ENDPOINT)
    lines = (tmp_path / "registry" / "log.jsonl").read_text().splitlines()
    assert [json.loads(line) for line in lines] == node.entries
    assert [e["height"] for e in node.entries] == [1, 2, 3] and node.entries[1]["time"] == T0 + 35
    dump = node.state.dump()
    await node.stop()
    again = make_node(tmp_path, clock)
    again.open()
    assert again.state.dump() == dump == RegistryState.replay(genesis_doc(), node.entries).dump()
    await put(again, BOB, "update", plot=list(A), endpoint=ENDPOINT)
    assert again.state.height == 4
    await again.stop()


@pytest.mark.spec("X-9")
@pytest.mark.spec("X-10")
async def test_entries_are_fsynced_before_they_count(tmp_path, monkeypatch):
    import mindform.xirang.node as node_mod

    clock = ManualClock(start=T0 + 5)
    node = make_node(tmp_path, clock)
    node.open()
    synced = []
    real_fsync = node_mod.os.fsync
    monkeypatch.setattr(node_mod.os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
    await claim(node)
    assert synced == [node._log_file.fileno()]
    path = tmp_path / "registry" / "log.jsonl"
    before, dump = path.read_bytes(), node.state.dump()

    def full(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(node_mod.os, "fsync", full)
    with pytest.raises(OSError):
        await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
    assert path.read_bytes() == before and node.state.dump() == dump and len(node.entries) == 1  # rolled back
    monkeypatch.setattr(node_mod.os, "fsync", real_fsync)
    await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
    await node.stop()
    reopened = make_node(tmp_path, clock)
    reopened.open()
    assert reopened.state.height == 2
    await reopened.stop()


async def test_log_time_is_monotonic_integer_seconds(tmp_path):
    clock = ManualClock(start=T0 + 100.7)
    node = make_node(tmp_path, clock)
    node.open()
    first = await claim(node)
    clock.t -= 50  # the host clock steps back
    second = await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
    assert first["time"] == second["time"] == T0 + 100 and isinstance(first["time"], int)
    await node.stop()


@pytest.mark.spec("X-9")
async def test_truncated_tail_is_cut_off(tmp_path, caplog):
    clock = ManualClock(start=T0 + 5)
    node = make_node(tmp_path, clock)
    node.open()
    await claim(node)
    await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
    dump = node.state.dump()
    await node.stop()
    path = tmp_path / "registry" / "log.jsonl"
    good = path.read_bytes()
    path.write_bytes(good + b'{"height": 3, "time": 18')  # a crash in the middle of a write
    again = make_node(tmp_path, clock)
    with caplog.at_level(logging.WARNING, logger="mindform.xirang.node"):
        again.open()
    assert "incomplete last line" in caplog.text
    assert path.read_bytes() == good and again.state.dump() == dump
    await put(again, ALICE, "update", plot=list(A), endpoint=ENDPOINT)
    await again.stop()
    third = make_node(tmp_path, clock)
    third.open()
    assert third.state.height == 3
    await third.stop()


@pytest.mark.spec("X-9")
async def test_corrupt_or_foreign_logs_are_refused(tmp_path):
    clock = ManualClock(start=T0 + 5)
    node = make_node(tmp_path, clock)
    node.open()
    await claim(node)
    await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
    await node.stop()
    path = tmp_path / "registry" / "log.jsonl"
    good = path.read_bytes()
    # a log written under another genesis does not replay
    with pytest.raises(RegistryLogError):
        make_node(tmp_path, clock, genesis=genesis_doc(grace_s=DAY)).open()
    # a corrupt line in the middle is not a torn write
    lines = good.splitlines(keepends=True)
    path.write_bytes(b"{broken\n" + lines[1])
    with pytest.raises(RegistryLogError):
        make_node(tmp_path, clock).open()
    # an entry whose record was tampered with does not replay
    entry = json.loads(lines[0])
    entry["record"]["endpoint"] = OTHER_ENDPOINT
    path.write_bytes(json.dumps(entry).encode() + b"\n")
    with pytest.raises(RegistryLogError):
        make_node(tmp_path, clock).open()


# ---- documents and snapshots ----------------------------------------------------------------------------
@pytest.mark.spec("X-38")
async def test_vocabulary_documents_are_append_only(tmp_path):
    node = make_node(tmp_path, ManualClock(start=T0 + 5))
    node.open()
    v1 = await vocab_doc(1, [BOX])
    h1 = node.put_doc(v1)
    assert h1 == canon.digest(canon.unsigned(v1)) and node.put_doc(v1) == h1  # idempotent
    assert node.doc("vocab") is None and node.doc(h1) == v1  # stored, not yet published
    with pytest.raises(Rejected) as e:
        await put(node, STEWARD, "publish", doc="vocab", version=2, hash=h1)  # the version must match
    assert e.value.code == "invalid"
    with pytest.raises(Rejected) as e:
        await put(node, STEWARD, "publish", doc="vocab", version=1, hash="0" * 64)  # never put
    assert e.value.code == "invalid"
    await put(node, STEWARD, "publish", doc="vocab", version=1, hash=h1)
    assert node.doc("vocab") == v1
    changed = await vocab_doc(2, [{**BOX, "label": "Crate"}, BENCH])
    with pytest.raises(Rejected) as e:
        node.put_doc(changed)
    assert e.value.code == "invalid" and "std/box@1" in e.value.message
    with pytest.raises(Rejected):
        node.put_doc(await vocab_doc(2, [BENCH]))  # removing a kind is a change too
    with pytest.raises(Rejected):
        node.put_doc(await vocab_doc(1, [BOX, BENCH]))  # not a newer version
    v2 = await vocab_doc(2, [BENCH, BOX])
    h2 = node.put_doc(v2)
    await put(node, STEWARD, "publish", doc="vocab", version=2, hash=h2)
    assert node.doc("vocab") == v2 and node.state.docs["vocab"] == (2, h2)
    # put_doc checks against the published version; publish checks again against whatever was published since
    well = {**BOX, "id": "std/well@1", "label": "Well"}
    h3 = node.put_doc(await vocab_doc(3, [BOX, BENCH, well]))
    h4 = node.put_doc(await vocab_doc(4, [BOX, BENCH, {**well, "label": "Pit"}]))  # fine against v2
    await put(node, STEWARD, "publish", doc="vocab", version=3, hash=h3)
    with pytest.raises(Rejected) as e:
        await put(node, STEWARD, "publish", doc="vocab", version=4, hash=h4)  # but it changes v3's well
    assert e.value.code == "invalid" and node.state.docs["vocab"] == (3, h3)
    await node.stop()


@pytest.mark.spec("X-37")
async def test_put_doc_checks_author_signature_and_form(tmp_path):
    node = make_node(tmp_path, ManualClock(start=T0 + 5))
    node.open()
    cases = [
        (await vocab_doc(1, [BOX], signer=ALICE), "not_entitled"),
        ({**(await vocab_doc(1, [BOX])), "version": 9}, "bad_signature"),
        ({"version": 1, "author": STEWARD.public_key, "sig": "x"}, "malformed"),
        (await vocab_doc(1, [BOX, BOX]), "malformed"),
        (await vocab_doc(1, [{**BOX, "params": {"type": "object", "pattern": "a*"}}]), "malformed"),  # check_vocab
        (await vocab_doc(1, [{**BOX, "id": "plot/box"}]), "malformed"),
        ({**(await vocab_doc(1, [BOX])), "kinds": [{**BOX, "label": "\ud800"}]}, "malformed"),  # no canonical form
        ({**(await denylist_doc(1)), "keys": ["nope"]}, "malformed"),
        ([1, 2], "malformed"),
    ]
    for doc, code in cases:
        with pytest.raises(Rejected) as e:
            node.put_doc(doc)
        assert e.value.code == code, doc
    d1 = await denylist_doc(1, plots=[[4, 4]], keys=[CAROL.public_key])
    h = node.put_doc(d1)
    await put(node, STEWARD, "publish", doc="denylist", version=1, hash=h)
    assert node.doc("denylist") == d1
    await node.stop()


async def test_a_known_snapshot_is_not_verified_again_and_new_ones_are_bounded(tmp_path):
    """put_snapshot verifies a whole snapshot only when the node does not keep it yet, a few per plot and minute:
    the same big snapshot sent over and over costs one check, not one each time."""
    from mindform.xirang.node import NEW_PUTS_PER_MINUTE

    clock = ManualClock(start=T0 + 5)
    node = make_node(tmp_path, clock)
    node.open()
    await claim(node)
    checked: list[int] = []
    real = node._verify
    node._verify = lambda *a: checked.append(1) or real(*a)  # type: ignore[method-assign]
    mine = await snapshot_of(ALICE, A)
    h = node.put_snapshot(mine)
    assert all(node.put_snapshot(mine) == h for _ in range(30)) and len(checked) == 1
    with pytest.raises(Rejected):
        node.put_snapshot({**mine, "version": 2})  # (the signature is still checked every time)
    for v in range(2, NEW_PUTS_PER_MINUTE + 1):
        node.put_snapshot(await snapshot_of(ALICE, A, version=v))
    with pytest.raises(Rejected) as e:
        node.put_snapshot(await snapshot_of(ALICE, A, version=99))
    assert e.value.code == "rate_limited" and len(checked) == NEW_PUTS_PER_MINUTE
    await clock.advance(61)
    node.put_snapshot(await snapshot_of(ALICE, A, version=99))
    await node.stop()


@pytest.mark.spec("X-13")
@pytest.mark.spec("X-17")
async def test_snapshots(tmp_path):
    clock = ManualClock(start=T0 + 5)
    node = make_node(tmp_path, clock)
    node.open()
    await claim(node)
    mine = await snapshot_of(ALICE, A)
    h = node.put_snapshot(mine)
    assert h == canon.digest(canon.unsigned(mine)) and node.snapshot(h) == mine
    for snap, code in (
        (await snapshot_of(BOB, A), "not_entitled"),
        (await snapshot_of(ALICE, (5, 5)), "invalid"),
        ({**mine, "version": 2}, "bad_signature"),
        ({"plot": "x"}, "malformed"),
    ):
        with pytest.raises(Rejected) as e:
            node.put_snapshot(snap)
        assert e.value.code == code
    # older put snapshots are dropped unless something refers to them
    await put(node, ALICE, "transfer", plot=list(A), to=BOB.public_key, snapshot=h)
    later = [node.put_snapshot(await snapshot_of(ALICE, A, version=v)) for v in range(2, 8)]
    assert node.snapshot(h) == mine  # the offer refers to it
    assert node.snapshot(later[0]) is None and node.snapshot(later[-1]) is not None
    await put(node, BOB, "accept", plot=list(A), endpoint=ENDPOINT)
    assert node.state.plots[A].snapshot == h
    await node.stop()


async def test_a_wrongly_wired_probe_shows_in_the_log(tmp_path, caplog):
    """`plotclient.probe` takes five arguments; the node calls a three-argument ProbeFn (`plotclient.make_probe`).
    Wired wrongly, every probe fails: that must show at WARNING, long before served plots would lapse."""
    import logging

    from mindform.xirang import plotclient

    node = make_node(tmp_path, ManualClock(start=T0 + 5), probe=plotclient.probe)
    node.open()
    with caplog.at_level(logging.WARNING, logger="mindform.xirang.node"):
        assert await node.probe_once() == {(0, 0): "unreachable"}
    assert "failed unexpectedly" in caplog.text and "TypeError" in caplog.text
    await node.stop()


# ---- the prober [X-32] ---------------------------------------------------------------------------------------
async def rounds(node: RegistryNode, clock: ManualClock, n: int) -> list[dict]:
    out = []
    for _ in range(n):
        await clock.advance(H)
        out.append(await node.probe_once())
    return out


async def probing(tmp_path, **kw):
    """A node with a fake probe on a manual clock; genesis parameters and node keywords may be given."""
    clock = ManualClock(start=T0)
    probe = FakeProbe()
    params = {k: kw.pop(k) for k in list(kw) if k in DEFAULT_PARAMS}
    node = make_node(tmp_path, clock, probe, genesis=genesis_doc(**params), **kw)
    node.open()
    probe.serving[(0, 0)] = await snapshot_of(STEWARD, (0, 0))
    await clock.advance(60)
    return clock, probe, node


@pytest.mark.spec("X-32")
@pytest.mark.spec("X-13")
async def test_lapse_with_the_default_parameters(tmp_path):
    clock, probe, node = await probing(tmp_path)
    assert node.state.params["lapse_s"] == 7 * DAY and node.state.params["probe_s"] == H
    await claim(node)
    served = await snapshot_of(ALICE, A)
    probe.serving[A] = served
    assert [c[A] for c in await rounds(node, clock, 2)] == ["ok", "ok"]
    del probe.serving[A]  # her server goes away
    first_failure = int(clock.now()) + H
    for codes in await rounds(node, clock, 168):  # a full week of failures is not yet more than a week
        assert codes == {(0, 0): "ok", A: "unreachable"}
    assert node.state.status(A, int(clock.now())) == "live" and node.entries[-1]["record"]["type"] == "claim"
    await rounds(node, clock, 1)
    now = int(clock.now())
    entry = node.entries[-1]
    record = entry["record"]
    assert record["type"] == "lapse" and record["signer"] == PROBER.public_key and entry["time"] == now
    ev = record["evidence"]
    assert (ev["first"], ev["last"], ev["count"], ev["max_gap"], ev["codes"]) == (
        first_failure,
        now,
        169,
        H,
        {"unreachable": 169},
    )
    assert ev["snapshot"] == canon.digest(canon.unsigned(served))
    trail = node.evidence_probes(ev["probes"])
    assert len(trail) == 169 and canon.digest(trail) == ev["probes"] and trail == node.probes(A)[-169:]
    view = node.state.view(A, now)
    assert (
        view["status"] == "ruin_grace" and view["grace_until"] == now + 30 * DAY and view["holder"] == ALICE.public_key
    )
    assert node.latest_snapshot(A) == served and node.state.status((0, 0), now) == "live"
    # ruins are not probed; after the grace period someone else claims the ruin and inherits its snapshot
    assert A not in (await rounds(node, clock, 1))[0]
    with pytest.raises(Rejected) as e:
        await claim(node, BOB)
    assert e.value.code == "invalid"
    await clock.advance(30 * DAY)
    await claim(node, BOB)
    assert node.state.plots[A].holder == BOB.public_key and node.state.plots[A].snapshot == ev["snapshot"]
    assert node.latest_snapshot(A) is None  # Alice's last probed snapshot is not Bob's plot (until a probe gets his)
    await node.stop()


@pytest.mark.spec("X-32")
async def test_update_does_not_reset_the_lapse_clock(tmp_path):
    clock, probe, node = await probing(tmp_path)
    await claim(node)
    await rounds(node, clock, 50)
    await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
    await rounds(node, clock, 118)
    assert node.state.plots[A].status == "live" and probe.calls[-1] == (OTHER_ENDPOINT, A)
    await rounds(node, clock, 1)
    assert node.state.plots[A].status == "ruin" and node.entries[-1]["record"]["type"] == "lapse"
    assert node.entries[-1]["record"]["evidence"]["snapshot"] is None  # never served: nothing to keep
    await node.stop()


@pytest.mark.spec("X-14")
@pytest.mark.spec("X-32")
async def test_suspended_plots_and_holders_never_lapse(tmp_path):
    clock, probe, node = await probing(tmp_path)
    await claim(node)
    await claim(node, BOB, (0, 1))
    await rounds(node, clock, 10)
    await put(node, STEWARD, "suspend", target={"plot": list(A)}, reason="abuse")
    await put(node, STEWARD, "suspend", target={"key": BOB.public_key}, reason="spam")
    for codes in await rounds(node, clock, 400):  # far longer than the lapse window
        assert set(codes) == {(0, 0)}  # neither is probed
    now = int(clock.now())
    assert node.state.status(A, now) == node.state.status((0, 1), now) == "live"
    await put(node, STEWARD, "unsuspend", target={"plot": list(A)}, reason="appeal_granted")
    await put(node, STEWARD, "unsuspend", target={"key": BOB.public_key}, reason="mistake")
    await rounds(node, clock, 168)
    assert node.state.status(A, int(clock.now())) == "live"
    assert all(t >= node.state.plots[A].tenure_reset for t, _ in node.probes(A))  # older probes no longer count
    await rounds(node, clock, 1)
    lapsed = {tuple(e["record"]["plot"]) for e in node.entries if e["record"]["type"] == "lapse"}
    assert lapsed == {A, (0, 1)}
    await node.stop()


@pytest.mark.spec("X-32")
async def test_a_probing_gap_breaks_the_evidence(tmp_path):
    clock, probe, node = await probing(tmp_path)
    await claim(node)
    await rounds(node, clock, 100)
    await clock.advance(3 * H)  # the node was down: no probes
    await rounds(node, clock, 168)
    assert node.state.plots[A].status == "live"  # it would have lapsed without the gap
    await rounds(node, clock, 1)
    assert node.state.plots[A].status == "ruin"
    ev = node.entries[-1]["record"]["evidence"]
    assert ev["count"] == 169 and ev["max_gap"] == H
    await node.stop()


@pytest.mark.spec("X-32")
async def test_probe_outcomes(tmp_path):
    clock, probe, node = await probing(tmp_path)
    await claim(node)
    good = await snapshot_of(ALICE, A)

    async def slow():
        await asyncio.sleep(1)
        return good

    node.probe_timeout = 0.05
    cases = [
        (ProbeFailed("refused"), "refused"),
        (ProbeFailed("whatever"), "unreachable"),
        (OSError("connection refused"), "unreachable"),
        (KeyError("bug"), "unreachable"),
        (slow, "timeout"),
        (await snapshot_of(BOB, A), "wrong_holder"),
        ({**good, "version": 9}, "bad_snapshot"),
        (await snapshot_of(ALICE, (2, 0)), "bad_snapshot"),
        ("not a snapshot", "bad_snapshot"),
        (good, "ok"),
    ]
    for served, code in cases:
        probe.serving[A] = served
        assert (await rounds(node, clock, 1))[0][A] == code
    assert [c for _, c in node.probes(A)] == [code for _, code in cases]
    assert node.latest_snapshot(A) == good
    # a verifier that rejects (or crashes) makes the probe a failure, never the node's
    for check in (lambda s, h, p: False, lambda s, h, p: 1 / 0):
        node._check = check
        assert (await rounds(node, clock, 1))[0][A] == "bad_snapshot"
    await node.stop()


@pytest.mark.spec("X-32")
async def test_probe_lists_are_kept_on_disk(tmp_path):
    clock, probe, node = await probing(tmp_path, lapse_s=10 * H)
    await claim(node)
    probe.serving[A] = await snapshot_of(ALICE, A)
    await rounds(node, clock, 30)
    assert len(node.probes(A)) == 12  # the lapse window and two probe periods
    await node.stop()
    again = make_node(tmp_path, clock, probe, genesis=genesis_doc(lapse_s=10 * H))
    again.open()
    assert again.probes(A) == node.probes(A)
    await again.stop()


@pytest.mark.spec("X-32")
async def test_the_probe_loop_follows_the_clock(tmp_path):
    clock = ManualClock(start=T0)
    probe = FakeProbe()
    probe.serving[(0, 0)] = await snapshot_of(STEWARD, (0, 0))
    async with running(tmp_path, clock, probe, probe_loop=True) as node:
        await asyncio.sleep(0)  # let the loop start sleeping
        await clock.advance(H - 1)
        assert not probe.calls
        await clock.advance(1)
        for _ in range(100):
            if node.probes((0, 0)):
                break
            await asyncio.sleep(0.01)
        assert node.probes((0, 0)) == [[T0 + H, "ok"]]


# ---- WebSocket ---------------------------------------------------------------------------------------------
async def test_reads_over_the_websocket(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with running(tmp_path, clock) as node:
        await claim(node)
        await claim(node, BOB, (2, 0))
        await put(node, STEWARD, "suspend", target={"plot": [2, 0]}, reason="spam")
        async with Raw(node.url) as c:
            assert c.hello == {"t": "hello", "world": node.world, "height": 3}
            assert (await c.ask("genesis"))["genesis"] == genesis_doc()
            plots = (await c.ask("plots", **{"from": [-16, -16], "to": [16, 16]}))["plots"]
            assert [v["plot"] for v in plots] == [[0, 0], [1, 0]]  # no free plots, no suspended ones
            assert plots[1] == node.state.view(A, int(clock.now()))
            assert (await c.ask("plot", plot=[2, 0]))["plot"]["suspended"] == "spam"
            assert (await c.ask("plot", plot=[9, 9]))["plot"] is None
            too_big = await c.ask("plots", **{"from": [0, 0], "to": [33, 0]})
            assert too_big["t"] == "err" and too_big["code"] == "bad_request"
            log = await c.ask("log", **{"from": 2, "limit": 1})
            assert log["height"] == 3 and log["entries"] == node.entries[1:2]
            assert (await c.ask("log", limit=1001))["code"] == "bad_request"
            assert (await c.ask("probes", plot=list(A)))["probes"] == []


@pytest.mark.spec("X-10")
@pytest.mark.spec("X-14")
async def test_submit_over_the_websocket(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with running(tmp_path, clock) as node:
        record = await signed(ALICE, "claim", 1, plot=list(A), endpoint=ENDPOINT)
        async with Raw(node.url) as c:
            ok = await c.ask("submit", record=record)
            assert ok["t"] == "ok" and ok["entry"] == node.entries[0] and ok["entry"]["height"] == 1
            again = await c.ask("submit", record=record)
            assert (again["t"], again["code"]) == ("err", "stale_seq")
            bad = await c.ask("submit", record={**record, "seq": 2, "extra": 1})
            assert bad["code"] == "malformed"
            # forged lapses: nobody but the genesis prober signs them, and the prober needs real evidence
            await clock.advance(8 * DAY)
            now = int(clock.now())
            ev = evidence(now - 7 * DAY, now, 169)
            for forger in (STEWARD, BOB, ALICE):
                forged = await signed(forger, "lapse", nseq(node, forger), plot=list(A), evidence=ev)
                reply = await c.ask("submit", record=forged)
                assert (reply["t"], reply["code"]) == ("err", "not_entitled")
            early = evidence(T0, now, 300)  # before the plot's tenure
            reply = await c.ask("submit", record=await signed(PROBER, "lapse", 1, plot=list(A), evidence=early))
            assert reply["code"] == "invalid"
            assert node.state.plots[A].status == "live" and node.state.height == 1


@pytest.mark.spec("X-9")
async def test_subscribe_catches_up_then_streams(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with running(tmp_path, clock) as node:
        await claim(node)
        await put(node, ALICE, "update", plot=list(A), endpoint=OTHER_ENDPOINT)
        await put(node, ALICE, "update", plot=list(A), endpoint=ENDPOINT)
        async with Raw(node.url) as c:
            await c.ws.send_json({"t": "subscribe", "rid": "s", "from": 2})
            assert await c.recv() == {"t": "ok", "rid": "s", "height": 3}
            assert [await c.recv() for _ in range(2)] == [{"t": "entry", "entry": e} for e in node.entries[1:3]]
            await claim(node, BOB, (2, 0))
            assert await c.recv() == {"t": "entry", "entry": node.entries[3]}
            # a request in between is answered while the stream goes on
            assert (await c.ask("plot", plot=[2, 0]))["plot"]["holder"] == BOB.public_key
            await put(node, BOB, "update", plot=[2, 0], endpoint=OTHER_ENDPOINT)
            pushed = c.pushed or [await c.recv()]
            assert pushed == [{"t": "entry", "entry": node.entries[4]}]


@pytest.mark.spec("X-37")
async def test_documents_and_snapshots_over_the_websocket(tmp_path):
    clock = ManualClock(start=T0 + 5)
    async with running(tmp_path, clock) as node:
        await claim(node)
        async with Raw(node.url) as c:
            v1 = await vocab_doc(1, [BOX])
            h = (await c.ask("put_doc", doc=v1))["hash"]
            assert (await c.ask("doc", name="vocab"))["doc"] is None
            publish = await signed(STEWARD, "publish", 1, doc="vocab", version=1, hash=h)
            assert (await c.ask("submit", record=publish))["t"] == "ok"
            assert (await c.ask("doc", name="vocab"))["doc"] == v1 == (await c.ask("doc", hash=h))["doc"]
            assert (await c.ask("doc", hash="../../log"))["doc"] is None
            refused = await c.ask("put_doc", doc=await vocab_doc(2, [{**BOX, "label": "other"}]))
            assert (refused["t"], refused["code"]) == ("err", "invalid")
            snap = await snapshot_of(ALICE, A)
            sh = (await c.ask("put_snapshot", snapshot=snap))["hash"]
            assert (await c.ask("snapshot", hash=sh))["snapshot"] == snap
            assert (await c.ask("put_snapshot", snapshot=await snapshot_of(BOB, A)))["code"] == "not_entitled"
            assert (await c.ask("snapshot", plot=list(A)))["snapshot"] is None  # no probe yet
            await put(node, STEWARD, "suspend", target={"plot": list(A)}, reason="privacy")
            assert (await c.ask("snapshot", hash=sh))["snapshot"] is None  # suspended plots are not shown


async def test_bad_requests(tmp_path):
    async with running(tmp_path, ManualClock(start=T0 + 5)) as node:
        async with Raw(node.url) as c:
            for frame in ({"t": "genesis"}, {"t": "genesis", "rid": "x" * 33}, {"t": "genesis", "rid": 5}):
                await c.ws.send_json(frame)
                reply = await c.recv()
                assert (reply["t"], reply["code"], reply["rid"]) == ("err", "bad_request", None)
            await c.ws.send_str("{not json")
            assert (await c.recv())["code"] == "bad_request"
            await c.ws.send_bytes(b"\x00")
            assert (await c.recv())["code"] == "bad_request"
            for t, fields in (("mint", {}), ("_handle", {}), ("plot", {"plot": [1]}), ("snapshot", {}), ("doc", {})):
                reply = await c.ask(t, **fields)
                assert (reply["t"], reply["code"]) == ("err", "bad_request"), t


@pytest.mark.spec("W-10")
async def test_browser_origins_are_refused(tmp_path):
    async with running(tmp_path, ManualClock(start=T0 + 5), allowed_origins=("https://ok.example",)) as node:
        with pytest.raises(aiohttp.WSServerHandshakeError) as e:
            async with Raw(node.url, Origin="http://127.0.0.1:8770"):
                pass
        assert e.value.status == 403
        async with Raw(node.url, Origin="https://ok.example") as c:
            assert c.hello["t"] == "hello"
        async with Raw(node.url) as c:  # no Origin: not a browser
            assert c.hello["t"] == "hello"


async def test_connection_caps(tmp_path):
    async with running(tmp_path, ManualClock(start=T0 + 5)) as node:
        node.max_per_ip = 2
        async with Raw(node.url), Raw(node.url):
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                async with Raw(node.url):
                    pass
            assert e.value.status == 503
        for _ in range(50):  # the slots are given back when connections close
            if not node._count:
                break
            await asyncio.sleep(0.01)
        node.max_per_ip, node.max_connections = 32, 1
        async with Raw(node.url):
            with pytest.raises(aiohttp.WSServerHandshakeError):
                async with Raw(node.url):
                    pass


async def test_requests_per_second(tmp_path):
    frozen = [0.0]
    async with running(tmp_path, ManualClock(start=T0 + 5), monotonic=lambda: frozen[0]) as node:
        async with Raw(node.url) as c:
            for _ in range(20):
                assert (await c.ask("plot", plot=[0, 0]))["t"] == "ok"
            assert (await c.ask("plot", plot=[0, 0]))["code"] == "rate_limited"
            frozen[0] += 0.5  # half a second refills half the bucket
            replies = [await c.ask("plot", plot=[0, 0]) for _ in range(11)]
            assert [r["t"] for r in replies] == ["ok"] * 10 + ["err"]


# ---- review fixes: snapshot verification, references, hostile input --------------------------------------------
FAKE_SIG = "A" * 86 + "=="
TEST_KIND = {**BOX, "id": "std/zz_test@1", "label": "Test kind"}


async def plot_snapshot(holder: ScopedSigner, plot, kind: str | None = None) -> dict:
    """A real snapshot (plotinfo) of a blank plot, with one element of `kind` if given."""
    from mindform.xirang import plotinfo

    info = plotinfo.blank(plot, holder.public_key)
    if kind:
        info["elements"] = [{"id": "e1", "kind": kind, "pos": [64, 0, 64], "yaw": 0, "params": {},
                             "author": holder.public_key, "sig": FAKE_SIG, "area": "land"}]  # fmt: skip
    return await plotinfo.make_snapshot(holder, info, {}, {}, version=1, time=T0)


@pytest.mark.spec("X-17")
@pytest.mark.spec("X-32")
async def test_default_verifier_uses_the_genesis_bounds_and_the_published_vocabulary(tmp_path):
    from mindform.xirang import plotinfo

    clock, probe, node = await probing(tmp_path / "a", verify_snapshot=None)  # the node's own default
    await claim(node)
    probe.serving[A] = await plot_snapshot(ALICE, A)
    assert (await rounds(node, clock, 1))[0][A] == "ok"
    # a kind the published vocabulary defines (and the bundled standard kinds do not)
    probe.serving[A] = await plot_snapshot(ALICE, A, "std/zz_test@1")
    assert (await rounds(node, clock, 1))[0][A] == "bad_snapshot"
    h = node.put_doc(await vocab_doc(1, [TEST_KIND]))
    await put(node, STEWARD, "publish", doc="vocab", version=1, hash=h)
    assert (await rounds(node, clock, 1))[0][A] == "ok"
    await node.stop()
    # the genesis bounds, not plotinfo's defaults (also when plotinfo.verify_snapshot is passed explicitly)
    for n, check in enumerate((None, plotinfo.verify_snapshot)):
        clock, probe, node = await probing(tmp_path / f"b{n}", verify_snapshot=check, info_bytes=500)
        await claim(node)
        probe.serving[A] = await plot_snapshot(ALICE, A)
        assert (await rounds(node, clock, 1))[0][A] == "bad_snapshot"
        await node.stop()


@pytest.mark.spec("X-32")
async def test_a_hostile_answer_does_not_stop_the_round(tmp_path):
    clock, probe, node = await probing(tmp_path)
    await claim(node)
    await claim(node, BOB, (0, 1))
    # a lone surrogate has no UTF-8 (canonical) encoding; it used to abort the whole round for every plot
    probe.serving[A] = {"plot": list(A), "holder": ALICE.public_key, "info": {"x": "\ud800"}, "states": {}}
    probe.serving[(0, 1)] = await snapshot_of(BOB, (0, 1))
    assert (await rounds(node, clock, 1))[0] == {(0, 0): "ok", A: "bad_snapshot", (0, 1): "ok"}

    async def crash():
        raise RecursionError("nested too deeply")

    probe.serving[A] = crash
    assert (await rounds(node, clock, 1))[0] == {(0, 0): "ok", A: "unreachable", (0, 1): "ok"}
    await node.stop()


@pytest.mark.spec("X-13")
async def test_transfer_and_release_name_a_snapshot_the_node_holds(tmp_path):
    node = make_node(tmp_path, ManualClock(start=T0 + 5))
    node.open()
    await claim(node)
    await claim(node, ALICE, (2, 0))
    h = node.put_snapshot(await snapshot_of(ALICE, A))
    other_plot = node.put_snapshot(await snapshot_of(ALICE, (2, 0)))
    for snap in ("0" * 64, other_plot):
        with pytest.raises(Rejected) as e:
            await put(node, ALICE, "transfer", plot=list(A), to=BOB.public_key, snapshot=snap)
        assert e.value.code == "invalid"
        with pytest.raises(Rejected) as e:
            await put(node, ALICE, "release", plot=list(A), snapshot=snap)
        assert e.value.code == "invalid"
    await put(node, ALICE, "transfer", plot=list(A), to=BOB.public_key, snapshot=h)
    await put(node, BOB, "accept", plot=list(A), endpoint=ENDPOINT)
    with pytest.raises(Rejected) as e:  # Alice's snapshot is not Bob's to release with
        await put(node, BOB, "release", plot=list(A), snapshot=h)
    assert e.value.code == "invalid"
    await put(node, BOB, "release", plot=list(A), snapshot=None)
    await put(node, ALICE, "release", plot=[2, 0], snapshot=other_plot)
    assert node.latest_snapshot((2, 0)) == node.snapshot(other_plot)
    await node.stop()


async def test_hostile_requests_get_answers_not_crashes(tmp_path):
    frozen = [0.0]
    async with running(tmp_path, ManualClock(start=T0 + 5), monotonic=lambda: frozen[0]) as node:
        await claim(node)
        async with Raw(node.url) as c:
            await c.ws.send_str('{"t": "genesis", "rid": "d", "x": ' + "[" * 100_000 + "]" * 100_000 + "}")
            reply = await c.recv()
            assert (reply["t"], reply["code"], reply["rid"]) == ("err", "bad_request", None)
            snap = {"plot": [1, 0], "holder": ALICE.public_key, "info": {}, "states": {}, "x": "\ud800"}
            await c.ws.send_str(json.dumps({"t": "put_snapshot", "rid": "s", "snapshot": snap}))  # sent as an escape
            reply = await c.recv()
            assert (reply["t"], reply["code"], reply["rid"]) == ("err", "malformed", "s")
            for _ in range(18):
                assert (await c.ask("plot", plot=[0, 0]))["t"] == "ok"
            # rate limited: the reply never echoes a rid the node did not accept
            await c.ws.send_json({"t": "plot", "rid": "x" * 100_000, "plot": [0, 0]})
            reply = await c.recv()
            assert (reply["code"], reply["rid"]) == ("rate_limited", None)
            frozen[0] += 1
            assert (await c.ask("plot", plot=list(A)))["plot"]["holder"] == ALICE.public_key


def test_the_outbox_is_bounded_in_bytes(monkeypatch):
    import mindform.xirang.node as node_mod

    msg = {"t": "ok", "x": "a" * 40}
    size = len(json.dumps(msg, ensure_ascii=False))
    monkeypatch.setattr(node_mod, "OUTBOX_BYTES", 2 * size + 1)
    conn = node_mod._Conn(ws=None, tokens=0.0, stamp=0.0)  # type: ignore[arg-type]
    conn.send(msg)
    assert conn.queued == size and not conn.closing
    conn.pop()
    assert conn.queued == 0
    conn.send(msg)
    conn.send(msg)
    assert not conn.closing
    conn.send(msg)  # more than OUTBOX_BYTES waiting: a client that asks but does not read is dropped
    assert conn.closing and len(conn.outbox) == 2


async def test_unreadable_probe_files_do_not_stop_the_node(tmp_path):
    clock = ManualClock(start=T0 + 5)
    root = tmp_path / "registry"
    (root / "probes").mkdir(parents=True)
    (root / "latest.json").write_text('{"x,y": {"hash": "%s", "time": 1}, "1,0": {"hash": "nope"}}' % ("a" * 64))
    (root / "probes" / "1,0.jsonl").write_text("[1, 2, 3]\n")
    (root / "probes" / "2,0.jsonl").write_text('[5, "on fire"]\n')
    (root / "probes" / "3,0.jsonl").write_text('[5, "timeout"]\n')
    node = make_node(tmp_path, clock)
    node.open()
    assert node.probes((1, 0)) == node.probes((2, 0)) == [] and node.probes((3, 0)) == [[5, "timeout"]]
    assert node.latest_snapshot((1, 0)) is None
    await node.stop()
