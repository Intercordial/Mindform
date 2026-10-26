"""The owner's body in the world (XR presence), as pure logic.

A viewer in immersive mode (WebXR, e.g. Vision Pro) reports the owner's head:
area, position, heading and the character the head faces (`presence`
messages, docs/design/world-protocol.md). This module validates those raw
samples and turns them into a few semantic events with hysteresis (arrived,
left, area changed, near / far, attention, gesture); it also implements the
addressing order of owner speech (spec R-3) and the notes that tell a mind why
it was addressed or what was pointed at. Nothing here does I/O or reads a
clock: every call takes `now` (seconds, monotonic within one tracker).
`mindform.xr.XRHub` drives it for the World and fans the events out to the
minds' presence modules (env/presence.py).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

Vec3 = tuple[float, float, float]

ZONE_RADIUS_M = 2.0  # the owner is "near" a zone of their area within this distance
NEAR_M = 1.8  # an agent counts as close at or below this horizontal distance...
FAR_M = 2.6  # ...and stops being close only beyond this one (hysteresis)
AREA_STABLE_S = 1.0  # a new area is reported once the owner stayed in it this long
ATTENTION_DWELL_S = 2.0  # facing the same agent this long is attention
ATTENTION_EVERY_S = 30.0  # at most one attention per agent in this window
GESTURE_EVERY_S = 20.0  # at most one gesture per agent in this window (each one wakes it)
POINT_WINDOW_S = 10.0  # a point this recent travels with the next thing said
MAX_COORD = 100.0  # |coordinate| and |yaw| bound
MAX_ID = 64  # longest id accepted from a viewer
GESTURE_KINDS = ("wave",)
HINTS = ("pinch", "facing")

# why a mind was addressed (R-3)
PINCH, NAMED, FACING, NEAREST, HOST = "pinch", "named", "facing", "nearest", "host"

# per-connection token buckets: kind -> (tokens per second, burst)
RATES: dict[str, tuple[float, float]] = {
    "presence": (8.0, 16.0),
    "point": (2.0, 4.0),
    "gesture": (2.0, 4.0),
    "xr_debug": (5.0, 30.0),
}


@dataclass(frozen=True)
class OwnerBody:
    """The owner's head in the world: area id, position (m, world space), yaw (rad), the agent the head faces
    (validated id or None), the zone of that area the owner is near (within ZONE_RADIUS_M) and the nearest zone
    of that area at any distance (both derived from the layout)."""

    area: str
    pos: Vec3
    yaw: float
    facing: str | None = None
    zone: str | None = None
    nearest: str | None = None


@dataclass(frozen=True)
class Spot:
    """Where an agent is for presence: its area and the position of its zone (None: the zone has none)."""

    area: str
    pos: Vec3 | None


@dataclass(frozen=True)
class PresenceEvent:
    """A semantic change: arrived / left / area_changed (area, zone, nearest; for every mind), near / far /
    attention (for `agent`), gesture (`kind`, for `agent`)."""

    type: str
    agent: str | None = None
    area: str | None = None
    zone: str | None = None
    nearest: str | None = None
    kind: str | None = None


def horizontal(a: Vec3, b: Vec3) -> float:
    return math.hypot(a[0] - b[0], a[2] - b[2])


# ---- validation (never raises) ---------------------------------------------------------------


def number(v: Any, bound: float = MAX_COORD) -> float | None:
    """A finite JSON number with |v| <= bound, else None (bool, NaN, infinities and huge integers are refused;
    the bound is compared before any float conversion, so a huge integer cannot overflow)."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    return float(v) if abs(v) <= bound else None


def vec3(v: Any) -> Vec3 | None:
    if not isinstance(v, list | tuple) or len(v) != 3:
        return None
    xs = [number(x) for x in v]
    return (xs[0], xs[1], xs[2]) if all(x is not None for x in xs) else None  # type: ignore[return-value]


def known_id(v: Any, known: Collection[str]) -> str | None:
    return v if isinstance(v, str) and len(v) <= MAX_ID and v in known else None


def parse_presence(msg: Mapping[str, Any], areas: Collection[str], agents: Collection[str]) -> OwnerBody | None:
    """A body from `{type: presence, xr: true, area, pos, yaw, facing}`, or None if anything is malformed. An unknown
    `facing` is read as facing nobody."""
    if msg.get("xr") is not True:
        return None
    area = known_id(msg.get("area"), areas)
    pos = vec3(msg.get("pos"))
    yaw = number(msg.get("yaw"))
    if area is None or pos is None or yaw is None:
        return None
    return OwnerBody(area, pos, yaw, known_id(msg.get("facing"), agents))


def parse_hint(msg: Mapping[str, Any], agents: Collection[str]) -> tuple[str | None, str | None]:
    """(to, by) of a `voice` segment: a known agent id and 'pinch' or 'facing', else (None, None)."""
    to, by = known_id(msg.get("to"), agents), msg.get("by")
    return (to, by) if to is not None and isinstance(by, str) and by in HINTS else (None, None)


def strongest_hint(hints: Iterable[tuple[str | None, str | None]]) -> tuple[str | None, str | None]:
    """The hint an utterance takes from its segments: the last pinch, else the last facing, else none."""
    best: dict[str, str] = {}
    for to, by in hints:
        if to is not None and by in HINTS:
            best[by] = to
    for by in HINTS:  # strongest first
        if by in best:
            return best[by], by
    return None, None


# ---- the layout ---------------------------------------------------------------------------------


class Places:
    """What presence needs from a layout: area ids, the zones' areas and positions, the objects by id."""

    def __init__(self, layout: Mapping[str, Any]) -> None:
        areas = [a["id"] for a in layout.get("areas") or []] or [layout.get("id", "studio")]
        self.areas = frozenset(areas)
        self.objects: dict[str, Mapping[str, Any]] = {o["id"]: o for o in layout.get("objects", [])}
        self.zones: list[tuple[str, str, Vec3]] = []
        for z in layout.get("zones", []):
            pos = vec3(z.get("pos"))
            if pos is not None:
                self.zones.append((z["id"], z.get("area") or areas[0], pos))

    def zone_pos(self, zone: str) -> Vec3 | None:
        return next((p for z, _, p in self.zones if z == zone), None)

    def zone_near(self, area: str, pos: Vec3, radius: float = ZONE_RADIUS_M) -> str | None:
        """The nearest zone of `area` within `radius` (ties by id), or None."""
        best = min(((horizontal(pos, p), z) for z, a, p in self.zones if a == area), default=None)
        return best[1] if best is not None and best[0] <= radius else None


def nearest_in_area(body: OwnerBody, agents: Mapping[str, Spot]) -> str | None:
    """The agent of the owner's area closest to the owner (ties by id)."""
    near = sorted((horizontal(body.pos, s.pos), a) for a, s in agents.items() if s.area == body.area and s.pos)
    return near[0][1] if near else None


# ---- the tracker ---------------------------------------------------------------------------------


@dataclass
class PresenceTracker:
    """Turns body samples into semantic events. Feed it every validated sample (`update`) and call `tick` about
    twice a second while a body exists, so dwell-based events fire without new samples."""

    places: Places
    body: OwnerBody | None = None
    _area: str | None = None  # the area last reported to the minds
    _pending: tuple[str, float] | None = None  # (area, since): a change not yet stable
    _near: set[str] = field(default_factory=set)
    _facing: tuple[str, float] | None = None  # (agent, since) of the current dwell
    _attended: bool = False  # the current dwell already produced its attention
    _last_attention: dict[str, float] = field(default_factory=dict)
    _last_gesture: dict[str, float] = field(default_factory=dict)

    def update(self, body: OwnerBody, agents: Mapping[str, Spot], now: float) -> list[PresenceEvent]:
        area, pos = body.area, body.pos
        body = replace(body, zone=self.places.zone_near(area, pos), nearest=self.places.zone_near(area, pos, math.inf))
        out: list[PresenceEvent] = []
        if self.body is None:
            self._area, self._pending = body.area, None
            out.append(PresenceEvent("arrived", area=body.area, zone=body.zone, nearest=body.nearest))
        elif body.area == self._area:
            self._pending = None  # back before the change became stable: nothing happened
        elif self._pending is None or self._pending[0] != body.area:
            self._pending = (body.area, now)
        if body.facing != (self._facing[0] if self._facing else None):
            self._facing = (body.facing, now) if body.facing else None
            self._attended = False
        self.body = body
        return out + self.tick(agents, now)

    def tick(self, agents: Mapping[str, Spot], now: float) -> list[PresenceEvent]:
        body = self.body
        if body is None:
            return []
        out: list[PresenceEvent] = []
        if self._pending and now - self._pending[1] >= AREA_STABLE_S:
            self._area, self._pending = self._pending[0], None
            out.append(PresenceEvent("area_changed", area=self._area, zone=body.zone, nearest=body.nearest))
        for agent in sorted(set(agents) | self._near):
            spot = agents.get(agent)
            d = horizontal(body.pos, spot.pos) if spot and spot.pos and spot.area == self._area else math.inf
            if agent not in self._near and d <= NEAR_M:
                self._near.add(agent)
                out.append(PresenceEvent("near", agent=agent))
            elif agent in self._near and d > FAR_M:
                self._near.discard(agent)
                if spot is not None:  # an agent that left the world just stops being close
                    out.append(PresenceEvent("far", agent=agent))
        if self._facing and not self._attended:
            agent, since = self._facing
            last = self._last_attention.get(agent)
            if (agent in agents and now - since >= ATTENTION_DWELL_S
                    and (last is None or now - last >= ATTENTION_EVERY_S)):  # fmt: skip
                self._attended = True
                self._last_attention[agent] = now
                out.append(PresenceEvent("attention", agent=agent))
        return out

    def end(self) -> list[PresenceEvent]:
        """The body is gone (left immersion, disconnected, server stopping). Cooldowns survive a re-entry."""
        if self.body is None:
            return []
        self.body, self._area, self._pending, self._facing, self._attended = None, None, None, None, False
        self._near.clear()
        return [PresenceEvent("left")]

    def gesture(self, kind: str, agent: str | None, now: float) -> PresenceEvent | None:
        """A gesture at `agent`, or None (no body, unknown kind, no agent, or within its cooldown)."""
        if self.body is None or kind not in GESTURE_KINDS or agent is None:
            return None
        last = self._last_gesture.get(agent)
        if last is not None and now - last < GESTURE_EVERY_S:
            return None
        self._last_gesture[agent] = now
        return PresenceEvent("gesture", agent=agent, kind=kind)


def gesture_target(to: str | None, body: OwnerBody, agents: Mapping[str, Spot]) -> str | None:
    """Who a gesture is for: the named agent, else the one the owner faces, else the nearest in the area."""
    if to is not None and to in agents:
        return to
    if body.facing is not None and body.facing in agents:
        return body.facing
    return nearest_in_area(body, agents)


# ---- addressing (R-3) ---------------------------------------------------------------------------


def choose_addressees(
    named: Iterable[str],
    to: str | None,
    by: str | None,
    body: OwnerBody | None,
    agents: Mapping[str, Spot],
    host: str | None,
) -> dict[str, str]:
    """Who owner speech is for, as {agent id: reason} in order (spec R-3):

    1. `by='pinch'` with a valid `to`: `to` plus everyone named;
    2. else everyone named in the text;
    3. else `by='facing'` with a valid `to`;
    4. else, with a body, the agent of the owner's area nearest to the owner (ties by id);
    5. else the host.

    Without a body the hints are ignored, so this is exactly the name-or-host rule (R-6). `agents` are the
    minds that can be addressed (with their spots); `named` may name others too, as the plain rule always did.
    """
    named = list(dict.fromkeys(named))
    if body is None:
        to = by = None
    valid = to if to is not None and to in agents else None
    if by == "pinch" and valid is not None:
        return {valid: PINCH, **{a: NAMED for a in named if a != valid}}
    if named:
        return dict.fromkeys(named, NAMED)
    if by == "facing" and valid is not None:
        return {valid: FACING}
    if body is not None and (nearest := nearest_in_area(body, agents)) is not None:
        return {nearest: NEAREST}
    return {host: HOST} if host is not None else {}


def reason_note(reason: str, owner: str, heard: bool = True) -> str | None:
    """Why a mind was addressed, for the steps a plain name or the host rule would not explain."""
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
