"""The owner's body in Xirang (XR presence), as pure logic (spec/presence.md).

A viewer in immersive mode (WebXR, e.g. Vision Pro) reports the owner's head in
the focus plot of the owner's window: position (plot-local metres), heading and
the character the head faces (`xr_pose`, docs/design/world-protocol.md). This
module validates those raw samples, finds where the owner is from the plot's
information (the area: the first floor polygon containing the head; the place:
the nearest zone of that area) and turns the samples into a few semantic events
with hysteresis (arrived, left, area changed, near / far, attention, gesture);
it also implements the addressing order of owner speech (R-3, merged with the
attention of [V-5]) and the notes that tell a mind why it was addressed or what
was pointed at. Nothing here does I/O or reads a clock: every call takes `now`
(seconds, monotonic within one tracker). `mindform.xr.XRHub` drives it for the
Gateway and fans the events out to the minds' presence modules
(env/presence.py).

Names: minds are named by their mind names here (the Gateway's names); the
browser names characters by fingerprint, which the hub maps (`ids`).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from mindform.xirang.geometry import PLOT_EDGE, Plot, as_plot, is_plot, point_in_polygon

Vec3 = tuple[float, float, float]

ZONE_RADIUS_M = 2.0  # the owner is "near" a zone of their area within this distance
NEAR_M = 1.8  # a mind counts as close at or below this horizontal distance...
FAR_M = 2.6  # ...and stops being close only beyond this one (hysteresis)
AREA_STABLE_S = 1.0  # a new area is reported once the owner stayed in it this long
ATTENTION_DWELL_S = 2.0  # facing the same mind this long is attention
ATTENTION_EVERY_S = 30.0  # at most one attention per mind in this window
GESTURE_EVERY_S = 20.0  # at most one gesture per mind in this window (each one wakes it)
POINT_WINDOW_S = 10.0  # a point this recent travels with the next thing said
MAX_COORD = 100.0  # |y| and |yaw| bound (x and z lie in the plot: 0..PLOT_EDGE)
MAX_ID = 64  # longest id or fingerprint accepted from a viewer
MAX_LABEL = 80  # a holder's label as presence text uses it
GESTURE_KINDS = ("wave",)
HINTS = ("pinch", "facing")

# why a mind was addressed (R-3)
PINCH, NAMED, FACING, ENGAGED, NEAREST, HOST = "pinch", "named", "facing", "engaged", "nearest", "host"

# per-connection token buckets: message type -> (tokens per second, burst)
RATES: dict[str, tuple[float, float]] = {
    "xr_pose": (8.0, 16.0),
    "point": (2.0, 4.0),
    "gesture": (2.0, 4.0),
    "xr_debug": (5.0, 30.0),
}


@dataclass(frozen=True)
class OwnerBody:
    """The owner's head in the focus plot: position (plot-local m), yaw (rad), the house mind the head faces (its
    name, or None), and what the plot's information says of the position: the area, the zone of that area the owner
    is near (within ZONE_RADIUS_M), the nearest zone of that area at any distance, and `where` in words."""

    plot: Plot
    pos: Vec3
    yaw: float
    facing: str | None = None
    area: str | None = None
    zone: str | None = None
    nearest: str | None = None
    where: str = "in the plot"


@dataclass(frozen=True)
class Spot:
    """Where a house mind is in the focus plot for presence: its area and position (None: not known)."""

    area: str | None
    pos: Vec3 | None


@dataclass(frozen=True)
class PresenceEvent:
    """A semantic change: arrived / left / area_changed (`area`, `where`; for every mind), near / far / attention
    (for `agent`), gesture (`kind`, for `agent`)."""

    type: str
    agent: str | None = None
    area: str | None = None
    where: str | None = None
    kind: str | None = None


def horizontal(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(a[0] - b[0], a[2] - b[2])


# ---- validation (never raises) ---------------------------------------------------------------


def number(v: Any, bound: float = MAX_COORD) -> float | None:
    """A finite JSON number with |v| <= bound, else None (bool, NaN, infinities and huge integers are refused;
    the bound is compared before any float conversion, so a huge integer cannot overflow)."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    return float(v) if abs(v) <= bound else None


def plot_pos(v: Any) -> Vec3 | None:
    """A plot-local position [x, y, z]: x and z within the plot (0..PLOT_EDGE), |y| <= MAX_COORD."""
    if not isinstance(v, list | tuple) or len(v) != 3:
        return None
    x, y, z = number(v[0], PLOT_EDGE), number(v[1]), number(v[2], PLOT_EDGE)
    if x is None or y is None or z is None or x < 0 or z < 0:
        return None
    return (x, y, z)


def known(v: Any, ids: Mapping[str, str]) -> str | None:
    """What a bounded string `v` names in `ids` (e.g. a fingerprint -> a mind's name), else None."""
    return ids.get(v) if isinstance(v, str) and len(v) <= MAX_ID else None


def parse_pose(msg: Mapping[str, Any], ids: Mapping[str, str]) -> tuple[Plot, Vec3, float, str | None] | None:
    """(plot, pos, yaw, facing) of `{type: xr_pose, plot, xr: true, pos, yaw, facing}`, or None if anything is
    malformed. `facing` is a fingerprint; one `ids` does not know is read as facing nobody."""
    if msg.get("xr") is not True or not is_plot(msg.get("plot")):
        return None
    pos, yaw = plot_pos(msg.get("pos")), number(msg.get("yaw"))
    if pos is None or yaw is None:
        return None
    return as_plot(msg["plot"]), pos, yaw, known(msg.get("facing"), ids)


def parse_hint(msg: Mapping[str, Any], ids: Mapping[str, str]) -> tuple[str | None, str | None]:
    """(to, by) of a `voice` segment: the mind a known fingerprint names and 'pinch' or 'facing', else (None, None)."""
    to, by = known(msg.get("to"), ids), msg.get("by")
    return (to, by) if to is not None and isinstance(by, str) and by in HINTS else (None, None)


def strongest_hint(hints: Iterable[tuple[str | None, str | None]]) -> tuple[str | None, str | None]:
    """The hint an utterance takes from its segments: the last pinch, else the last facing, else none."""
    best: dict[str, str] = {}
    for to, by in hints:
        if to is not None and by in HINTS:
            best[str(by)] = to
    for by in HINTS:  # strongest first
        if by in best:
            return best[by], by
    return None, None


def clean_label(v: Any) -> str | None:
    """A label on one line, at most MAX_LABEL characters (None: not a non-empty string)."""
    if not isinstance(v, str):
        return None
    text = " ".join(v.split())[:MAX_LABEL]
    return text or None


# ---- the plot ------------------------------------------------------------------------------------


class Places:
    """What presence needs of a plot's information (the Gateway's verified, filtered PlotInfo): which area a point
    is in (the first floor polygon containing it), the zones of each area (positions, labels) and the area labels.
    With `labels` (the plots the owner holds) the holder's words name the places; elsewhere (the minds' plots
    included), or for an area or zone someone else wrote (`by`), only the ids do, so nobody else's text (another
    holder's, a mind's) reaches a mind as the owner's words."""

    def __init__(self, info: Mapping[str, Any], *, labels: bool = True) -> None:
        self.labels = labels
        self.area_labels: dict[str, str | None] = {}
        for a in info.get("areas") or []:
            if isinstance(a, Mapping) and isinstance(a.get("id"), str):
                self.area_labels[a["id"]] = self._label(a)
        self.floors: list[tuple[str, Sequence[Sequence[float]]]] = [
            (f["area"], f["polygon"])
            for f in info.get("floors") or []
            if isinstance(f, Mapping) and isinstance(f.get("area"), str) and isinstance(f.get("polygon"), list)
        ]
        self.zones: list[tuple[str, str | None, Vec3, str | None]] = []  # (id, area, pos, label)
        for z in info.get("zones") or []:
            pos = plot_pos(z.get("pos")) if isinstance(z, Mapping) else None
            if pos is not None and isinstance(z.get("id"), str):
                area = z.get("area") if isinstance(z.get("area"), str) else None
                self.zones.append((z["id"], area, pos, self._label(z)))

    def _label(self, item: Mapping[str, Any]) -> str | None:
        return clean_label(item.get("label")) if self.labels and "by" not in item else None

    def area_at(self, pos: Sequence[float]) -> str | None:
        """The area of the first floor whose polygon contains (x, z), else None."""
        for area, polygon in self.floors:
            try:
                if point_in_polygon(pos[0], pos[2], polygon):
                    return area
            except (TypeError, IndexError, ZeroDivisionError):
                continue
        return None

    def zone_near(self, area: str | None, pos: Sequence[float], radius: float = ZONE_RADIUS_M) -> str | None:
        """The nearest zone of `area` within `radius` (ties by id), or None."""
        if area is None:
            return None
        best = min(((horizontal(pos, p), z) for z, a, p, _ in self.zones if a == area), default=None)
        return best[1] if best is not None and best[0] <= radius else None

    def where(self, area: str | None, zone: str | None, nearest: str | None = None) -> str:
        """'in the spring garden, near pond (By the koi pond)' within 2 m of a zone, else the nearest zone of the
        area: 'in the spring garden, a few metres from bridge (On the arched bridge)' — words and ids, never
        coordinates. Without labels: 'in the garden area, near pond'."""
        if area is None:
            return "in the plot"
        label = self.area_labels.get(area)
        out = f"in the {label.lower()}" if label else f"in the {area} area"
        labels = {z: lb for z, _, _, lb in self.zones}
        if zone is not None:
            out += f", near {zone}" + (f" ({labels[zone]})" if labels.get(zone) else "")
        elif nearest is not None:
            out += f", a few metres from {nearest}" + (f" ({labels[nearest]})" if labels.get(nearest) else "")
        return out


def nearest_in_area(body: OwnerBody, spots: Mapping[str, Spot]) -> str | None:
    """The mind of the owner's area closest to the owner (ties by name)."""
    if body.area is None:
        return None
    near = sorted((horizontal(body.pos, s.pos), a) for a, s in spots.items() if s.area == body.area and s.pos)
    return near[0][1] if near else None


# ---- the tracker ---------------------------------------------------------------------------------


@dataclass
class PresenceTracker:
    """Turns body samples into semantic events. Feed it every validated sample (`update`) and call `tick` about
    twice a second while a body exists, so dwell-based events fire without new samples. One tracker lives as long
    as the hub: the cooldowns of attention and gestures survive a re-entry."""

    body: OwnerBody | None = None
    _area: str | None = None  # the area last reported to the minds
    _pending: tuple[str | None, float] | None = None  # (area, since): a change not yet stable
    _near: set[str] = field(default_factory=set)
    _facing: tuple[str, float] | None = None  # (mind, since) of the current dwell
    _attended: bool = False  # the current dwell already produced its attention
    _last_attention: dict[str, float] = field(default_factory=dict)
    _last_gesture: dict[str, float] = field(default_factory=dict)

    def update(self, body: OwnerBody, spots: Mapping[str, Spot], now: float) -> list[PresenceEvent]:
        out: list[PresenceEvent] = []
        if self.body is None:
            self._area, self._pending = body.area, None
            out.append(PresenceEvent("arrived", area=body.area, where=body.where))
        elif body.area == self._area:
            self._pending = None  # back before the change became stable: nothing happened
        elif self._pending is None or self._pending[0] != body.area:
            self._pending = (body.area, now)
        if body.facing != (self._facing[0] if self._facing else None):
            self._facing = (body.facing, now) if body.facing else None
            self._attended = False
        self.body = body
        return out + self.tick(spots, now)

    def tick(self, spots: Mapping[str, Spot], now: float) -> list[PresenceEvent]:
        body = self.body
        if body is None:
            return []
        out: list[PresenceEvent] = []
        if self._pending and now - self._pending[1] >= AREA_STABLE_S:
            self._area, self._pending = self._pending[0], None
            out.append(PresenceEvent("area_changed", area=self._area, where=body.where))
        for mind in sorted(set(spots) | self._near):
            spot = spots.get(mind)
            d = math.inf
            if spot is not None and spot.pos is not None and spot.area is not None and spot.area == self._area:
                d = horizontal(body.pos, spot.pos)
            if mind not in self._near and d <= NEAR_M:
                self._near.add(mind)
                out.append(PresenceEvent("near", agent=mind))
            elif mind in self._near and d > FAR_M:
                self._near.discard(mind)
                if spot is not None:  # a mind that left the plot just stops being close
                    out.append(PresenceEvent("far", agent=mind))
        if self._facing and not self._attended:
            mind, since = self._facing
            last = self._last_attention.get(mind)
            if (mind in spots and now - since >= ATTENTION_DWELL_S
                    and (last is None or now - last >= ATTENTION_EVERY_S)):  # fmt: skip
                self._attended = True
                self._last_attention[mind] = now
                out.append(PresenceEvent("attention", agent=mind))
        return out

    def end(self) -> list[PresenceEvent]:
        """The body is gone (left immersion, disconnected, fell silent, the focus moved, the window stopping)."""
        if self.body is None:
            return []
        self.body, self._area, self._pending, self._facing, self._attended = None, None, None, None, False
        self._near.clear()
        return [PresenceEvent("left")]

    def gesture(self, kind: str, mind: str | None, now: float) -> PresenceEvent | None:
        """A gesture at `mind`, or None (no body, unknown kind, nobody, or within its cooldown)."""
        if self.body is None or kind not in GESTURE_KINDS or mind is None:
            return None
        last = self._last_gesture.get(mind)
        if last is not None and now - last < GESTURE_EVERY_S:
            return None
        self._last_gesture[mind] = now
        return PresenceEvent("gesture", agent=mind, kind=kind)


def gesture_target(to: str | None, body: OwnerBody, spots: Mapping[str, Spot]) -> str | None:
    """Whom a gesture is for: the mind named, else the one the owner faces, else the nearest in the area."""
    if to is not None and to in spots:
        return to
    if body.facing is not None and body.facing in spots:
        return body.facing
    return nearest_in_area(body, spots)


# ---- addressing (R-3, with the attention of [V-5]) ---------------------------------------------------------


def choose_addressees(
    named: Iterable[str],
    to: str | None,
    by: str | None,
    body: OwnerBody | None,
    spots: Mapping[str, Spot],
    *,
    engaged: str | None,
    host: str | None,
    hands_free: bool = False,
    typed: bool = False,
) -> dict[str, str]:
    """Whom owner speech is for, as {mind: reason} in order (spec R-3):

    1. `by='pinch'` with a valid `to` (a house mind in the focus plot): `to` and every mind named;
    2. else every mind named in the text;
    3. else `by='facing'` with a valid `to`: that mind;
    4. else (spoken only) the mind engaged in a conversation with the owner ([V-5]);
    5. else push-to-talk (or typed) with a body: the mind of the owner's area nearest to the owner (ties by name);
       push-to-talk (or typed) without a body: the host; hands-free: nobody.

    Hints count only with a body and never for typed speech. Without a body this is exactly the attention rule
    of [V-5] (R-6). `spots` are the house minds in the focus plot; `named` may name others too."""
    named = list(dict.fromkeys(named))
    if body is None or typed:
        to = by = None
    valid = to if to is not None and to in spots else None
    if by == PINCH and valid is not None:
        return {valid: PINCH, **{a: NAMED for a in named if a != valid}}
    if named:
        return dict.fromkeys(named, NAMED)
    if by == FACING and valid is not None:
        return {valid: FACING}
    if not typed and engaged is not None:
        return {engaged: ENGAGED}
    if hands_free:
        return {}
    if body is not None and (nearest := nearest_in_area(body, spots)) is not None:
        return {nearest: NEAREST}
    return {host: HOST} if host is not None else {}


def reason_note(reason: str | None, owner: str, heard: bool = True) -> str | None:
    """Why a mind was addressed, for the steps a plain name, the conversation or the host rule would not explain."""
    unnamed = "no name was heard" if heard else "no name was mentioned"
    if reason == PINCH:
        return f"{owner} looked at you and pinched while saying this, so it is meant for you."
    if reason == FACING:
        return f"{owner} was facing you while saying this ({unnamed})."
    if reason == NEAREST:
        return f"{owner} is here in person and you were the nearest ({unnamed})."
    return None


def point_note(owner: str, referent: str) -> str:
    return f"While saying this, {owner} pointed at {referent}."


def thing_referent(element: str, label: str | None) -> str:
    """How a pointed-at element is named in a note: its kind's name from the vocabulary and its id."""
    if label:
        return f"the {label[:1].lower()}{label[1:]} ({element})"
    return f"the element {element}"


# ---- rate limits ------------------------------------------------------------------------------------


@dataclass
class TokenBucket:
    rate: float  # tokens per second
    burst: float
    tokens: float = -1.0  # starts full
    at: float | None = None

    def take(self, now: float) -> bool:
        if self.at is None:
            self.tokens = self.burst
        else:
            self.tokens = min(self.burst, self.tokens + max(0.0, now - self.at) * self.rate)
        self.at = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        return False


@dataclass
class Connection:
    """Per-viewer XR state: a short id for telemetry, the rate limits, and whether it is a debug page."""

    viewer: str
    debug: bool = False
    buckets: dict[str, TokenBucket] = field(default_factory=lambda: {k: TokenBucket(*v) for k, v in RATES.items()})

    def allow(self, kind: str, now: float) -> bool:
        bucket = self.buckets.get(kind)
        return bucket is not None and bucket.take(now)
