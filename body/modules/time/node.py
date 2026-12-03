#!/usr/bin/env python3
"""The time module: a Patchbay node that keeps time for whoever subscribes.

    out tick    application/json   a heartbeat every `heartbeat_minutes`: {"heartbeat": n, "now": ISO time}
    out alarm   application/json   an alarm that is due: {"id", "note", "at", "now"}; one that rings more than a minute
                                   late (the host slept, the module was down) adds "late": true and "late_seconds",
                                   and a repeating one "missed": how many more of its times passed meanwhile
    in  set     application/json   set or cancel an alarm (see README.md)
    in  pace    application/json   set the heartbeat: {"minutes", "quiet"?: {"window", "minutes"}} | {"reset": true}

Times are local: the kernel gives its modules the owner's time zone (`TZ`), so an `at` without an offset, the
quiet window and the times it reports are the owner's. A daily or weekly alarm keeps its time of day on the owner's
clock, over a change to or from summer time and after the owner's time zone has changed.

Alarms are kept in `alarms.json`, the pace of the heartbeat in `pace.json`, in the data directory; both survive a
restart, and a power cut (`durable`). A file that cannot be read is set aside (`*.broken-<time>`), its backup is read
if there is one, else the module starts without it; the log says so.
"""

import argparse
import asyncio
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import durable
import otlp
from patchbay import Node, Port, jsonsig

log = logging.getLogger("time")

LATE = 60  # seconds after which an alarm that rings says it is late
REPEATS = {"hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekly": timedelta(weeks=1)}


def local_zone():
    """The local time zone as a zone with its rules (the owner's, from `TZ`), or None for the system's."""
    try:
        return ZoneInfo(os.environ["TZ"].lstrip(":"))
    except (KeyError, ValueError, OSError):
        return None


def following(alarm, now, zone=None):
    """The first time of a repeating alarm after `now`. An hourly one goes by the hour; a daily or weekly one by the
    clock of `zone`, at the time of day it was set for (`wall`): over a change to or from summer time, and after the
    owner's time zone has changed, it is still at that time of day."""
    if alarm["repeat"] == "hourly":
        step = REPEATS["hourly"].total_seconds()
        return alarm["at"] + step * (int((now - alarm["at"]) // step) + 1)
    at = datetime.fromtimestamp(alarm["at"], zone) if zone else datetime.fromtimestamp(alarm["at"]).astimezone()
    if isinstance(alarm.get("wall"), str) and re.fullmatch(r"\d\d:\d\d:\d\d", alarm["wall"]):
        hour, minute, second = map(int, alarm["wall"].split(":"))
        at = at.replace(hour=hour, minute=minute, second=second)
    while at.timestamp() <= now:
        at += REPEATS[alarm["repeat"]]  # on the wall clock of `zone`: a day is a day, 23 or 25 hours long
    return at.timestamp()


class Clock:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.path = Path(data) / "alarms.json"
        self.alarms = {
            alarm_id: {"at": alarm["at"], "note": str(alarm.get("note", "")), **({"repeat": alarm["repeat"]} if alarm.get("repeat") in REPEATS else {}),
                       **({"wall": alarm["wall"]} if isinstance(alarm.get("wall"), str) else {})}
            for alarm_id, alarm in durable.load_json(self.path, {}, dict, log)[0].items()
            if isinstance(alarm, dict) and isinstance(alarm.get("at"), (int, float)) and math.isfinite(alarm["at"])
        }
        self.pace_path = Path(data) / "pace.json"
        self.pace = durable.load_json(self.pace_path, {}, dict, log)[0]
        self.paced = asyncio.Event()
        self.node = Node(
            config.get("id", "time"),
            inputs=[
                Port(
                    "set",
                    ["application/json"],
                    doc='{"id": "tea", "in": 600, "note": "..."} | {"id", "at": ISO time, "repeat": hourly|daily|weekly} | {"id", "cancel": true}',
                ),
                Port(
                    "pace",
                    ["application/json"],
                    doc='{"minutes": 30, "quiet"?: {"window": "23:00-07:00", "minutes": 180}} | {"reset": true}: the heartbeat',
                ),
            ],
            outputs=[
                Port("tick", ["application/json"], doc="heartbeat"),
                Port("alarm", ["application/json"], doc="an alarm that is due"),
            ],
        )
        self.node.on_hello = lambda conn: conn.patch_same_name()
        self.node.on_signal = self.on_set
        self.changed = asyncio.Event()

    def save(self):
        durable.write_json(self.path, self.alarms, backup=True, indent=2)
        self.changed.set()

    def on_set(self, conn, input_id, signal, meta):
        if input_id == "pace":
            return self.on_pace(signal.data)
        req = signal.data
        if not isinstance(req, dict) or not isinstance(req.get("id"), str):
            return
        if req.get("cancel"):
            self.alarms.pop(req["id"], None)
            return self.save()
        try:
            if "in" in req:
                at = time.time() + float(req["in"])
            else:
                at = datetime.fromisoformat(req["at"]).astimezone().timestamp()
        except (KeyError, TypeError, ValueError):
            return
        alarm = {"at": at, "note": str(req.get("note", ""))}
        if req.get("repeat") in REPEATS:
            alarm["repeat"] = req["repeat"]
            if req["repeat"] != "hourly":  # the time of day on the owner's clock
                alarm["wall"] = datetime.fromtimestamp(at).strftime("%H:%M:%S")
        self.alarms[req["id"]] = alarm
        self.save()

    def on_pace(self, req):
        """Set how often the heartbeat comes, with an optional quieter pace inside a daily window."""
        if not isinstance(req, dict):
            return
        if req.get("reset"):
            pace = {}
        else:
            try:
                pace = {"minutes": float(req["minutes"])}
                quiet = req.get("quiet")
                if quiet:
                    window = str(quiet["window"])
                    parts = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", window)
                    if not parts or int(parts[1]) > 23 or int(parts[3]) > 23 or int(parts[2]) > 59 or int(parts[4]) > 59:
                        return
                    pace["quiet"] = {"window": window, "minutes": float(quiet["minutes"])}
            except (KeyError, TypeError, ValueError):
                return
            if not all(math.isfinite(m) and m > 0 for m in (pace["minutes"], pace.get("quiet", {}).get("minutes", 1))):
                return  # a NaN would never fall due, and the heartbeat's loop would spin without yielding
        self.pace = pace
        durable.write_json(self.pace_path, pace, backup=True, indent=2)
        self.paced.set()

    def period(self, now):
        """The time between heartbeats at this moment, in seconds."""
        minutes = float(self.pace.get("minutes") or self.config.get("heartbeat_minutes", 30))
        quiet = self.pace.get("quiet")
        if quiet:
            (sh, sm), (eh, em) = (map(int, part.split(":")) for part in quiet["window"].split("-"))
            start, end, minute = sh * 60 + sm, eh * 60 + em, now.hour * 60 + now.minute
            inside = start <= minute < end if start <= end else minute >= start or minute < end
            if inside:
                minutes = quiet["minutes"]
        return minutes * 60

    async def ring(self):
        """Send each alarm when it is due. One that came due while the node was down, or the host slept, rings at
        once, once, and says how late it is."""
        while True:
            now = time.time()
            for alarm_id, alarm in sorted(self.alarms.items(), key=lambda item: item[1]["at"]):
                if alarm["at"] > now:
                    continue
                data = {
                    "id": alarm_id,
                    "note": alarm["note"],
                    "at": datetime.fromtimestamp(alarm["at"]).astimezone().isoformat(timespec="seconds"),
                    "now": datetime.now().astimezone().isoformat(timespec="seconds"),
                }
                late = now - alarm["at"]
                if late > LATE:
                    data.update(late=True, late_seconds=round(late))
                    if "repeat" in alarm:
                        data["missed"] = int(late // REPEATS[alarm["repeat"]].total_seconds())
                if not self.node.send("alarm", jsonsig(data, time=now)):
                    continue  # nobody is listening: keep it until somebody is
                if "repeat" in alarm:
                    alarm["at"] = following(alarm, now, local_zone())
                else:
                    del self.alarms[alarm_id]
                self.save()
            self.changed.clear()
            upcoming = [alarm["at"] for alarm in self.alarms.values() if alarm["at"] > now]
            wait = min([at - now for at in upcoming] + [1.0]) if self.alarms else None
            try:
                await asyncio.wait_for(self.changed.wait(), wait)
            except asyncio.TimeoutError:
                pass

    async def beat(self):
        """A heartbeat when the current pace says one is due since the last. A change of pace counts from the last."""
        count, last = 0, time.time()
        while True:
            self.paced.clear()
            due = last + self.period(datetime.now().astimezone())
            if time.time() < due:
                try:
                    await asyncio.wait_for(self.paced.wait(), min(due - time.time(), 60))
                except asyncio.TimeoutError:
                    pass
                continue
            last = time.time()
            count += 1
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            self.node.send("tick", jsonsig({"heartbeat": count, "now": now}, time=time.time(), flush=True))

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        await asyncio.gather(self.ring(), self.beat())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("time")  # its logs go to the owner's telemetry too, when the kernel has it on
    asyncio.run(Clock(args.port, args.data, json.loads(args.config)).run())
