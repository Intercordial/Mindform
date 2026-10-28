"""The plot server together with the registry node: suspensions and the denylist, transfers and inherited ruins, and
the node's prober using the real `probe` [X-12], [X-13], [X-17], [X-32], [X-37], [X-39]."""

from __future__ import annotations

import asyncio

import pytest

from mindform import canon
from mindform.xirang import plotinfo, vocab
from mindform.xirang.plotclient import PlotError, probe
from mindform.xirang.plotserver import PlotServer
from tests.xirang.fixtures import HOUSE, MEADOW, XirangWorld, participant, xirang_world
from tests.xirang.test_plotserver import build, drained, element, entered, refill


@pytest.fixture
async def w(tmp_path):
    async with xirang_world(tmp_path) as world:
        yield world


def published(w: XirangWorld, plot) -> dict:
    return w.server.served[plot].snapshot


# ---- the steward [X-37] [X-39] ----------------------------------------------------------------------------------
async def test_a_suspended_plot_is_closed_but_still_answers_the_prober(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([MEADOW])
    visitor = await entered(w, participant("visitor"), MEADOW, at="west_gate")
    await w.submit(w.owner.steward, "suspend", target={"plot": list(MEADOW)}, reason="spam")
    await w.server.sync()
    closed = await watcher.inbox.wait_for("closed")
    assert closed["plot"] == [1, 0] and closed["reason"] == "suspended"
    assert w.server.open_plots() == [HOUSE] and not w.server.served[MEADOW].presences
    await refill(w)
    with pytest.raises(PlotError) as e:
        await visitor.client.enter(MEADOW, at="west_gate")
    assert e.value.code == "suspended"
    with pytest.raises(PlotError) as e:
        await watcher.client.get(MEADOW)
    assert e.value.code == "suspended"
    assert await watcher.client.subscribe([HOUSE, MEADOW]) == [HOUSE]
    snap = await probe(w.server.endpoint, MEADOW, w.prober, w.world, w.clock, local=True)  # no lapse by suspension
    assert snap["holder"] == w.owner.key
    assert (await w.node.probe_once()) == {HOUSE: "ok"}  # the node does not even probe it
    await w.submit(w.owner.steward, "unsuspend", target={"plot": list(MEADOW)}, reason="mistake")
    await w.server.sync()
    await refill(w)
    await visitor.client.enter(MEADOW, at="west_gate")


async def test_a_denylisted_plot_is_served_to_the_prober_only(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([MEADOW])
    await w.publish_denylist(2, plots=[MEADOW])
    assert (await watcher.inbox.wait_for("closed"))["reason"] == "denylisted"
    with pytest.raises(PlotError) as e:
        await watcher.client.get(MEADOW)
    assert e.value.code == "denylisted"
    assert (await probe(w.server.endpoint, MEADOW, w.prober, w.world, w.clock, local=True))["plot"] == [1, 0]
    assert (await w.node.probe_once())[MEADOW] == "ok"


@pytest.mark.spec("X-37")
@pytest.mark.spec("X-39")
async def test_sanctioned_keys_are_removed_and_their_actions_not_run(w):
    watcher = await entered(w, w.owner, at="center")
    yui = await entered(w, w.minds["yui"], at="sofa")
    pest = await entered(w, participant("pest"))
    await w.submit(w.owner.steward, "suspend", target={"key": yui.key}, reason="abuse")
    await w.server.sync()
    left = await watcher.inbox.wait_for(lambda m: m["t"] == "left" and m["key"] == yui.key)
    assert left["reason"] == "suspended"
    assert await yui.inbox.wait_for("disconnected")
    await w.publish_denylist(2, keys=[pest.key])
    left = await watcher.inbox.wait_for(lambda m: m["t"] == "left" and m["key"] == pest.key)
    assert left["reason"] == "denylisted"
    with pytest.raises(PlotError):
        await pest.client.act("say", HOUSE, text="still here?", duration_ms=1800)
    assert sorted(w.server.served[HOUSE].presences) == [w.owner.key]


@pytest.mark.spec("X-39")
async def test_denylisted_authors_and_scripts_are_neither_published_nor_run(w):
    sora = await entered(w, w.minds["sora"], MEADOW, at="center")
    well = await element(w.minds["sora"], "her_well", "std/well@1", [42, 0, 62], "meadow", zone="center")
    await build(sora, MEADOW, {"op": "place", "element": well})
    await refill(w)
    await sora.client.act("use", MEADOW, element="her_well", use="draw", args={})
    await w.publish_denylist(2, authors=[sora.key])
    assert all(el["id"] != "her_well" for el in published(w, MEADOW)["info"]["elements"])
    assert "her_well" in [el["id"] for el in w.server.served[MEADOW].info["elements"]]  # kept, not shown
    await refill(w)
    with pytest.raises(PlotError) as e:
        await sora.client.act("use", MEADOW, element="her_well", use="draw", args={})
    assert e.value.code == "unknown_element"
    lantern = vocab.kind_script_hash(vocab.KindResolver.std()("std/stone_lantern@1"))
    await w.publish_denylist(3, scripts=[lantern])
    assert "her_well" in w.server.served[MEADOW].visible  # the author is no longer denylisted
    assert "lanterns" not in w.server.served[HOUSE].visible
    assert all(el["kind"] != "std/stone_lantern@1" for el in published(w, HOUSE)["info"]["elements"])
    await refill(w)
    await sora.client.enter(HOUSE, at="lantern")
    with pytest.raises(PlotError) as e:
        await sora.client.act("use", HOUSE, element="lanterns", use="light", args={})
    assert e.value.code == "unknown_element"
    assert plotinfo.verify_snapshot(published(w, HOUSE), w.owner.key, HOUSE, w.server._vocab, w.server.params)


# ---- hands change [X-12] [X-13] ---------------------------------------------------------------------------------
@pytest.mark.spec("X-12")
@pytest.mark.spec("X-13")
async def test_a_transfer_hands_the_content_over(w):
    owner = await entered(w, w.owner, MEADOW, at="center")
    sora = w.minds["sora"]
    grant = await plotinfo.make_grant(w.owner.holder, participant("g").key, [0, 0, 10, 10], ["build"], MEADOW)
    await build(owner, MEADOW, {"op": "grant", "grant": grant}, {"op": "ban", "key": participant("pest").key})
    before = w.server.served[MEADOW].info
    digest = await w.server.put_snapshot(MEADOW)
    await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=sora.key, snapshot=digest)
    await w.server.sync()
    assert w.server.served[MEADOW].holder == w.owner.key  # nothing changes until she accepts [X-12]
    w.server.host(sora.hosting)
    await w.submit(sora.land, "accept", plot=list(MEADOW), endpoint=w.server.endpoint)
    await w.server.sync()
    rt = w.server.served[MEADOW]
    assert rt.holder == sora.key and rt.info["version"] == before["version"] + 1
    assert rt.info["grants"] == [] and rt.bans == set()
    assert [el["id"] for el in rt.info["elements"]] == [el["id"] for el in before["elements"]]
    assert all(el["author"] == w.owner.key and plotinfo.attributed(el) for el in rt.info["elements"])  # [X-13]
    snap = published(w, MEADOW)
    assert plotinfo.verify_snapshot(snap, sora.key, MEADOW, w.server._vocab, w.server.params)
    assert await owner.inbox.wait_for(lambda m: m["t"] == "snapshot" and m["snapshot"]["holder"] == sora.key)


async def test_a_transfer_to_another_server(w, tmp_path):
    stranger = participant("stranger")
    other = PlotServer(tmp_path / "other", clock=w.clock, port=0)
    await other.listen()
    try:
        await other.attach(w.registry, w.scripts)
        other.host(stranger.hosting)
        watcher = await w.connect(participant("watcher"))
        await watcher.client.subscribe([MEADOW])
        digest = await w.server.put_snapshot(MEADOW)
        await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=stranger.key, snapshot=digest)
        await w.submit(stranger.land, "accept", plot=list(MEADOW), endpoint=other.endpoint)
        await w.server.sync()
        await other.sync()
        assert MEADOW not in w.server.served and (await watcher.inbox.wait_for("closed"))["plot"] == [1, 0]
        rt = other.served[MEADOW]
        assert rt.holder == stranger.key and any(el["id"] == "well" for el in rt.info["elements"])
        snap = await probe(other.endpoint, MEADOW, w.prober, w.world, w.clock, local=True)
        assert snap["holder"] == stranger.key
        assert (await w.node.probe_once())[MEADOW] == "ok"
    finally:
        await other.stop()


@pytest.mark.spec("X-32")
@pytest.mark.spec("X-13")
async def test_an_unserved_plot_lapses_and_its_ruin_is_inherited(tmp_path):
    params = {"probe_s": 60, "lapse_s": 600, "grace_s": 600}
    async with xirang_world(tmp_path, params=params) as w:
        sora, heir = w.minds["sora"], participant("heir")
        await w.submit(sora.land, "claim", plot=[0, 1], endpoint=w.server.endpoint)
        w.server.host(sora.hosting)
        await w.server.sync()
        her = await entered(w, sora, (0, 1), at="center")
        box = await element(sora, "her_box", "std/box@1", [70, 0.5, 70], "land", size=[2, 2, 2], color="teal")
        await build(her, (0, 1), {"op": "place", "element": box})
        assert await w.node.probe_once() == {HOUSE: "ok", MEADOW: "ok", (0, 1): "ok"}
        kept = canon.digest(canon.unsigned(published(w, (0, 1))))
        w.server.unhost(sora.key)  # she stops serving it
        await w.server.sync()
        codes = []
        for _ in range(12):
            await w.clock.advance(60)
            codes.append((await w.node.probe_once()).get((0, 1)))
            if w.node.state.plots[(0, 1)].status == "ruin":
                break
        assert set(codes) == {"refused"}
        await w.registry.until_height(w.node.state.height, 5)
        entry = w.registry.state.plots[(0, 1)]
        assert entry.status == "ruin" and entry.snapshot == kept  # the last probed snapshot [X-32]
        assert w.registry.state.status((0, 1), int(w.clock.now())) == "ruin_grace"
        await w.clock.advance(601)
        w.server.host(heir.hosting)
        await w.submit(heir.land, "claim", plot=[0, 1], endpoint=w.server.endpoint)
        await w.server.sync()
        rt = w.server.served[(0, 1)]
        assert rt.holder == heir.key
        (inherited,) = [el for el in rt.info["elements"] if el["id"] == "her_box"]
        assert inherited["author"] == sora.key and plotinfo.attributed(inherited)  # authorship kept [X-13]
        assert plotinfo.verify_snapshot(published(w, (0, 1)), heir.key, (0, 1), w.server._vocab, w.server.params)


@pytest.mark.spec("X-32")
async def test_the_prober_finds_every_served_plot(w):
    codes = await w.node.probe_once()
    assert codes == {HOUSE: "ok", MEADOW: "ok"}
    latest = w.node.latest_snapshot(HOUSE)
    assert latest is not None and latest["holder"] == w.owner.key
    assert w.node.probes(HOUSE)[-1][1] == "ok"


@pytest.mark.spec("X-13")
async def test_a_released_plot_is_inherited_by_its_next_claimant(w):
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([MEADOW])
    digest = await w.server.put_snapshot(MEADOW)
    await w.submit(w.owner.land, "release", plot=list(MEADOW), snapshot=digest)
    await w.server.sync()
    assert MEADOW not in w.server.served and (await watcher.inbox.wait_for("closed"))["reason"] == "not_served"
    heir = participant("heir")
    w.server.host(heir.hosting)
    await w.submit(heir.land, "claim", plot=list(MEADOW), endpoint=w.server.endpoint)
    await w.server.sync()
    rt = w.server.served[MEADOW]
    assert rt.holder == heir.key and rt.info["title"] == "East meadow"
    assert all(el["author"] == w.owner.key for el in rt.info["elements"])
    assert rt.info["title_by"] == w.owner.key and {a.get("by") for a in rt.info["areas"]} == {w.owner.key}
    assert (await w.node.probe_once())[MEADOW] == "ok"


@pytest.mark.spec("X-12")
@pytest.mark.spec("X-13")
async def test_a_plot_that_comes_back_starts_from_what_it_was_handed_back_with(w, tmp_path):
    owner = await entered(w, w.owner, MEADOW, at="center")
    pest = participant("pest")
    await build(owner, MEADOW, {"op": "ban", "key": pest.key})
    await w.server.flush()  # the owner's server keeps the meadow's files (with the ban)
    stranger = participant("stranger")
    other = PlotServer(tmp_path / "other", clock=w.clock, port=0)
    await other.listen()
    try:
        await other.attach(w.registry, w.scripts)
        other.host(stranger.hosting)
        digest = await w.server.put_snapshot(MEADOW)
        await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=stranger.key, snapshot=digest)
        await w.submit(stranger.land, "accept", plot=list(MEADOW), endpoint=other.endpoint)
        await w.server.sync()
        await other.sync()
        assert MEADOW not in w.server.served
        conn = w.client(stranger, endpoint=other.endpoint)
        await conn.client.connect()
        await conn.client.enter(MEADOW, at="center")
        box = await element(stranger, "her_box", "std/box@1", [70, 0.5, 70], "meadow", size=[2, 2, 2], color="teal")
        await build(conn, MEADOW, {"op": "place", "element": box})
        back = await other.put_snapshot(MEADOW)
        await w.submit(stranger.land, "transfer", plot=list(MEADOW), to=w.owner.key, snapshot=back)
        await w.submit(w.owner.land, "accept", plot=list(MEADOW), endpoint=w.server.endpoint)
        await other.sync()
        await w.server.sync()
        rt = w.server.served[MEADOW]
        assert rt.holder == w.owner.key
        assert "her_box" in [el["id"] for el in rt.info["elements"]]  # not the owner's stale files
        assert rt.bans == set()  # a plot that changed hands starts without bans
        await w.server.flush()
        await w.server.stop()  # and a restart keeps what it was handed back with
        again = PlotServer(w.server.root, clock=w.clock, port=w.server.port)
        await again.listen()
        await again.attach(w.registry, w.scripts)
        again.host(w.owner.holder)
        await again.sync()
        assert "her_box" in [el["id"] for el in again.served[MEADOW].info["elements"]]
        w.server = again
    finally:
        await other.stop()


@pytest.mark.spec("X-12")
@pytest.mark.spec("X-28")
async def test_a_build_waiting_while_the_plot_changes_hands_is_judged_by_the_new_holder(w):
    import asyncio

    owner = await entered(w, w.owner, MEADOW, at="center")
    sora, yui = w.minds["sora"], w.minds["yui"]
    digest = await w.server.put_snapshot(MEADOW)
    await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=sora.key, snapshot=digest)
    w.server.host(sora.hosting)
    rt = w.server.served[MEADOW]
    async with rt.lock:  # a transaction is running; the hand-over (on the accept) waits for it, then the build
        await w.submit(sora.land, "accept", plot=list(MEADOW), endpoint=w.server.endpoint)
        await asyncio.sleep(0.2)
        late = asyncio.create_task(build(owner, MEADOW, {"op": "ban", "key": yui.key}))
        await asyncio.sleep(0.2)
    with pytest.raises(PlotError) as e:
        await asyncio.wait_for(late, 5)
    assert e.value.code == "not_permitted"  # the former holder no longer rules the plot
    assert rt.holder == sora.key and rt.bans == set()


# ---- spec conformance review -----------------------------------------------------------------------------------
@pytest.mark.spec("X-14")
@pytest.mark.spec("X-32")
@pytest.mark.spec("X-38")
async def test_the_prober_is_never_refused_by_the_denylist(w):
    await w.publish_denylist(2, keys=[w.prober.public_key])  # the steward cannot make served land lapse this way
    assert await w.node.probe_once() == {HOUSE: "ok", MEADOW: "ok"}
    await w.publish_denylist(3, keys=[participant("someone").key])
    assert await w.node.probe_once() == {HOUSE: "ok", MEADOW: "ok"}


@pytest.mark.spec("X-12")
@pytest.mark.spec("X-15")
async def test_presences_are_resettled_when_the_plot_changes_hands(w):
    sora = w.minds["sora"]
    yui = await entered(w, w.minds["yui"], MEADOW, at="well")
    walker = await entered(w, participant("walker"), MEADOW, at="west_gate")
    await walker.client.move(MEADOW, pos=[12.5, 0, 99])
    await yui.inbox.wait_for(lambda m: m["t"] == "moved" and m["key"] == walker.key)
    yui.inbox.clear()
    await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=sora.key, snapshot=None)  # nothing to build on
    w.server.host(sora.hosting)
    await w.submit(sora.land, "accept", plot=list(MEADOW), endpoint=w.server.endpoint)
    await w.server.sync()
    rt = w.server.served[MEADOW]
    assert rt.holder == sora.key and "well" not in rt.zones  # open land
    moved = await yui.inbox.wait_for(lambda m: m["t"] == "moved" and m["key"] == yui.key)
    assert (moved["zone"], moved["area"]) == ("center", "land")  # not left on a zone that is gone
    moved = await yui.inbox.wait_for(lambda m: m["t"] == "moved" and m["key"] == walker.key)
    assert (moved["zone"], moved["pos"], moved["area"]) == (None, [12.5, 0, 99], "land")
    await refill(w)
    assert (await yui.client.move(MEADOW, zone="east_gate"))["zone"] == "east_gate"


@pytest.mark.spec("X-12")
@pytest.mark.spec("X-13")
async def test_a_hand_over_whose_snapshot_cannot_be_fetched_is_tried_again(w, monkeypatch):
    from mindform.xirang import plotserver

    sora = w.minds["sora"]
    watcher = await w.connect(participant("watcher"))
    await watcher.client.subscribe([MEADOW])
    real, down = w.registry.snapshot, [True]

    async def snapshot(plot=None, hash=None):
        if down[0]:
            raise ConnectionError("the registry is busy")
        return await real(plot, hash)

    monkeypatch.setattr(w.registry, "snapshot", snapshot)
    digest = await w.server.put_snapshot(MEADOW)
    await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=sora.key, snapshot=digest)
    w.server.host(sora.hosting)
    await w.submit(sora.land, "accept", plot=list(MEADOW), endpoint=w.server.endpoint)
    await drained(w.server)
    assert MEADOW not in w.server.served  # closed rather than served as open land (or under its former holder)
    assert (await watcher.inbox.wait_for("closed"))["plot"] == [1, 0]
    down[0] = False
    await w.clock.advance(plotserver.RETRY_S[1])
    for _ in range(100):
        if MEADOW in w.server.served:
            break
        await asyncio.sleep(0.02)
    rt = w.server.served[MEADOW]
    assert rt.holder == sora.key and any(el["id"] == "well" for el in rt.info["elements"])


@pytest.mark.spec("X-12")
@pytest.mark.spec("X-13")
async def test_a_change_of_hands_while_the_server_was_down_is_not_undone(w, tmp_path):
    owner = await entered(w, w.owner, MEADOW, at="center")
    await build(owner, MEADOW, {"op": "ban", "key": participant("pest").key})
    digest = await w.server.put_snapshot(MEADOW)
    await w.server.flush()
    await w.server.stop()  # the owner's house is down while the meadow changes hands twice
    stranger = participant("stranger")
    other = PlotServer(tmp_path / "other", clock=w.clock, port=0)
    await other.listen()
    try:
        await other.attach(w.registry, w.scripts)
        other.host(stranger.hosting)
        await w.submit(w.owner.land, "transfer", plot=list(MEADOW), to=stranger.key, snapshot=digest)
        await w.submit(stranger.land, "accept", plot=list(MEADOW), endpoint=other.endpoint)
        await other.sync()
        conn = w.client(stranger, endpoint=other.endpoint)
        await conn.client.connect()
        await conn.client.enter(MEADOW, at="center")
        box = await element(stranger, "her_box", "std/box@1", [70, 0.5, 70], "meadow", size=[2, 2, 2], color="teal")
        await build(conn, MEADOW, {"op": "place", "element": box})
        back = await other.put_snapshot(MEADOW)
        await w.submit(stranger.land, "transfer", plot=list(MEADOW), to=w.owner.key, snapshot=back)
        await w.submit(w.owner.land, "accept", plot=list(MEADOW), endpoint=w.server.endpoint)
        await other.sync()
        again = PlotServer(w.server.root, clock=w.clock, port=w.server.port)  # the house comes back
        await again.listen()
        w.server = again
        await again.attach(w.registry, w.scripts)
        again.host(w.owner.holder)
        await again.sync()
        rt = again.served[MEADOW]
        assert "her_box" in [el["id"] for el in rt.info["elements"]]  # what it was handed back, not its old files
        assert rt.bans == set()
        await again.flush()
        await again.stop()  # and from now on its own content is resumed
        third = PlotServer(w.server.root, clock=w.clock, port=w.server.port)
        await third.listen()
        w.server = third
        await third.attach(w.registry, w.scripts)
        third.host(w.owner.holder)
        await third.sync()
        assert "her_box" in [el["id"] for el in third.served[MEADOW].info["elements"]]
        assert third.served[MEADOW].info["version"] == rt.info["version"]
    finally:
        await other.stop()


@pytest.mark.spec("X-13")
@pytest.mark.spec("X-32")
async def test_a_restored_ruin_resumes_its_own_content(tmp_path):
    params = {"probe_s": 60, "lapse_s": 600, "grace_s": 600}
    async with xirang_world(tmp_path, params=params) as w:
        sora = w.minds["sora"]
        await w.submit(sora.land, "claim", plot=[0, 1], endpoint=w.server.endpoint)
        w.server.host(sora.hosting)
        await w.server.sync()
        her = await entered(w, sora, (0, 1), at="center")
        box = await element(sora, "her_box", "std/box@1", [70, 0.5, 70], "land", size=[2, 2, 2], color="teal")
        await build(her, (0, 1), {"op": "place", "element": box})
        assert (await w.node.probe_once())[(0, 1)] == "ok"
        await refill(w)
        later = await element(sora, "later_box", "std/box@1", [80, 0.5, 80], "land", size=[1, 1, 1])
        await build(her, (0, 1), {"op": "place", "element": later})  # after the last probe: not in the ruin
        version = w.server.served[(0, 1)].info["version"]
        await w.server.flush()
        w.server.unhost(sora.key)
        await w.server.sync()
        for _ in range(12):
            await w.clock.advance(60)
            await w.node.probe_once()
            if w.node.state.plots[(0, 1)].status == "ruin":
                break
        await w.registry.until_height(w.node.state.height, 5)
        assert w.registry.state.status((0, 1), int(w.clock.now())) == "ruin_grace"
        w.server.host(sora.hosting)
        await w.submit(sora.land, "restore", plot=[0, 1], endpoint=w.server.endpoint)
        await w.server.sync()
        rt = w.server.served[(0, 1)]
        assert {"her_box", "later_box"} <= {el["id"] for el in rt.info["elements"]}  # her own files, not the ruin's
        assert rt.info["version"] == version
