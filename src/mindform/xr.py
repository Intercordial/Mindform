"""The Gateway's XR side: the owner's body, pointing, gestures and viewer telemetry (spec/presence.md).

A viewer in immersive mode (WebXR) sends `xr_pose` samples, `point`, `gesture`
and, on debug pages, `xr_debug` (docs/design/world-protocol.md, "XR
additions"). `XRHub` rate-limits them per connection, validates them
(presence.py; nothing malformed is ever acted on, and nothing here raises into
the socket loop), gives the owner's body to one connection at a time (until it
leaves, disconnects or falls silent), runs the `PresenceTracker` and fans its
events out to the house minds' presence modules (env/presence.py, registered in
`Gateway.presences`). It also decides whom owner speech is for (R-3: pinch,
names, facing, then R1's conversation, then the nearest mind, then the primary
mind) and leaves the notes that travel with it on the minds' Xirang
environments (`note_for`, taken with the utterance they were made for).

The body lives only here [D1]: the owner's window presence on the house's plots
is unchanged, nothing of the body is sent to a plot server, and other houses and
visitors see nothing of it. It is limited to the focus plot [D3]: samples of
another plot are ignored, the window neither follows the primary mind nor obeys
focus requests while a body exists, and a focus change ends it. Pointing names
something only on the plots of the owner and of its minds [D4].

Telemetry is written under runs/xr and never reaches a mind or another viewer.
Time comes from the Gateway's clock (rate limits, dwell, staleness); the build
watcher polls a file in real time.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import secrets
from collections.abc import Callable, Iterable, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mindform import presence as pr
from mindform.identity import fingerprint
from mindform.journal import redact
from mindform.paths import runs_dir
from mindform.xirang import protocol
from mindform.xirang.geometry import Plot, as_plot, is_plot

if TYPE_CHECKING:
    from mindform.gateway import Gateway

log = logging.getLogger("mindform.xr")

MESSAGES = ("xr_pose", "point", "gesture", "xr_debug")
TICK_S = 0.5  # dwell events (area, attention) and staleness are checked this often while a body exists
STALE_S = 15.0  # a body without a sample for this long has ended (three missed keep-alives of 5 s)
RELOAD_POLL_S = 2.0
MAX_EVENT_CHARS = 64
MAX_DATA_BYTES = 16 * 1024
CLIP_CHARS = (4096, 2048, 1024, 512, 256, 128, 64)  # long strings of oversized data are cut to these, in turn
MAX_DAY_BYTES = 50 * 1024 * 1024
MAX_VIEWER_BYTES = MAX_DAY_BYTES // 4  # one viewer's share of a day, so a runaway page cannot starve the others
KEEP_DAYS = 14  # day files older than this are deleted
REFUSED_FOCUS = "the owner is in the world in person (XR): leave immersive mode to move the window"


def _json_size(data: Any) -> int | None:
    try:
        return len(json.dumps(data, ensure_ascii=False, sort_keys=True).encode())
    except (TypeError, ValueError, RecursionError):
        return None


def _clip(data: Any, chars: int) -> Any:
    if isinstance(data, str):
        return data if len(data) <= chars else f"{data[:chars]}…(clipped, {len(data)} chars)"
    if isinstance(data, dict):
        return {k: _clip(v, chars) for k, v in data.items()}
    if isinstance(data, list):
        return [_clip(v, chars) for v in data]
    return data


def fit(data: Any) -> Any:
    """`data` if it is at most MAX_DATA_BYTES as JSON; else with its long strings clipped (shorter and shorter)
    until it fits, so a batch of log entries keeps its short ones whole; else a truncation marker."""
    size = _json_size(data)
    if size is not None and size <= MAX_DATA_BYTES:
        return data
    if size is not None:
        with contextlib.suppress(RecursionError):
            for chars in CLIP_CHARS:
                clipped = _clip(data, chars)
                if (n := _json_size(clipped)) is not None and n <= MAX_DATA_BYTES:
                    return clipped
    return {"truncated": True, "bytes": size}


class XRTelemetry:
    """Viewer telemetry as JSON lines, one file per day under runs/xr: each entry's data at most MAX_DATA_BYTES
    (`fit`), each viewer at most MAX_VIEWER_BYTES and each file at most MAX_DAY_BYTES a day (a warning once when a
    bound is first hit), every line redacted (the journal's known secrets and `hidden()`, e.g. the window's access
    token). The first write of a day deletes day files older than KEEP_DAYS."""

    def __init__(self, root: Path | None = None, hidden: Callable[[], Iterable[str | None]] = tuple) -> None:
        self.root = root  # None: runs_dir()/xr, resolved at each write
        self.hidden = hidden
        self._day: str | None = None  # the day the counters below are for
        self._spent: dict[str, int] = {}  # viewer -> bytes written that day
        self._warned: set[str] = set()  # the bounds hit that day: a viewer id, or "" for the day's file

    def dir(self) -> Path:
        return self.root or runs_dir() / "xr"

    def path(self, day: str) -> Path:
        return self.dir() / f"{day}.jsonl"

    def _redact(self, text: str) -> str:
        text = redact(text)
        for s in self.hidden():
            if s:
                text = text.replace(s, "[REDACTED]")
        return text

    def _scrub(self, data: Any) -> Any:
        """`data` with every string redacted, before `fit` clips it: a clip must not cut a secret into a prefix
        that no longer matches it (the written line is redacted again, keys included)."""
        if isinstance(data, str):
            return self._redact(data)
        if isinstance(data, dict):
            return {k: self._scrub(v) for k, v in data.items()}
        if isinstance(data, list):
            return [self._scrub(v) for v in data]
        return data

    def write(self, ts: float, day: str, viewer: str, event: str, data: Any) -> bool:
        if day != self._day:
            self._day, self._spent, self._warned = day, {}, set()
            self._prune(day)
        try:
            data = fit(self._scrub(data))
        except RecursionError:  # (nested too deep to walk: as fit() says of what it cannot measure)
            data = {"truncated": True, "bytes": None}
        entry = {"ts": ts, "viewer": viewer, "event": event, "data": data}
        line = (self._redact(json.dumps(entry, ensure_ascii=False, sort_keys=True)) + "\n").encode()
        spent = self._spent.get(viewer, 0)
        if spent + len(line) > MAX_VIEWER_BYTES:
            self._warn(viewer, f"viewer {viewer} used its share of the day ({MAX_VIEWER_BYTES} bytes)")
            return False
        path = self.path(day)
        try:
            if path.exists() and path.stat().st_size + len(line) > MAX_DAY_BYTES:
                self._warn("", f"{path.name} is full ({MAX_DAY_BYTES} bytes)")
                return False
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as f:
                f.write(line)
        except OSError as exc:
            log.warning("xr telemetry not written: %s", exc)
            return False
        self._spent[viewer] = spent + len(line)
        return True

    def _warn(self, key: str, what: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning("xr telemetry: %s; dropped until tomorrow", what)

    def _prune(self, today: str) -> None:
        try:
            cutoff = date.fromisoformat(today) - timedelta(days=KEEP_DAYS)
            files = list(self.dir().glob("*.jsonl"))
        except (ValueError, OSError):
            return
        for f in files:
            try:
                if date.fromisoformat(f.stem) < cutoff:
                    f.unlink(missing_ok=True)
            except (ValueError, OSError):
                continue  # not a day file, or already gone


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class XRHub:
    """Owner presence for one Gateway. The Gateway forwards XR messages (`message`), voice hints (`hint`), closed
    connections (`gone`), focus changes (`refuse_focus`, `focus_moved`) and asks it whom owner speech is for
    (`route`). Viewers are the Gateway's per-connection objects (compared by identity)."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self.tracker = pr.PresenceTracker()
        self.owner: Any = None  # the viewer connection that owns the body
        self._sampled = -math.inf  # when the owner last sent a valid sample
        self.conns: dict[Any, pr.Connection] = {}
        self.telemetry = XRTelemetry(hidden=lambda: (gateway.access_token,))
        self._places: tuple[tuple[Any, ...], pr.Places] | None = None  # (what it was made from, the places)
        self._point: tuple[str, float] | None = None  # (referent, when)
        self._ticker: asyncio.Task | None = None
        self._reloader: asyncio.Task | None = None

    @property
    def body(self) -> pr.OwnerBody | None:
        return self.tracker.body

    # ---- the focus plot -----------------------------------------------------------------------------
    def _view(self) -> Any:
        return self.gateway._views.get(self.gateway.focus)

    def _house_plot(self, v: Any) -> bool:
        """Is `v` a plot of the owner or of its minds (where the owner is a window, [X-8])?"""
        return v is not None and self.gateway._may_window(v.holder)

    def places(self) -> pr.Places | None:
        """The focus plot's places (None while its information is not known), named in the holder's words only on a
        plot the owner holds: a mind's words must not reach the other minds as the owner's ([X-42])."""
        v = self._view()
        if v is None or v.info is None:
            return None
        labels = v.holder == self.gateway.owner_key
        made_of = (v.plot, v.snap_hash, id(v.info), labels)
        if self._places is None or self._places[0] != made_of:
            self._places = (made_of, pr.Places(v.info, labels=labels))
        return self._places[1]

    def spots(self) -> dict[str, pr.Spot]:
        """The house's minds present in the focus plot, by name, where they are (presence area and position)."""
        v = self._view()
        if v is None:
            return {}
        out: dict[str, pr.Spot] = {}
        for key, env in self.gateway._mind_by_key().items():
            p = v.presences.get(key)
            name = getattr(env, "me", None)
            if not isinstance(p, dict) or not isinstance(name, str) or p.get("window"):
                continue
            area = p.get("area") if protocol.valid_id(p.get("area")) else None
            out[name] = pr.Spot(area, pr.plot_pos(p.get("pos")))
        return out

    def audible(self, spots: Mapping[str, pr.Spot]) -> dict[str, pr.Spot]:
        """The minds of `spots` that hear the owner's speech in the focus plot: all of them where the owner is a
        window (heard plot-wide, [W-2]); where the owner is a guest (someone else's plot) only those in the area of
        the owner's presence there ([W-6]), so that XR never addresses speech to a mind that cannot hear it (R-3)."""
        g, v = self.gateway, self._view()
        here = g._present is not None and g._present[1] == g.focus
        window = g._present_window if here else self._house_plot(v)  # (not there yet: as the say will enter)
        if window:
            return dict(spots)
        p = v.presences.get(g.owner_key) if here and v is not None else None
        area = p.get("area") if isinstance(p, dict) else None
        return {n: s for n, s in spots.items() if area is not None and s.area == area}

    def ids(self) -> dict[str, str]:
        """The browser's ids (fingerprints) of the house's minds present in the focus plot -> their names."""
        spots = self.spots()
        out: dict[str, str] = {}
        for key, env in self.gateway._mind_by_key().items():
            name = getattr(env, "me", None)
            if name in spots:
                with contextlib.suppress(ValueError, TypeError):
                    out[fingerprint(key)] = name
        return out

    # ---- from viewers ----------------------------------------------------------------------------
    def message(self, viewer: Any, kind: str, msg: Mapping[str, Any]) -> None:
        """An XR message of a viewer; whatever it holds, nothing raises (R-2)."""
        try:
            self._message(viewer, kind, msg)
        except Exception:  # noqa: BLE001 - a viewer's message must never close its connection
            log.warning("an %s message could not be handled", kind, exc_info=True)

    def _message(self, viewer: Any, kind: str, msg: Mapping[str, Any]) -> None:
        now = self.gateway.clock.now()
        conn = self.conns.get(viewer)
        if conn is None:
            conn = self.conns[viewer] = pr.Connection(secrets.token_hex(3))
        if kind == "xr_pose" and msg.get("xr") is False:  # leaving immersion is never rate-limited
            if viewer is self.owner:
                self.end()
            return
        if not conn.allow(kind, now):
            return
        if kind == "xr_pose":
            self._pose(viewer, msg, now)
        elif kind == "point":
            self._point_at(viewer, msg, now)
        elif kind == "gesture":
            self._gesture(viewer, msg, now)
        elif kind == "xr_debug":
            self._debug(viewer, conn, msg)

    def hint(self, viewer: Any, msg: Mapping[str, Any]) -> tuple[str | None, str | None]:
        """(to, by) of a voice segment, `to` a house mind's name; only the viewer owning the body gives hints."""
        if viewer is None or viewer is not self.owner or self.body is None:
            return None, None
        try:
            return pr.parse_hint(msg, self.ids())
        except Exception:  # noqa: BLE001 - see message()
            return None, None

    def gone(self, viewer: Any) -> None:
        self.conns.pop(viewer, None)
        if viewer is self.owner:
            self.end()

    def end(self) -> None:
        """The body is gone: tell the minds, forget the pending point, stop the dwell ticker."""
        self.owner, self._point, self._sampled = None, None, -math.inf
        current = None
        with contextlib.suppress(RuntimeError):  # (no running loop)
            current = asyncio.current_task()
        if self._ticker is not None and self._ticker is not current:
            self._ticker.cancel()
        self._ticker = None
        self._fan(self.tracker.end())

    def stop(self) -> None:
        self.end()
        self.conns.clear()
        if self._reloader is not None:
            self._reloader.cancel()
            self._reloader = None

    def refuse_focus(self, plot: Plot) -> str | None:
        """Why a viewer's focus request is refused: the owner is in the focus plot in person [D3]."""
        return REFUSED_FOCUS if self.body is not None and plot != self.gateway.focus else None

    def focus_moved(self) -> None:
        """The focus changed: a body in another plot ends [D3]."""
        body = self.body
        if body is not None and body.plot != self.gateway.focus:
            self.end()

    def _pose(self, viewer: Any, msg: Mapping[str, Any], now: float) -> None:
        parsed = pr.parse_pose(msg, self.ids())
        if parsed is None:
            return
        plot, pos, yaw, facing = parsed
        places = self.places()
        if plot != self.gateway.focus or places is None:
            return  # XR is limited to the focus plot (one the window knows) [D3]
        if self.owner is not None and viewer is not self.owner:
            if now - self._sampled <= STALE_S:
                return  # one body: a second immersive viewer only watches
            self.end()  # the owning page fell silent (e.g. a half-open socket after a reconnect): this one takes over
        area = places.area_at(pos)
        zone, nearest = places.zone_near(area, pos), places.zone_near(area, pos, math.inf)
        body = pr.OwnerBody(plot, pos, yaw, facing, area, zone, nearest, places.where(area, zone, nearest))
        self.owner, self._sampled = viewer, now
        self._fan(self.tracker.update(body, self.spots(), now))
        if self._ticker is None or self._ticker.done():
            self._ticker = self.gateway._spawn(self._tick())

    async def _tick(self) -> None:
        clock = self.gateway.clock
        while self.body is not None:
            await clock.sleep(TICK_S)
            body, now = self.body, clock.now()
            if body is None:
                return
            if now - self._sampled > STALE_S or body.plot != self.gateway.focus:
                self.end()  # no keep-alive: the page is gone even if its socket is not; or the window moved
                return
            self._fan(self.tracker.tick(self.spots(), now))

    def _point_at(self, viewer: Any, msg: Mapping[str, Any], now: float) -> None:
        body, v, plot = self.body, self._view(), msg.get("plot")
        if viewer is not self.owner or body is None or not is_plot(plot) or as_plot(plot) != body.plot:
            return
        if v is None or v.info is None or not self._house_plot(v):
            return  # a referent only on the plots of the owner and of its minds [D4]
        target = msg.get("target")
        if isinstance(target, str) and len(target) <= pr.MAX_ID and (referent := self.referent(v, target)):
            self._point = (referent, now)

    def referent(self, v: Any, target: str) -> str | None:
        """How a thing (element id) or someone (fingerprint) of plot view `v` is named in a note, from trusted
        data only: the element kind's name in the published vocabulary and the element id; a house mind's display
        name and name; anyone else as a visitor with a short fingerprint."""
        for el in v.info.get("elements", []):
            if el.get("id") == target and protocol.valid_id(target):
                kind = el.get("kind")
                definition = self.gateway._kinds(kind) if isinstance(kind, str) else None
                label = pr.clean_label(definition.get("label")) if isinstance(definition, dict) else None
                return pr.thing_referent(target, label)
        minds = self.gateway._mind_by_key()
        for key, p in v.presences.items():
            if key == self.gateway.owner_key or not isinstance(p, dict) or p.get("window"):
                continue
            try:
                if fingerprint(key) != target or self.gateway._blocked(key):
                    continue
            except (ValueError, TypeError):
                continue
            env = minds.get(key)
            if env is None:
                return f"a visitor ({target[:8]})"
            display = pr.clean_label(getattr(env, "display", None)) or str(getattr(env, "me", ""))
            return f"{display} ({getattr(env, 'me', '')})"
        return None

    def _gesture(self, viewer: Any, msg: Mapping[str, Any], now: float) -> None:
        body, kind = self.body, msg.get("kind")
        if viewer is not self.owner or body is None or not isinstance(kind, str) or kind not in pr.GESTURE_KINDS:
            return
        spots = self.spots()
        target = pr.gesture_target(pr.known(msg.get("to"), self.ids()), body, spots)
        if (ev := self.tracker.gesture(kind, target, now)) is not None:
            self._fan([ev])

    def _fan(self, events: list[pr.PresenceEvent]) -> None:
        for ev in events:
            for env in list(self.gateway.presences.values()):
                try:
                    env.presence(ev)
                except Exception:  # noqa: BLE001 - one mind's module must not keep the others from it
                    log.warning("a presence module failed on %s", ev.type, exc_info=True)

    # ---- owner speech (R-3, R-4) -------------------------------------------------------------
    def route(
        self,
        text: str,
        named: list[str],
        host: str | None,
        *,
        hands_free: bool = False,
        hint: tuple[str | None, str | None] = (None, None),
        typed: bool = False,
    ) -> list[str]:
        """Whom owner speech is for (names of the house's minds, in order; R-3 with [V-5]); the minds it chose by a
        pinch, by facing or as the nearest (and every mind named, typed or spoken) become engaged. A hint and the
        nearest mind count only among the minds that hear the owner there (`audible`). Without a body or without any
        presence module this is exactly the attention rule of [V-5] (R-6). The notes (why, and a point of the last
        POINT_WINDOW_S, consumed) are left on the chosen minds' Xirang environments for this `text`, and on every mind
        they replace a note left for the same words before (whose utterance never reached it)."""
        attention = self.gateway.attention
        body = self.body if self.gateway.presences else None
        spots = self.audible(self.spots()) if body is not None else {}
        picks = pr.choose_addressees(named, *hint, body, spots, engaged=attention.engaged(), host=host,
                                     hands_free=hands_free, typed=typed)  # fmt: skip
        minds = list(picks)
        if minds and pr.ENGAGED not in picks.values():
            attention.addressed(minds)  # the conversation is with them now (an unnamed follow-up does not extend it)
        point = self._take_point() if body is not None else None
        owner = self.gateway.owner_name
        notes = {mind: " ".join(n for n in (pr.reason_note(reason, owner, heard=not typed), point) if n)
                 for mind, reason in picks.items()}  # fmt: skip
        for mind, env in self.gateway.minds.items():
            leave = getattr(env, "note_for", None)
            if callable(leave):
                leave(text, notes.get(mind) or None)
        return minds

    def _take_point(self) -> str | None:
        point, self._point = self._point, None
        if point is None or self.gateway.clock.now() - point[1] > pr.POINT_WINDOW_S:
            return None
        return pr.point_note(self.gateway.owner_name, point[0])

    # ---- telemetry (R-7) -------------------------------------------------------------------------
    def _debug(self, viewer: Any, conn: pr.Connection, msg: Mapping[str, Any]) -> None:
        event = msg.get("event")
        if not isinstance(event, str) or not 0 < len(event) <= MAX_EVENT_CHARS:
            return
        clock = self.gateway.clock
        self.telemetry.write(clock.now(), clock.local().strftime("%Y-%m-%d"), conn.viewer, event, msg.get("data"))
        if event == "hello" and not conn.debug:
            conn.debug = True
            if self._reloader is None or self._reloader.done():
                self._reloader = self.gateway._spawn(self._watch_build())

    async def _watch_build(self) -> None:
        """While a debug page is connected, tell debug pages when a new viewer build is on disk (announced once
        index.html has kept its new mtime for one poll, so a build in progress is not loaded). Real time: it polls
        a file."""
        index = self.gateway.static_dir / "index.html"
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
                for viewer, c in list(self.conns.items()):
                    if c.debug:
                        viewer.put(json.dumps({"type": "reload"}))
