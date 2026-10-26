"""Time environment: heartbeats and self-set alarms.

Waking up is part of the environment: the heartbeat is a perception stream,
and alarms the mind sets with `time.set_alarm` come back as perceptions.
State (last heartbeat, pending alarms) persists across restarts.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, schema
from mindform.genome import Tunable
from mindform.perception import Modality, StreamSpec, new_id

log = logging.getLogger("mindform.env.time")

MAX_SLEEP_CHUNK_S = 60.0
MIN_ALARM_S = 30
MAX_ALARM_S = 30 * 86400


DAY_NOTE = (
    "free time: if you feel like it, take one small concrete step on something of your own (self/goals.md, "
    "the project board) or enjoy the world around you; if nothing calls you, just rest"
)
NIGHT_NOTE = "night: sleep; only act if something important happened"


ACTIVE_NOTE = (
    "free time, and you have energy now: do one small, concrete thing of your own — a step on a project or a "
    "habit from self/goals.md or the board, or something you enjoy in the world (music, the garden, a book) — then "
    "end the wake. Keep it small, and don't message anyone without a real reason"
)


def heartbeat_note(hour: int, n: int = 1, active_every: int = 0) -> str:
    """Guidance carried by heartbeat number `n`: rest at night (23-7); by day every `active_every`-th heartbeat is
    an active one (0: never), the others lean towards rest."""
    if hour >= 23 or hour < 7:
        return NIGHT_NOTE
    return ACTIVE_NOTE if active_every and n % active_every == 0 else DAY_NOTE


class TimeEnv(Env):
    name = "time"

    def __init__(
        self,
        heartbeat_seconds: float = 600,
        startup_delay: float = 5.0,
        heartbeat_min: float = 300,
        active_every: int = 3,
    ) -> None:
        super().__init__()
        self.heartbeat_seconds = heartbeat_seconds
        self.configured_heartbeat = heartbeat_seconds
        self.active_every = active_every
        self.configured_active_every = active_every
        self.heartbeat_min = min(heartbeat_min, heartbeat_seconds) if heartbeat_seconds > 0 else heartbeat_min
        self.startup_delay = startup_delay
        self.alarms: list[dict[str, Any]] = []
        self.last_heartbeat: float | None = None
        self.heartbeats = 0
        self._tasks: list[asyncio.Task] = []
        self._alarm_changed = asyncio.Event()

    # ---- signature -------------------------------------------------------------
    def tunables(self) -> list[Tunable]:
        if self.configured_heartbeat <= 0:
            return []  # heartbeats switched off by the operator
        return [
            Tunable(self.name, "heartbeat_seconds", int(self.configured_heartbeat), int(self.heartbeat_min), 3600,
                    "seconds between your heartbeats (free time)"),
            Tunable(self.name, "active_every", self.configured_active_every, 0, 12,
                    "every n-th daytime heartbeat is an active one (0: never)"),
        ]  # fmt: skip

    def tune(self, name: str, value: Any) -> None:
        if name == "heartbeat_seconds":
            self.heartbeat_seconds = float(value)
        elif name == "active_every":
            self.active_every = int(value)
        else:
            raise KeyError(name)

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("heartbeat", Modality.EVENT, overflow="latest", wake=True, description="periodic free time"),
            StreamSpec("alarm", Modality.EVENT, overflow="keep_all", wake=True, description="alarms you set yourself"),
        ]

    def actions(self) -> list[ActionSpec]:
        return [
            ActionSpec(
                "set_alarm",
                "Set an alarm that wakes you later with your note. Give exactly one of "
                "delay_seconds (from now) or at (local ISO time like 2026-10-25T18:30). "
                "Use 0 / empty string for the one you don't use.",
                schema(
                    {
                        "delay_seconds": {"type": "integer", "description": "seconds from now, or 0"},
                        "at": {"type": "string", "description": "local ISO datetime, or empty"},
                        "note": {"type": "string", "description": "what the alarm is for"},
                    }
                ),
                self._set_alarm,
            ),
            ActionSpec(
                "cancel_alarm",
                "Cancel a pending alarm by id.",
                schema({"alarm_id": {"type": "string"}}),
                self._cancel_alarm,
            ),
            ActionSpec("list_alarms", "List pending alarms.", schema({}), self._list_alarms),
        ]

    def instructions(self) -> str:
        minutes = round(self.heartbeat_seconds / 60, 1)
        return (
            f"Heartbeats (time.heartbeat) wake you about every {minutes:g} minutes: that is free time. "
            "If anything happened since your last diary entry, write one; tend your memory; plan with alarms; "
            "otherwise just rest (end the wake without tools). "
            f"Alarms you set with time__set_alarm (between {MIN_ALARM_S} s and 30 days ahead) come back as "
            "time.alarm perceptions carrying your note. Pending alarms survive restarts."
        )

    def observe(self) -> str:
        assert self.ctx is not None
        clock = self.ctx.clock
        now = clock.now()
        lines = [f"Now: {clock.local(now):%Y-%m-%d %A %H:%M} ({clock.local(now).tzname()})"]
        nxt = self._next_heartbeat_at()
        if nxt is not None:
            lines.append(f"Next heartbeat: ~{clock.local(nxt):%H:%M}")
        if self.alarms:
            for a in sorted(self.alarms, key=lambda a: a["due"]):
                lines.append(f"Alarm {a['id']} at {clock.local(a['due']):%m-%d %H:%M}: {a['note']}")
        else:
            lines.append("No pending alarms.")
        return "\n".join(lines)

    # ---- lifecycle ---------------------------------------------------------------
    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self._started_at = ctx.clock.now()
        self._load()
        self._tasks = [
            asyncio.create_task(self._heartbeat_loop(), name="time:heartbeat"),
            asyncio.create_task(self._alarm_loop(), name="time:alarms"),
        ]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []

    # ---- state -----------------------------------------------------------------
    def _path(self):
        assert self.ctx is not None
        return self.ctx.state_dir / "time.json"

    def _load(self) -> None:
        p = self._path()
        if p.exists():
            data = json.loads(p.read_text())
            self.last_heartbeat = data.get("last_heartbeat")
            self.heartbeats = data.get("heartbeats", 0)
            self.alarms = data.get("alarms", [])

    def _save(self) -> None:
        data = {"last_heartbeat": self.last_heartbeat, "heartbeats": self.heartbeats, "alarms": self.alarms}
        tmp = self._path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, sort_keys=True, indent=1))
        tmp.replace(self._path())

    # ---- heartbeat -----------------------------------------------------------------
    def _next_heartbeat_at(self) -> float | None:
        if self.heartbeat_seconds <= 0 or self.ctx is None:
            return None
        if self.last_heartbeat is None:
            return self._started_at + self.heartbeat_seconds
        return self.last_heartbeat + self.heartbeat_seconds

    async def _heartbeat_loop(self) -> None:
        assert self.ctx is not None
        clock = self.ctx.clock
        if self.heartbeat_seconds <= 0:
            return
        due = self._next_heartbeat_at()
        assert due is not None
        if due <= clock.now():
            due = clock.now() + self.startup_delay  # overdue after downtime: beat soon after start
        while True:
            try:
                # sleep in short chunks against the wall clock, so suspend/resume cannot delay a beat for hours
                while (remaining := due - clock.now()) > 0:
                    await clock.sleep(min(remaining, MAX_SLEEP_CHUNK_S))
                self.heartbeats += 1
                self.last_heartbeat = clock.now()
                self._save()
                self.emit(
                    "heartbeat",
                    "tick",
                    {
                        "text": "heartbeat",
                        "n": self.heartbeats,
                        "note_for_mind": heartbeat_note(clock.local().hour, self.heartbeats, self.active_every),
                    },
                )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a failing beat must not stop future beats
                log.exception("heartbeat failed")
            due = max(self._next_heartbeat_at() or 0.0, clock.now() + 1.0)

    _started_at: float = 0.0

    # ---- alarms ------------------------------------------------------------------
    async def _alarm_loop(self) -> None:
        assert self.ctx is not None
        clock = self.ctx.clock
        while True:
            now = clock.now()
            due = [a for a in self.alarms if a["due"] <= now]
            if due:
                self.alarms = [a for a in self.alarms if a["due"] > now]
                self._save()
                for a in sorted(due, key=lambda a: a["due"]):
                    self.emit(
                        "alarm",
                        "alarm",
                        {"text": a["note"], "alarm_id": a["id"], "set_at": a["set_at"], "due": a["due"]},
                    )
                continue
            nxt = min((a["due"] for a in self.alarms), default=None)
            self._alarm_changed.clear()
            timeout = MAX_SLEEP_CHUNK_S if nxt is None else min(max(0.0, nxt - now), MAX_SLEEP_CHUNK_S)
            children = [asyncio.create_task(clock.sleep(timeout)), asyncio.create_task(self._alarm_changed.wait())]
            try:
                await asyncio.wait(children, return_when=asyncio.FIRST_COMPLETED)
            finally:  # also when this loop is cancelled: leave no orphan tasks behind
                for t in children:
                    t.cancel()
                await asyncio.gather(*children, return_exceptions=True)

    def _set_alarm(self, args: dict[str, Any]) -> str:
        assert self.ctx is not None
        clock = self.ctx.clock
        now = clock.now()
        delay = int(args.get("delay_seconds") or 0)
        at = (args.get("at") or "").strip()
        note = (args.get("note") or "").strip()
        if not note:
            raise ActionError("note is required")
        if delay and at:
            raise ActionError("give either delay_seconds or at, not both")
        if at:
            try:
                dt = datetime.fromisoformat(at)
            except ValueError:
                raise ActionError(f"cannot parse at={at!r}; use ISO format like 2026-10-25T18:30") from None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=clock.tz)
            due = dt.timestamp()
        elif delay:
            due = now + delay
        else:
            raise ActionError("give delay_seconds or at")
        if not (MIN_ALARM_S <= due - now <= MAX_ALARM_S):
            raise ActionError(f"alarm must be between {MIN_ALARM_S} seconds and 30 days from now")
        alarm = {"id": new_id("alarm"), "due": due, "note": note, "set_at": now}
        self.alarms.append(alarm)
        self._save()
        self._alarm_changed.set()
        return f"alarm {alarm['id']} set for {clock.local(due):%Y-%m-%d %H:%M:%S}"

    def _cancel_alarm(self, args: dict[str, Any]) -> str:
        aid = args.get("alarm_id", "")
        before = len(self.alarms)
        self.alarms = [a for a in self.alarms if a["id"] != aid]
        if len(self.alarms) == before:
            raise ActionError(f"no pending alarm {aid}")
        self._save()
        self._alarm_changed.set()
        return f"alarm {aid} cancelled"

    def _list_alarms(self, args: dict[str, Any]) -> str:
        assert self.ctx is not None
        if not self.alarms:
            return "no pending alarms"
        return "\n".join(
            f"{a['id']}: {self.ctx.clock.local(a['due']):%Y-%m-%d %H:%M:%S} {a['note']}"
            for a in sorted(self.alarms, key=lambda a: a["due"])
        )
