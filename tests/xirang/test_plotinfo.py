"""Plot information: validation, blank plots, rebasing, grants, element signatures, snapshots, templates."""

from __future__ import annotations

import copy
import json
import logging
import struct

import pytest
from nacl.signing import SigningKey

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.keys import Signer
from mindform.xirang import assets, geometry, plotinfo, seed, vocab
from mindform.xirang.plotinfo import PlotError, TooLarge
from mindform.xirang.vocab import KindResolver
from tests.xirang.fixtures import PLOTS

STD = KindResolver.std()


def scoped(*purposes: str) -> ScopedSigner:
    return ScopedSigner(Signer(SigningKey.generate(), {"*": "auto"}).handle("t"), set(purposes))


@pytest.fixture
def holder() -> ScopedSigner:
    return scoped("element", "snapshot", "grant", "kind", "asset")


@pytest.fixture
async def house(holder) -> dict:
    return await seed.plot_from_template(seed.load_template("house", PLOTS), (0, 0), holder.public_key, holder)


@pytest.fixture
async def meadow(holder) -> dict:
    return await seed.plot_from_template(seed.load_template("meadow", PLOTS), (1, 0), holder.public_key, holder)


def changed(info: dict, fn) -> dict:
    out = copy.deepcopy(info)
    fn(out)
    return out


def element(info: dict, eid: str) -> dict:
    return next(e for e in info["elements"] if e["id"] == eid)


def zone(info: dict, zid: str) -> dict:
    return next(z for z in info["zones"] if z["id"] == zid)


# ---- templates and blank plots ---------------------------------------------------------------------------------
@pytest.mark.spec("X-6")
@pytest.mark.spec("X-15")
@pytest.mark.spec("X-27")
async def test_templates_are_valid_signed_plots(house, meadow, holder):
    for info, plot in ((house, [0, 0]), (meadow, [1, 0])):
        plotinfo.validate(info, STD)
        assert info["plot"] == plot and info["holder"] == holder.public_key and info["version"] == 0
        assert info["utc_offset"] == 480
        assert all(e["author"] == holder.public_key and plotinfo.attributed(e) for e in info["elements"])
    assert plotinfo.gate_zone(house, "east") == "east_gate" and plotinfo.gate_zone(meadow, "west") == "west_gate"
    assert house["spawn"] == "garden_path" and meadow["spawn"] == "path"
    assert {element(house, "computer")["kind"], element(house, "lanterns")["kind"]} == {
        "std/computer@1",
        "std/stone_lantern@1",
    }
    other = await seed.plot_from_template(
        seed.load_template("meadow", PLOTS), (2, 0), holder.public_key, holder, utc_offset=-300
    )
    assert other["utc_offset"] == -300 and other["plot"] == [2, 0]
    plotinfo.validate(other, STD)


def test_blank_plot(holder):
    info = plotinfo.blank((3, -2), holder.public_key)
    plotinfo.validate(info, STD)
    assert info["plot"] == [3, -2] and info["version"] == 0 and info["elements"] == []
    assert info["areas"] == [{"id": "land", "label": "Open land", "kind": "outdoor"}] and info["spawn"] == "center"
    gates = {z["gate"]: z["id"] for z in info["zones"] if "gate" in z}
    assert gates == {s: f"{s}_gate" for s in ("east", "west", "south", "north")}
    assert sorted(zone(info, "center")["links"]) == sorted(gates.values())


# ---- [X-6] the column, [X-15] floors, zones and gates ----------------------------------------------------------
@pytest.mark.parametrize(
    ("why", "fn"),
    [
        ("element outside", lambda i: element(i, "sofa").update(pos=[128.0, 0, 10])),
        ("element negative", lambda i: element(i, "sofa").update(pos=[-0.1, 0, 10])),
        ("box over the edge", lambda i: element(i, "sofa").update(pos=[127.5, 0, 10], yaw=0)),
        ("turned box over the edge", lambda i: element(i, "rug").update(pos=[1.3, 0, 60], yaw=45)),
        ("path over the edge", lambda i: element(i, "garden_path")["params"].update(points=[[-28.2, 0], [29.0, 0]])),
        ("floor vertex", lambda i: i["floors"][2]["polygon"][1].__setitem__(0, 128.5)),
        ("zone outside", lambda i: zone(i, "east_gate").update(pos=[128.0, 0, 58])),
    ],
)
@pytest.mark.spec("X-6")
def test_everything_lies_inside_the_column(house, why, fn):
    with pytest.raises(PlotError):
        plotinfo.validate(changed(house, fn), STD)


@pytest.mark.spec("X-6")
def test_column_edges(house):
    plotinfo.validate(changed(house, lambda i: element(i, "rug").update(pos=[1.15, 0, 60], yaw=0)), STD)
    plotinfo.validate(changed(house, lambda i: element(i, "rug").update(pos=[1.15, 0, 60], yaw=360)), STD)
    plotinfo.validate(changed(house, lambda i: i["floors"][2].update(y=-3.5)), STD)
    zone_far_up = changed(house, lambda i: zone(i, "desk").update(face=[-5, 99, 200]))  # hints may point outside
    plotinfo.validate(zone_far_up, STD)


@pytest.mark.parametrize(
    ("why", "fn"),
    [
        ("zone off its floors", lambda i: zone(i, "desk").update(pos=[70.0, 0, 70.0])),
        ("zone on another area's floor", lambda i: zone(i, "pond").update(area="studio")),
        ("one-way link", lambda i: zone(i, "garden_path")["links"].remove("east_gate")),
        ("unknown link", lambda i: zone(i, "desk")["links"].append("attic")),
        ("self link", lambda i: zone(i, "desk")["links"].append("desk")),
        ("gate far from its edge", lambda i: zone(i, "east_gate").update(pos=[126.9, 0, 58])),
        ("gate on the wrong edge", lambda i: zone(i, "east_gate").update(gate="west")),
        ("bad gate", lambda i: zone(i, "east_gate").update(gate="up")),
    ],
)
@pytest.mark.spec("X-15")
def test_zones_are_on_floors_and_linked_both_ways(house, why, fn):
    with pytest.raises(PlotError):
        plotinfo.validate(changed(house, fn), STD)


@pytest.mark.spec("X-15")
def test_gate_within_a_metre(meadow):
    plotinfo.validate(changed(meadow, lambda i: zone(i, "west_gate").update(pos=[1.0, 0, 58])), STD)
    with pytest.raises(PlotError, match="within 1 m"):
        plotinfo.validate(changed(meadow, lambda i: zone(i, "west_gate").update(pos=[1.01, 0, 58])), STD)


# ---- references, structure and bounds --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("why", "fn"),
    [
        ("unknown kind", lambda i: element(i, "sofa").update(kind="std/sofa@9")),
        ("bad kind id", lambda i: element(i, "sofa").update(kind="sofa")),
        ("bad params", lambda i: element(i, "sofa")["params"].update(colour="red")),
        ("long label", lambda i: element(i, "sofa")["params"].update(label="x" * 81)),
        ("bad param type", lambda i: element(i, "poster_1")["params"].update(variant="two")),
        ("missing param", lambda i: element(i, "ambient_garden")["params"].pop("events")),
        ("unknown zone", lambda i: element(i, "sofa").update(zone="attic")),
        ("unknown area", lambda i: element(i, "sofa").update(area="attic")),
        ("unknown spawn", lambda i: i.update(spawn="attic")),
        ("spawn not text", lambda i: i.update(spawn=["desk"])),
        ("duplicate element", lambda i: i["elements"].append(copy.deepcopy(element(i, "sofa")))),
        ("duplicate zone", lambda i: i["zones"].append(copy.deepcopy(zone(i, "desk")))),
        ("duplicate area", lambda i: i["areas"].append(copy.deepcopy(i["areas"][0]))),
        ("extra field", lambda i: i.update(owner="me")),
        ("extra element field", lambda i: element(i, "sofa").update(state={})),
        ("missing field", lambda i: i.pop("grants")),
        ("bad holder", lambda i: i.update(holder="me")),
        ("bad offset", lambda i: i.update(utc_offset=900)),
        ("bad yaw", lambda i: element(i, "sofa").update(yaw=400)),
        ("bad author", lambda i: element(i, "sofa").update(author="someone")),
        ("bad by", lambda i: element(i, "sofa").update(by="someone")),
        ("bad id", lambda i: element(i, "sofa").update(id="-sofa")),
        ("no areas", lambda i: i.update(areas=[])),
        ("bad posture", lambda i: zone(i, "desk").update(posture="lie")),
        ("too many slots", lambda i: zone(i, "sofa").update(slots=9)),
        ("nan", lambda i: element(i, "sofa").update(yaw=float("nan"))),
        ("asset not in plot", lambda i: element(i, "sofa").update(asset={"package": "a" * 64, "path": "m.glb"})),
        ("long title", lambda i: i.update(title="x" * 81)),
    ],
)
@pytest.mark.spec("X-16")
def test_invalid_information(house, why, fn):
    with pytest.raises(PlotError):
        plotinfo.validate(changed(house, fn), STD)


@pytest.mark.spec("X-4")
def test_values_are_checked_in_canonical_form(house):
    plotinfo.validate(changed(house, lambda i: element(i, "poster_1")["params"].update(variant=1.0)), STD)


@pytest.mark.spec("X-16")
def test_size_bounds(house):
    n = len(house["elements"])
    plotinfo.validate(house, STD, {"elements": n})
    with pytest.raises(TooLarge):
        plotinfo.validate(house, STD, {"elements": n - 1})
    size = len(canon.canonical(house))
    plotinfo.validate(house, STD, {"info_bytes": size})
    with pytest.raises(TooLarge):
        plotinfo.validate(house, STD, {"info_bytes": size - 1})


@pytest.mark.spec("X-22")
async def test_plot_kinds(house, holder):
    lamp = {
        "id": "plot/lamp",
        "label": "Paper lamp",
        "params": {"type": "object", "properties": {}, "additionalProperties": False},
        "state": {"type": "object", "properties": {"on": {"type": "boolean"}}},
        "initial": {"on": False},
        "bbox": [0.4, 1.2, 0.4],
        "uses": [{"id": "toggle", "label": "Toggle", "args": {"type": "object"}}],
        "script": "export function onUse(s) { return { state: { on: !s.on } }; }",
    }
    signed = await vocab.sign_kind(holder, lamp)
    el = await plotinfo.sign_element(
        holder, {"id": "lamp", "kind": "plot/lamp", "pos": [62.0, 0, 64.0], "yaw": 0, "area": "studio", "params": {}}
    )
    info = changed(house, lambda i: (i["kinds"].append(signed), i["elements"].append(el)))
    plotinfo.validate(info, STD)
    forged = changed(info, lambda i: i["kinds"][0].update(label="Someone else's lamp"))
    plotinfo.validate(forged, STD)  # a bad kind signature is unattributed, not invalid
    assert not vocab.kind_attributed(forged["kinds"][0]) and vocab.kind_attributed(info["kinds"][0])
    with pytest.raises(PlotError, match="unknown kind"):
        plotinfo.validate(changed(info, lambda i: i.update(kinds=[])), STD)
    with pytest.raises(PlotError, match="plot kind"):
        plotinfo.validate(changed(info, lambda i: i["kinds"][0].update(id="std/lamp@1")), STD)
    with pytest.raises(PlotError, match="twice"):
        plotinfo.validate(changed(info, lambda i: i["kinds"].append(copy.deepcopy(signed))), STD)


@pytest.mark.spec("X-30")
async def test_asset_references(house, holder):
    data = png(64, 64)
    m = await assets.sign_manifest(holder, [assets.file_entry("tex/sofa.png", "image/png", data)], "CC0-1.0")
    pid = assets.package_id(m)
    el = changed(element(house, "sofa"), lambda e: e.update(asset={"package": pid, "path": "tex/sofa.png"}))
    el = await plotinfo.sign_element(holder, el)
    info = changed(
        house, lambda i: (i["assets"].append(m), i["elements"].__setitem__(i["elements"].index(element(i, "sofa")), el))
    )
    plotinfo.validate(info, STD)
    with pytest.raises(PlotError, match="not a file"):
        plotinfo.validate(changed(info, lambda i: element(i, "sofa")["asset"].update(path="tex/other.png")), STD)
    with pytest.raises(PlotError, match="twice"):
        plotinfo.validate(changed(info, lambda i: i["assets"].append(copy.deepcopy(m))), STD)
    with pytest.raises(TooLarge):
        plotinfo.validate(info, STD, {"asset_plot_bytes": len(data) - 1})
    with pytest.raises(PlotError, match="manifest"):
        plotinfo.validate(changed(info, lambda i: i["assets"][0].update(licence="")), STD)


def png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">II5B", width, height, 8, 6, 0, 0, 0)
    return assets.PNG_SIGNATURE + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\0" * 16


# ---- [X-27] element definitions --------------------------------------------------------------------------------
@pytest.mark.spec("X-27")
async def test_element_signatures_cover_the_definition_only(house):
    sofa = element(house, "sofa")
    assert plotinfo.attributed(sofa)
    assert set(plotinfo.definition(sofa)) == {"kind", "params", "author"}
    moved = {**sofa, "pos": [62.0, 0, 65.0], "yaw": 45, "zone": "center", "area": "studio", "by": scoped().public_key}
    assert plotinfo.attributed(moved)  # placement is not covered
    for forged in (
        {**sofa, "params": {"label": "Not the original"}},
        {**sofa, "kind": "std/bench@1"},
        {**sofa, "author": scoped().public_key},
        {**sofa, "asset": {"package": "a" * 64, "path": "x.glb"}},
        {k: v for k, v in sofa.items() if k != "sig"},
    ):
        assert not plotinfo.attributed(forged)
    forged = changed(house, lambda i: element(i, "sofa")["params"].update(label="Forged"))
    plotinfo.validate(forged, STD)  # shown as unattributed, not refused [X-27]
    assert not plotinfo.attributed(element(forged, "sofa"))


# ---- [X-28] grants ---------------------------------------------------------------------------------------------
@pytest.mark.spec("X-28")
async def test_grants_signed_by_the_holder_count(house, holder):
    friend, stranger = scoped().public_key, scoped("grant")
    g = await plotinfo.make_grant(holder, friend, [60, 50, 72, 68], ["script", "build"], [0, 0])
    assert g["rights"] == ["build", "script"]
    by_other = await plotinfo.make_grant(stranger, friend, [0, 0, 10, 10], ["build"], [0, 0])
    elsewhere = await plotinfo.make_grant(holder, friend, [0, 0, 10, 10], ["build"], [1, 0])
    info = changed(house, lambda i: i["grants"].extend([g, by_other, elsewhere]))
    plotinfo.validate(info, STD)  # invalid grants are ignored, not fatal
    assert plotinfo.valid_grants(info) == [g]
    assert plotinfo.granted(info, friend, "build", [(61, 51), (71.9, 67)])
    assert not plotinfo.granted(info, friend, "build", [(59, 51)])
    assert plotinfo.granted(info, friend, "script") and not plotinfo.granted(info, stranger.public_key, "build")
    rebased = plotinfo.rebase(info, scoped().public_key)
    assert rebased["grants"] == []
    for bad in ({**g, "rights": ["fly"]}, {**g, "region": [10, 0, 5, 5]}, {**g, "region": [0, 0, 129, 5]}):
        with pytest.raises(PlotError):
            plotinfo.validate(changed(house, lambda i, b=bad: i["grants"].append(b)), STD)


@pytest.mark.spec("X-27")
async def test_remembered_signature_checks_are_by_the_exact_signed_bytes():
    author = scoped("element")
    el = await plotinfo.sign_element(
        author, {"id": "a", "kind": "std/box@1", "pos": [1.0, 0, 1.0], "yaw": 0, "area": "x", "params": {"size": [1]}}
    )
    assert plotinfo.attributed(el) and plotinfo.attributed({**el, "id": "b", "pos": [2.0, 0, 2.0]})  # placement
    assert not plotinfo.attributed({**el, "params": {"size": [2]}})  # the same signature over other params
    assert not plotinfo.attributed({**el, "author": scoped().public_key})
    assert plotinfo.attributed(el)
    big = await plotinfo.sign_element(author, {**el, "params": {"note": "x" * 200_000}})
    assert plotinfo.attributed(big) and not plotinfo.attributed({**big, "params": {"note": "y" * 200_000}})
    # remembered by a digest: what a hostile plot puts in its elements does not pile up in memory
    assert all(isinstance(k, bytes) and len(k) == 32 for k in plotinfo._ATTRIBUTED)


# ---- [X-13] changing hands -------------------------------------------------------------------------------------
@pytest.mark.spec("X-13")
async def test_rebase_keeps_authorship(house, holder, caplog):
    new = scoped().public_key
    banned = scoped("element")
    odd = await plotinfo.sign_element(
        banned, {"id": "odd", "kind": "std/box@1", "pos": [10.0, 0, 10.0], "yaw": 0, "area": "grounds", "params": {}}
    )
    gone = {**element(house, "sofa"), "id": "gone", "kind": "std/sofa@7"}
    info = changed(house, lambda i: i["elements"].extend([odd, gone]))
    # pin the level: another test may have quieted the "mindform" logger for the rest of the session
    with caplog.at_level(logging.WARNING, logger="mindform.xirang.plotinfo"):
        out = plotinfo.rebase(info, new, kinds=STD, denied={"authors": [banned.public_key]})
    assert out["holder"] == new and out["version"] == info["version"] + 1 and out["grants"] == []
    ids = [e["id"] for e in out["elements"]]
    assert "odd" not in ids and "gone" not in ids and len(ids) == len(house["elements"])
    assert all(e["author"] == holder.public_key and plotinfo.attributed(e) for e in out["elements"])
    assert "unknown kind" in caplog.text
    plotinfo.validate(out, STD)
    assert info["holder"] == holder.public_key  # the input is not changed
    # the former holder's words stay theirs [X-42]: areas, zones and the title are marked as by it
    assert {a.get("by") for a in out["areas"]} == {z.get("by") for z in out["zones"]} == {holder.public_key}
    assert out["title"] == info["title"] and out["title_by"] == holder.public_key and "by" not in info["areas"][0]


# ---- [X-17] snapshots ------------------------------------------------------------------------------------------
@pytest.mark.spec("X-17")
async def test_snapshots_are_signed_and_verified(house, holder):
    states = {"lanterns": {"lit": True}, "window": {"open": False}, "nobody": {"x": 1}}
    writers = {"lanterns": scoped().public_key}
    snap = await plotinfo.make_snapshot(holder, house, states, writers, version=3, time=1793000000)
    assert snap["states"] == {"lanterns": {"lit": True}, "window": {"open": False}}  # only elements of the plot
    assert snap["version"] == 3 and snap["holder"] == holder.public_key and snap["writers"] == writers
    assert plotinfo.verify_snapshot(snap, holder.public_key, (0, 0), STD)
    assert plotinfo.verify_snapshot(json.loads(json.dumps(snap)), holder.public_key, [0, 0])  # survives the wire
    assert not plotinfo.verify_snapshot(snap, scoped().public_key, (0, 0), STD)  # another holder in the registry
    assert not plotinfo.verify_snapshot(snap, holder.public_key, (1, 0), STD)
    for bad in (
        changed(snap, lambda s: s["states"]["lanterns"].update(lit=False)),
        changed(snap, lambda s: s.update(version=4)),
        changed(snap, lambda s: element(s["info"], "sofa").update(pos=[90.0, 0, 90.0])),
        changed(snap, lambda s: s.pop("writers")),
        "not a snapshot",
    ):
        assert not plotinfo.verify_snapshot(bad, holder.public_key, (0, 0), STD)
    assert plotinfo.snapshot_hash(snap) == canon.digest(canon.unsigned(snap))
    with pytest.raises(ValueError):
        await plotinfo.make_snapshot(scoped("snapshot"), house, {}, {}, version=0, time=0)


@pytest.mark.spec("X-17")
@pytest.mark.spec("X-6")
async def test_invalid_information_is_never_a_valid_snapshot(house, holder):
    bad = changed(house, lambda i: element(i, "sofa").update(pos=[127.9, 0, 64.0]))
    snap = await plotinfo.make_snapshot(holder, bad, {}, {}, version=1, time=0)
    assert canon.check_signed(holder.public_key, "snapshot", snap)
    assert not plotinfo.verify_snapshot(snap, holder.public_key, (0, 0), STD)


@pytest.mark.spec("X-16")
async def test_state_bounds(house, holder):
    plotinfo.check_states({"computer": {"on": True, "title": "x", "text": "y" * 4000}})
    with pytest.raises(TooLarge):
        plotinfo.check_states({"computer": {"on": True, "title": "x", "text": "y" * 4100}})
    many = {f"e{i}": {"t": "y" * 100} for i in range(20)}
    plotinfo.check_states(many, {"states_bytes": len(canon.canonical(many))})
    with pytest.raises(TooLarge):
        plotinfo.check_states(many, {"states_bytes": len(canon.canonical(many)) - 1})
    with pytest.raises(TooLarge):
        await plotinfo.make_snapshot(holder, house, {"computer": {"text": "y" * 5000}}, {}, version=1, time=0)
    big = {"computer": {"text": "y" * 4000}, "window": {"text": "y" * 4000}}
    snap = await plotinfo.make_snapshot(holder, house, big, {}, version=1, time=0)
    assert not plotinfo.verify_snapshot(snap, holder.public_key, (0, 0), STD, {"states_bytes": 6000})


@pytest.mark.spec("X-39")
async def test_published_view_leaves_out_denylisted_content(house, holder):
    banned = scoped("element")
    odd = await plotinfo.sign_element(
        banned, {"id": "odd", "kind": "std/box@1", "pos": [10.0, 0, 10.0], "yaw": 0, "area": "grounds", "params": {}}
    )
    info = changed(house, lambda i: i["elements"].append(odd))
    states = {"odd": {}, "window": {"open": True}, "lanterns": {"lit": True}}
    writers = {"odd": banned.public_key, "window": holder.public_key}
    window_script = vocab.kind_script_hash(STD.resolve("std/window@1"))
    deny = {"authors": [banned.public_key], "scripts": [window_script]}
    out, st, wr = plotinfo.filtered(info, states, writers, deny, STD)
    ids = {e["id"] for e in out["elements"]}
    assert "odd" not in ids and "window" not in ids and "lanterns" in ids
    assert st == {"lanterns": {"lit": True}} and wr == {}
    assert len(info["elements"]) == len(house["elements"]) + 1  # the full information is untouched
    plotinfo.validate(out, STD)
    same, st2, _ = plotinfo.filtered(info, states, writers, None, STD)
    assert same["elements"] == info["elements"] and st2 == states


# ---- review additions ------------------------------------------------------------------------------------------
async def path_plot(holder, pos, points, yaw=0, width=2.0) -> dict:
    info = plotinfo.blank((0, 0), holder.public_key)
    el = await plotinfo.sign_element(
        holder,
        {"id": "p", "kind": "std/path@1", "pos": pos, "yaw": yaw, "area": "land",
         "params": {"points": points, "width": width}},
    )  # fmt: skip
    info["elements"].append(el)
    return info


@pytest.mark.spec("X-6")
async def test_a_path_is_boxed_by_its_own_points(holder):
    """A path that starts at its position and runs one way fits as long as its points (turned by its yaw and widened
    by its width) do; the box need not be symmetric about the position."""
    plotinfo.validate(await path_plot(holder, [120.0, 0, 64.0], [[0, 0], [-100, 0]]), STD)
    plotinfo.validate(await path_plot(holder, [126.0, 0, 64.0], [[0, 0], [-100, 0], [-100, 50]]), STD)
    for pos, points, yaw in (
        ([120.0, 0, 64.0], [[0, 0], [-100, 0]], 180),  # turned round: now it runs east, out of the plot
        ([120.0, 0, 64.0], [[0, 0], [-100, 0]], 90),  # now it runs south: z = 164
        ([127.5, 0, 64.0], [[0, 0], [-100, 0]], 0),  # the width sticks out over the east edge
    ):
        with pytest.raises(PlotError, match="column"):
            plotinfo.validate(await path_plot(holder, pos, points, yaw), STD)
    corners = plotinfo.footprint({"pos": [10.0, 0, 20.0], "yaw": 90, "params": {}}, STD.resolve("std/sofa@1"))
    assert corners == geometry.footprint([10.0, 0, 20.0], 90, (2.0, 0.9, 0.85))


@pytest.mark.spec("X-30")
async def test_asset_manifests_must_be_signed_by_their_author(house, holder):
    data = png(8, 8)
    m = await assets.sign_manifest(holder, [assets.file_entry("a.png", "image/png", data)], "CC0-1.0")
    plotinfo.validate(changed(house, lambda i: i["assets"].append(m)), STD)
    impostor = scoped("asset")
    claimed = {**(await assets.sign_manifest(impostor, m["files"], "CC0-1.0")), "author": holder.public_key}
    unsigned = {**m, "licence": "MIT"}  # changed after signing
    for bad in (claimed, unsigned):
        with pytest.raises(PlotError, match="signature"):
            plotinfo.validate(changed(house, lambda i, b=bad: i["assets"].append(b)), STD)


@pytest.mark.parametrize(
    ("why", "fn"),
    [
        ("lone surrogate in a label", lambda i: i["areas"][0].update(label="Studio \ud800")),
        ("element id with a newline", lambda i: element(i, "sofa").update(id="sofa\n")),
        ("zone id with a newline", lambda i: zone(i, "garden_path").update(id="garden_path\n")),
        ("kind id with a newline", lambda i: element(i, "sofa").update(kind="std/sofa@1\n")),
        ("unhashable media type", lambda i: i["assets"].append({"files": [{"path": "a.png", "type": [], "size": 1,
                                                                            "sha256": "a" * 64}],
                                                                 "author": i["holder"], "licence": "MIT",
                                                                 "sig": "A" * 86 + "=="})),
        ("unhashable bbox parameter", lambda i: i["kinds"].append({**LAMP, "bbox": {"param": [], "default": [1, 1, 1]},
                                                                   "author": i["holder"], "sig": "A" * 86 + "=="})),
    ],
)  # fmt: skip
@pytest.mark.spec("X-16")
def test_malformed_information_is_a_plot_error(house, why, fn):
    """Whatever the information holds, validate answers with PlotError (what the server maps to invalid_plot)."""
    with pytest.raises(PlotError):
        plotinfo.validate(changed(house, fn), STD)


LAMP = {
    "id": "plot/lamp",
    "label": "Paper lamp",
    "params": {"type": "object", "properties": {}, "additionalProperties": False},
    "state": {"type": "object", "properties": {"on": {"type": "boolean"}}},
    "initial": {"on": False},
    "bbox": [0.4, 1.2, 0.4],
    "uses": [{"id": "toggle", "label": "Toggle", "args": {"type": "object"}}],
    "script": "export function onUse(s) { return { state: { on: !s.on } }; }",
}


@pytest.mark.spec("X-16")
def test_state_without_canonical_form_is_a_plot_error():
    with pytest.raises(PlotError):
        plotinfo.check_states({"computer": {"on": True, "title": "x", "text": "\udc00"}})
    with pytest.raises(PlotError):
        plotinfo.check_states({"computer": {"text": float("nan")}})


@pytest.mark.spec("X-15")
def test_zones_on_many_floors(holder):
    """A zone is on a floor when one of its area's floors holds it, wherever that floor is in the list; floors are
    culled by their bounds, which must not change the answer (edges count as on the floor)."""
    info = plotinfo.blank((0, 0), holder.public_key)
    far = [{"area": "land", "polygon": [[1, 1], [3, 1], [2, 3]], "y": 0} for _ in range(200)]
    info["floors"] = [*far, {"area": "land", "polygon": [[0, 0], [128, 0], [128, 128], [0, 128]], "y": 0}]
    plotinfo.validate(info, STD)
    corner = {"id": "corner", "area": "land", "label": "On a corner", "pos": [3.0, 0, 1.0], "links": []}
    tri = {"area": "land", "polygon": [[1, 1], [3, 1], [2, 3]], "y": 0}
    info = plotinfo.blank((0, 0), holder.public_key)
    info["floors"] = [tri]
    info["zones"] = [corner]
    del info["spawn"]
    plotinfo.validate(info, STD)  # on a vertex
    info["zones"] = [{**corner, "pos": [2.5, 0, 2.0]}]  # on the edge from (3, 1) to (2, 3)
    plotinfo.validate(info, STD)
    info["zones"] = [{**corner, "pos": [2.6, 0, 2.0]}]
    with pytest.raises(PlotError, match="not on a floor"):
        plotinfo.validate(info, STD)


@pytest.mark.spec("X-15")
def test_floor_lookup_agrees_with_geometry():
    import random

    rnd = random.Random(7)
    shapes = [
        [[0, 0], [10, 0], [10, 10], [0, 10]],
        [[0, 0], [10, 10], [10, 0], [0, 10]],  # a bow tie (self-intersecting)
        [[k * 2.0, 0.0 if k % 2 == 0 else 20.0] for k in range(11)] + [[20.0, 20.0]],  # a comb
        [[5, 0], [10, 5], [5, 10], [0, 5]],
    ]
    for shape in shapes:
        polys = plotinfo._polygons([shape])
        for _ in range(3000):
            x, z = rnd.uniform(-1, 21), rnd.uniform(-1, 21)
            if rnd.random() < 0.3:
                x = float(round(x))
            if rnd.random() < 0.3:
                z = float(round(z))
            assert plotinfo._on_floor(x, z, polys) == geometry.point_in_polygon(x, z, shape), (shape, x, z)


@pytest.mark.spec("X-39")
async def test_published_view_leaves_out_denylisted_packages_and_plot_kinds(house, holder):
    banned = scoped("kind", "element", "asset")
    lamp = await vocab.sign_kind(banned, LAMP)
    own = await vocab.sign_kind(holder, {**LAMP, "id": "plot/own_lamp"})
    data = png(8, 8)
    m = await assets.sign_manifest(holder, [assets.file_entry("a.png", "image/png", data)], "CC0-1.0")
    pid = assets.package_id(m)

    async def placed(eid, kind, **extra):
        return await plotinfo.sign_element(
            holder,
            {"id": eid, "kind": kind, "pos": [10.0, 0, 10.0], "yaw": 0, "area": "grounds", "params": {}, **extra},
        )

    els = [
        await placed("lamp_1", "plot/lamp"),
        await placed("own_1", "plot/own_lamp"),
        await placed("skinned", "std/box@1", asset={"package": pid, "path": "a.png"}),
    ]
    info = changed(house, lambda i: (i["kinds"].extend([lamp, own]), i["assets"].append(m), i["elements"].extend(els)))
    plotinfo.validate(info, STD)
    by_author, _, _ = plotinfo.filtered(info, {}, {}, {"authors": [banned.public_key]}, STD)
    assert [k["id"] for k in by_author["kinds"]] == ["plot/own_lamp"]
    ids = {e["id"] for e in by_author["elements"]}
    assert "lamp_1" not in ids and {"own_1", "skinned"} <= ids
    by_script, _, _ = plotinfo.filtered(info, {}, {}, {"scripts": [vocab.script_hash(LAMP["script"])]}, STD)
    assert by_script["kinds"] == [] and not {"lamp_1", "own_1"} & {e["id"] for e in by_script["elements"]}
    by_package, st, _ = plotinfo.filtered(info, {"skinned": {}, "sofa": {}}, {}, {"assets": [pid]}, STD)
    assert by_package["assets"] == [] and "skinned" not in {e["id"] for e in by_package["elements"]}
    assert st == {"sofa": {}}
    for view in (by_author, by_script, by_package):
        plotinfo.validate(view, STD)  # the published view is itself valid information


@pytest.mark.spec("X-16")
def test_floor_vertices_are_bounded(holder):
    """At most MAX_FLOOR_VERTICES floor vertices per plot, so validating zones on floors stays cheap."""
    import math

    info = plotinfo.blank((0, 0), holder.public_key)
    ring = [[64 + 30 * math.cos(2 * math.pi * k / 64), 64 + 30 * math.sin(2 * math.pi * k / 64)] for k in range(64)]
    square = info["floors"][0]["polygon"]  # the whole plot (4 vertices): every zone stays on a floor
    info["floors"] = [info["floors"][0]] + [{"area": "land", "polygon": ring, "y": 0} for _ in range(31)]
    info["floors"].append({"area": "land", "polygon": ring[:60], "y": 0})
    assert sum(len(f["polygon"]) for f in info["floors"]) == 2048 and len(square) == 4
    plotinfo.validate(info, STD)  # 2048 vertices: still fine
    info["floors"].append({"area": "land", "polygon": ring[:3], "y": 0})
    with pytest.raises(PlotError, match="vertices"):
        plotinfo.validate(info, STD)
