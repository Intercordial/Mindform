"""The registry state machine: genesis, check order, every rule of the table, lapses, suspensions, rate limits and
replay determinism [X-9]..[X-14], [X-37], [X-38]."""

from __future__ import annotations

import copy
import random
from typing import Any

import pytest

from mindform.xirang import canon
from mindform.xirang.canon import ScopedSigner
from mindform.xirang.records import Rejected, make, sign_record
from mindform.xirang.registry import DEFAULT_PARAMS, Genesis, GenesisError, RegistryState, make_genesis
from tests.xirang.test_records import (
    ALICE,
    BOB,
    CAROL,
    DAVE,
    ENDPOINT,
    OTHER_ENDPOINT,
    PROBER,
    STEWARD,
    T0,
    evidence,
    genesis_doc,
)

DAY = 86400
H = 3600
SNAP = "cd" * 32
SNAP2 = "ef" * 32


async def consent(agent: ScopedSigner, operator: ScopedSigner, issued: int, expires: int) -> str:
    """The agent's signature over the certificate an operator registers for it."""
    cert = {"agent": agent.public_key, "operator": operator.public_key, "issued": issued, "expires": expires}
    if "cert" not in agent.purposes:  # e.g. the steward's test signer: a well-formed signature that never verifies
        return canon.b64(bytes(64))
    return await canon.sign(agent, "cert", cert)


class Ledger:
    """Drives a RegistryState directly, assigning heights and times like the node does."""

    def __init__(self, **params: int) -> None:
        self.genesis = genesis_doc(**params)
        self.state = RegistryState.initial(self.genesis)
        self.p = self.state.params
        self.now = T0 + 10
        self.entries: list[dict[str, Any]] = []
        self.seqs: dict[str, int] = {}

    async def record(self, signer: ScopedSigner, type: str, *, seq: int | None = None, **fields: Any) -> dict:
        seq = self.seqs.get(signer.public_key, 0) + 1 if seq is None else seq
        return await sign_record(signer, make(type, world=self.state.world, **fields), seq)

    def put(self, record: dict[str, Any]) -> dict[str, Any]:
        entry = {"height": self.state.height + 1, "time": self.now, "record": record}
        self.state.apply(record, entry["height"], entry["time"])
        self.seqs[record["signer"]] = record["seq"]
        self.entries.append(entry)
        return entry

    async def ok(self, signer: ScopedSigner, type: str, **fields: Any) -> dict[str, Any]:
        return self.put(await self.record(signer, type, **fields))

    def refuse_record(self, record: dict[str, Any], code: str) -> None:
        before = copy.deepcopy(self.state.dump())
        with pytest.raises(Rejected) as e:
            self.state.apply(record, self.state.height + 1, self.now)
        assert e.value.code == code, e.value
        assert self.state.dump() == before  # a rejected record changes nothing [X-10]

    async def refuse(self, signer: ScopedSigner, type: str, code: str, **fields: Any) -> None:
        self.refuse_record(await self.record(signer, type, **fields), code)

    def status(self, plot: tuple[int, int]) -> str:
        return self.state.status(plot, self.now)

    def entry(self, plot: tuple[int, int]):
        return self.state.plots[plot]


async def lapse(led: Ledger, plot: tuple[int, int], snap: str | None = SNAP) -> dict:
    """A valid prober lapse of `plot` at the current time (the probes of the last lapse window all failed)."""
    p, now = led.p, led.now
    first = now - p["lapse_s"]
    count = p["lapse_s"] // p["probe_s"] + 1
    assert first >= led.entry(plot).tenure_reset
    return await led.ok(PROBER, "lapse", plot=list(plot), evidence=evidence(first, now, count, snap=snap))


async def held(led: Ledger, signer: ScopedSigner = ALICE, plot: tuple[int, int] = (1, 0)) -> None:
    await led.ok(signer, "claim", plot=list(plot), endpoint=ENDPOINT)


# ---- genesis -------------------------------------------------------------------------------------------
@pytest.mark.spec("X-11")
def test_genesis_parse_and_world_id():
    doc = genesis_doc()
    g = Genesis.parse(doc)
    assert g.world == canon.digest(doc)[:16] and len(g.world) == 16
    assert g.params == DEFAULT_PARAMS and g.local is True and g.time == T0
    state = RegistryState.initial(doc)
    view = state.view((0, 0), T0)
    assert view["holder"] == STEWARD.public_key and view["status"] == "live" and view["endpoint"] == ENDPOINT
    assert state.height == 0 and state.time == T0


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.pop("params"),
        lambda d: d.update(extra=1),
        lambda d: d.update(xirang=2),
        lambda d: d.update(xirang=True),
        lambda d: d.update(prober=d["steward"]),
        lambda d: d.update(steward="x"),
        lambda d: d.update(time=-1),
        lambda d: d.update(local="yes"),
        lambda d: d["params"].pop("lapse_s"),
        lambda d: d["params"].update(extra=1),
        lambda d: d["params"].update(probe_s=0),
        lambda d: d["params"].update(probe_s=True),
        lambda d: d["params"].update(plot_edge=64),
        lambda d: d.update(plots=[]),
        lambda d: d.update(plots=[{"plot": [0, 1], "endpoint": ENDPOINT}]),
        lambda d: d["plots"].append({"plot": [1, 0], "endpoint": ENDPOINT}),
        lambda d: d["plots"][0].update(plot=[False, False]),  # equal to [0, 0] in Python, not a plot index
        lambda d: d["plots"][0].update(endpoint=ENDPOINT + "\n"),
        lambda d: d.update(local=False),  # then the loopback endpoint is not acceptable
    ],
)
def test_bad_genesis(change):
    doc = genesis_doc()
    change(doc)
    with pytest.raises(GenesisError):
        Genesis.parse(doc)


def test_make_genesis_writes_every_parameter():
    doc = make_genesis(STEWARD.public_key, PROBER.public_key, ENDPOINT, time=T0, params={"probe_s": 60})
    assert set(doc["params"]) == set(DEFAULT_PARAMS) and doc["params"]["probe_s"] == 60 and doc["local"] is True


# ---- check order -------------------------------------------------------------------------------------
@pytest.mark.spec("X-10")
async def test_check_order():
    led = Ledger(records_per_hour=2)
    await held(led)
    good = await led.record(ALICE, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    # malformed before wrong_world
    led.refuse_record({**good, "world": "f" * 16, "extra": 1}, "malformed")
    # wrong_world before bad_signature
    led.refuse_record({**good, "world": "f" * 16}, "wrong_world")
    # bad_signature: a changed field, or a signature for another purpose
    led.refuse_record({**good, "endpoint": ENDPOINT}, "bad_signature")
    body = canon.unsigned(good)
    led.refuse_record({**body, "sig": await canon.sign(ALICE, "snapshot", body)}, "bad_signature")
    # stale_seq before rate_limited, rate_limited before not_entitled
    await led.ok(ALICE, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    await led.refuse(ALICE, "update", "stale_seq", seq=2, plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(ALICE, "update", "rate_limited", plot=[5, 5], endpoint=ENDPOINT)
    # suspended before stale_seq and bad entitlement
    await led.ok(STEWARD, "suspend", target={"key": ALICE.public_key}, reason="spam")
    await led.refuse(ALICE, "update", "suspended", seq=1, plot=[1, 0], endpoint=ENDPOINT)
    forged = await led.record(ALICE, "update", plot=[1, 0], endpoint=ENDPOINT)
    led.refuse_record({**forged, "seq": forged["seq"] + 1}, "bad_signature")


@pytest.mark.spec("X-10")
async def test_seq_must_grow_but_may_skip():
    led = Ledger()
    await led.ok(ALICE, "claim", seq=5, plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(ALICE, "update", "stale_seq", seq=5, plot=[1, 0], endpoint=OTHER_ENDPOINT)
    await led.refuse(ALICE, "update", "stale_seq", seq=4, plot=[1, 0], endpoint=OTHER_ENDPOINT)
    await led.ok(ALICE, "update", seq=9, plot=[1, 0], endpoint=OTHER_ENDPOINT)
    assert led.state.seq[ALICE.public_key] == 9
    # a rejected record does not consume its seq
    await led.refuse(BOB, "update", "not_entitled", seq=1, plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(BOB, "claim", seq=1, plot=[2, 0], endpoint=ENDPOINT)


# ---- claim [X-11] ---------------------------------------------------------------------------------------
@pytest.mark.spec("X-11")
async def test_claim_needs_a_neighbour_or_an_open_ruin():
    led = Ledger()
    await led.refuse(ALICE, "claim", "invalid", plot=[2, 0], endpoint=ENDPOINT)  # not adjacent
    await led.refuse(ALICE, "claim", "invalid", plot=[1, 1], endpoint=ENDPOINT)  # diagonal is not adjacent
    await led.refuse(ALICE, "claim", "invalid", plot=[0, 0], endpoint=ENDPOINT)  # live
    await held(led)
    e = led.entry((1, 0))
    assert (e.status, e.holder, e.endpoint, e.tenure_since, e.tenure_reset) == (
        "live",
        ALICE.public_key,
        ENDPOINT,
        led.now,
        led.now,
    )
    await led.ok(ALICE, "claim", plot=[2, 0], endpoint=ENDPOINT)  # no limit per key
    assert led.state.holdings(ALICE.public_key) == [(1, 0), (2, 0)]
    await led.ok(ALICE, "release", plot=[2, 0], snapshot=SNAP)
    await led.ok(BOB, "claim", plot=[3, 0], endpoint=ENDPOINT)  # a ruin is not free: its neighbours can be claimed
    await led.ok(BOB, "claim", plot=[2, 0], endpoint=OTHER_ENDPOINT)  # the open ruin
    e = led.entry((2, 0))
    assert e.holder == BOB.public_key and e.snapshot == SNAP and e.grace_until is None  # inherits the snapshot
    await led.refuse(CAROL, "claim", "invalid", plot=[2, 0], endpoint=ENDPOINT)


@pytest.mark.spec("X-11")
@pytest.mark.spec("X-13")
async def test_claim_refused_on_a_ruin_in_grace_or_a_suspended_ruin():
    led = Ledger()
    await held(led)
    led.now += led.p["lapse_s"] + H
    await lapse(led, (1, 0))
    assert led.status((1, 0)) == "ruin_grace"
    await led.refuse(BOB, "claim", "invalid", plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(STEWARD, "suspend", target={"plot": [1, 0]}, reason="abuse")
    led.now += led.p["grace_s"]
    assert led.status((1, 0)) == "ruin_open"
    await led.refuse(BOB, "claim", "invalid", plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(STEWARD, "unsuspend", target={"plot": [1, 0]}, reason="mistake")
    await led.ok(BOB, "claim", plot=[1, 0], endpoint=ENDPOINT)


# ---- update, transfer, cancel, accept [X-12] -------------------------------------------------------------
async def test_update():
    led = Ledger()
    await held(led)
    since = led.entry((1, 0)).tenure_since
    led.now += DAY
    await led.ok(ALICE, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    e = led.entry((1, 0))
    assert e.endpoint == OTHER_ENDPOINT and e.tenure_since == e.tenure_reset == since  # no reset
    await led.refuse(BOB, "update", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(STEWARD, "update", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(ALICE, "update", "invalid", plot=[5, 5], endpoint=ENDPOINT)  # free
    await led.ok(ALICE, "release", plot=[1, 0], snapshot=None)
    await led.refuse(ALICE, "update", "invalid", plot=[1, 0], endpoint=ENDPOINT)  # a ruin


@pytest.mark.spec("X-12")
async def test_transfer_takes_effect_only_when_accepted():
    led = Ledger()
    await held(led)
    await led.refuse(ALICE, "transfer", "invalid", plot=[1, 0], to=ALICE.public_key, snapshot=None)
    await led.refuse(BOB, "transfer", "not_entitled", plot=[1, 0], to=BOB.public_key, snapshot=None)
    await led.ok(ALICE, "transfer", plot=[1, 0], to=CAROL.public_key, snapshot=SNAP2)
    await led.ok(ALICE, "transfer", plot=[1, 0], to=BOB.public_key, snapshot=SNAP)  # replaces the offer
    e = led.entry((1, 0))
    assert e.holder == ALICE.public_key and e.offer == (BOB.public_key, led.now + led.p["offer_s"], SNAP)
    assert led.state.offers_to(BOB.public_key, led.now) == [(1, 0)] and not led.state.offers_to(CAROL.public_key, 0)
    assert led.state.view((1, 0), led.now)["offer"] == {"to": BOB.public_key, "until": e.offer[1]}
    await led.refuse(CAROL, "accept", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(STEWARD, "accept", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    since = e.tenure_since
    led.now += DAY
    await led.ok(BOB, "accept", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    e = led.entry((1, 0))
    assert (e.holder, e.endpoint, e.snapshot, e.offer) == (BOB.public_key, OTHER_ENDPOINT, SNAP, None)
    assert e.tenure_since == since  # accept does not reset the tenure
    await led.refuse(BOB, "accept", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)  # no offer any more


@pytest.mark.spec("X-12")
async def test_offers_expire_and_can_be_cancelled():
    led = Ledger()
    await held(led)
    await led.refuse(ALICE, "cancel", "invalid", plot=[1, 0])  # nothing to cancel
    await led.ok(ALICE, "transfer", plot=[1, 0], to=BOB.public_key, snapshot=None)
    await led.refuse(BOB, "cancel", "not_entitled", plot=[1, 0])
    await led.ok(ALICE, "cancel", plot=[1, 0])
    assert led.entry((1, 0)).offer is None
    await led.refuse(BOB, "accept", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(ALICE, "transfer", plot=[1, 0], to=BOB.public_key, snapshot=None)
    led.now += led.p["offer_s"]
    assert led.state.offers_to(BOB.public_key, led.now) == [(1, 0)]  # until is inclusive
    led.now += 1
    assert led.state.offers_to(BOB.public_key, led.now) == [] and led.state.view((1, 0), led.now)["offer"] is None
    await led.refuse(BOB, "accept", "invalid", plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(ALICE, "cancel", "invalid", plot=[1, 0])
    assert led.entry((1, 0)).holder == ALICE.public_key  # no key receives a plot it did not accept


# ---- release, restore, lapse [X-13] [X-32] ---------------------------------------------------------------
@pytest.mark.spec("X-13")
async def test_release_makes_an_open_ruin():
    led = Ledger()
    await held(led)
    await led.ok(ALICE, "transfer", plot=[1, 0], to=BOB.public_key, snapshot=None)
    await led.refuse(BOB, "release", "not_entitled", plot=[1, 0], snapshot=None)
    await led.refuse(STEWARD, "release", "not_entitled", plot=[1, 0], snapshot=None)
    await led.ok(ALICE, "release", plot=[1, 0], snapshot=SNAP)
    e = led.entry((1, 0))
    assert (e.status, e.endpoint, e.offer, e.snapshot, e.grace_until) == ("ruin", None, None, SNAP, led.now)
    view = led.state.view((1, 0), led.now)
    assert view["status"] == "ruin_open" and view["holder"] == ALICE.public_key and view["snapshot"] == SNAP
    await led.refuse(ALICE, "release", "invalid", plot=[1, 0], snapshot=None)
    await led.refuse(ALICE, "restore", "invalid", plot=[1, 0], endpoint=ENDPOINT)  # no grace after a release


@pytest.mark.spec("X-13")
@pytest.mark.spec("X-32")
async def test_lapse_restore_and_grace():
    led = Ledger()
    await held(led)
    led.now += led.p["lapse_s"] + H
    await led.ok(ALICE, "transfer", plot=[1, 0], to=BOB.public_key, snapshot=None)
    await lapse(led, (1, 0), snap=SNAP)
    e = led.entry((1, 0))
    assert (e.status, e.grace_until, e.snapshot, e.offer, e.endpoint) == (
        "ruin",
        led.now + led.p["grace_s"],
        SNAP,
        None,
        None,
    )
    assert led.status((1, 0)) == "ruin_grace"
    await led.refuse(BOB, "restore", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(STEWARD, "restore", "not_entitled", plot=[1, 0], endpoint=ENDPOINT)
    led.now += DAY
    await led.ok(ALICE, "restore", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    e = led.entry((1, 0))
    assert (e.status, e.endpoint, e.tenure_since, e.tenure_reset, e.grace_until) == (
        "live",
        OTHER_ENDPOINT,
        led.now,
        led.now,
        None,
    )
    await led.refuse(ALICE, "restore", "invalid", plot=[1, 0], endpoint=ENDPOINT)  # live
    await led.refuse(ALICE, "restore", "invalid", plot=[4, 4], endpoint=ENDPOINT)  # free
    # lapse again; after the grace period only a claim helps, and it inherits the snapshot
    led.now += led.p["lapse_s"] + H
    await lapse(led, (1, 0), snap=SNAP2)
    led.now += led.p["grace_s"] - 1
    assert led.status((1, 0)) == "ruin_grace"
    led.now += 1
    assert led.status((1, 0)) == "ruin_open"
    await led.refuse(ALICE, "restore", "invalid", plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(BOB, "claim", plot=[1, 0], endpoint=ENDPOINT)
    assert led.entry((1, 0)).holder == BOB.public_key and led.entry((1, 0)).snapshot == SNAP2


@pytest.mark.spec("X-14")
@pytest.mark.spec("X-32")
async def test_lapse_is_signed_by_the_prober_only():
    led = Ledger()
    await held(led)
    led.now += led.p["lapse_s"] + H
    p, now = led.p, led.now
    good = evidence(now - p["lapse_s"], now, p["lapse_s"] // p["probe_s"] + 1)
    for forger in (STEWARD, ALICE, BOB):
        await led.refuse(forger, "lapse", "not_entitled", plot=[1, 0], evidence=good)
    await led.refuse(PROBER, "lapse", "invalid", plot=[3, 3], evidence=good)  # free
    await led.ok(PROBER, "lapse", plot=[1, 0], evidence=good)
    await led.refuse(PROBER, "lapse", "invalid", plot=[1, 0], evidence=good)  # already a ruin


@pytest.mark.spec("X-32")
async def test_lapse_evidence_conditions():
    led = Ledger()
    await held(led)
    reset = led.entry((1, 0)).tenure_reset
    led.now += led.p["lapse_s"] + 10 * H
    now, probe_s, lapse_s = led.now, led.p["probe_s"], led.p["lapse_s"]
    first, n = now - lapse_s, lapse_s // probe_s + 1
    bad = [
        evidence(first, now, n, codes={"unreachable": n - 1, "ok": 1}),  # a success is no failure
        evidence(first, now, n, codes={"unreachable": n - 1}),  # codes do not add up
        evidence(reset - 1, now, n),  # starts before the tenure
        evidence(first + 1, now, n),  # does not cover the window
        evidence(first, now - 2 * probe_s - 1, n),  # the last probe is old
        evidence(first, now + 1, n),  # from the future
        evidence(first, now, n, max_gap=2 * probe_s + 1),  # probes too far apart
        evidence(first, now, lapse_s // (2 * probe_s) - 1),  # too few probes
        evidence(now, now - 10, 1),  # first after last
        evidence(first, now, 0, codes={}),  # no probes
    ]
    for ev in bad:
        await led.refuse(PROBER, "lapse", "invalid", plot=[1, 0], evidence=ev)
    # the thinnest valid evidence: one probe per two periods, mixed failure codes
    sparse = evidence(first, now, lapse_s // (2 * probe_s), max_gap=2 * probe_s)
    sparse["codes"] = {"timeout": 1, "refused": sparse["count"] - 1}
    await led.ok(PROBER, "lapse", plot=[1, 0], evidence=sparse)


@pytest.mark.spec("X-14")
@pytest.mark.spec("X-38")
async def test_suspension_freezes_the_lapse_clock():
    led = Ledger()
    await held(led)
    await held(led, BOB, (0, 1))
    await led.ok(STEWARD, "suspend", target={"plot": [1, 0]}, reason="abuse")
    await led.ok(STEWARD, "suspend", target={"key": BOB.public_key}, reason="spam")
    led.now += 3 * led.p["lapse_s"]
    p, now = led.p, led.now
    good = evidence(now - p["lapse_s"], now, p["lapse_s"] // p["probe_s"] + 1)
    await led.refuse(PROBER, "lapse", "invalid", plot=[1, 0], evidence=good)  # the plot is suspended
    await led.refuse(PROBER, "lapse", "invalid", plot=[0, 1], evidence=good)  # its holder is suspended
    await led.ok(STEWARD, "unsuspend", target={"plot": [1, 0]}, reason="appeal_granted")
    await led.ok(STEWARD, "unsuspend", target={"key": BOB.public_key}, reason="mistake")
    assert led.entry((1, 0)).tenure_reset == led.entry((0, 1)).tenure_reset == led.now
    await led.refuse(PROBER, "lapse", "invalid", plot=[1, 0], evidence=good)  # evidence from before the unsuspension
    led.now += led.p["lapse_s"]
    await lapse(led, (1, 0))
    await lapse(led, (0, 1))


@pytest.mark.spec("X-13")
@pytest.mark.spec("X-14")
async def test_suspended_former_holder_keeps_the_ruin_in_grace():
    led = Ledger()
    await held(led)
    led.now += led.p["lapse_s"] + H
    await lapse(led, (1, 0))
    await led.ok(STEWARD, "suspend", target={"key": ALICE.public_key}, reason="spam")
    led.now += 2 * led.p["grace_s"]
    assert led.status((1, 0)) == "ruin_grace"  # frozen: nobody can claim it meanwhile
    await led.refuse(BOB, "claim", "invalid", plot=[1, 0], endpoint=ENDPOINT)
    await led.refuse(ALICE, "restore", "suspended", plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(STEWARD, "unsuspend", target={"key": ALICE.public_key}, reason="appeal_granted")
    assert led.entry((1, 0)).grace_until == led.now + led.p["grace_s"]  # a fresh grace period
    led.now += DAY
    await led.ok(ALICE, "restore", plot=[1, 0], endpoint=ENDPOINT)


# ---- suspend, unsuspend [X-37] ---------------------------------------------------------------------------
@pytest.mark.spec("X-37")
async def test_suspend_and_unsuspend():
    led = Ledger()
    await held(led)
    await led.refuse(ALICE, "suspend", "not_entitled", target={"key": BOB.public_key}, reason="spam")
    await led.refuse(STEWARD, "suspend", "invalid", target={"plot": [7, 7]}, reason="spam")  # free
    await led.refuse(STEWARD, "suspend", "invalid", target={"key": STEWARD.public_key}, reason="spam")
    await led.refuse(STEWARD, "suspend", "invalid", target={"key": PROBER.public_key}, reason="spam")
    await led.refuse(STEWARD, "unsuspend", "invalid", target={"key": BOB.public_key}, reason="mistake")
    await led.ok(STEWARD, "suspend", target={"plot": [1, 0]}, reason="copyright")
    await led.ok(STEWARD, "suspend", target={"key": BOB.public_key}, reason="malware")
    await led.refuse(STEWARD, "suspend", "invalid", target={"plot": [1, 0]}, reason="spam")  # already
    await led.refuse(STEWARD, "suspend", "invalid", target={"key": BOB.public_key}, reason="spam")
    assert led.state.view((1, 0), led.now)["suspended"] == "copyright"
    assert led.entry((1, 0)).holder == ALICE.public_key  # suspension never changes the holder [X-38]
    assert led.state.is_suspended_key(BOB.public_key, led.now)
    await led.refuse(BOB, "claim", "suspended", plot=[2, 0], endpoint=ENDPOINT)
    await led.ok(ALICE, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)  # the holder still holds it
    await led.refuse(ALICE, "unsuspend", "not_entitled", target={"plot": [1, 0]}, reason="mistake")
    await led.ok(STEWARD, "unsuspend", target={"plot": [1, 0]}, reason="mistake")
    await led.ok(STEWARD, "unsuspend", target={"key": BOB.public_key}, reason="appeal_granted")
    assert led.state.view((1, 0), led.now)["suspended"] is None
    await led.ok(BOB, "claim", plot=[2, 0], endpoint=ENDPOINT)


@pytest.mark.spec("X-7")
@pytest.mark.spec("X-37")
async def test_operator_suspension_extends_to_certified_agents():
    led = Ledger()
    await led.refuse(
        ALICE,
        "certify",
        "invalid",
        agent=ALICE.public_key,
        issued=led.now,
        expires=led.now + DAY,
        consent=await consent(ALICE, ALICE, led.now, led.now + DAY),
    )
    await led.refuse(
        ALICE,
        "certify",
        "invalid",
        agent=STEWARD.public_key,
        issued=led.now,
        expires=led.now + DAY,
        consent=await consent(STEWARD, ALICE, led.now, led.now + DAY),
    )
    await led.refuse(
        ALICE,
        "certify",
        "invalid",
        agent=BOB.public_key,
        issued=led.now - DAY,
        expires=led.now,
        consent=await consent(BOB, ALICE, led.now - DAY, led.now),
    )
    await led.ok(
        ALICE,
        "certify",
        agent=BOB.public_key,
        issued=led.now,
        expires=led.now + 30 * DAY,
        consent=await consent(BOB, ALICE, led.now, led.now + 30 * DAY),
    )
    assert led.state.agents[BOB.public_key] == (ALICE.public_key, led.now + 30 * DAY)
    assert led.state.agent_operator(BOB.public_key, led.now) == ALICE.public_key
    await led.refuse(
        CAROL,
        "certify",
        "not_entitled",
        agent=BOB.public_key,
        issued=led.now,
        expires=led.now + DAY,
        consent=await consent(BOB, CAROL, led.now, led.now + DAY),
    )
    await held(led, BOB)
    await led.ok(STEWARD, "suspend", target={"key": ALICE.public_key}, reason="abuse")
    assert led.state.is_suspended_key(BOB.public_key, led.now)
    await led.refuse(BOB, "update", "suspended", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    led.now += led.p["lapse_s"] + H
    p, now = led.p, led.now
    good = evidence(now - p["lapse_s"], now, p["lapse_s"] // p["probe_s"] + 1)
    await led.refuse(PROBER, "lapse", "invalid", plot=[1, 0], evidence=good)  # the agent's plot is frozen too
    await led.ok(STEWARD, "unsuspend", target={"key": ALICE.public_key}, reason="mistake")
    assert led.entry((1, 0)).tenure_reset == led.now  # the agent's clock starts again too
    await led.ok(BOB, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    # while the certificate holds only its operator renews it; an expired one ties the agent to nobody
    await led.ok(
        ALICE,
        "certify",
        agent=BOB.public_key,
        issued=led.now,
        expires=led.now + DAY,
        consent=await consent(BOB, ALICE, led.now, led.now + DAY),
    )
    await led.ok(STEWARD, "suspend", target={"key": ALICE.public_key}, reason="abuse")
    await led.refuse(
        CAROL,
        "certify",
        "not_entitled",
        agent=BOB.public_key,
        issued=led.now,
        expires=led.now + DAY,
        consent=await consent(BOB, CAROL, led.now, led.now + DAY),
    )
    led.now += DAY
    assert not led.state.is_suspended_key(BOB.public_key, led.now)
    assert led.state.agent_operator(BOB.public_key, led.now) is None
    # so a key that certified someone else's key unasked cannot hold it hostage past the certificate's expiry
    await led.ok(
        CAROL,
        "certify",
        agent=BOB.public_key,
        issued=led.now,
        expires=led.now + DAY,
        consent=await consent(BOB, CAROL, led.now, led.now + DAY),
    )
    assert led.state.agent_operator(BOB.public_key, led.now) == CAROL.public_key


# ---- publish ---------------------------------------------------------------------------------------------
@pytest.mark.spec("X-37")
async def test_publish():
    led = Ledger()
    await led.refuse(ALICE, "publish", "not_entitled", doc="vocab", version=1, hash=SNAP)
    await led.ok(STEWARD, "publish", doc="vocab", version=1, hash=SNAP)
    await led.ok(STEWARD, "publish", doc="denylist", version=1, hash=SNAP2)
    await led.refuse(STEWARD, "publish", "invalid", doc="vocab", version=1, hash=SNAP2)
    await led.ok(STEWARD, "publish", doc="vocab", version=3, hash=SNAP2)
    assert led.state.docs == {"vocab": (3, SNAP2), "denylist": (1, SNAP2)}


# ---- the steward's limits [X-14] [X-38] --------------------------------------------------------------------
@pytest.mark.spec("X-14")
@pytest.mark.spec("X-38")
async def test_the_steward_cannot_take_land():
    led = Ledger()
    await held(led)
    await led.ok(ALICE, "transfer", plot=[1, 0], to=BOB.public_key, snapshot=None)
    for type, fields in (
        ("update", {"endpoint": ENDPOINT}),
        ("transfer", {"to": STEWARD.public_key, "snapshot": None}),
        ("cancel", {}),
        ("release", {"snapshot": None}),
        ("accept", {"endpoint": ENDPOINT}),
    ):
        await led.refuse(STEWARD, type, "not_entitled", plot=[1, 0], **fields)
    await led.refuse(STEWARD, "claim", "invalid", plot=[1, 0], endpoint=ENDPOINT)
    now = led.now
    await led.refuse(STEWARD, "lapse", "not_entitled", plot=[1, 0], evidence=evidence(now - 10, now, 1))
    await led.ok(STEWARD, "suspend", target={"plot": [1, 0]}, reason="abuse")
    await led.ok(STEWARD, "suspend", target={"key": ALICE.public_key}, reason="abuse")
    led.now += 10 * led.p["lapse_s"]
    assert led.entry((1, 0)).holder == ALICE.public_key and led.status((1, 0)) == "live"
    # the steward is bound by the same rules on its own plot
    await led.refuse(STEWARD, "transfer", "invalid", plot=[0, 0], to=STEWARD.public_key, snapshot=None)


# ---- rate limits ---------------------------------------------------------------------------------------
@pytest.mark.spec("X-10")
async def test_records_per_hour():
    led = Ledger()
    await held(led)
    for _ in range(led.p["records_per_hour"] - 1):
        await led.ok(ALICE, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)
    await led.refuse(ALICE, "update", "rate_limited", plot=[1, 0], endpoint=ENDPOINT)
    await led.ok(BOB, "claim", plot=[2, 0], endpoint=ENDPOINT)  # per key
    led.now += H - 1
    await led.refuse(ALICE, "update", "rate_limited", plot=[1, 0], endpoint=ENDPOINT)
    led.now += 1  # the window is (now - 3600, now]
    await led.ok(ALICE, "update", plot=[1, 0], endpoint=ENDPOINT)
    for version in range(1, 2 * led.p["records_per_hour"]):  # the steward is not limited
        await led.ok(STEWARD, "publish", doc="vocab", version=version, hash=SNAP)


@pytest.mark.spec("X-10")
async def test_claims_per_hour_is_global():
    led = Ledger(claims_per_hour=3)
    await held(led, ALICE, (1, 0))
    await held(led, BOB, (2, 0))
    await held(led, CAROL, (3, 0))
    await led.refuse(DAVE, "claim", "rate_limited", plot=[4, 0], endpoint=ENDPOINT)
    await led.refuse(STEWARD, "claim", "rate_limited", plot=[0, 1], endpoint=ENDPOINT)
    await led.ok(ALICE, "update", plot=[1, 0], endpoint=OTHER_ENDPOINT)  # other records are not claims
    led.now += H
    await held(led, DAVE, (4, 0))


# ---- determinism [X-9] -----------------------------------------------------------------------------------
KEYS = [STEWARD, PROBER, ALICE, BOB, CAROL]
PLOTS = [(i, j) for i in range(-1, 3) for j in range(-1, 2)]


async def random_record(rng: random.Random, state: RegistryState, now: int, seqs: dict[str, int]) -> dict:
    """A random record: often valid, often not (wrong signer, stale seq, bad state, bad signature)."""
    signer = rng.choice(KEYS)
    plot = list(rng.choice(PLOTS))
    endpoint = rng.choice([ENDPOINT, OTHER_ENDPOINT])
    type = rng.choice(
        ["claim"] * 4
        + ["update", "transfer", "cancel", "accept", "release", "restore", "lapse"] * 2
        + ["suspend", "unsuspend", "unsuspend", "publish", "certify"]
    )
    snap = rng.choice([None, SNAP, SNAP2])
    offered = sorted(p for p, e in state.plots.items() if e.offer)
    if type == "accept" and offered and rng.random() < 0.8:
        plot = list(rng.choice(offered))
    entry = state.plots.get(tuple(plot))
    if entry is not None and rng.random() < 0.7 and type not in ("suspend", "unsuspend", "publish", "certify"):
        holder = next(k for k in KEYS if k.public_key == entry.holder)
        offered = entry.offer and next(k for k in KEYS if k.public_key == entry.offer[0])
        signer = {"accept": offered or signer, "lapse": PROBER}.get(type, holder)
    if type in ("suspend", "unsuspend", "publish") and rng.random() < 0.8:
        signer = STEWARD
    p = state.params
    fields: dict[str, Any] = {
        "claim": {"plot": plot, "endpoint": endpoint},
        "update": {"plot": plot, "endpoint": endpoint},
        "transfer": {"plot": plot, "to": rng.choice(KEYS).public_key, "snapshot": snap},
        "cancel": {"plot": plot},
        "accept": {"plot": plot, "endpoint": endpoint},
        "release": {"plot": plot, "snapshot": snap},
        "restore": {"plot": plot, "endpoint": endpoint},
        "lapse": {
            "plot": plot,
            "evidence": evidence(now - p["lapse_s"] - rng.choice([0, 0, 5000]), now, p["lapse_s"] // p["probe_s"]),
        },
        "suspend": {
            "target": rng.choice([{"plot": plot}, {"key": rng.choice(KEYS[2:]).public_key}]),
            "reason": rng.choice(["spam", "abuse"]),
        },
        "unsuspend": {
            "target": rng.choice(
                [{"plot": list(p)} for p in sorted(state.suspended_plots)]
                + [{"key": k} for k in sorted(state.suspended_keys)]
                or [{"plot": plot}]
            ),
            "reason": "mistake",
        },
        "publish": {"doc": rng.choice(["vocab", "denylist"]), "version": rng.randint(1, 6), "hash": SNAP},
        "certify": {},
    }[type]
    if type == "certify":
        fields = await certify_fields(rng, signer, now)
    seq = seqs.get(signer.public_key, 0) + (1 if rng.random() < 0.9 else 0)
    record = await sign_record(signer, make(type, world=state.world, **fields), seq)
    if rng.random() < 0.03:
        record["sig"] = record["sig"][:-4] + ("AAA=" if record["sig"][-4:] != "AAA=" else "BBB=")
    return record


async def certify_fields(rng: random.Random, operator: ScopedSigner, now: int) -> dict[str, Any]:
    agent = rng.choice(KEYS)
    expires = now + rng.choice([-1, DAY, 9 * DAY])
    signer = agent if rng.random() < 0.8 else rng.choice(KEYS)  # sometimes the consent is not the agent's
    issued = now
    if expires <= issued:
        return {"agent": agent.public_key, "issued": issued, "expires": expires, "consent": "A" * 86 + "=="}
    return {"agent": agent.public_key, "issued": issued, "expires": expires,
            "consent": await consent(signer, operator, issued, expires)}  # fmt: skip


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.spec("X-9")
async def test_replay_reproduces_the_state(seed):
    rng = random.Random(seed)
    state = RegistryState.initial(genesis_doc(lapse_s=6 * H, grace_s=12 * H, offer_s=12 * H, records_per_hour=6))
    now, seqs, entries, accepted = T0, {}, [], set()
    required = {"claim", "transfer", "accept", "release", "lapse", "suspend"}
    for i in range(3000):  # until every kind of transition happened (the seed fixes the run)
        if i >= 400 and required <= accepted:
            break
        now += rng.choice([0, 0, 60, 600, 1800, 3 * H, 8 * H])
        record = await random_record(rng, state, now, seqs)
        try:
            state.apply(record, state.height + 1, now)
        except Rejected:
            continue
        seqs[record["signer"]] = record["seq"]
        entries.append({"height": state.height, "time": now, "record": record})
        accepted.add(record["type"])
    assert len(entries) > 60 and required <= accepted
    assert RegistryState.replay(state.genesis.raw, entries).dump() == state.dump()
    # a log that breaks a rule does not replay
    with pytest.raises((Rejected, ValueError)):
        RegistryState.replay(state.genesis.raw, entries[:3] + entries[2:])
    if len(entries) > 3:
        swapped = [*entries[:2], {**entries[2], "time": entries[1]["time"] - 1}]
        with pytest.raises(ValueError):
            RegistryState.replay(state.genesis.raw, swapped)


@pytest.mark.spec("X-7")
async def test_certify_needs_the_agents_consent():
    led = Ledger()
    issued, expires = led.now, led.now + DAY
    stolen = await consent(BOB, CAROL, issued, expires)  # Bob consented to Carol, not to Alice
    await led.refuse(
        ALICE, "certify", "not_entitled", agent=BOB.public_key, issued=issued, expires=expires, consent=stolen
    )
    forged = await consent(ALICE, ALICE, issued, expires)  # signed by the operator itself
    await led.refuse(
        ALICE, "certify", "not_entitled", agent=BOB.public_key, issued=issued, expires=expires, consent=forged
    )
    assert led.state.agent_operator(BOB.public_key, led.now) is None
    await led.ok(CAROL, "certify", agent=BOB.public_key, issued=issued, expires=expires, consent=stolen)


@pytest.mark.spec("X-13")
@pytest.mark.spec("X-14")
@pytest.mark.spec("X-38")
async def test_only_lapsed_ruins_are_frozen_and_extended_by_suspension():
    led = Ledger()
    await held(led, ALICE, (1, 0))
    await held(led, ALICE, (2, 0))
    await led.ok(ALICE, "release", plot=[2, 0], snapshot=None)
    led.now += led.p["lapse_s"] + H
    p, now = led.p, led.now
    good = evidence(now - p["lapse_s"], now, p["lapse_s"] // p["probe_s"] + 1)
    await led.ok(PROBER, "lapse", plot=[1, 0], evidence=good)
    assert led.entry((1, 0)).lapsed and not led.entry((2, 0)).lapsed
    await led.ok(STEWARD, "suspend", target={"key": ALICE.public_key}, reason="abuse")
    led.now += led.p["grace_s"] + DAY
    assert led.state.status((1, 0), led.now) == "ruin_grace"  # frozen while its former holder is suspended
    assert led.state.status((2, 0), led.now) == "ruin_open"  # a released plot was given up: it stays open
    await led.ok(STEWARD, "unsuspend", target={"key": ALICE.public_key}, reason="mistake")
    assert led.entry((1, 0)).grace_until == led.now + led.p["grace_s"]
    assert led.state.status((2, 0), led.now) == "ruin_open"
    await led.ok(BOB, "claim", plot=[2, 0], endpoint=ENDPOINT)
    await led.ok(ALICE, "restore", plot=[1, 0], endpoint=ENDPOINT)
