"""The World's XR side: the owner's body, pointing, gestures and viewer telemetry (spec/presence.md).

A viewer in immersive mode sends `presence` samples, `point`, `gesture` and, on
debug pages, `xr_debug` (docs/design/world-protocol.md). `XRHub` rate-limits
them per connection, validates them (presence.py; nothing malformed is ever
acted on), gives the owner's body to one connection at a time, runs the
`PresenceTracker` and fans its events out to the minds' presence modules
(env/presence.py). It also decides who owner speech is for (R-3) and the notes
that travel with it. Telemetry is written under runs/xr and never reaches a
mind or another viewer.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from mindform import presence as pr
from mindform.journal import redact
from mindform.paths import runs_dir

if TYPE_CHECKING:
    from mindform.world import World

log = logging.getLogger("mindform.xr")

MESSAGES = ("presence", "point", "gesture", "xr_debug")
TICK_S = 0.5  # dwell events (area, attention) are checked this often while a body exists
RELOAD_POLL_S = 2.0
MAX_EVENT_CHARS = 64
MAX_DATA_BYTES = 16 * 1024
MAX_DAY_BYTES = 50 * 1024 * 1024


class XRTelemetry:
    """Viewer telemetry as JSON lines, one file per day under runs/xr: each entry's data is at most
    MAX_DATA_BYTES (else a truncation marker), each file at most MAX_DAY_BYTES, every line redacted."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root  # None: runs_dir()/xr, resolved at each write

    def path(self, day: str) -> Path:
        return (self.root or runs_dir() / "xr") / f"{day}.jsonl"

    def write(self, ts: float, day: str, viewer: str, event: str, data: Any) -> bool:
        try:
            size = len(json.dumps(data, ensure_ascii=False, sort_keys=True).encode())
        except (TypeError, ValueError, RecursionError):
            size = None
        if size is None or size > MAX_DATA_BYTES:
            data = {"truncated": True, "bytes": size}
        entry = {"ts": ts, "viewer": viewer, "event": event, "data": data}
        line = (redact(json.dumps(entry, ensure_ascii=False, sort_keys=True)) + "\n").encode()
        path = self.path(day)
        try:
            if path.exists() and path.stat().st_size + len(line) > MAX_DAY_BYTES:
                return False
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as f:
                f.write(line)
        except OSError as exc:
            log.warning("xr telemetry not written: %s", exc)
            return False
        return True


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class XRHub:
    """Owner presence for one World. The World forwards XR messages (`message`), voice hints (`hint`), closed
    connections (`gone`) and asks it who owner speech is for (`address`)."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.tracker: pr.PresenceTracker | None = None
        self.owner_ws: web.WebSocketResponse | None = None  # the connection that owns the body
        self.conns: dict[web.WebSocketResponse, pr.Connection] = {}
        self.telemetry = XRTelemetry()
        self._places: pr.Places | None = None
        self._point: tuple[str, float] | None = None  # (referent id, when)
        self._ticker: asyncio.Task | None = None
        self._reloader: asyncio.Task | None = None

    @property
    def places(self) -> pr.Places:
        if self._places is None:
            self._places = pr.Places(self.world.layout)
        return self._places

    @property
    def body(self) -> pr.OwnerBody | None:
        return self.tracker.body if self.tracker else None

    def spots(self) -> dict[str, pr.Spot]:
        """The minds with a body here, where they are."""
        w = self.world
        return {a.id: pr.Spot(w.area_of(a.zone), self.places.zone_pos(a.zone)) for a in w.agents.values()
                if a.id in w.envs}  # fmt: skip

    # ---- from viewers ----------------------------------------------------------------------
    async def message(self, ws: web.WebSocketResponse, kind: str, msg: dict[str, Any]) -> None:
        now = self.world.clock.now()
        conn = self.conns.get(ws)
        if conn is None:
            conn = self.conns[ws] = pr.Connection(secrets.token_hex(3))
        if kind == "presence" and msg.get("xr") is False:  # leaving immersion is never rate-limited
            if ws is self.owner_ws:
                self.end()
            return
        if not conn.allow(kind, now):
            return
        if kind == "presence":
            self._presence(ws, msg, now)
        elif kind == "point":
            self._point_at(ws, msg, now)
        elif kind == "gesture":
            self._gesture(ws, msg, now)
        elif kind == "xr_debug":
            self._debug(conn, msg)

    def hint(self, ws: web.WebSocketResponse | None, msg: dict[str, Any]) -> tuple[str | None, str | None]:
        """(to, by) of a voice segment; only the connection that owns the body gives hints."""
        if ws is None or ws is not self.owner_ws:
            return None, None
        return pr.parse_hint(msg, self.world.agents)

    def gone(self, ws: web.WebSocketResponse) -> None:
        self.conns.pop(ws, None)
        if ws is self.owner_ws:
            self.end()

    def end(self) -> None:
        """The body is gone: tell the minds, forget the pending point, stop the dwell ticker."""
        self.owner_ws = None
        self._point = None
        if self._ticker is not None:
            self._ticker.cancel()
            self._ticker = None
        if self.tracker is not None:
            self._fan(self.tracker.end())

    def stop(self) -> None:
        self.end()
        self.conns.clear()

    def _presence(self, ws: web.WebSocketResponse, msg: dict[str, Any], now: float) -> None:
        if self.owner_ws is not None and ws is not self.owner_ws:
            return  # one body: a second immersive viewer only watches
        body = pr.parse_presence(msg, self.places.areas, self.world.agents)
        if body is None:
            return
        if self.tracker is None:
            self.tracker = pr.PresenceTracker(self.places)
        self.owner_ws = ws
        self._fan(self.tracker.update(body, self.spots(), now))
        if self._ticker is None or self._ticker.done():
            self._ticker = self.world.spawn(self._tick())

    async def _tick(self) -> None:
        while self.body is not None:
            await self.world.clock.sleep(TICK_S)
            if self.tracker is not None:
                self._fan(self.tracker.tick(self.spots(), self.world.clock.now()))

    def _point_at(self, ws: web.WebSocketResponse, msg: dict[str, Any], now: float) -> None:
        if ws is not self.owner_ws:
            return
        target = msg.get("target")
        target = pr.known_id(target, self.world.agents) or pr.known_id(target, self.places.objects)
        if target is not None:
            self._point = (target, now)

    def _gesture(self, ws: web.WebSocketResponse, msg: dict[str, Any], now: float) -> None:
        body, kind = self.body, msg.get("kind")
        if ws is not self.owner_ws or body is None or self.tracker is None or kind not in pr.GESTURE_KINDS:
            return
        spots = self.spots()
        target = pr.gesture_target(pr.known_id(msg.get("to"), spots), body, spots)
        if (ev := self.tracker.gesture(str(kind), target, now)) is not None:
            self._fan([ev])

    def _fan(self, events: list[pr.PresenceEvent]) -> None:
        for ev in events:
            for env in list(self.world.presences.values()):
                env.presence(ev)

    # ---- owner speech (R-3, R-4) -------------------------------------------------------------
    def address(
        self, text: str, to: str | None = None, by: str | None = None, *, heard: bool = True
    ) -> dict[str, str | None]:
        """Who owner speech is for -> {agent id: note for that mind or None}, in order. Without a body or without
        any presence module this is exactly the name-or-host rule (R-6). A point of the last POINT_WINDOW_S
        travels with it (consumed)."""
        w = self.world
        body = self.body if w.presences else None
        picks = pr.choose_addressees(w.addressed(text), to, by, body, self.spots(), w.host_agent())
        point = self._take_point() if body is not None else None
        out: dict[str, str | None] = {}
        for agent, reason in picks.items():
            out[agent] = " ".join(n for n in (pr.reason_note(reason, w.owner, heard), point) if n) or None
        return out

    def _take_point(self) -> str | None:
        point, self._point = self._point, None
        if point is None or self.world.clock.now() - point[1] > pr.POINT_WINDOW_S:
            return None
        return pr.point_note(self.world.owner, self.referent(point[0]))

    def referent(self, target: str) -> str:
        """How a pointed-at agent or object is named in a note: 'Yui (yui)', 'the stone lanterns (lanterns)'."""
        agent = self.world.agents.get(target)
        if agent is not None:
            return f"{agent.name} ({target})"
        obj = self.places.objects.get(target, {})
        label = str(obj.get("label") or obj.get("kind") or target)
        return f"the {label[:1].lower()}{label[1:]} ({target})"

    # ---- telemetry (R-7) -------------------------------------------------------------------------
    def _debug(self, conn: pr.Connection, msg: dict[str, Any]) -> None:
        event = msg.get("event")
        if not isinstance(event, str) or not 0 < len(event) <= MAX_EVENT_CHARS:
            return
        clock = self.world.clock
        self.telemetry.write(clock.now(), clock.local().strftime("%Y-%m-%d"), conn.viewer, event, msg.get("data"))
        if event == "hello" and not conn.debug:
            conn.debug = True
            if self._reloader is None or self._reloader.done():
                self._reloader = self.world.spawn(self._watch_build())

    async def _watch_build(self) -> None:
        """While a debug page is connected, tell debug pages when a new viewer build is on disk (announced once
        index.html has kept its new mtime for one poll, so a build in progress is not loaded)."""
        index = self.world.static_dir / "index.html"
        seen, candidate = _mtime(index), None
        while any(c.debug for c in self.conns.values()):
            await asyncio.sleep(RELOAD_POLL_S)
            mtime = _mtime(index)
            if mtime is None or mtime == seen:
                candidate = None
            elif mtime != candidate:
                candidate = mtime
            else:
                seen, candidate = mtime, None
                for ws, c in list(self.conns.items()):
                    if c.debug:
                        with contextlib.suppress(ConnectionError, RuntimeError):
                            await ws.send_json({"type": "reload"})
