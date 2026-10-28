"""The local deployment (design M7 1): keys, genesis, the steward's documents, the house's land, seeded plots and
the minds' certificates, idempotent across restarts [X-7][X-11][X-38]."""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from mindform import canon
from mindform.clock import ManualClock
from mindform.xirang import protocol, seed, vocab
from mindform.xirang.node import RegistryNode
from mindform.xirang.plotclient import make_probe
from mindform.xirang.plotserver import PlotServer
from mindform.xirang.regclient import RegistryClient
from mindform.xirang.registry import DEFAULT_PARAMS, Genesis, make_genesis
from mindform.xirang.script import ScriptHost
from tests.xirang.fixtures import PLOTS, T0, participant

HOUSE, MEADOW = (0, 0), (1, 0)


@dataclass
class Deployment:
    root: Path
    genesis: dict
    owner: seed.OwnerSigners
    node: RegistryNode
    registry: RegistryClient
    server: PlotServer


@contextlib.asynccontextmanager
async def deployment(
    tmp_path: Path, clock: ManualClock, *, records: bool = True, params: dict | None = None
) -> AsyncIterator[Deployment]:
    """The house's steps 2-8 (design 11) on port 0: keys, plot server, genesis, node, replica, scripts, records.
    With `params`, a first genesis is written with them (ensure_genesis then keeps it)."""
    root = tmp_path / "xirang"
    owner = seed.owner_signers(seed.load_key(tmp_path / "owner" / "keystore"))
    prober = seed.prober_signer(seed.load_key(root / "registry" / "keystore"))
    server = PlotServer(root / "plots", clock=clock, port=0)
    await server.listen()
    if params is not None and not (root / seed.GENESIS_FILE).exists():
        doc = make_genesis(owner.key, prober.public_key, server.endpoint, time=int(clock.now()), params=params)
        (root / seed.GENESIS_FILE).write_text(json.dumps(doc))
    genesis = seed.ensure_genesis(root, owner.key, prober.public_key, server.endpoint, time=int(clock.now()))
    node = RegistryNode(root / "registry", genesis, port=0, clock=clock, prober=prober,
                        probe=make_probe(genesis, clock), probe_loop=False)  # fmt: skip
    registry = RegistryClient("", clock)
    scripts = ScriptHost(Genesis.parse(genesis).params)
    try:
        await node.start()
        registry.url = node.url
        await registry.start()
        await registry.ready(5)
        await scripts.start()
        await server.attach(registry, scripts)
        server.host(owner.holder)
        if records:
            await seed.ensure_records(registry, server, owner, PLOTS)
        yield Deployment(root, genesis, owner, node, registry, server)
    finally:
        await server.stop()
        await scripts.stop()
        await registry.stop()
        await node.stop()


def test_genesis_is_written_once_with_every_parameter(tmp_path):
    steward, prober = participant("steward").key, participant("prober").key
    doc = seed.ensure_genesis(tmp_path, steward, prober, "ws://127.0.0.1:8773/xirang", time=T0)
    assert doc["local"] is True and doc["time"] == T0 and set(doc["params"]) == set(DEFAULT_PARAMS)
    assert doc["plots"] == [{"plot": [0, 0], "endpoint": "ws://127.0.0.1:8773/xirang"}]
    stored = json.loads((tmp_path / "genesis.json").read_text())
    assert Genesis.parse(stored).world == Genesis.parse(doc).world
    again = seed.ensure_genesis(tmp_path, steward, prober, "ws://127.0.0.1:9999/xirang", time=T0 + 99)
    assert again == stored  # read as it is: a new port is an `update` record, not a new world
    with pytest.raises(seed.DeployError, match="restore those key files"):
        seed.ensure_genesis(tmp_path, participant("someone else").key, prober, "ws://127.0.0.1:8773/xirang")


def test_keys_are_kept_and_their_capabilities_scoped(tmp_path):
    signer = seed.load_key(tmp_path / "keystore")
    assert seed.load_key(tmp_path / "keystore").public_key == signer.public_key
    assert oct((tmp_path / "keystore" / "identity.key").stat().st_mode & 0o777) == "0o600"
    owner = seed.owner_signers(signer)
    assert owner.steward.purposes == {"record", "vocab", "denylist"}
    assert owner.holder.purposes == {"record", "grant", "snapshot", "element", "kind", "asset"}
    assert owner.operator.purposes == {"cert", "record"}
    assert owner.viewer.purposes == {"action", "session"}
    assert owner.modules.purposes == {"module_package", "module_index"}
    assert seed.prober_signer(signer).purposes == {"session", "record"}


async def test_snapshot_signing_is_not_the_stewards_power(tmp_path):
    owner = seed.owner_signers(seed.load_key(tmp_path / "keystore"))
    with pytest.raises(PermissionError):
        await canon.sign(owner.steward, "snapshot", {"x": 1})
    with pytest.raises(PermissionError):
        await canon.sign(owner.viewer, "record", {"x": 1})


async def test_module_signatures_are_their_own_domain(tmp_path):  # M11: module_package / module_index
    owner = seed.owner_signers(seed.load_key(tmp_path / "keystore"))
    doc = {"files": [], "author": owner.key}
    sig = await canon.sign(owner.modules, "module_package", doc)
    assert canon.check(owner.key, "module_package", doc, sig)
    assert not canon.check(owner.key, "module_index", doc, sig)  # the same bytes, another purpose
    assert not canon.check(owner.key, "asset", doc, sig)
    with pytest.raises(PermissionError):  # the modules capability signs nothing else
        await canon.sign(owner.modules, "asset", doc)
    with pytest.raises(PermissionError):  # and no other owner capability signs packages or indexes
        await canon.sign(owner.holder, "module_package", doc)
    with pytest.raises(PermissionError):
        await canon.sign(owner.steward, "module_index", doc)


async def test_the_deployment_is_idempotent_across_restarts(tmp_path):  # X-11
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock) as d:
        state = d.registry.state
        assert state.docs["vocab"][0] == 1 and state.docs["denylist"][0] == 1
        assert state.view(MEADOW, T0)["holder"] == d.owner.key
        assert state.plots[HOUSE].endpoint == state.plots[MEADOW].endpoint == d.server.endpoint
        assert d.server.served[HOUSE].info["title"] == "Sora's house" and d.server.served[MEADOW].info["elements"]
        types = [e["record"]["type"] for e in d.node.entries]
        assert types == ["publish", "publish", "claim"]  # (0, 0)'s genesis endpoint is already the server's
        height, world = state.height, Genesis.parse(d.genesis).world
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS)
        assert d.registry.state.height == height  # nothing more to say
        house = json.dumps(d.server.served[HOUSE].info, sort_keys=True)
        await d.server.flush()
    await clock.advance(60)
    async with deployment(tmp_path, clock) as d:  # a new plot port: the land follows it
        assert Genesis.parse(d.genesis).world == world
        new = [e["record"] for e in d.node.entries[height:]]
        assert [(r["type"], r["plot"], r["endpoint"]) for r in new] == [
            ("update", [0, 0], d.server.endpoint),
            ("update", [1, 0], d.server.endpoint),
        ]
        assert sorted(d.server.open_plots()) == [HOUSE, MEADOW]
        assert json.dumps(d.server.served[HOUSE].info, sort_keys=True) == house  # kept, not seeded again


@pytest.mark.spec("X-22")
@pytest.mark.spec("X-38")
async def test_a_changed_standard_kind_needs_a_new_id(tmp_path):
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock) as d:
        kinds = vocab.std_kinds()
        bench = next(k for k in kinds if k["id"] == "std/bench@1")
        changed = [{**k, "label": "A longer bench"} if k is bench else k for k in kinds]
        with pytest.raises(seed.VocabChanged) as e:
            await seed.ensure_vocab(d.registry, d.owner.steward, changed)
        assert "std/bench@1" in str(e.value) and "std/<name>@2" in str(e.value)
        assert d.registry.state.docs["vocab"][0] == 1  # nothing was published
        bench2 = {**bench, "id": "std/bench@2", "label": "A longer bench"}
        rest = [k for k in kinds if k["id"] != "std/sign@1"]  # a kind gone from the directory is kept
        assert await seed.ensure_vocab(d.registry, d.owner.steward, [*rest, bench2]) == 2
        doc = await d.registry.doc("vocab")
        ids = {k["id"] for k in doc["kinds"]}
        assert {"std/bench@1", "std/bench@2", "std/sign@1"} <= ids
        assert await seed.ensure_vocab(d.registry, d.owner.steward, [*kinds, bench2]) == 2  # nothing new


@pytest.mark.spec("X-13")
@pytest.mark.spec("X-32")
async def test_land_that_lapsed_while_the_house_was_down_is_restored(tmp_path):
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock, params={"probe_s": 60, "lapse_s": 600, "grace_s": 6000}) as d:
        state = d.registry.state
        d.server.unhost(d.owner.key)  # the house is down: nobody serves its land
        await d.server.sync()
        for _ in range(15):
            await clock.advance(60)
            await d.node.probe_once()
            if all(d.node.state.plots[p].status == "ruin" for p in (HOUSE, MEADOW)):
                break
        await d.registry.until_height(d.node.state.height, 5)
        assert {state.status(p, int(clock.now())) for p in (HOUSE, MEADOW)} == {"ruin_grace"}
        d.server.host(d.owner.holder)  # back up within the grace period
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS)
        assert [e["record"]["type"] for e in d.node.entries[-2:]] == ["restore", "restore"]
        assert {state.status(p, int(clock.now())) for p in (HOUSE, MEADOW)} == {"live"}
        assert sorted(d.server.open_plots()) == [HOUSE, MEADOW]
        assert d.server.served[HOUSE].info["title"] == "Sora's house"  # its own content, resumed


async def test_the_owners_plots_follow_the_owners_time_zone(tmp_path):
    """The house seeds the owner's plots in the owner's time zone and moves already seeded ones to it (the sky over
    the owner's home is the owner's day and night, and the minds' "local time" agrees with their clocks)."""
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock, records=False) as d:
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS, utc_offset=60)
        assert {d.server.served[p].info["utc_offset"] for p in (HOUSE, MEADOW)} == {60}
        version = d.server.served[HOUSE].info["version"]
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS, utc_offset=60)
        assert d.server.served[HOUSE].info["version"] == version  # nothing to change
        # e.g. summer time, a later start
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS, utc_offset=120)
        house = d.server.served[HOUSE].info
        assert house["utc_offset"] == 120 and house["version"] == version + 1
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS)  # without an offset: left as it is
        assert d.server.served[MEADOW].info["utc_offset"] == 120


async def test_the_house_does_not_take_land_it_does_not_hold(tmp_path):
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock, records=False) as d:
        stranger = participant("stranger")
        await seed.ensure_vocab(d.registry, d.owner.steward)
        await seed.submit(d.registry, stranger.land, "claim", plot=list(MEADOW), endpoint="ws://127.0.0.1:1/xirang")
        await seed.ensure_records(d.registry, d.server, d.owner, PLOTS)
        state = d.registry.state
        assert state.plots[MEADOW].holder == stranger.key and state.plots[MEADOW].endpoint == "ws://127.0.0.1:1/xirang"
        assert sorted(d.server.open_plots()) == [HOUSE]


@pytest.mark.spec("X-7")
async def test_certificates_are_registered_with_the_minds_consent(tmp_path):
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock) as d:
        sora = participant("sora")
        cert = await seed.house_cert(d.owner.operator, sora.key, clock.now())
        assert protocol.check_cert(cert, sora.key, clock.now()) and cert["expires"] - cert["issued"] == 365 * 86400
        # a house that runs for months keeps its minds agents of their home (the session's certificate is fixed)
        assert protocol.check_cert(cert, sora.key, clock.now() + 90 * 86400)
        consent = await protocol.sign_consent(sora.world, d.owner.key, cert["issued"], cert["expires"])
        with pytest.raises(ValueError, match="consent"):
            await seed.certify(d.registry, d.owner.operator, cert, "A" * 86 + "==")
        entry = await seed.certify(d.registry, d.owner.operator, cert, consent)
        assert entry["record"]["type"] == "certify" and entry["record"]["agent"] == sora.key
        assert d.registry.state.agents[sora.key] == (d.owner.key, cert["expires"])
        assert await seed.certify(d.registry, d.owner.operator, cert, consent) is None  # already registered
        await clock.advance(24 * 86400)  # close to its end: a new certificate is registered again
        renewed = await seed.house_cert(d.owner.operator, sora.key, clock.now())
        consent = await protocol.sign_consent(sora.world, d.owner.key, renewed["issued"], renewed["expires"])
        assert await seed.certify(d.registry, d.owner.operator, renewed, consent) is not None
        other = seed.owner_signers(seed.load_key(tmp_path / "other"))
        foreign = await seed.house_cert(other.operator, sora.key, clock.now())
        with pytest.raises(ValueError, match="this operator"):
            await seed.certify(d.registry, d.owner.operator, foreign, consent)
