#!/usr/bin/env python3
"""The resource module: a Patchbay node that keeps account of what the mind's agent consumes, and of the limits
of the subscription it runs on.

    in  agent   application/json   what the mind's node reports of its agent: each turn, and the provider's limits
    in  ask     application/json   {}: answered on `usage`
    in  set     application/json   set or cancel an alert (see README.md)
    out usage   application/json   the answer to `ask`: the limits as last reported, and the mind's own consumption
    out alert   application/json   an alert has come true

The node learns only what the mind's node reports, so the limits are as fresh as the mind's last turn. Costs are
what the tokens would cost at list price; a subscription is not billed by them. Each turn says what it is billed to
(`billing`): "subscription" (an OAuth token) or "api" (an API key, which has no windows: the costs are then what is
billed, and only alerts on the mind's own consumption ring).
"""

import argparse
import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import durable
import otlp
from patchbay import Node, Port, jsonsig

log = logging.getLogger("resource")

SPANS = {"last_hour": 3600, "last_24h": 86400, "last_7d": 7 * 86400}
MEASURES = ("cost_usd", "turns", "input", "output", "cache_read", "cache_write")
NOTES = {
    "api": "The agent runs on an Anthropic API key, billed per token: cost_usd is what the tokens cost at list price, "
    "and there are no subscription windows, so `limits` is null and alerts on a window do not ring; set one on "
    'your own cost_usd instead ({"id": "day", "own": "cost_usd", "hours": 24, "above": 20}).',
    None: "utilization is a fraction of a window's limit. cost_usd is what the tokens would cost at list "
    "price; a subscription is not billed by it. The limits are as of the last turn that reported them.",
}


def iso(epoch):
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


class Resource:
    def __init__(self, port, data, config):
        self.port, self.data = port, Path(data)
        self.turns_path, self.limits_path, self.alerts_path = (self.data / n for n in ("turns.jsonl", "limits.json", "alerts.json"))
        # a line cut short by a power cut is skipped, a file that cannot be read set aside (see `durable`)
        self.turns = [turn for turn in durable.load_jsonl(self.turns_path, log) if isinstance(turn, dict) and isinstance(turn.get("time"), (int, float))]
        self.limits = durable.load_json(self.limits_path, None, dict, log)[0]
        # what the turns are billed to, as the last turn said: "subscription", "api", or None (not said)
        self.billing = next((turn["billing"] for turn in reversed(self.turns) if turn.get("billing")), None)
        self.alerts = {k: v for k, v in durable.load_json(self.alerts_path, {}, dict, log)[0].items() if isinstance(v, dict) and self.valid(v)}
        for alert in config.get("alerts", []):  # the alerts of the settings are set once, and are then the mind's
            if isinstance(alert, dict) and alert.get("id") not in self.alerts and self.valid(alert):
                self.alerts[alert["id"]] = {**alert, "armed": True}
        self.node = Node(
            config.get("id", "resource"),
            inputs=[
                Port("agent", ["application/json"], doc="what the mind's node reports of its agent"),
                Port("ask", ["application/json"], doc="{}: answered on `usage`"),
                Port(
                    "set",
                    ["application/json"],
                    doc='{"id", "window": "seven_day", "above": 0.8} | {"id", "own": "cost_usd", "hours": 24, "above": 20} | {"id", "cancel": true}',
                ),
            ],
            outputs=[
                Port("usage", ["application/json"], doc="the limits of the subscription and the mind's own consumption"),
                Port("alert", ["application/json"], doc="an alert has come true"),
            ],
        )
        self.node.on_hello = lambda conn: conn.patch_same_name()
        self.node.on_signal = self.on_signal

    def save(self, path, value):
        durable.write_json(path, value, backup=True, indent=2)

    # -- what is known

    def own(self, seconds, now=None):
        """The mind's consumption over the last `seconds`."""
        now = now or time.time()
        total = dict.fromkeys(MEASURES, 0)
        for turn in self.turns:
            if turn["time"] > now - seconds:
                total["turns"] += 1
                total["cost_usd"] += turn.get("cost_usd") or 0
                for name in MEASURES[2:]:
                    total[name] += (turn.get("tokens") or {}).get(name) or 0
        total["cost_usd"] = round(total["cost_usd"], 4)
        return total

    def window(self, name, now=None):
        """How much of a window of the subscription is used, as a fraction; None when it was never reported.
        A window whose reset time has passed counts as empty."""
        info = ((self.limits or {}).get("unifiedWindows") or {}).get(name)
        if not isinstance(info, dict) or not isinstance(info.get("utilization"), (int, float)):
            return None
        if isinstance(info.get("resetsAt"), (int, float)) and info["resetsAt"] <= (now or time.time()):
            return 0
        return info["utilization"]

    def usage(self):
        limits = None
        if self.limits:
            limits = json.loads(json.dumps(self.limits))
            limits["reported"] = iso(limits.pop("time"))
            for scope in [limits, *(limits.get("unifiedWindows") or {}).values()]:
                if isinstance(scope, dict) and isinstance(scope.get("resetsAt"), (int, float)):
                    scope["resets"] = iso(scope["resetsAt"])
        days = {}
        for turn in self.turns:
            day = days.setdefault(datetime.fromtimestamp(turn["time"]).strftime("%Y-%m-%d"), {"turns": 0, "cost_usd": 0, "output": 0})
            day["turns"] += 1
            day["cost_usd"] = round(day["cost_usd"] + (turn.get("cost_usd") or 0), 4)
            day["output"] += (turn.get("tokens") or {}).get("output") or 0
        return {
            "billing": self.billing,
            "limits": None if self.billing == "api" else limits,
            "own": {name: self.own(seconds) for name, seconds in SPANS.items()},
            "days": dict(sorted(days.items())[-14:]),
            "alerts": {key: {k: v for k, v in alert.items() if k != "id"} for key, alert in self.alerts.items()},
            "notes": NOTES.get(self.billing, NOTES[None]),
        }

    # -- alerts

    @staticmethod
    def valid(alert):
        if not isinstance(alert.get("id"), str) or isinstance(alert.get("above"), bool) or not isinstance(alert.get("above"), (int, float)):
            return False
        if isinstance(alert.get("window"), str):
            return True
        hours = alert.get("hours", 24)
        return alert.get("own") in MEASURES and isinstance(hours, (int, float)) and not isinstance(hours, bool) and hours > 0

    def check(self):
        """Ring each alert whose value has come to its threshold; it rings again only after the value fell below."""
        changed = False
        for key, alert in self.alerts.items():
            if "window" in alert:
                value = None if self.billing == "api" else self.window(alert["window"])
            else:
                value = self.own(alert.get("hours", 24) * 3600)[alert["own"]]
            if value is None:
                continue
            if value >= alert["above"] and alert["armed"]:
                told = {k: v for k, v in alert.items() if k != "armed"}
                if self.node.send("alert", jsonsig({**told, "value": value}, time=time.time())):
                    alert["armed"], changed = False, True
            elif value < alert["above"] and not alert["armed"]:
                alert["armed"], changed = True, True
        if changed:
            self.save(self.alerts_path, self.alerts)

    # -- signals

    def on_signal(self, conn, input_id, signal, meta):
        data = signal.data
        if not isinstance(data, dict):
            return
        if input_id == "ask":
            self.check()
            self.node.send("usage", jsonsig(self.usage(), time=time.time()))
        elif input_id == "set":
            if isinstance(data.get("id"), str) and data.get("cancel"):
                self.alerts.pop(data["id"], None)
            elif self.valid(data):
                self.alerts[data["id"]] = {**{k: v for k, v in data.items() if k != "cancel"}, "armed": True}
            else:
                return
            self.save(self.alerts_path, self.alerts)
            self.check()
        elif input_id == "agent":
            now = signal.time or time.time()
            if data.get("event") == "turn":
                turn = {"time": now, **{k: data[k] for k in ("kind", "ok", "seconds", "cost_usd", "tokens", "models", "billing") if k in data}}
                if turn.get("billing") and turn["billing"] != self.billing:
                    if self.limits and (self.billing is not None or turn["billing"] == "api"):  # they were the other account's
                        log.info("the turns are billed to %s now, not %s: the limits reported before are dropped", turn["billing"], self.billing)
                        self.limits = None
                        self.save(self.limits_path, {})
                    self.billing = turn["billing"]
                self.turns.append(turn)
                with open(self.turns_path, "a") as out:
                    out.write(json.dumps(turn, ensure_ascii=False) + "\n")
            elif data.get("event") == "limits" and isinstance(data.get("limits"), dict):
                before = (self.limits or {}).get("status")
                self.limits = {**data["limits"], "time": now}
                self.save(self.limits_path, self.limits)
                status = self.limits.get("status")
                if before is not None and status != before:  # the provider's verdict changed: always worth knowing
                    self.node.send("alert", jsonsig({"id": "status", "status": status, "was": before, "limits": data["limits"]}, time=now))
            self.check()

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        await asyncio.Event().wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("resource")  # its logs go to the owner's telemetry too, when the kernel has it on
    asyncio.run(Resource(args.port, args.data, json.loads(args.config)).run())
