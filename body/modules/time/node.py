#!/usr/bin/env python3
"""The time module: a Patchbay node that keeps time for whoever subscribes.

    out tick    application/json   a heartbeat every `heartbeat_minutes`: {"heartbeat": n, "now": ISO time}
    out alarm   application/json   an alarm that is due: {"id", "note", "at", "now"}
    in  set     application/json   set or cancel an alarm (see README.md)

Alarms are kept in `alarms.json` in the data directory, and survive a restart.
"""

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from patchbay import Node, Port, jsonsig

REPEATS = {"hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekly": timedelta(weeks=1)}


class Clock:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.path = Path(data) / "alarms.json"
        self.alarms = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.node = Node(
            config.get("id", "time"),
            inputs=[
                Port(
                    "set",
                    ["application/json"],
                    doc='{"id": "tea", "in": 600, "note": "..."} | {"id", "at": ISO time, "repeat": hourly|daily|weekly} | {"id", "cancel": true}',
                )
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
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.alarms, ensure_ascii=False, indent=2))
        os.replace(tmp, self.path)
        self.changed.set()

    def on_set(self, conn, input_id, signal, meta):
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
        self.alarms[req["id"]] = alarm
        self.save()

    async def ring(self):
        """Send each alarm when it is due. One that came due while the node was down rings at once."""
        while True:
            now = time.time()
            for alarm_id, alarm in sorted(self.alarms.items(), key=lambda item: item[1]["at"]):
                if alarm["at"] > now:
                    continue
                if not self.node.send(
                    "alarm",
                    jsonsig(
                        {
                            "id": alarm_id,
                            "note": alarm["note"],
                            "at": datetime.fromtimestamp(alarm["at"]).astimezone().isoformat(timespec="seconds"),
                            "now": datetime.now().astimezone().isoformat(timespec="seconds"),
                        },
                        time=now,
                    ),
                ):
                    continue  # nobody is listening: keep it until somebody is
                if "repeat" in alarm:
                    step = REPEATS[alarm["repeat"]].total_seconds()
                    alarm["at"] += step * (int((now - alarm["at"]) // step) + 1)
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
        period = float(self.config.get("heartbeat_minutes", 30)) * 60
        count = 0
        while True:
            await asyncio.sleep(period)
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
    asyncio.run(Clock(args.port, args.data, json.loads(args.config)).run())
