"""Conformance tests for Xirang statements (spec/xirang.md) and the identity statement on signature domains that the
unit and integration tests in tests/xirang/ do not cover by themselves."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import aiohttp
import pytest
from nacl.signing import SigningKey

from mindform.env.identity import IdentityEnv
from mindform.identity import DEFAULT_POLICY
from mindform.keys import Signer, unb64, verify
from mindform.relay import hello_message
from mindform.xirang import assets, geometry, plotinfo, protocol, records, vocab
from mindform.xirang.plotclient import PlotError as Refused
from mindform.xirang.plotinfo import PlotError
from mindform.xirang.records import Rejected
from mindform.xirang.registry import DEFAULT_PARAMS, RegistryState, make_genesis
from tests.xirang.fixtures import MEADOW, T0, participant, xirang_world
from tests.xirang.test_assets import png
from tests.xirang.test_gateway import first, until, window
from tests.xirang.test_plotserver import build, element, refill

ROOT = Path(__file__).resolve().parents[2]
ENDPOINT = "ws://127.0.0.1:8773/xirang"
VALUE_WORDS = ("amount", "balance", "price", "fee", "cost", "pay", "coin", "token", "fund", "credit", "sell", "buy")


async def _apply(state: RegistryState, who, type: str, time: int, **fields) -> None:
    record = records.make(type, world=state.world, **fields)
    record = await records.sign_record(who.land, record, state.seq.get(who.key, 0) + 1)
    state.apply(record, state.height + 1, time)


# ---- [X-1] no currency ----------------------------------------------------------------------------------------
@pytest.mark.spec("X-1")
async def test_nothing_in_the_registry_or_the_plot_interface_carries_value():
    # no record field, genesis parameter, action or build operation is an amount, a balance or a price
    names = set(records.COMMON) | {f for fs in records.FIELDS.values() for f in fs} | set(records.EVIDENCE_FIELDS)
    names |= set(records.FIELDS) | set(DEFAULT_PARAMS) | set(protocol.ACTION_TYPES) | set(protocol.OPS)
    names |= {f for required, optional in protocol.ACTION_FIELDS.values() for f in (*required, *optional)}
    assert not [n for n in names if any(w in n.lower() for w in VALUE_WORDS)]

    owner, alice, bob = participant("owner"), participant("alice"), participant("bob")
    state = RegistryState.initial(make_genesis(owner.key, participant("prober").key, ENDPOINT, time=T0))
    await _apply(state, alice, "claim", T0 + 1, plot=[1, 0], endpoint=ENDPOINT)  # land is free
    # a record that names a price is not a record at all
    priced = records.make("transfer", world=state.world, plot=[1, 0], to=bob.key, snapshot=None)
    priced = await records.sign_record(alice.land, {**priced, "price": 10}, 2)
    with pytest.raises(Rejected) as e:
        state.check(priced, T0 + 2)
    assert e.value.code == "malformed"
    await _apply(state, alice, "transfer", T0 + 2, plot=[1, 0], to=bob.key, snapshot=None)
    await _apply(state, bob, "accept", T0 + 3, plot=[1, 0], endpoint=ENDPOINT)
    # changing hands moves the plot and nothing else: the registry keeps no account of any key
    dump = state.dump()
    assert set(dump) == {"world", "height", "time", "plots", "seq", "recent", "recent_claims", "suspended_plots",
                         "suspended_keys", "agents", "docs"}  # fmt: skip
    assert dump["plots"]["1,0"]["holder"] == bob.key
    assert set(dump["plots"]["1,0"]) == {"status", "holder", "endpoint", "offer", "grace_until", "snapshot",
                                         "tenure_since", "tenure_reset", "lapsed"}  # fmt: skip


# ---- [X-3] information and appearance -------------------------------------------------------------------------
@pytest.mark.spec("X-3")
@pytest.mark.spec("X-31")
async def test_a_plot_kind_reaches_the_renderer_with_what_its_generic_shape_needs(tmp_path):
    async with window(tmp_path) as x:
        owner = x.w.owner
        session = await x.w.connect(owner, signer=owner.scoped("action", "session"))
        kiosk = await vocab.sign_kind(owner.scoped("kind"), {
            "id": "plot/kiosk", "label": "Kiosk", "params": {"type": "object"}, "state": {"type": "object"},
            "initial": {}, "bbox": [2, 2.5, 1.5], "uses": []})  # fmt: skip
        el = await element(owner, "kiosk_1", "plot/kiosk", [60, 1.25, 60], "meadow", label="The kiosk")
        await build(session, MEADOW, {"op": "kind", "kind": kiosk}, {"op": "place", "element": el})
        await until(lambda: "kiosk_1" in {e["id"] for e in (x.gw._views[MEADOW].info or {}).get("elements", [])})
        async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
            _, plots = await first(ws)
        info = plots[MEADOW]["info"]
        (kind,) = [k for k in info["kinds"] if k["id"] == "plot/kiosk"]
        assert kind["bbox"] == [2, 2.5, 1.5] and kind["label"] == "Kiosk"  # the box of its generic shape
        assert "script" not in kind  # a renderer is never sent code to run
        (shown,) = [e for e in info["elements"] if e["id"] == "kiosk_1"]
        assert shown["kind"] == "plot/kiosk" and shown["params"] == {"label": "The kiosk"} and shown["attributed"]
    # the information says what is there, not how it looks: no field beyond the grammar, parameters only as the
    # kind's schema allows
    info = plotinfo.blank((1, 0), owner.key)
    looks = {**el, "kind": "std/box@1", "params": {}, "id": "box", "area": "land"}
    plotinfo.validate({**info, "elements": [looks]})
    for bad in ({**looks, "mesh": "https://example.com/kiosk.glb"}, {**looks, "params": {"shininess": 3}}):
        with pytest.raises(PlotError):
            plotinfo.validate({**info, "elements": [bad]})


@pytest.mark.spec("X-3")
def test_the_default_renderer_draws_unknown_kinds_as_generic_shapes():
    """The web renderer's own unit tests (Node's test runner): unknown kinds, and other versions of known ones, are
    generic boxes of the declared size; its table of standard boxes is the vocabulary's."""
    node = shutil.which("node")
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout if node else ""
    found = re.match(r"v(\d+)\.(\d+)", version)
    if found is None or (int(found[1]), int(found[2])) < (22, 18):  # TypeScript type stripping by default
        pytest.skip("needs node >= 22.18")
    out = subprocess.run(
        [node, "--test", "--test-reporter=tap", "--test-name-pattern=^(generic shapes|the standard vocabulary)",
         "test/plot-math.test.ts"],
        cwd=ROOT / "web", capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert out.returncode == 0, out.stdout + out.stderr
    lines = out.stdout.splitlines()
    assert "# pass 2" in lines and "# fail 0" in lines, out.stdout  # both ran, and passed


# ---- [X-5] the grid -------------------------------------------------------------------------------------------
@pytest.mark.spec("X-5")
def test_plots_are_128_metre_columns_of_an_integer_grid():
    for plot in [(0, 0), (3, -2), (-1, -1), (2**31 - 1, -(2**31 - 1))]:
        x0, z0 = geometry.origin(plot)
        assert (x0, z0) == (128 * plot[0], 128 * plot[1])
        for lx, lz in [(0, 0), (127.999, 0), (0, 127.999), (64.5, 64.5)]:
            assert geometry.plot_of(x0 + lx, z0 + lz) == plot
            local = geometry.to_local(plot, geometry.to_world(plot, [lx, 7, lz]))
            assert local == pytest.approx([lx, 7, lz])
        assert geometry.plot_of(x0 + 128, z0) == (plot[0] + 1, plot[1])  # the next column starts there
        assert geometry.plot_of(x0, z0 - 0.001) == (plot[0], plot[1] - 1)
    assert geometry.in_column(0, 0) and geometry.in_column(127.999, 127.999)
    assert not geometry.in_column(128, 0) and not geometry.in_column(0, -0.001)
    assert geometry.is_plot([-(2**31) + 1, 2**31 - 1])
    for bad in ([2**31, 0], [0, -(2**31)], [True, 0], [0.5, 0], [0], "0,0"):
        assert not geometry.is_plot(bad)
    # a record may name a plot anywhere on the grid, and nowhere else
    owner, prober = participant("owner"), participant("prober")
    state = RegistryState.initial(make_genesis(owner.key, prober.key, ENDPOINT, time=T0))
    far = records.make("claim", world=state.world, plot=[-(2**31) + 1, 2**31 - 1], endpoint=ENDPOINT)
    records.validate({**far, "signer": owner.key, "seq": 1, "sig": "A" * 86 + "=="}, state.genesis)
    with pytest.raises(Rejected):
        records.validate({**far, "plot": [2**31, 0], "signer": owner.key, "seq": 1, "sig": "A" * 86 + "=="},
                         state.genesis)  # fmt: skip


@pytest.mark.spec("X-5")
async def test_a_column_is_unbounded_in_y():
    owner = participant("owner")
    info = plotinfo.blank((0, 0), owner.key)
    things = [await element(owner, f"box{i}", "std/box@1", [64, y, 64], "land") for i, y in enumerate((-40, 0, 600))]
    plotinfo.validate({**info, "elements": things})  # high above the ground and below it, still in the plot
    floor = {"area": "land", "polygon": [[0, 0], [10, 0], [10, 10]], "y": 250}
    plotinfo.validate({**info, "floors": [*info["floors"], floor]})
    outside = await element(owner, "far", "std/box@1", [128, 0, 64], "land")  # x = 128 is the next plot
    with pytest.raises(PlotError):
        plotinfo.validate({**info, "elements": [outside]})


# ---- [X-28] who builds ---------------------------------------------------------------------------------------
@pytest.mark.spec("X-28")
async def test_the_holders_agents_build_like_the_holder_but_never_grant_or_ban(tmp_path):
    async with xirang_world(tmp_path) as w:
        sora = await w.connect(w.minds["sora"])  # an agent certified by the owner, who holds the meadow
        lamp = await element(w.minds["sora"], "lamp", "std/box@1", [70, 0.5, 70], "meadow")
        await build(sora, MEADOW, {"op": "place", "element": lamp}, {"op": "remove", "element": "signpost"})
        assert "lamp" in w.server.served[MEADOW].visible and "signpost" not in w.server.served[MEADOW].visible
        other = participant("other")
        grant = await plotinfo.make_grant(w.owner.holder, other.key, [0, 0, 10, 10], ["build"], MEADOW)
        for op in ({"op": "grant", "grant": grant}, {"op": "revoke", "to": other.key}, {"op": "ban", "key": other.key},
                   {"op": "unban", "key": other.key}, {"op": "enable", "kind": "std/box@1"}):  # fmt: skip
            await refill(w, 1)
            with pytest.raises(Refused) as e:
                await build(sora, MEADOW, op)
            assert e.value.code == "not_permitted", op


@pytest.mark.spec("X-28")
async def test_grantees_shape_the_land_of_their_region_and_add_packages(tmp_path):
    async with xirang_world(tmp_path) as w:
        owner = await w.connect(w.owner)
        g = participant("grantee")
        grant = await plotinfo.make_grant(w.owner.holder, g.key, [10, 40, 30, 80], ["build"], MEADOW)
        await build(owner, MEADOW, {"op": "grant", "grant": grant})
        grantee = await w.connect(g)
        rt = w.server.served[MEADOW]
        # an area of its own, with a floor and a zone inside the region
        floor = {"area": "shed", "polygon": [[12, 42], [20, 42], [20, 50], [12, 50]], "y": 0.2}
        zone = {"id": "shed", "area": "shed", "label": "In the shed", "pos": [16, 0.2, 46], "links": []}
        await build(grantee, MEADOW, {"op": "area", "set": {"id": "shed", "label": "The shed"}},
                    {"op": "floor", "set": floor}, {"op": "zone", "set": zone})  # fmt: skip
        assert "shed" in {a["id"] for a in rt.info["areas"]} and rt.zones["shed"]["area"] == "shed"
        await refill(w, 1)
        # and an asset package of its own
        data = png(8, 8)
        manifest = await assets.sign_manifest(g.scoped("asset"), [assets.file_entry("a.png", "image/png", data)], "CC0")
        pid = assets.package_id(manifest)
        await grantee.client.upload(pid, manifest, {"a.png": data}, plot=MEADOW)
        await build(grantee, MEADOW, {"op": "asset", "manifest": manifest})
        assert pid in {assets.package_id(m) for m in rt.info["assets"]}
        await refill(w, 1)
        # but not the land beyond its region, the areas that were there, or the plot's packages
        outside = {"area": "meadow", "polygon": [[50, 50], [60, 50], [60, 60]], "y": 0}
        for op in ({"op": "floor", "set": outside}, {"op": "floor", "remove": 0},  # the meadow's floor is all of it
                   {"op": "area", "set": {"id": "meadow", "label": "Mine now"}}, {"op": "area", "remove": "shed"},
                   {"op": "unasset", "package": pid}):  # fmt: skip
            with pytest.raises(Refused) as e:
                await build(grantee, MEADOW, op)
            assert e.value.code == "not_permitted", op
            await refill(w, 1)
        assert len(rt.info["floors"]) == 2 and pid in {assets.package_id(m) for m in rt.info["assets"]}


# ---- [I-18] signature domains ---------------------------------------------------------------------------------
@pytest.mark.spec("I-18")
async def test_a_statement_is_never_a_relay_login_or_a_message():
    signer = Signer(SigningKey.generate(), DEFAULT_POLICY)  # the default policies
    env = IdentityEnv(signer, "sora")
    login = hello_message(b"n" * 32, "sora")
    res = await env.act("sign_statement", {"text": login.decode()})
    sig = unb64(res.content.rsplit(" ", 1)[1])
    assert not verify(signer.public_key, login, sig)  # whatever the text, it is not a login to the relay
    assert verify(signer.public_key, b"mindform/statement/v1\n" + login.strip(), sig)
    head = b'{"from":"sora","to":"yui"}'
    res = await env.act("sign_statement", {"text": head.decode()})
    assert not verify(signer.public_key, head, unb64(res.content.rsplit(" ", 1)[1]))  # nor an envelope's head
