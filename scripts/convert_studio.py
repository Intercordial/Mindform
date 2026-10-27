"""Historical, one-off: how the M6 layout (world/studio.json + world/ambient.json) became the Xirang plot templates.

It wrote world/plots/house.json (the genesis plot (0, 0), Sora's house) and world/plots/meadow.json (plot (1, 0)).
Positions moved from the house frame (centred on the studio) into plot-local coordinates by OFFSET; element
definitions are unsigned here: the house signs them with the steward key when it seeds a plot.

The M6 sources were removed in M7 (wave 3b): the templates in world/plots/ are the source now and are edited
directly. The script is kept as their provenance; it runs only against a checkout that still has the M6 files
(`git show <rev>:world/studio.json`), and otherwise exits with a note.

    uv run python scripts/convert_studio.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFFSET = (64.0, 0.0, 64.0)


def at(p: list[float]) -> list[float]:
    return [round(p[0] + OFFSET[0], 3), round(p[1] + OFFSET[1], 3), round(p[2] + OFFSET[2], 3)]


def rect(x0: float, z0: float, x1: float, z1: float) -> list[list[float]]:
    return [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]


def path_element(eid: str, area: str, points: list[list[float]], width: float) -> dict:
    """A std/path element: its pos is the centre of the points' bounding box, the points are relative to it."""
    xs, zs = [p[0] for p in points], [p[1] for p in points]
    cx, cz = round((min(xs) + max(xs)) / 2, 3), round((min(zs) + max(zs)) / 2, 3)
    rel = [[round(x - cx, 3), round(z - cz, 3)] for x, z in points]
    return {"id": eid, "kind": "std/path@1", "pos": [cx, 0, cz], "yaw": 0, "area": area,
            "params": {"points": rel, "width": width}}  # fmt: skip


def mesh(ids: list[str]) -> dict[str, set[str]]:
    return {i: {j for j in ids if j != i} for i in ids}


def house() -> dict:
    studio = json.loads((ROOT / "world" / "studio.json").read_text(encoding="utf-8"))
    ambient = json.loads((ROOT / "world" / "ambient.json").read_text(encoding="utf-8"))
    zones = []
    for z in studio["zones"]:
        out = {k: v for k, v in z.items() if k not in ("instrument",)}
        for key in ("pos", "face", "seat"):
            if key in out:
                out[key] = at(out[key])
        zones.append(out)
    # the way out: a path from the garden's east side to a gate on the plot's east edge
    zones.append({"id": "garden_path", "area": "grounds", "label": "On the path east of the garden",
                  "pos": [72.5, 0, 58.0], "face": [80.0, 1.2, 58.0]})  # fmt: skip
    zones.append({"id": "east_gate", "area": "grounds", "label": "At the east gate (to the meadow)",
                  "pos": [127.4, 0, 58.0], "face": [128.0, 1.2, 58.0], "gate": "east"})  # fmt: skip
    by_area: dict[str, list[str]] = {}
    for z in zones:
        by_area.setdefault(z["area"], []).append(z["id"])
    links = {}
    for area, ids in by_area.items():
        if area != "grounds":
            links.update(mesh(ids))
    links["garden_path"] = {"east_gate"}
    links["east_gate"] = {"garden_path"}
    for a, b in (("window", "engawa"), ("corridor", "garden_path")):  # the sliding door; the corridor's end
        links[a].add(b)
        links[b].add(a)
    for z in zones:
        z["links"] = sorted(links[z["id"]])

    elements = [
        {"id": "studio_room", "kind": "std/room@1", "pos": [64.0, 0, 64.0], "yaw": 0, "area": "studio",
         "params": {"label": "Studio", "size": studio["room"]["size"]}},
        {"id": "garden", "kind": "std/spring_garden@1", "pos": [64.0, 0, 64.0], "yaw": 0, "area": "garden",
         "params": {"label": "Spring garden"}},
    ]  # fmt: skip
    kinds = {"computer": "computer", "window": "window", "bookshelf": "bookshelf",
             "keyboard_instrument": "keyboard_instrument", "sofa": "sofa", "weeping_cherry": "weeping_cherry",
             "koi_pond": "koi_pond", "stone_lantern": "stone_lantern", "koto": "koto"}  # fmt: skip
    for o in studio["objects"]:
        el = {"id": o["id"], "kind": f"std/{kinds[o['kind']]}@1", "pos": at(o["pos"]), "yaw": o.get("yaw", 0),
              "area": o["area"], "zone": o["zone"], "params": {"label": o["label"]}}  # fmt: skip
        if o["id"] == "lanterns":
            el["params"]["notify"] = ["ambient_garden", "ambient_studio"]
        elements.append(el)
    counts: dict[str, int] = {}
    for d in studio["decor"]:
        kind = d["kind"]
        n = counts[kind] = counts.get(kind, 0) + 1
        same = sum(1 for x in studio["decor"] if x["kind"] == kind)
        el = {"id": kind if same == 1 else f"{kind}_{n}", "kind": f"std/{kind}@1", "pos": at(d["pos"]),
              "yaw": d.get("yaw", 0), "area": "studio", "params": {}}  # fmt: skip
        if kind == "plant_tall":
            el["params"]["seed"] = n - 1
        if kind == "poster":
            el["params"]["variant"] = d.get("variant", 0)
        if kind == "fairy_lights":
            el["params"]["span"] = studio["room"]["size"][0]
        elements.append(el)
    for area, pos in (("studio", [64.35, 2.6, 64.55]), ("garden", [64.35, 3.0, 58.25])):
        events = []
        for e in ambient:
            if e["area"] != area:
                continue
            ev = {k: e[k] for k in ("id", "text", "times", "weight") if k in e}
            ev["effect"] = e.get("effect") or "none"
            if e.get("requires"):
                ev["requires"] = e["requires"]
            events.append(ev)
        elements.append({"id": f"ambient_{area}", "kind": "std/ambient@1", "pos": pos, "yaw": 0, "area": area,
                         "params": {"events": events}})  # fmt: skip
    elements.append(path_element("garden_path", "grounds", [[70.6, 58.0], [127.0, 58.0]], 1.6))

    return {
        "title": studio["title"],
        "utc_offset": 480,
        "spawn": "garden_path",
        "areas": [*studio["areas"], {"id": "grounds", "label": "Grounds", "kind": "outdoor",
                                     "note": "open land around the house; a path leads east to the meadow"}],
        "floors": [
            {"area": "studio", "polygon": rect(60.8, 61.4, 67.2, 66.6), "y": 0},
            {"area": "garden", "polygon": rect(57.6, 51.4, 70.1, 61.4), "y": -0.45},
            {"area": "grounds", "polygon": rect(0, 0, 128, 128), "y": 0},
        ],
        "zones": zones,
        "elements": elements,
        "kinds": [],
        "assets": [],
        "grants": [],
    }  # fmt: skip


def meadow() -> dict:
    zones = [
        {"id": "west_gate", "label": "At the west gate (to Sora's house)", "pos": [0.6, 0, 58.0],
         "face": [-1.0, 1.2, 58.0], "gate": "west"},
        {"id": "path", "label": "On the path by the signpost", "pos": [8.0, 0, 58.0], "face": [9.0, 1.2, 56.0]},
        {"id": "center", "label": "In the middle of the meadow", "pos": [40.0, 0, 60.0], "face": [46.0, 1.2, 64.0]},
        {"id": "well", "label": "By the old well", "pos": [36.0, 0, 66.0], "face": [36.0, 0.8, 68.0]},
        {"id": "bench", "label": "On the bench under the trees", "pos": [46.0, 0, 54.0], "face": [46.0, 1.1, 60.0],
         "posture": "sit", "hands": "lap", "seat": [46.0, 0.45, 53.4], "slots": 2, "slot_spacing": 0.6},
        {"id": "tree", "label": "Under the big tree", "pos": [30.0, 0, 50.0], "face": [28.0, 2.0, 48.0]},
    ]  # fmt: skip
    inner = [z["id"] for z in zones if z["id"] != "west_gate"]
    links = mesh(inner)
    links["west_gate"] = {"path"}
    links["path"].add("west_gate")
    for z in zones:
        z["area"] = "meadow"
        z["links"] = sorted(links[z["id"]])
    elements = [
        {"id": "well", "kind": "std/well@1", "pos": [36.0, 0, 68.0], "yaw": 0, "area": "meadow", "zone": "well",
         "params": {"label": "Old stone well"}},
        {"id": "bench", "kind": "std/bench@1", "pos": [46.0, 0, 53.2], "yaw": 0, "area": "meadow", "zone": "bench",
         "params": {"label": "Wooden bench"}},
        {"id": "big_tree", "kind": "std/tree@1", "pos": [28.0, 0, 47.5], "yaw": 0, "area": "meadow", "zone": "tree",
         "params": {"label": "Big camphor tree", "height": 9.0, "seed": 1}},
        {"id": "tree_2", "kind": "std/tree@1", "pos": [52.0, 0, 50.0], "yaw": 40, "area": "meadow",
         "params": {"height": 6.5, "seed": 2}},
        {"id": "tree_3", "kind": "std/tree@1", "pos": [41.0, 0, 46.0], "yaw": 110, "area": "meadow",
         "params": {"height": 5.5, "seed": 3}},
        {"id": "signpost", "kind": "std/sign@1", "pos": [9.0, 0, 56.0], "yaw": 0, "area": "meadow", "zone": "path",
         "params": {"text": "East meadow / 东边的草地"}},
        path_element("meadow_path", "meadow", [[0.9, 58.0], [40.0, 60.0]], 1.4),
    ]  # fmt: skip
    return {
        "title": "East meadow",
        "utc_offset": 480,
        "spawn": "path",
        "areas": [{"id": "meadow", "label": "East meadow", "kind": "outdoor",
                   "note": "an open meadow east of Sora's house, with an old well and a bench under the trees"}],
        "floors": [{"area": "meadow", "polygon": rect(0, 0, 128, 128), "y": 0}],
        "zones": zones,
        "elements": elements,
        "kinds": [],
        "assets": [],
        "grants": [],
    }  # fmt: skip


def main() -> None:
    missing = [f for f in ("studio.json", "ambient.json") if not (ROOT / "world" / f).exists()]
    if missing:
        raise SystemExit(
            f"world/{' and world/'.join(missing)} no longer exist (removed in M7): world/plots/*.json are the source "
            "now; this converter only documents where they came from."
        )
    out = ROOT / "world" / "plots"
    out.mkdir(parents=True, exist_ok=True)
    for name, plot in (("house", house()), ("meadow", meadow())):
        path = out / f"{name}.json"
        path.write_text(json.dumps(plot, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}: {len(plot['zones'])} zones, {len(plot['elements'])} elements")


if __name__ == "__main__":
    main()
