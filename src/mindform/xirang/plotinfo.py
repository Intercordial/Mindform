"""Plot information, grants and snapshots ([X-6], [X-15], [X-16], [X-17], [X-27], [X-28]).

A plot's information says what is there: areas (the scope of hearing), floors
(walkable polygons), zones (named positions on floors, linked into a
navigation graph; gates on the plot's edges), elements (placed instances of
kinds, each definition signed by its author), the plot's own kinds, asset
package manifests and grants. Element state lives beside the information; a
snapshot, signed by the holder, carries both.

`validate` decides whether information may be served. Signatures of element
definitions are not part of it: an element whose signature fails is shown and
perceived as unattributed (`attributed`), and a grant not signed by the current
holder is ignored (`valid_grants`); neither makes the plot invalid.
"""

from __future__ import annotations

import copy
import hashlib
import logging
import math
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from mindform import schema_check
from mindform.xirang import assets, canon, geometry
from mindform.xirang.assets import AssetError, check_manifest, package_id, total_bytes
from mindform.xirang.canon import CanonError, ScopedSigner
from mindform.xirang.geometry import PLOT_EDGE, SIDES, in_column, in_rect, is_plot
from mindform.xirang.registry import DEFAULT_PARAMS as GENESIS_PARAMS
from mindform.xirang.vocab import (
    KIND_ID_RE,
    PATH_KIND,
    Denied,
    KindResolver,
    VocabError,
    check_kind,
    doc_hash,
    extent,
    finite,
    params_schema,
    text_ok,
    valid_hash,
    valid_id,
    valid_key,
    valid_sig,
)

log = logging.getLogger(__name__)

PlotInfo = dict[str, Any]
PLOT_PARAMS = ("elements", "info_bytes", "state_bytes", "states_bytes", "asset_file_bytes", "asset_plot_bytes")
DEFAULT_PARAMS: dict[str, int] = {k: GENESIS_PARAMS[k] for k in PLOT_PARAMS}  # the genesis values (spec §11)
MAX_AREAS, MAX_FLOORS, MAX_ZONES = 64, 256, 512
MAX_FLOOR_VERTICES = 2048  # all floors of a plot together: bounds the zone-on-floor work of every validation
MAX_KINDS, MAX_ASSETS, MAX_GRANTS = 64, 64, 64
MAX_LINKS = 32
MAX_LABEL, MAX_TITLE, MAX_AREA_KIND, MAX_NOTE, MAX_ASSET_PATH = 80, 80, 32, 300, 200
UTC_OFFSETS = (-720, 840)  # minutes
GATE_REACH = 1.0  # a gate zone lies within this many metres of its edge
POSTURES = ("stand", "sit")
HANDS = ("rest", "lap", "desk", "keys")
RIGHTS = (["build"], ["script"], ["build", "script"])
MAX_SAFE = 2**53

INFO_FIELDS = (
    ("plot", "holder", "version", "utc_offset", "areas", "floors", "zones", "elements", "kinds", "assets", "grants"),
    ("title", "spawn", "title_by"),  # title_by: who named the plot, when not the holder (a former one) [X-42]
)
AREA_FIELDS = (("id", "label"), ("kind", "note", "by"))  # by: who wrote it, when not the holder [X-42]
FLOOR_FIELDS = (("area", "polygon", "y"), ())
ZONE_FIELDS = (
    ("id", "area", "label", "pos", "links"),
    ("face", "posture", "gate", "seat", "hands", "slots", "slot_spacing", "by"),
)
ELEMENT_FIELDS = (("id", "kind", "pos", "yaw", "params", "author", "sig", "area"), ("asset", "zone", "by"))
GRANT_FIELDS = (("to", "region", "rights", "plot", "sig"), ())
SNAPSHOT_FIELDS = frozenset({"plot", "version", "time", "holder", "info", "states", "writers", "sig"})


class PlotError(ValueError):
    """Plot information (or a snapshot) that may not be served; the message says why."""


class TooLarge(PlotError):
    """Plot information or state over a size bound of the genesis ([X-16])."""


def limits(params: Mapping[str, Any] | None = None) -> dict[str, int]:
    """The genesis size bounds, with defaults for what `params` does not set."""
    return {**DEFAULT_PARAMS, **{k: int(v) for k, v in (params or {}).items() if k in DEFAULT_PARAMS}}


# ---- small checks --------------------------------------------------------------------------------------------
def _need(ok: Any, why: str) -> None:
    if not ok:
        raise PlotError(why)


def _fields(obj: Any, spec: tuple[tuple[str, ...], tuple[str, ...]], what: str) -> None:
    required, optional = spec
    _need(isinstance(obj, dict), f"{what} must be an object")
    missing = [f for f in required if f not in obj]
    extra = sorted(set(obj) - set(required) - set(optional))
    _need(not missing, f"{what}: missing {', '.join(missing)}")
    _need(not extra, f"{what}: unexpected fields {', '.join(extra)}")


def _vec(v: Any, n: int) -> bool:
    return isinstance(v, list) and len(v) == n and all(finite(x) for x in v)


def _local(pos: Any) -> bool:
    """A local position [x, y, z] with x, z in [0, 128) [X-6]."""
    return _vec(pos, 3) and in_column(pos[0], pos[2])


def _int(v: Any, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _list(v: Any, lo: int, hi: int) -> bool:
    return isinstance(v, list) and lo <= len(v) <= hi


def _member(v: Any, collection: Any) -> bool:
    return isinstance(v, str) and v in collection


def _unique(ids: Sequence[str], what: str) -> None:
    seen: set[str] = set()
    for i in ids:
        _need(i not in seen, f"{what} id {i!r} is used twice")
        seen.add(i)


def near_edge(side: str, x: float, z: float, reach: float = GATE_REACH) -> bool:
    """Is local (x, z) within `reach` metres of the plot's edge on `side`?"""
    return {"east": PLOT_EDGE - x, "west": x, "south": PLOT_EDGE - z, "north": z}[side] <= reach


# ---- validation ----------------------------------------------------------------------------------------------
def validate(info: Any, kinds: KindResolver | None = None, params: Mapping[str, Any] | None = None) -> None:
    """Raise PlotError (TooLarge for size bounds) unless the information may be served.

    `kinds` resolves the vocabulary (default: the bundled standard kinds); the plot's own kinds always come from
    `info`. Values are checked in their canonical form, as they are signed."""
    lim = limits(params)
    try:
        info = canon.normalize(info)
        size = len(canon.canonical(info))
    except (CanonError, UnicodeError) as exc:  # UnicodeError: a string with a lone surrogate
        raise PlotError(f"no canonical encoding: {exc}") from exc
    if size > lim["info_bytes"]:
        raise TooLarge(f"plot information is {size} bytes, over the limit of {lim['info_bytes']} [X-16]")
    _fields(info, INFO_FIELDS, "plot information")
    _need(is_plot(info["plot"]), "plot must be [i, j]")
    _need(valid_key(info["holder"]), "holder must be a public key")
    _need(_int(info["version"], 0, MAX_SAFE - 1), "version must be a non-negative integer")
    _need(_int(info["utc_offset"], *UTC_OFFSETS), "utc_offset must be minutes in -720..840")
    _need(text_ok(info.get("title", ""), MAX_TITLE), f"title must be at most {MAX_TITLE} characters")
    _need("title_by" not in info or valid_key(info["title_by"]), "title_by must be a public key")
    elements = info["elements"]
    _need(isinstance(elements, list), "elements must be a list")
    if len(elements) > lim["elements"]:
        raise TooLarge(f"{len(elements)} elements, over the limit of {lim['elements']} [X-16]")

    areas = _check_areas(info["areas"])
    zones = _check_zones(info["zones"], areas, _check_floors(info["floors"], areas))
    if "spawn" in info:
        _need(_member(info["spawn"], zones), f"spawn {info['spawn']!r} is not a zone")
    plot_kinds = _check_kinds(info["kinds"])
    packages = _check_assets(info["assets"], lim)
    _check_grants(info["grants"])
    resolver = (kinds if kinds is not None else KindResolver.std()).with_plot(plot_kinds)
    for el in elements:
        _check_element(el, areas, zones, packages, resolver)
    _unique([el["id"] for el in elements], "element")


def _check_areas(areas: Any) -> set[str]:
    _need(_list(areas, 1, MAX_AREAS), f"areas must be a list of 1..{MAX_AREAS}")
    for a in areas:
        _fields(a, AREA_FIELDS, "area")
        _need(valid_id(a["id"]), f"bad area id {a['id']!r}")
        _need(text_ok(a["label"], MAX_LABEL, 1), f"area {a['id']}: label must be 1..{MAX_LABEL} characters")
        _need(text_ok(a.get("kind", "x"), MAX_AREA_KIND, 1), f"area {a['id']}: kind must be 1..{MAX_AREA_KIND} chars")
        _need(text_ok(a.get("note", ""), MAX_NOTE), f"area {a['id']}: note must be at most {MAX_NOTE} characters")
        _need("by" not in a or valid_key(a["by"]), f"area {a['id']}: by must be a public key")
    ids = [a["id"] for a in areas]
    _unique(ids, "area")
    return set(ids)


def _check_floors(floors: Any, areas: set[str]) -> dict[str, list[list[list[float]]]]:
    """Floors by area (their polygons)."""
    _need(_list(floors, 1, MAX_FLOORS), f"floors must be a list of 1..{MAX_FLOORS}")
    by_area: dict[str, list[list[list[float]]]] = {}
    for i, f in enumerate(floors):
        _fields(f, FLOOR_FIELDS, f"floor {i}")
        _need(_member(f["area"], areas), f"floor {i}: unknown area {f['area']!r}")
        poly = f["polygon"]
        _need(_list(poly, 3, 64) and all(_vec(p, 2) for p in poly), f"floor {i}: polygon must be 3..64 points [x, z]")
        _need(
            all(0 <= p[0] <= PLOT_EDGE and 0 <= p[1] <= PLOT_EDGE for p in poly),
            f"floor {i}: a vertex lies outside the plot's column [X-6]",
        )
        _need(finite(f["y"]), f"floor {i}: y must be a number")
        by_area.setdefault(f["area"], []).append(poly)
    vertices = sum(len(f["polygon"]) for f in floors)
    _need(vertices <= MAX_FLOOR_VERTICES, f"the floors have {vertices} vertices (at most {MAX_FLOOR_VERTICES})")
    return by_area


EPS = 1e-9  # geometry.point_in_polygon's tolerance: points on an edge count as inside


Polygons = list[tuple[float, float, float, float, list[float], list[float]]]  # bounds, then xs and zs


def _polygons(polys: list[list[list[float]]]) -> Polygons:
    out = []
    for poly in polys:
        xs, zs = [p[0] for p in poly], [p[1] for p in poly]
        out.append((min(xs) - EPS, min(zs) - EPS, max(xs) + EPS, max(zs) + EPS, xs, zs))
    return out


def _on_floor(x: float, z: float, polygons: Polygons) -> bool:
    """Is (x, z) in one of the polygons? The same answer as geometry.point_in_polygon (even-odd, edges inside),
    but with bounding-box culling and edges outside the point's z skipped, since validate runs it for every zone
    against every floor of its area (up to 512 x 256 x 64 edges)."""
    for x0, z0, x_1, z_1, xs, zs in polygons:
        if not (x0 <= x <= x_1 and z0 <= z <= z_1):
            continue
        inside = False
        x1, z1 = xs[-1], zs[-1]
        for x2, z2 in zip(xs, zs, strict=True):
            # an edge whose z-range (widened by EPS) misses z neither holds the point nor crosses its ray; when
            # both ends lie on one side of z, the point can only be on the edge if z is within EPS of an end
            crosses = (z1 > z) != (z2 > z)
            if (crosses or abs(z - z1) <= EPS or abs(z - z2) <= EPS) and (
                abs((x - x1) * (z2 - z1) - (z - z1) * (x2 - x1)) < EPS
                and (x1 if x1 < x2 else x2) - EPS <= x <= (x2 if x1 < x2 else x1) + EPS
            ):
                return True
            if crosses and x < x1 + (z - z1) * (x2 - x1) / (z2 - z1):
                inside = not inside
            x1, z1 = x2, z2
        if inside:
            return True
    return False


def _check_zones(zones: Any, areas: set[str], floors: dict[str, list[list[list[float]]]]) -> dict[str, dict]:
    _need(_list(zones, 1, MAX_ZONES), f"zones must be a list of 1..{MAX_ZONES}")
    polygons = {area: _polygons(polys) for area, polys in floors.items()}
    for z in zones:
        _fields(z, ZONE_FIELDS, "zone")
        zid = z["id"]
        _need(valid_id(zid), f"bad zone id {zid!r}")
        _need(_member(z["area"], areas), f"zone {zid}: unknown area {z['area']!r}")
        _need(text_ok(z["label"], MAX_LABEL, 1), f"zone {zid}: label must be 1..{MAX_LABEL} characters")
        _need("by" not in z or valid_key(z["by"]), f"zone {zid}: by must be a public key")
        _need(_local(z["pos"]), f"zone {zid}: pos must be [x, y, z] inside the plot's column [X-6]")
        for hint in ("face", "seat"):  # presentation hints may point outside the column
            _need(hint not in z or _vec(z[hint], 3), f"zone {zid}: {hint} must be [x, y, z]")
        _need(z.get("posture", "stand") in POSTURES, f"zone {zid}: posture must be one of {POSTURES}")
        _need(z.get("hands", "rest") in HANDS, f"zone {zid}: hands must be one of {HANDS}")
        _need(_int(z.get("slots", 1), 1, 8), f"zone {zid}: slots must be 1..8")
        sp = z.get("slot_spacing", 1.0)
        _need(finite(sp) and 0.2 <= sp <= 2.0, f"zone {zid}: slot_spacing must be 0.2..2.0")
        links = z["links"]
        _need(_list(links, 0, MAX_LINKS) and all(isinstance(x, str) for x in links), f"zone {zid}: bad links")
        _need(len(set(links)) == len(links) and zid not in links, f"zone {zid}: links repeat or link to itself")
        x, _, zz = z["pos"]
        _need(
            _on_floor(x, zz, polygons.get(z["area"], [])),
            f"zone {zid}: pos is not on a floor of area {z['area']} [X-15]",
        )
        if "gate" in z:
            _need(_member(z["gate"], SIDES), f"zone {zid}: gate must be one of {sorted(SIDES)}")
            _need(near_edge(z["gate"], x, zz), f"zone {zid}: a {z['gate']} gate must be within 1 m of that edge [X-15]")
    _unique([z["id"] for z in zones], "zone")
    by_id = {z["id"]: z for z in zones}
    for z in zones:
        for other in z["links"]:
            _need(other in by_id, f"zone {z['id']}: links to unknown zone {other!r}")
            _need(z["id"] in by_id[other]["links"], f"zone {z['id']} links to {other} but not back [X-15]")
    return by_id


def _check_kinds(kinds: Any) -> list[dict]:
    _need(_list(kinds, 0, MAX_KINDS), f"kinds must be a list of at most {MAX_KINDS}")
    for k in kinds:
        try:
            check_kind(k, std=False)
        except VocabError as exc:
            raise PlotError(f"plot kind: {exc}") from exc
    _unique([k["id"] for k in kinds], "kind")
    return kinds


def _check_assets(manifests: Any, lim: dict[str, int]) -> dict[str, set[str]]:
    """Packages by id (their file paths)."""
    _need(_list(manifests, 0, MAX_ASSETS), f"assets must be a list of at most {MAX_ASSETS} manifests")
    packages: dict[str, set[str]] = {}
    for m in manifests:
        try:
            check_manifest(m, lim)
        except AssetError as exc:
            raise PlotError(f"asset manifest: {exc}") from exc
        pid = package_id(m)
        # [X-30] a package is a manifest signed by its author; unlike an element definition there is nothing to
        # show unattributed, and the denylist's `authors` only means something for packages if the author is real
        _need(assets.attributed(m), f"asset package {pid[:12]}: the manifest's signature by its author fails [X-30]")
        _need(pid not in packages, f"asset package {pid[:12]} is listed twice")
        packages[pid] = {f["path"] for f in m["files"]}
    if total_bytes(manifests) > lim["asset_plot_bytes"]:
        raise TooLarge(f"asset packages exceed {lim['asset_plot_bytes']} bytes in this plot")
    return packages


def _check_grants(grants: Any) -> None:
    _need(_list(grants, 0, MAX_GRANTS), f"grants must be a list of at most {MAX_GRANTS}")
    for g in grants:
        _fields(g, GRANT_FIELDS, "grant")
        _need(valid_key(g["to"]), "grant: to must be a public key")
        r = g["region"]
        _need(
            _vec(r, 4) and all(0 <= v <= PLOT_EDGE for v in r) and r[0] < r[2] and r[1] < r[3],
            "grant: region must be [x0, z0, x1, z1] inside the plot with x0 < x1, z0 < z1",
        )
        _need(g["rights"] in RIGHTS, f"grant: rights must be one of {RIGHTS}")
        _need(is_plot(g["plot"]), "grant: plot must be [i, j]")
        _need(valid_sig(g["sig"]), "grant: sig must be a signature")


def _check_element(
    el: Any, areas: set[str], zones: dict[str, dict], packages: dict[str, set[str]], kinds: KindResolver
) -> None:
    _fields(el, ELEMENT_FIELDS, "element")
    eid = el["id"]
    _need(valid_id(eid), f"bad element id {eid!r}")
    _need(isinstance(el["kind"], str) and KIND_ID_RE.match(el["kind"]), f"element {eid}: bad kind id {el['kind']!r}")
    _need(_local(el["pos"]), f"element {eid}: pos must be [x, y, z] inside the plot's column [X-6]")
    _need(finite(el["yaw"]) and -360 <= el["yaw"] <= 360, f"element {eid}: yaw must be -360..360 degrees")
    _need(isinstance(el["params"], dict), f"element {eid}: params must be an object")
    _need(valid_key(el["author"]), f"element {eid}: author must be a public key")
    _need(valid_sig(el["sig"]), f"element {eid}: sig must be a signature")
    _need(_member(el["area"], areas), f"element {eid}: unknown area {el['area']!r}")
    _need("zone" not in el or _member(el["zone"], zones), f"element {eid}: unknown zone {el.get('zone')!r}")
    _need("by" not in el or valid_key(el["by"]), f"element {eid}: by must be a public key")
    if "asset" in el:
        a = el["asset"]
        _need(
            isinstance(a, dict) and set(a) == {"package", "path"} and valid_hash(a["package"])
            and text_ok(a["path"], MAX_ASSET_PATH, 1),
            f"element {eid}: asset must be {{package, path}}",
        )  # fmt: skip
        _need(a["package"] in packages, f"element {eid}: asset package {a['package'][:12]} is not in this plot")
        _need(a["path"] in packages[a["package"]], f"element {eid}: {a['path']!r} is not a file of its package")
    kind = kinds.resolve(el["kind"])
    _need(kind is not None, f"element {eid}: unknown kind {el['kind']}")
    errors = schema_check.validate(params_schema(kind), el["params"])
    _need(not errors, f"element {eid} ({el['kind']}): params: {errors[0] if errors else ''}")
    try:
        corners = footprint(el, kind)
    except VocabError as exc:
        raise PlotError(f"element {eid}: {exc}") from exc
    _need(
        all(-1e-6 <= x <= PLOT_EDGE + 1e-6 and -1e-6 <= z <= PLOT_EDGE + 1e-6 for x, z in corners),
        f"element {eid}: its bounding box leaves the plot's column [X-6]",
    )


def footprint(element: Mapping[str, Any], kind: Mapping[str, Any]) -> list[tuple[float, float]]:
    """Local (x, z) points whose convex hull covers the element on the ground: the corners of its kind's bounding
    box turned by its yaw, or, for `std/path@1`, a square of the path's width around each of its points (relative
    to the element and turned by its yaw). What [X-6] keeps inside the column (and a grant region can be checked
    against). Raises VocabError if the kind's box cannot be computed for these parameters."""
    pos, yaw, params = element["pos"], element["yaw"], element["params"]
    size = extent(kind, params)  # also checks a path's points and width
    if kind.get("id") != PATH_KIND:
        return geometry.footprint(pos, yaw, size)
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    w = params["width"] / 2
    out = []
    for px, pz in params["points"]:  # turned as geometry.footprint (three.js rotation.y)
        x, z = pos[0] + px * c + pz * s, pos[2] - px * s + pz * c
        out += [(x - w, z - w), (x + w, z - w), (x + w, z + w), (x - w, z + w)]
    return out


def is_valid(info: Any, kinds: KindResolver | None = None, params: Mapping[str, Any] | None = None) -> bool:
    try:
        validate(info, kinds, params)
    except PlotError:
        return False
    return True


# ---- new and changed hands -----------------------------------------------------------------------------------
def blank(plot: Sequence[int], holder: str, *, utc_offset: int = 0) -> PlotInfo:
    """A newly claimed plot: open land with a centre zone (the spawn) linked to a gate on each edge."""
    mid = PLOT_EDGE / 2
    gates = {"east": [PLOT_EDGE - 0.5, 0, mid], "west": [0.5, 0, mid], "south": [mid, 0, PLOT_EDGE - 0.5],
             "north": [mid, 0, 0.5]}  # fmt: skip
    zones = [{"id": "center", "area": "land", "label": "In the middle of the plot", "pos": [mid, 0, mid],
              "links": sorted(f"{side}_gate" for side in gates)}]  # fmt: skip
    for side, pos in gates.items():
        zones.append({"id": f"{side}_gate", "area": "land", "label": f"At the {side} gate", "pos": pos,
                      "gate": side, "links": ["center"]})  # fmt: skip
    return canon.normalize(
        {
            "plot": [int(plot[0]), int(plot[1])],
            "holder": holder,
            "version": 0,
            "utc_offset": utc_offset,
            "spawn": "center",
            "areas": [{"id": "land", "label": "Open land", "kind": "outdoor"}],
            "floors": [
                {"area": "land", "polygon": [[0, 0], [PLOT_EDGE, 0], [PLOT_EDGE, PLOT_EDGE], [0, PLOT_EDGE]], "y": 0}
            ],  # fmt: skip
            "zones": zones,
            "elements": [],
            "kinds": [],
            "assets": [],
            "grants": [],
        }
    )


def rebase(
    info: PlotInfo, new_holder: str, *, kinds: KindResolver | None = None, denied: Denied | Mapping | None = None
) -> PlotInfo:
    """The information for a new holder (accept, or a claimed ruin [X-13]): version + 1, no grants; elements
    keep their authors, except those of kinds that no longer resolve or by denylisted authors, which are dropped.
    The words of the former holder stay theirs: areas and zones it wrote are marked `by` it and its title
    `title_by` it, so they never pass for the new holder's [X-42]. (The server clears the bans.)"""
    resolver = (kinds if kinds is not None else KindResolver.std()).with_plot(info.get("kinds", []))
    deny = Denied.of(denied)
    out = copy.deepcopy(info)
    keep = []
    for el in out.get("elements", []):
        kid = el.get("kind")
        if not isinstance(kid, str) or resolver.resolve(kid) is None:
            log.warning("rebase %s: dropped element %s of unknown kind %r", info.get("plot"), el.get("id"), kid)
        elif el.get("author") in deny.authors:
            log.warning("rebase %s: dropped element %s by a denylisted author", info.get("plot"), el.get("id"))
        else:
            keep.append(el)
    former = info.get("holder")
    if isinstance(former, str) and former != new_holder:
        for item in [*out.get("areas", []), *out.get("zones", [])]:
            item.setdefault("by", former)
        if "title" in out:
            out.setdefault("title_by", former)
    out.update(holder=new_holder, version=int(info.get("version", 0)) + 1, grants=[], elements=keep)
    return out


def filtered(
    info: PlotInfo,
    states: Mapping[str, Any],
    writers: Mapping[str, str],
    denied: Denied | Mapping | None,
    kinds: KindResolver | None = None,
) -> tuple[PlotInfo, dict[str, Any], dict[str, str]]:
    """The published view [X-39]: without elements by denylisted authors, plot kinds whose script (or author) is
    denylisted, asset packages that are denylisted (or by denylisted authors), and the elements of those kinds and
    packages, or of standard kinds with a denylisted script. The full information stays with the server."""
    deny = Denied.of(denied)
    resolver = (kinds if kinds is not None else KindResolver.std()).with_plot(info.get("kinds", []))
    plot_kinds = [k for k in info.get("kinds", []) if not deny.kind(k)]
    kept_kinds = {k["id"] for k in plot_kinds}
    manifests = [
        m for m in info.get("assets", []) if package_id(m) not in deny.assets and m.get("author") not in deny.authors
    ]
    packages = {package_id(m) for m in manifests}
    kind_denied: dict[str, bool] = {}  # by kind id: hashing a 64 KiB script once per element would add up

    def shown(el: dict[str, Any]) -> bool:
        kid = el.get("kind", "")
        if el.get("author") in deny.authors:
            return False
        if kid.startswith("plot/") and kid not in kept_kinds:
            return False
        if kid not in kind_denied:
            kind_denied[kid] = deny.kind(resolver.resolve(kid))
        if kind_denied[kid]:
            return False
        return "asset" not in el or el["asset"].get("package") in packages

    elements = [el for el in info.get("elements", []) if shown(el)]
    ids = {el["id"] for el in elements}
    out = {**info, "kinds": plot_kinds, "assets": manifests, "elements": elements}
    return (
        out,
        {k: v for k, v in states.items() if k in ids},
        {k: v for k, v in writers.items() if k in ids},
    )


def gate_zone(info: PlotInfo, side: str) -> str | None:
    """The first zone that is a gate on `side` (east, west, south, north), if any."""
    return next((z["id"] for z in info.get("zones", []) if z.get("gate") == side), None)


# ---- element definitions [X-27] ------------------------------------------------------------------------------
def definition(element: Mapping[str, Any]) -> dict[str, Any]:
    """What the author signs: kind, parameters, asset reference and author (not placement or state)."""
    d = {"kind": element["kind"], "params": element["params"], "author": element["author"]}
    if "asset" in element:
        d["asset"] = element["asset"]
    return d


async def sign_element(author: ScopedSigner, element: Mapping[str, Any]) -> dict[str, Any]:
    """The element with `author` set to the signer and its definition signed (purpose `element`)."""
    out = canon.normalize({k: v for k, v in element.items() if k != "sig"})
    out["author"] = author.public_key
    out["sig"] = await canon.sign(author, "element", definition(out))
    return out


_ATTRIBUTED: OrderedDict[bytes, bool] = OrderedDict()  # sha256 of (author, sig, signed definition) -> verified
ATTRIBUTED_CACHE = 16384  # a plot holds at most 4096 elements: the window's nine plots, and then some


def attributed(element: Mapping[str, Any]) -> bool:
    """Does the element's definition verify against its author? If not, it is shown as unattributed [X-27].
    Answers are remembered by a digest of the exact signed bytes (a new snapshot of a big plot repeats most of its
    elements, and checking thousands of signatures again each time would hold up everything else on the event
    loop); a digest, not the bytes, so that what is remembered stays small whatever the plots hold."""
    try:
        author, sig = element["author"], element["sig"]
        if not isinstance(author, str) or not isinstance(sig, str):
            return False
        signed = canon.canonical([author, sig]) + canon.signing_bytes("element", definition(element))
    except (KeyError, TypeError, ValueError, CanonError):
        return False
    key = hashlib.sha256(signed).digest()
    known = _ATTRIBUTED.get(key)
    if known is not None:
        _ATTRIBUTED.move_to_end(key)
        return known
    ok = canon.check(author, "element", definition(element), sig)
    _ATTRIBUTED[key] = ok
    while len(_ATTRIBUTED) > ATTRIBUTED_CACHE:
        _ATTRIBUTED.popitem(last=False)
    return ok


# ---- grants [X-28] -------------------------------------------------------------------------------------------
def grant_payload(grant: Mapping[str, Any]) -> dict[str, Any]:
    return {"to": grant["to"], "region": grant["region"], "rights": grant["rights"], "plot": grant["plot"]}


async def make_grant(
    holder: ScopedSigner, to: str, region: Sequence[float], rights: Sequence[str], plot: Sequence[int]
) -> dict[str, Any]:
    """A grant of `rights` in `region` [x0, z0, x1, z1] of `plot`, signed by the holder (purpose `grant`)."""
    order = [r for r in ("build", "script") if r in rights]
    g = canon.normalize({"to": to, "region": list(region), "rights": order, "plot": [int(plot[0]), int(plot[1])]})
    g["sig"] = await canon.sign(holder, "grant", g)
    return g


def valid_grants(info: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The grants signed by the current holder for this plot; others are ignored, not fatal [X-28]."""
    out = []
    for g in info.get("grants", []):
        try:
            if list(g["plot"]) == list(info["plot"]) and canon.check(
                info["holder"], "grant", grant_payload(g), g["sig"]
            ):
                out.append(g)
        except (KeyError, TypeError):
            continue
    return out


def granted(info: Mapping[str, Any], key: str, right: str, points: Iterable[Sequence[float]] = ()) -> bool:
    """Does `key` hold `right` through a valid grant whose region contains every (x, z) point (any region when
    no points are given)?"""
    pts = [(p[0], p[1]) for p in points]
    return any(
        g["to"] == key and right in g["rights"] and all(in_rect(x, z, g["region"]) for x, z in pts)
        for g in valid_grants(info)
    )


# ---- state and snapshots [X-17] ------------------------------------------------------------------------------
def check_states(states: Any, params: Mapping[str, Any] | None = None) -> None:
    """Each element's state within `state_bytes` and all of them within `states_bytes` (TooLarge)."""
    lim = limits(params)
    _need(isinstance(states, dict), "states must be an object")
    try:
        for eid, st in states.items():
            _need(isinstance(st, dict), f"state of {eid} must be an object")
            n = len(canon.canonical(st))
            if n > lim["state_bytes"]:
                raise TooLarge(f"state of {eid} is {n} bytes, over the limit of {lim['state_bytes']}")
        n = len(canon.canonical(states))
    except (CanonError, UnicodeError) as exc:
        raise PlotError(f"state has no canonical encoding: {exc}") from exc
    if n > lim["states_bytes"]:
        raise TooLarge(f"states are {n} bytes, over the limit of {lim['states_bytes']}")


async def make_snapshot(
    holder: ScopedSigner,
    info: PlotInfo,
    states: Mapping[str, Any],
    writers: Mapping[str, str],
    *,
    version: int,
    time: int,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """A snapshot signed by the holder (purpose `snapshot`): the information, the state of its elements and who
    last changed each state. States and writers of elements not in the information are left out."""
    if holder.public_key != info["holder"]:
        raise ValueError("the snapshot signer is not the plot's holder")
    ids = {el["id"] for el in info["elements"]}
    states = {k: v for k, v in states.items() if k in ids}
    check_states(states, params)
    snap = canon.normalize(
        {
            "plot": info["plot"],
            "version": int(version),
            "time": int(time),
            "holder": info["holder"],
            "info": info,
            "states": states,
            "writers": {k: v for k, v in writers.items() if k in ids},
        }
    )
    snap["sig"] = await canon.sign(holder, "snapshot", snap)
    return snap


snapshot_hash = doc_hash  # the hash of a snapshot: digest of it without the signature


def check_snapshot(
    snap: Any,
    holder_key: str,
    plot: Sequence[int],
    kinds: KindResolver | None = None,
    params: Mapping[str, Any] | None = None,
) -> None:
    """Raise PlotError unless `snap` is a snapshot of `plot` signed by `holder_key` whose information is valid."""
    _need(isinstance(snap, dict) and set(snap) == SNAPSHOT_FIELDS, f"a snapshot has exactly {sorted(SNAPSHOT_FIELDS)}")
    want = [int(plot[0]), int(plot[1])]
    info = snap["info"]
    _need(snap["plot"] == want and isinstance(info, dict) and info.get("plot") == want, "snapshot of another plot")
    _need(snap["holder"] == holder_key and info.get("holder") == holder_key, "snapshot by another holder")
    _need(_int(snap["version"], 0, MAX_SAFE - 1) and _int(snap["time"], 0, MAX_SAFE - 1), "bad version or time")
    _need(canon.check_signed(holder_key, "snapshot", snap), "bad snapshot signature")
    validate(info, kinds, params)
    ids = {el["id"] for el in info["elements"]}
    states, writers = snap["states"], snap["writers"]
    check_states(states, params)
    _need(set(states) <= ids, "states of elements that are not in the plot")
    _need(isinstance(writers, dict) and set(writers) <= ids, "writers of elements that are not in the plot")
    _need(all(valid_key(k) for k in writers.values()), "writers must be public keys")


def verify_snapshot(
    snap: Any,
    holder_key: str,
    plot: Sequence[int],
    kinds: KindResolver | None = None,
    params: Mapping[str, Any] | None = None,
) -> bool:
    """Is `snap` a valid snapshot of `plot` signed by `holder_key` (the holder in the registry)? Never raises."""
    try:
        check_snapshot(snap, holder_key, plot, kinds, params)
    except (PlotError, KeyError, TypeError, ValueError):
        return False
    return True
