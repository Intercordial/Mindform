"""The modules, each run as its own process and reached over Patchbay as any node would reach it."""

import asyncio
import email
import email.policy
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
LIB = REPO / "body" / "lib"
sys.path.insert(0, str(LIB))

from patchbay import Node, Port, jsonsig  # noqa: E402

PORT = 19700


def module_path(name):
    """The folder of a module: in the body template, or the module of a body of MindKit (mindkit/<name>/module/)."""
    folder = REPO / "body" / "modules" / name
    return folder if folder.is_dir() else REPO / "mindkit" / name / "module"


def load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_node", module_path(name) / "node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings(config=None, secrets=None):
    """Settings and secrets for one test, on top of those of its class."""

    def mark(test):
        test.config, test.secrets = config or {}, secrets or {}
        return test

    return mark


class ModuleCase(unittest.IsolatedAsyncioTestCase):
    """Starts one module, and a node that mirrors its inputs and collects its outputs, as the mind does."""

    module = None
    config = {}
    secrets = {}

    async def asyncSetUp(self):
        global PORT
        PORT += 1
        self.port = PORT
        self.data = tempfile.mkdtemp(prefix="mindform-module-")
        self.got = []
        test = getattr(self, self._testMethodName)
        self.config = {**self.config, **getattr(test, "config", {})}
        self.secrets = {**self.secrets, **getattr(test, "secrets", {})}
        await self.start_module()

    async def start_module(self):
        env = dict(os.environ, PYTHONPATH=str(LIB), **self.secrets)
        self.proc = subprocess.Popen(
            [sys.executable, str(module_path(self.module) / "node.py"), "--port", str(self.port), "--data", self.data, "--config", json.dumps(self.config)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )  # fmt: skip
        self.peer = Node("tester", inputs=[Port("sense", ["*/*"])])

        def on_hello(conn):
            mirror = [Port(p.id, p.types) for p in conn.peer_inputs.values()]
            if set(conn.outputs) != {p.id for p in mirror}:
                conn.describe(outputs=mirror)
            conn.patch_all("sense")

        self.peer.on_hello = on_hello
        self.peer.on_signal = lambda conn, input_id, signal, meta: self.got.append((meta["output"], signal))
        self.peer.dial(f"ws://127.0.0.1:{self.port}")
        await self.until(self.patched)

    def patched(self):
        """Both directions are in place: the module hears our outputs, and we hear every output of the module."""
        if not self.peer.conns:
            return False
        conn = next(iter(self.peer.conns))
        heard = {output for output, _, accepted in conn.subscribed.values() if accepted}
        return bool(conn.peer_inputs) and all(conn.subscribers(p) for p in conn.peer_inputs) and heard == set(conn.peer_outputs)

    async def stop_module(self):
        await self.peer.close()
        self.proc.terminate()
        self.proc.wait(5)
        self.proc.stdout.close()

    async def asyncTearDown(self):
        await self.stop_module()

    async def until(self, condition, seconds=5):
        for _ in range(int(seconds / 0.02)):
            if condition():
                return
            await asyncio.sleep(0.02)
        self.fail("timed out")

    def of(self, output):
        return [signal.data for name, signal in self.got if name == output]


class Time(ModuleCase):
    module = "time"
    config = {"heartbeat_minutes": 0.005}

    async def test_heartbeat(self):
        await self.until(lambda: len(self.of("tick")) >= 2)
        ticks = self.of("tick")
        self.assertEqual(ticks[1]["heartbeat"], ticks[0]["heartbeat"] + 1)
        self.assertTrue(all(signal.flush for name, signal in self.got if name == "tick"))

    async def test_alarm_in_seconds_and_cancel(self):
        self.peer.send("set", jsonsig({"id": "soon", "in": 0.3, "note": "茶"}))
        self.peer.send("set", jsonsig({"id": "never", "in": 0.3}))
        self.peer.send("set", jsonsig({"id": "never", "cancel": True}))
        await self.until(lambda: self.of("alarm"))
        await asyncio.sleep(0.5)
        alarms = self.of("alarm")
        self.assertEqual([(a["id"], a["note"]) for a in alarms], [("soon", "茶")])
        self.assertNotIn("late", alarms[0])  # on time
        self.assertEqual(json.loads((Path(self.data) / "alarms.json").read_text()), {})

    async def test_alarm_at_a_time_repeats(self):
        at = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() - 3 * 3600 - 10))
        self.peer.send("set", jsonsig({"id": "hourly", "at": at[:-2] + ":" + at[-2:], "repeat": "hourly"}))
        await self.until(lambda: self.of("alarm"))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.of("alarm")), 1)  # a repeating alarm that is long due rings once, not once per period
        (alarm,) = self.of("alarm")
        self.assertEqual((alarm["late"], alarm["missed"]), (True, 3))  # it says how late, and how many times passed
        self.assertAlmostEqual(alarm["late_seconds"], 3 * 3600 + 10, delta=3)
        kept = json.loads((Path(self.data) / "alarms.json").read_text())["hourly"]
        self.assertTrue(time.time() < kept["at"] <= time.time() + 3600)

    async def test_alarms_survive_a_restart_and_wait_for_a_listener(self):
        self.peer.send("set", jsonsig({"id": "later", "in": 0.5, "note": "重启之后"}))
        await self.until(lambda: (Path(self.data) / "alarms.json").exists())
        await self.stop_module()
        await asyncio.sleep(0.7)  # the alarm comes due while nothing runs
        self.got.clear()
        await self.start_module()
        await self.until(lambda: self.of("alarm"))
        self.assertEqual(self.of("alarm")[0]["note"], "重启之后")

    async def test_files_cut_short_by_a_power_cut_do_not_stop_the_module(self):
        await self.stop_module()
        data = Path(self.data)
        (data / "alarms.json").write_text('{"tea": {"at": 1')  # cut short, and no backup
        (data / "pace.json").write_text("")
        self.got.clear()
        await self.start_module()  # it comes up
        await self.until(lambda: len(self.of("tick")) >= 1)  # with the heartbeat of the settings
        self.assertEqual(len(list(data.glob("alarms.json.broken-*"))), 1)
        self.assertEqual(len(list(data.glob("pace.json.broken-*"))), 1)
        self.peer.send("set", jsonsig({"id": "a", "in": 600}))
        self.peer.send("set", jsonsig({"id": "b", "in": 0.2, "note": "备份里的"}))
        await self.until(lambda: self.of("alarm"))
        # each write is whole, and keeps the one before as the backup
        self.assertEqual(sorted(json.loads((data / "alarms.json").read_text())), ["a"])
        self.assertEqual(sorted(json.loads((data / "alarms.json.bak").read_text())), ["a", "b"])
        await self.stop_module()
        (data / "alarms.json").write_bytes(b"\x00" * 16)  # what a lost write can leave
        self.got.clear()
        await self.start_module()
        # the backup is read: one write behind, so the alarm that rang last rings again, and the others are kept
        await self.until(lambda: self.of("alarm"))
        self.assertEqual([a["id"] for a in self.of("alarm")], ["b"])
        await self.until(lambda: sorted(json.loads((data / "alarms.json").read_text())) == ["a"])
        self.assertEqual(len(list(data.glob("alarms.json.broken-*"))), 2)

    async def test_malformed_requests_are_ignored(self):
        for bad in ({"in": 1}, {"id": "x", "at": "yesterday-ish"}, {"id": "x", "in": "soon"}, "text"):
            self.peer.send("set", jsonsig(bad))
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("alarm"), [])
        self.assertIsNone(self.proc.poll())

    def pace_file(self):
        path = Path(self.data) / "pace.json"
        return json.loads(path.read_text()) if path.exists() else None

    async def settled_ticks(self):
        """The number of heartbeats, once one that was on its way has arrived."""
        await asyncio.sleep(0.4)
        return len(self.of("tick"))

    @settings(config={"heartbeat_minutes": 60})
    async def test_pace_sets_the_heartbeat_and_reset_returns_to_the_settings(self):
        await asyncio.sleep(0.4)
        self.assertEqual(self.of("tick"), [])  # an hour of the settings
        self.peer.send("pace", jsonsig({"minutes": 0.005}))  # counts from the start: a heartbeat is long due
        await self.until(lambda: len(self.of("tick")) >= 3)
        self.assertEqual(self.pace_file(), {"minutes": 0.005})
        self.peer.send("pace", jsonsig({"reset": True}))
        await self.until(lambda: self.pace_file() == {})
        ticks = await self.settled_ticks()
        await asyncio.sleep(0.8)
        self.assertEqual(len(self.of("tick")), ticks)  # back to an hour

    @settings(config={"heartbeat_minutes": 60})
    async def test_pace_survives_a_restart(self):
        now = datetime.now()
        pace = {"minutes": 0.005, "quiet": {"window": self.window(now + timedelta(hours=3), now + timedelta(hours=4)), "minutes": 120}}
        self.peer.send("pace", jsonsig(pace))
        await self.until(lambda: self.pace_file() is not None)
        self.assertEqual(self.pace_file(), pace)
        await self.stop_module()
        self.got.clear()
        await self.start_module()
        await self.until(lambda: len(self.of("tick")) >= 2)  # not the hour of the settings

    async def test_malformed_pace_is_ignored(self):
        for bad in (
            {"minutes": 0},
            {"minutes": -5},
            {"minutes": "soon"},
            {},
            "faster",
            {"minutes": 60, "quiet": "at night"},
            {"minutes": 60, "quiet": {"window": "night", "minutes": 120}},
            {"minutes": 60, "quiet": {"window": "23:00-07:00"}},
            {"minutes": 60, "quiet": {"window": "23:00-07:00", "minutes": 0}},
        ):
            self.peer.send("pace", jsonsig(bad))
        await asyncio.sleep(0.3)
        self.assertIsNone(self.pace_file())
        before = len(self.of("tick"))
        await self.until(lambda: len(self.of("tick")) >= before + 2)  # still the pace of the settings
        self.assertIsNone(self.proc.poll())

    @staticmethod
    def window(start, end):
        return f"{start:%H:%M}-{end:%H:%M}"

    @settings(config={"heartbeat_minutes": 60})
    async def test_the_quiet_window_paces_the_heartbeat_inside_it(self):
        now = datetime.now()
        around_now = self.window(now - timedelta(minutes=5), now + timedelta(minutes=5))
        self.peer.send("pace", jsonsig({"minutes": 60, "quiet": {"window": around_now, "minutes": 0.005}}))
        await self.until(lambda: len(self.of("tick")) >= 2)

    @settings(config={"heartbeat_minutes": 60})
    async def test_outside_the_quiet_window_the_heartbeat_keeps_its_pace(self):
        now = datetime.now()
        later = self.window(now + timedelta(hours=3), now + timedelta(hours=4))
        self.peer.send("pace", jsonsig({"minutes": 60, "quiet": {"window": later, "minutes": 0.005}}))
        await self.until(lambda: self.pace_file() is not None)
        await asyncio.sleep(0.8)
        self.assertEqual(self.of("tick"), [])
        self.peer.send("pace", jsonsig({"minutes": 0.005, "quiet": {"window": later, "minutes": 60}}))
        await self.until(lambda: len(self.of("tick")) >= 2)


class TimePeriod(unittest.TestCase):
    """The period between heartbeats at a given moment, from the settings and the pace."""

    def setUp(self):
        self.clock = load("time").Clock(0, tempfile.mkdtemp(), {"heartbeat_minutes": 30})

    def at(self, hhmm):
        hour, minute = map(int, hhmm.split(":"))
        return self.clock.period(datetime(2026, 12, 1, hour, minute))

    def test_without_a_pace_the_settings_hold(self):
        self.assertEqual(self.at("12:00"), 30 * 60)
        self.clock.on_pace({"minutes": 45})
        self.assertEqual(self.at("12:00"), 45 * 60)
        self.clock.on_pace({"reset": True})
        self.assertEqual(self.at("12:00"), 30 * 60)

    def test_a_window_across_midnight(self):
        self.clock.on_pace({"minutes": 45, "quiet": {"window": "23:00-07:00", "minutes": 180}})
        for inside in ("23:00", "23:59", "00:00", "03:00", "06:59"):
            self.assertEqual(self.at(inside), 180 * 60, inside)
        for outside in ("07:00", "12:00", "22:59"):
            self.assertEqual(self.at(outside), 45 * 60, outside)

    def test_a_window_within_a_day(self):
        self.clock.on_pace({"minutes": 45, "quiet": {"window": "9:30-13:00", "minutes": 90}})
        for inside in ("09:30", "12:59"):
            self.assertEqual(self.at(inside), 90 * 60, inside)
        for outside in ("09:29", "13:00", "00:00"):
            self.assertEqual(self.at(outside), 45 * 60, outside)

    def test_a_malformed_pace_leaves_the_last_one(self):
        self.clock.on_pace({"minutes": 45})
        self.clock.on_pace({"minutes": 10, "quiet": {"window": "23-7", "minutes": 180}})
        self.assertEqual(self.clock.pace, {"minutes": 45})
        for bad in ({"minutes": "nan"}, {"minutes": "inf"}, {"minutes": 10, "quiet": {"window": "23:00-07:00", "minutes": "nan"}},
                    {"minutes": 10, "quiet": {"window": "99:00-07:00", "minutes": 180}},
                    {"minutes": 10, "quiet": {"window": "23:60-07:00", "minutes": 180}}):
            self.clock.on_pace(bad)  # a NaN would never fall due, and the heartbeat would spin
            self.assertEqual(self.clock.pace, {"minutes": 45}, bad)


class TimeRepeats(unittest.TestCase):
    """When a repeating alarm rings next: daily and weekly ones on the owner's clock."""

    def test_a_daily_alarm_keeps_its_time_of_day(self):
        from zoneinfo import ZoneInfo

        following = load("time").following
        berlin, tokyo = ZoneInfo("Europe/Berlin"), ZoneInfo("Asia/Tokyo")
        at = lambda zone, *when: datetime(*when, tzinfo=zone).timestamp()  # noqa: E731
        daily = {"at": at(berlin, 2026, 10, 24, 7, 0), "repeat": "daily", "wall": "07:00:00"}
        # summer time ends in the night to 25 October: that day has 25 hours, and the alarm is still at seven
        self.assertEqual(following(daily, daily["at"], berlin), at(berlin, 2026, 10, 25, 7, 0))
        self.assertEqual(following(daily, daily["at"], berlin) - daily["at"], 25 * 3600)
        # long overdue: the first seven o'clock after now
        self.assertEqual(following(daily, at(berlin, 2026, 10, 30, 9, 0), berlin), at(berlin, 2026, 10, 31, 7, 0))
        # the owner flew to Tokyo: seven o'clock there, not the moment that was seven in Berlin
        self.assertEqual(following(daily, at(tokyo, 2026, 10, 24, 20, 0), tokyo), at(tokyo, 2026, 10, 25, 7, 0))
        weekly = {"at": at(berlin, 2026, 3, 22, 9, 30), "repeat": "weekly", "wall": "09:30:00"}  # a Sunday, before summer time
        self.assertEqual(following(weekly, weekly["at"], berlin), at(berlin, 2026, 3, 29, 9, 30))
        hourly = {"at": 1000.0, "repeat": "hourly"}
        self.assertEqual(following(hourly, 1000.0 + 2.5 * 3600), 1000.0 + 3 * 3600)
        old = {"at": at(berlin, 2026, 10, 24, 7, 0), "repeat": "daily"}  # set before `wall` was kept: by its own time
        self.assertEqual(following(old, old["at"], berlin), at(berlin, 2026, 10, 25, 7, 0))


def turn(cost=1.0, output=100, ago=0, billing=None):
    tokens = {"input": 10, "output": output, "cache_read": 1000, "cache_write": 50}
    data = {"event": "turn", "kind": "awake", "ok": True, "seconds": 3, "cost_usd": cost, "tokens": tokens, "models": ["m"]}
    return jsonsig({**data, **({"billing": billing} if billing else {})}, time=time.time() - ago)


def limits(status="allowed", ago=0, **windows):
    info = {name: {"utilization": value, "resetsAt": int(time.time()) + 3600, "status": "allowed"} for name, value in windows.items()}
    return jsonsig({"event": "limits", "limits": {"status": status, "rateLimitType": "seven_day", "unifiedWindows": info}}, time=time.time() - ago)


class Resource(ModuleCase):
    module = "resource"
    config = {"alerts": [{"id": "week", "window": "seven_day", "above": 0.8}, {"id": "broken"}]}

    async def ask(self):
        await asyncio.sleep(0.2)  # order holds within one subscription only: let what was sent on the others arrive
        before = len(self.of("usage"))
        self.peer.send("ask", jsonsig({}))
        await self.until(lambda: len(self.of("usage")) > before)
        return self.of("usage")[-1]

    async def test_accounts_for_turns_and_limits(self):
        usage = await self.ask()
        self.assertIsNone(usage["limits"])  # nothing was reported yet
        self.assertEqual(usage["own"]["last_24h"]["turns"], 0)
        self.peer.send("agent", limits(seven_day=0.25, five_hour=0.5))
        self.peer.send("agent", turn(cost=1.5, output=100))
        self.peer.send("agent", turn(cost=0.25, output=40))
        self.peer.send("agent", turn(cost=8, output=900, ago=2 * 86400))  # two days ago
        usage = await self.ask()
        self.assertEqual(usage["limits"]["status"], "allowed")
        week = usage["limits"]["unifiedWindows"]["seven_day"]
        self.assertEqual(week["utilization"], 0.25)
        self.assertRegex(week["resets"], r"^\d{4}-\d\d-\d\dT")
        self.assertRegex(usage["limits"]["reported"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(usage["own"]["last_hour"], {"cost_usd": 1.75, "turns": 2, "input": 20, "output": 140, "cache_read": 2000, "cache_write": 100})
        self.assertEqual(usage["own"]["last_24h"]["turns"], 2)
        self.assertEqual((usage["own"]["last_7d"]["turns"], usage["own"]["last_7d"]["cost_usd"]), (3, 9.75))
        self.assertEqual(len(usage["days"]), 2)
        self.assertEqual(sorted(usage["alerts"]), ["week"])  # the well-formed alert of the settings
        self.assertEqual(self.of("alert"), [])

    async def test_a_window_alert_rings_once_and_again_after_the_window_fell(self):
        self.peer.send("agent", limits(seven_day=0.5))
        self.peer.send("agent", limits(seven_day=0.82))
        self.peer.send("agent", limits(seven_day=0.9))
        await self.until(lambda: self.of("alert"))
        await asyncio.sleep(0.2)
        self.assertEqual(self.of("alert"), [{"id": "week", "window": "seven_day", "above": 0.8, "value": 0.82}])
        self.peer.send("agent", limits(seven_day=0.05))  # the window was reset
        self.peer.send("agent", limits(seven_day=0.8))
        await self.until(lambda: len(self.of("alert")) == 2)
        self.assertEqual(self.of("alert")[1]["value"], 0.8)

    async def test_an_alert_on_the_minds_own_consumption(self):
        self.peer.send("set", jsonsig({"id": "day", "own": "cost_usd", "hours": 24, "above": 5}))
        self.peer.send("set", jsonsig({"id": "words", "own": "output", "hours": 1, "above": 1000}))
        self.peer.send("agent", turn(cost=3, output=600))
        self.peer.send("agent", turn(cost=4, output=10, ago=30 * 3600))  # outside the 24 hours
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("alert"), [])
        self.peer.send("agent", turn(cost=2.5, output=300))
        await self.until(lambda: self.of("alert"))
        await asyncio.sleep(0.2)
        self.assertEqual(self.of("alert"), [{"id": "day", "own": "cost_usd", "hours": 24, "above": 5, "value": 5.5}])
        self.peer.send("agent", turn(cost=0.1, output=200))
        await self.until(lambda: len(self.of("alert")) == 2)
        self.assertEqual((self.of("alert")[1]["id"], self.of("alert")[1]["value"]), ("words", 1100))

    async def test_a_change_of_status_is_always_told(self):
        self.peer.send("agent", limits(seven_day=0.1))
        self.peer.send("agent", limits(seven_day=0.1))
        self.peer.send("agent", limits("allowed_warning", seven_day=0.1))
        self.peer.send("agent", limits("allowed", seven_day=0.1))
        await self.until(lambda: len(self.of("alert")) == 2)
        first, second = self.of("alert")
        self.assertEqual((first["id"], first["status"], first["was"]), ("status", "allowed_warning", "allowed"))
        self.assertEqual((second["status"], second["was"]), ("allowed", "allowed_warning"))

    async def test_cancel_and_malformed_alerts(self):
        self.peer.send("set", jsonsig({"id": "week", "cancel": True}))
        for bad in ({"id": "x"}, {"id": "x", "window": "seven_day", "above": "much"}, {"id": "x", "own": "joy", "above": 1}, {"window": "w", "above": 1}):
            self.peer.send("set", jsonsig(bad))
        await asyncio.sleep(0.2)
        self.peer.send("agent", limits(seven_day=0.99))
        usage = await self.ask()
        self.assertEqual(usage["alerts"], {})
        self.assertEqual(self.of("alert"), [])

    async def test_everything_survives_a_restart(self):
        self.peer.send("set", jsonsig({"id": "day", "own": "turns", "above": 2}))
        self.peer.send("agent", limits(seven_day=0.9))
        self.peer.send("agent", turn(cost=1))
        await self.until(lambda: self.of("alert"))
        await self.stop_module()
        self.got.clear()
        await self.start_module()
        usage = await self.ask()
        self.assertEqual(usage["own"]["last_hour"]["turns"], 1)
        self.assertEqual(usage["limits"]["unifiedWindows"]["seven_day"]["utilization"], 0.9)
        self.assertEqual(usage["alerts"]["week"], {"window": "seven_day", "above": 0.8, "armed": False})  # it rang before the restart
        self.assertEqual(usage["alerts"]["day"]["armed"], True)
        self.assertEqual(self.of("alert"), [])
        self.peer.send("agent", turn(cost=1))
        await self.until(lambda: self.of("alert"))
        self.assertEqual(self.of("alert")[0]["id"], "day")


    async def test_on_an_api_key_there_are_no_windows(self):
        """An API key has no subscription windows: the limits of the subscription before it are dropped, window
        alerts stay quiet, alerts on the mind's own cost ring, and the usage says how it is billed."""
        self.peer.send("agent", limits(seven_day=0.5))
        self.peer.send("agent", turn(cost=1, billing="subscription"))
        usage = await self.ask()
        self.assertEqual((usage["billing"], usage["limits"]["unifiedWindows"]["seven_day"]["utilization"]), ("subscription", 0.5))
        self.peer.send("set", jsonsig({"id": "day", "own": "cost_usd", "hours": 24, "above": 3}))
        self.peer.send("agent", turn(cost=2.5, billing="api"))
        await self.until(lambda: self.of("alert"))
        self.assertEqual([(a["id"], a["value"]) for a in self.of("alert")], [("day", 3.5)])
        usage = await self.ask()
        self.assertEqual((usage["billing"], usage["limits"]), ("api", None))
        self.assertIn("API key", usage["notes"])
        self.peer.send("agent", limits(seven_day=0.95))  # should the provider say anything of windows: no alert on them
        await asyncio.sleep(0.3)
        self.assertEqual([a["id"] for a in self.of("alert")], ["day"])
        await self.stop_module()  # it remembers how the turns are billed
        self.got.clear()
        await self.start_module()
        usage = await self.ask()
        self.assertEqual((usage["billing"], usage["limits"]), ("api", None))
        self.assertEqual(usage["own"]["last_hour"]["cost_usd"], 3.5)

    async def test_turns_that_do_not_say_how_they_are_billed(self):
        """From a kernel older than API keys: as before, a subscription's."""
        self.peer.send("agent", limits(seven_day=0.25))
        self.peer.send("agent", turn(cost=1))
        usage = await self.ask()
        self.assertIsNone(usage["billing"])
        self.assertEqual(usage["limits"]["unifiedWindows"]["seven_day"]["utilization"], 0.25)
        self.assertIn("a subscription is not billed by it", usage["notes"])
        self.peer.send("agent", turn(cost=1, billing="subscription"))  # a newer kernel: the limits are kept
        usage = await self.ask()
        self.assertEqual((usage["billing"], usage["limits"]["unifiedWindows"]["seven_day"]["utilization"]), ("subscription", 0.25))

    async def test_a_line_cut_short_by_a_power_cut_is_skipped(self):
        self.peer.send("agent", turn(cost=1))
        self.peer.send("agent", turn(cost=2))
        data = Path(self.data)
        await self.until(lambda: (data / "turns.jsonl").exists() and len((data / "turns.jsonl").read_text().splitlines()) == 2)
        await self.stop_module()
        with open(data / "turns.jsonl", "a") as out:
            out.write('{"time": 17000')  # the power went while the line was written
        (data / "alerts.json").write_text("{")
        self.got.clear()
        await self.start_module()  # it comes up
        self.peer.send("agent", turn(cost=4))
        usage = await self.ask()
        self.assertEqual((usage["own"]["last_hour"]["turns"], usage["own"]["last_hour"]["cost_usd"]), (3, 7))
        self.assertEqual(len(list(data.glob("alerts.json.broken-*"))), 1)
        lines = (data / "turns.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 4)  # the line cut short was ended, and the next one is a line of its own
        self.assertEqual(json.loads(lines[-1])["cost_usd"], 4)


class FakeZulip(BaseHTTPRequestHandler):
    """Enough of the Zulip API: users/me, register, events (long-poll), messages, flags, presence, get_stream_id and
    user_topics (the topics followed: `followed`, of (stream_id, topic in lower case)).

    Like a server that hides addresses, it shows the account bot@example.org as user7@zulip.example.
    Its API key is "secret"; `auths` holds the Authorization header of every request."""

    events, sent, registered, forget_queue, read, presence, auths = [], [], 0, False, [], [], []
    history = []  # the messages the account can see, for GET /messages: each with its "flags"
    followed, topic_requests, channels = set(), [], {"general": 5, "plans": 6}
    KEY = "Basic Ym90QGV4YW1wbGUub3JnOnNlY3JldA=="  # bot@example.org:secret

    def authorized(self):
        type(self).auths.append(self.headers["Authorization"])
        if self.headers["Authorization"] == self.KEY:
            return True
        self.reply({"result": "error", "msg": "Invalid API key"}, 401)
        return False

    def log_message(self, *args):
        pass

    def reply(self, payload, status=200):
        body = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the module was stopped while it waited

    def params(self):
        if self.command == "GET":
            return dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
        return dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))

    def do_POST(self):
        cls, params = type(self), self.params()
        if not self.authorized():
            return
        if self.path.endswith("/register"):
            cls.registered += 1
            reply = {"result": "success", "queue_id": f"q{cls.registered}", "last_event_id": -1}
            if "user_topic" in json.loads(params["event_types"]):
                reply["user_topics"] = [{"stream_id": sid, "topic_name": topic, "visibility_policy": 3} for sid, topic in sorted(cls.followed)]
            return self.reply(reply)
        if self.path.endswith("/user_topics"):
            cls.topic_requests.append(params)
            key = (int(params["stream_id"]), params["topic"].lower())
            (cls.followed.add if params["visibility_policy"] == "3" else cls.followed.discard)(key)
            return self.reply({"result": "success"})
        if self.path.endswith("/messages/flags"):
            cls.read.append((params["op"], params["flag"], json.loads(params["messages"])))
            return self.reply({"result": "success", "messages": json.loads(params["messages"])})
        if self.path.endswith("/users/me/presence"):
            cls.presence.append(params)
            return self.reply({"result": "success"})
        if self.path.endswith("/messages"):
            if params.get("to") == "nowhere":
                return self.reply({"result": "error", "msg": "Channel 'nowhere' does not exist"}, 400)
            cls.sent.append(params)
            return self.reply({"result": "success", "id": 99})

    def do_GET(self):
        cls, params = type(self), self.params()
        if not self.authorized():
            return
        if "/get_stream_id" in self.path:
            if params["stream"] not in cls.channels:
                return self.reply({"result": "error", "msg": f"Invalid channel name '{params['stream']}'"}, 400)
            return self.reply({"result": "success", "stream_id": cls.channels[params["stream"]]})
        if "/users/me" in self.path:
            return self.reply({"result": "success", "user_id": 7, "email": "user7@zulip.example", "delivery_email": "bot@example.org"})
        if urllib.parse.urlparse(self.path).path.endswith("/messages"):
            narrow = json.loads(params.get("narrow", "[]"))
            ops = {
                "private": lambda m: m["type"] == "private",
                "mentioned": lambda m: "mentioned" in m["flags"],
                "followed": lambda m: (m.get("stream_id"), m["subject"].lower()) in cls.followed,
            }
            chosen = [m for m in cls.history if all(ops[term["operand"]](m) for term in narrow)]
            if params["anchor"] == "newest":
                before = int(params["num_before"])
                return self.reply({"result": "success", "messages": chosen[-before:] if before else [], "found_newest": True})
            after = [m for m in chosen if m["id"] > int(params["anchor"])]
            count = int(params["num_after"])
            return self.reply({"result": "success", "messages": after[:count], "found_newest": len(after) <= count})
        if cls.forget_queue:
            cls.forget_queue = False
            return self.reply({"result": "error", "code": "BAD_EVENT_QUEUE_ID", "msg": "Bad event queue ID"}, 400)
        last = int(params["last_event_id"])
        for _ in range(40):
            fresh = [event for event in cls.events if event["id"] > last]
            if fresh:
                return self.reply({"result": "success", "events": fresh})
            time.sleep(0.05)
        self.reply({"result": "success", "events": []})


def stored(event):
    """A message event as GET /messages gives the message."""
    return {**event["message"], "flags": event["flags"]}


def message(event_id, sender, content, kind="private", flags=(), channel="general", topic="hello", sender_id=3):
    recipient = [{"email": sender}, {"email": "user7@zulip.example"}] if kind == "private" else channel
    return {
        "type": "message",
        "id": event_id,
        "flags": list(flags),
        "message": {"id": 1000 + event_id, "type": kind, "sender_email": sender, "sender_id": sender_id, "sender_full_name": sender.split("@")[0],
                    "display_recipient": recipient, "subject": topic, "content": content,
                    **({} if kind == "private" else {"stream_id": FakeZulip.channels[channel]})},
    }  # fmt: skip


def topic_event(event_id, channel, topic, followed):
    return {"type": "user_topic", "id": event_id, "stream_id": FakeZulip.channels[channel], "topic_name": topic, "visibility_policy": 3 if followed else 0}


class Zulip(ModuleCase):
    module = "zulip"
    secrets = {"ZULIP_API_KEY": "secret"}

    async def asyncSetUp(self):
        FakeZulip.events, FakeZulip.sent, FakeZulip.registered, FakeZulip.forget_queue = [], [], 0, False
        FakeZulip.read, FakeZulip.presence, FakeZulip.auths, FakeZulip.history = [], [], [], []
        FakeZulip.followed, FakeZulip.topic_requests = set(), []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeZulip)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.config = {"site": f"http://127.0.0.1:{self.server.server_port}/", "email": "bot@example.org"}
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.server.shutdown()
        self.server.server_close()

    async def test_receives_direct_messages_and_mentions_only(self):
        FakeZulip.events += [
            message(0, "ann@example.org", "你好"),
            message(1, "user7@zulip.example", "my own message, under the address the server shows", sender_id=7),
            message(2, "bob@example.org", "channel chatter", kind="stream"),
            message(3, "bob@example.org", "@**bot** 看这里", kind="stream", flags=["mentioned"]),
        ]
        await self.until(lambda: len(self.of("message")) == 2)
        direct, mention = self.of("message")
        self.assertEqual((direct["sender"], direct["sender_id"], direct["kind"], direct["content"]), ("ann@example.org", 3, "direct", "你好"))
        self.assertEqual(direct["to"], ["ann@example.org", "user7@zulip.example"])
        self.assertEqual((mention["kind"], mention["channel"], mention["topic"], mention["mentioned"]), ("channel", "general", "hello", True))
        self.assertEqual((direct["why"], mention["why"]), ("direct", "mention"))
        await asyncio.sleep(0.5)
        self.assertEqual(self.of("digest"), [])  # only "conversations" and "all" tell of the rest

    @settings(config={"deliver": "conversations", "agents": [9], "digest_minutes": 0.02})
    async def test_conversations_are_the_topics_followed_and_the_rest_is_a_quiet_digest(self):
        FakeZulip.followed.add((6, "monday"))  # followed before the node registered: it learns of it at registering
        FakeZulip.forget_queue = True
        await self.until(lambda: FakeZulip.registered == 2)
        FakeZulip.events += [
            message(0, "ann@example.org", "周一的计划", kind="stream", channel="plans", topic="Monday"),  # a topic's case is no matter
            message(1, "bob@example.org", "闲聊\n第二行", kind="stream", topic="lunch"),
            message(2, "aki@example.org", "我接着说", kind="stream", channel="plans", topic="monday", sender_id=9),  # an agent
            message(3, "aki@example.org", "@**bot** 请看", kind="stream", topic="lunch", flags=["mentioned"], sender_id=9),
            message(4, "ann@example.org", "私信"),
            topic_event(5, "general", "Later", True),  # the server followed it for the account (it spoke there)
            message(6, "ann@example.org", "后来的话题", kind="stream", topic="later"),
            topic_event(7, "plans", "Monday", False),
            message(8, "ann@example.org", "不再关注了", kind="stream", channel="plans", topic="Monday"),
            message(9, "carl@example.org", "也在闲聊", kind="stream", topic="lunch"),
        ]
        await self.until(lambda: len(self.of("message")) == 4)
        self.assertEqual([(m["content"], m["why"]) for m in self.of("message")],
                         [("周一的计划", "followed"), ("@**bot** 请看", "mention"), ("私信", "direct"), ("后来的话题", "followed")])  # fmt: skip
        await self.until(lambda: self.of("digest"))
        (signal,) = [signal for output, signal in self.got if output == "digest"]
        self.assertTrue(signal.quiet)  # it starts no turn
        lunch, monday = signal.data["topics"]
        self.assertEqual((lunch["channel"], lunch["stream_id"], lunch["topic"], lunch["count"]), ("general", 5, "lunch", 2))
        self.assertEqual((lunch["senders"], lunch["first_id"], lunch["last_id"], lunch["last"]), (["bob", "carl"], 1001, 1009, "也在闲聊"))
        self.assertEqual((monday["topic"], monday["count"], monday["senders"]), ("monday", 2, ["aki", "ann"]))
        self.assertTrue(signal.data["from"] <= signal.data["to"])
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.of("digest")), 1)  # nothing more to tell
        self.assertEqual(sorted(i for _, _, ids in FakeZulip.read for i in ids), [1000, 1003, 1004, 1006])  # what a digest tells stays unread

    @settings(config={"deliver": "conversations"})
    async def test_a_topic_is_followed_and_no_longer(self):
        await self.until(lambda: FakeZulip.registered == 1)
        self.peer.send("follow", jsonsig({"channel": "plans", "topic": "Friday"}))
        await self.until(lambda: FakeZulip.topic_requests)
        self.assertEqual(FakeZulip.topic_requests[0], {"stream_id": "6", "topic": "Friday", "visibility_policy": "3"})
        FakeZulip.events.append(message(0, "ann@example.org", "周五见", kind="stream", channel="plans", topic="friday"))
        await self.until(lambda: self.of("message"))
        self.assertEqual(self.of("message")[0]["why"], "followed")
        self.peer.send("follow", jsonsig({"channel": "plans", "topic": "Friday", "follow": False}))
        self.peer.send("follow", jsonsig({"channel": "nowhere", "topic": "t"}))
        self.peer.send("follow", jsonsig({"channel": "plans"}))
        await self.until(lambda: len(FakeZulip.topic_requests) == 2 and len(self.of("error")) == 2)
        self.assertEqual(FakeZulip.topic_requests[1]["visibility_policy"], "0")
        FakeZulip.events.append(message(1, "ann@example.org", "改天", kind="stream", channel="plans", topic="Friday"))
        await asyncio.sleep(0.5)
        self.assertEqual(len(self.of("message")), 1)
        errors = sorted(error["error"] for error in self.of("error"))
        self.assertIn("Invalid channel name", errors[0])
        self.assertIn('"channel" and "topic"', errors[1])

    @settings(config={"deliver": "conversations"})
    async def test_conversations_catch_up_on_the_topics_followed(self):
        FakeZulip.followed.add((5, "hello"))
        a = message(0, "ann@example.org", "A")
        FakeZulip.events.append(a)
        FakeZulip.history.append(stored(a))
        await self.until(lambda: self.of("message"))
        FakeZulip.history += [stored(message(1, "bob@example.org", "followed", kind="stream")),
                              stored(message(2, "bob@example.org", "not followed", kind="stream", topic="other"))]  # fmt: skip
        FakeZulip.forget_queue = True
        await self.until(lambda: len(self.of("message")) == 2)
        await asyncio.sleep(0.3)
        caught = self.of("message")[1]
        self.assertEqual((caught["content"], caught["why"], caught["caught_up"]), ("followed", "followed", True))
        self.assertEqual(self.of("digest"), [])  # a digest is not caught up

    async def test_delivered_messages_are_marked_read_and_the_account_is_present(self):
        await self.until(lambda: FakeZulip.presence)
        self.assertEqual(FakeZulip.presence[0]["status"], "active")
        FakeZulip.events += [
            message(0, "ann@example.org", "你好"),
            message(1, "bob@example.org", "channel chatter, not delivered", kind="stream"),
            message(2, "ann@example.org", "还有一句"),
        ]
        await self.until(lambda: sorted(i for _, _, ids in FakeZulip.read for i in ids) == [1000, 1002])
        self.assertTrue(all((op, flag) == ("add", "read") for op, flag, _ in FakeZulip.read))

    @settings(config={"mark_read": False, "presence": False})
    async def test_a_persons_account_is_left_unread_and_absent(self):
        FakeZulip.events += [message(0, "ann@example.org", "你好"), message(1, "ann@example.org", "还有一句")]
        await self.until(lambda: len(self.of("message")) == 2)
        await asyncio.sleep(1.2)  # the node looks for what to mark as read every half second
        self.assertEqual(FakeZulip.read, [])
        self.assertEqual(FakeZulip.presence, [])
        self.assertEqual(FakeZulip.registered, 1)

    @settings(config={"key_env": "ZULIP_WORK_API_KEY"}, secrets={"ZULIP_WORK_API_KEY": "secret", "ZULIP_API_KEY": "wrong"})
    async def test_the_key_comes_from_the_variable_key_env_names(self):
        FakeZulip.events.append(message(0, "ann@example.org", "换了个账号"))
        await self.until(lambda: self.of("message"))
        self.assertEqual(set(FakeZulip.auths), {FakeZulip.KEY})

    @settings(config={"key_env": "ZULIP_WORK_API_KEY"}, secrets={"ZULIP_WORK_API_KEY": ""})
    async def test_without_its_key_the_account_is_refused(self):
        await self.until(lambda: FakeZulip.auths)
        await asyncio.sleep(0.3)
        self.assertEqual(set(FakeZulip.auths), {"Basic Ym90QGV4YW1wbGUub3JnOg=="})  # bot@example.org: and no key
        self.assertEqual(FakeZulip.registered, 0)

    async def test_registers_again_when_the_queue_is_forgotten(self):
        await self.until(lambda: FakeZulip.registered == 1)
        FakeZulip.forget_queue = True
        await self.until(lambda: FakeZulip.registered == 2)
        FakeZulip.events.append(message(0, "ann@example.org", "还在吗"))
        await self.until(lambda: self.of("message"))

    async def test_what_came_while_no_queue_was_followed_is_caught_up(self):
        FakeZulip.history.append(stored(message(0, "ann@example.org", "第一次启动之前的，不送")))
        a = message(1, "ann@example.org", "A")
        FakeZulip.events.append(a)
        FakeZulip.history.append(stored(a))
        await self.until(lambda: len(self.of("message")) == 1)
        self.assertEqual(self.of("message")[0]["content"], "A")
        await self.until(lambda: json.loads((Path(self.data) / "state.json").read_text()) == {"last_id": 1001})
        # the laptop slept: the server forgot the queue, and what came meanwhile is not in the next one
        FakeZulip.history += [stored(message(2, "bob@example.org", "B")), stored(message(3, "bob@example.org", "channel chatter", kind="stream")),
                              stored(message(4, "bob@example.org", "@**bot** C", kind="stream", flags=["mentioned"]))]  # fmt: skip
        FakeZulip.forget_queue = True
        await self.until(lambda: len(self.of("message")) == 3)
        b, c = self.of("message")[1:]
        self.assertEqual((b["content"], b["caught_up"], c["content"], c["mentioned"]), ("B", True, "@**bot** C", True))
        self.assertNotIn("caught_up", self.of("message")[0])
        # what the new queue brings as well is not handed over twice
        FakeZulip.events.append(message(2, "bob@example.org", "B"))
        d = message(5, "ann@example.org", "D")
        FakeZulip.events.append(d)
        FakeZulip.history.append(stored(d))
        await self.until(lambda: len(self.of("message")) == 4)
        await asyncio.sleep(0.5)
        self.assertEqual([m["content"] for m in self.of("message")], ["A", "B", "@**bot** C", "D"])
        # and across a restart of the module (the container, the kernel)
        await self.until(lambda: json.loads((Path(self.data) / "state.json").read_text()) == {"last_id": 1005})
        await self.stop_module()
        FakeZulip.history.append(stored(message(6, "ann@example.org", "E")))
        self.got.clear()
        await self.start_module()
        await self.until(lambda: self.of("message"))
        await asyncio.sleep(0.3)
        self.assertEqual([(m["content"], m["caught_up"]) for m in self.of("message")], [("E", True)])

    async def test_sends_and_reports_errors(self):
        self.peer.send("send", jsonsig({"to": "ann@example.org", "content": "私信"}))
        self.peer.send("send", jsonsig({"to": [3, 4], "content": "按用户 ID"}))
        self.peer.send("send", jsonsig({"to": 3, "content": "一个用户 ID"}))
        self.peer.send("send", jsonsig({"channel": "general", "topic": "t", "content": "频道"}))
        self.peer.send("send", jsonsig({"channel": "nowhere", "topic": "t", "content": "x"}))
        self.peer.send("send", jsonsig({"to": "ann@example.org"}))
        await self.until(lambda: len(FakeZulip.sent) == 4 and len(self.of("error")) == 2)
        by_type = {sent["type"]: sent for sent in FakeZulip.sent}
        self.assertIn({"type": "private", "to": '["ann@example.org"]', "content": "私信"}, FakeZulip.sent)
        self.assertIn({"type": "private", "to": "[3, 4]", "content": "按用户 ID"}, FakeZulip.sent)
        self.assertIn({"type": "private", "to": "[3]", "content": "一个用户 ID"}, FakeZulip.sent)
        self.assertEqual(by_type["stream"], {"type": "stream", "to": "general", "topic": "t", "content": "频道"})
        errors = sorted(error["error"] for error in self.of("error"))
        self.assertIn("does not exist", errors[0])
        self.assertIn("content", errors[1])


class MailPieces(unittest.TestCase):
    """The parts of the mail module that need no server. The live mailbox is tested in tests/live_mail.py."""

    def setUp(self):
        self.mail = load("mail").Mail(0, tempfile.mkdtemp(), {"address": "Agent@Example.org", "accept_from": ["*"], "allow_to": ["owner@example.org", "@team.example"]})

    def parse(self, raw):
        return self.mail.payload(email.message_from_bytes(raw.encode(), policy=email.policy.default))

    def test_allow_to(self):
        self.assertTrue(self.mail.listed("allow_to", "Owner@example.org"))
        self.assertTrue(self.mail.listed("allow_to", "anyone@team.example"))
        self.assertFalse(self.mail.listed("allow_to", "stranger@example.org"))
        self.assertFalse(self.mail.listed("allow_to", "x@notteam.example.org"))
        self.mail.config["allow_to"] = ["*"]
        self.assertTrue(self.mail.listed("allow_to", "stranger@example.org"))

    def test_accept_from(self):
        raw = "From: Stranger <stranger@example.net>\nSubject: s\n\nbody\n"
        self.assertIsNotNone(self.parse(raw))
        self.mail.config["accept_from"] = ["owner@example.org"]
        self.assertIsNone(self.parse(raw))
        self.assertIsNotNone(self.parse(raw.replace("stranger@example.net", "OWNER@example.org")))
        self.mail.config["accept_from"] = []
        self.assertIsNone(self.parse(raw))

    def test_payload(self):
        payload = self.parse(
            "From: =?utf-8?b?5byg5LiJ?= <Zhang@Example.net>\nTo: agent@example.org\nSubject: =?utf-8?b?5L2g5aW9?=\n"
            "Message-ID: <abc@example.net>\nIn-Reply-To: <prev@example.org>\nDate: Tue, 24 Nov 2026 10:00:00 +0100\n"
            "Authentication-Results: mx.example.org; dkim=pass;\n spf=pass; dmarc=pass header.from=example.net\nAuto-Submitted: auto-replied\n"
            "MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=B\n\n"
            "--B\nContent-Type: text/html; charset=utf-8\n\n<html><style>p{}</style><p>正文 <b>在这里</b></p></html>\n"
            "--B\nContent-Type: application/pdf\nContent-Disposition: attachment; filename=a.pdf\n\nJVBERg==\n--B--\n"
        )
        self.assertEqual(payload["sender"], "zhang@example.net")
        self.assertEqual(payload["from"], "张三 <Zhang@Example.net>")
        self.assertEqual(payload["subject"], "你好")
        self.assertEqual(payload["message_id"], "<abc@example.net>")
        self.assertEqual(payload["in_reply_to"], "<prev@example.org>")
        self.assertEqual(payload["body"], "正文 在这里")
        self.assertEqual(payload["attachments"], ["a.pdf"])
        self.assertEqual(
            payload["headers"],
            {"Authentication-Results": "mx.example.org; dkim=pass; spf=pass; dmarc=pass header.from=example.net", "Auto-Submitted": "auto-replied"},
        )

    def test_own_mail_is_not_delivered_back(self):
        own = "From: agent@example.org\nTo: x@y.z\nSubject: s\nX-Mindform-Node: mail\n\nbody\n"
        self.assertIsNone(self.parse(own))
        self.assertIsNotNone(self.parse(own.replace("X-Mindform-Node: mail\n", "")))  # written by hand from the same address

    def test_long_bodies_are_cut(self):
        payload = self.parse("From: a@b.c\nSubject: s\n\n" + "x" * 30000)
        self.assertLess(len(payload["body"]), 20100)
        self.assertIn("the whole body has 30000 characters", payload["body"])

    def test_accept_to(self):
        self.mail.config["accept_to"] = ["aki@example.org", "Lily@Example.org"]
        mail = "From: a@b.c\n{}Subject: s\n\nbody\n"
        for headers in (
            "To: Aki <AKI@example.org>\n",
            "To: someone@example.org\nCc: x@y.z, lily@example.org\n",
            "To: list@example.org\nDelivered-To: aki@example.org\n",
            "To: undisclosed-recipients:;\nX-Original-To: lily@example.org\n",
        ):
            self.assertIsNotNone(self.parse(mail.format(headers)), headers)
        for headers in ("To: other@example.org\nCc: aki@example.org.evil\n", "", "To: \"aki@example.org\" <other@example.org>\n"):
            self.assertIsNone(self.parse(mail.format(headers)), headers)


class FakeSMTP:
    """Enough of smtplib.SMTP for the mail module; `connections` holds what each connection did."""

    connections = []

    def __init__(self, host, port, timeout=None):
        self.did = [("connect", host, port)]
        type(self).connections.append(self.did)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.did.append(("quit",))

    def starttls(self):
        self.did.append(("starttls",))

    def login(self, user, password):
        self.did.append(("login", user, password))

    def send_message(self, message, to_addrs):
        self.did.append(("send", message, to_addrs))


class FakeMailbox:
    """Enough of an IMAP server, as imaplib.IMAP4_SSL shows it, for the mail module: INBOX and its folders.

    `inbox` maps a UID to [raw message, set of flags]; `folders` holds the moved UIDs by folder name; `calls` holds
    the commands each connection sent, `connections` how many there were."""

    def __init__(self, capabilities=("IMAP4REV1", "MOVE"), folders=()):
        self.capabilities = capabilities
        self.listing = [f'({flags}) "/" {name}'.encode() for flags, name in folders]
        self.folders = {name.strip('"'): [] for _, name in folders}
        self.inbox, self.uidvalidity, self.uidnext = {}, 7, 1
        self.calls, self.connections = [], 0

    def add(self, raw, flags=()):
        self.inbox[self.uidnext] = [raw.encode(), set(flags)]
        self.uidnext += 1
        return self.uidnext - 1

    def __call__(self, host, port, timeout=None):
        self.connections += 1
        self.calls.append(("connect", host, port))
        return self

    def login(self, user, password):
        self.calls.append(("login", user, password))
        return "OK", [b"logged in"]

    def capability(self):
        return "OK", [" ".join(self.capabilities).encode()]

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return "OK", [str(len(self.inbox)).encode()]

    def response(self, code):
        return code, [str(self.uidvalidity).encode()]

    def status(self, mailbox, names):
        return "OK", [f"{mailbox} (UIDNEXT {self.uidnext})".encode()]

    def list(self):
        return "OK", self.listing

    def logout(self):
        self.calls.append(("logout",))

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == "search":
            first, rest = re.fullmatch(r"UID (\d+)(:\*)?", args[1]).groups()
            found = [u for u in self.inbox if u >= int(first)] if rest else [u for u in self.inbox if u == int(first)]
            if rest and not found and self.inbox:
                found = [max(self.inbox)]  # n:* names the last message even when it is below n
            return "OK", [" ".join(map(str, sorted(found))).encode()]
        uid = int(args[0])
        if command == "fetch":
            return "OK", [(f"1 (UID {uid} BODY[] {{{len(self.inbox[uid][0])}}}".encode(), self.inbox[uid][0]), b")"]
        if command == "store":
            change = set(args[2].strip("()").split())
            if uid in self.inbox:
                self.inbox[uid][1] = self.inbox[uid][1] | change if args[1] == "+FLAGS" else self.inbox[uid][1] - change
            return "OK", [b"stored"]
        if command in ("move", "copy"):
            folder = args[1].strip('"')
            if folder not in self.folders or uid not in self.inbox:
                return "NO", [b"no such mailbox"]
            self.folders[folder].append(uid)
            if command == "move":
                del self.inbox[uid]
            return "OK", [b"done"]
        if command == "expunge":
            if "\\Deleted" in self.inbox.get(uid, [b"", set()])[1]:
                del self.inbox[uid]
            return "OK", [b"expunged"]
        raise AssertionError(f"unexpected command {command}")


class MailWithServers(unittest.IsolatedAsyncioTestCase):
    """The mail module's sending, acting and fetching, against an SMTP and an IMAP server faked inside the test."""

    base = {"address": "agent@example.org", "imap_host": "imap.example.org", "smtp_host": "smtp.example.org",
            "accept_from": ["*"], "allow_to": ["owner@example.org", "@team.example"]}  # fmt: skip

    async def asyncSetUp(self):
        self.module = load("mail")
        self.box = FakeMailbox(folders=[("\\HasNoChildren", "INBOX")])
        FakeSMTP.connections = []
        for patch in (mock.patch.object(self.module.imaplib, "IMAP4_SSL", lambda *a, **k: self.box(*a, **k)),
                      mock.patch.object(self.module.smtplib, "SMTP", FakeSMTP),
                      mock.patch.object(self.module.log, "disabled", True)):  # its warnings are the errors checked here  # fmt: skip
            patch.start()
            self.addCleanup(patch.stop)
        self.out = []

    def make(self, env=None, **config):
        with mock.patch.dict(os.environ, env or {}):
            mail = self.module.Mail(0, tempfile.mkdtemp(), {**self.base, **config})
        mail.node.send = lambda output, signal: self.out.append((output, signal.data)) or 1
        return mail

    def of(self, output):
        return [data for name, data in self.out if name == output]

    async def test_an_unreachable_mailbox_is_told_once_and_again_when_it_works(self):
        mail = self.make(poll_seconds=30)
        refused = self.module.imaplib.IMAP4.error("LOGIN failed: too many logins")
        outcomes = [OSError(101, "Network is unreachable")] * 6 + [None] + [refused] * 6

        def fetch():
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome
            return []

        waits = []

        async def sleep(seconds):
            waits.append(seconds)
            if not outcomes:
                raise asyncio.CancelledError

        mail.fetch = fetch
        with mock.patch.object(self.module.asyncio, "sleep", sleep), self.assertRaises(asyncio.CancelledError):
            await mail.poll()
        # no network: soon again, at most every five minutes; a server that refuses: up to half an hour
        self.assertEqual(waits, [60, 120, 240, 300, 300, 300, 30, 60, 120, 240, 480, 960, 1800])
        down, up, refusing = self.of("health")
        self.assertEqual((down["ok"], down["failures"]), (False, 5))
        self.assertIn("Network is unreachable", down["error"])
        self.assertEqual((up["ok"], up["failures"], up["since"]), (True, 6, down["since"]))
        self.assertEqual((refusing["ok"], refusing["failures"]), (False, 5))
        self.assertIn("too many logins", refusing["error"])

    async def test_send_with_cc(self):
        mail = self.make(env={"MAIL_WORK_PASSWORD": "pw"}, password_env="MAIL_WORK_PASSWORD", user="agent-login",
                         smtp_user="agent-smtp", name="Agent")  # fmt: skip
        await mail.send({"to": "owner@example.org", "cc": ["a@team.example", "b@team.example"], "subject": "主题",
                         "body": "正文", "in_reply_to": "<prev@example.org>"})  # fmt: skip
        await mail.send({"to": ["owner@example.org"], "cc": "c@team.example", "subject": "s", "body": "b"})
        self.assertEqual(self.of("error"), [])
        first, second = FakeSMTP.connections
        self.assertEqual([step[0] for step in first], ["connect", "starttls", "login", "send", "quit"])
        self.assertEqual(first[0], ("connect", "smtp.example.org", 587))
        self.assertEqual(first[2], ("login", "agent-smtp", "pw"))
        _, message, recipients = first[3]
        self.assertEqual(recipients, ["owner@example.org", "a@team.example", "b@team.example"])
        self.assertEqual(message["To"], "owner@example.org")
        self.assertEqual(message["Cc"], "a@team.example, b@team.example")
        self.assertEqual(message["From"], "Agent <agent@example.org>")
        self.assertEqual((message["Subject"], message.get_content().strip()), ("主题", "正文"))
        self.assertEqual((message["In-Reply-To"], message["References"]), ("<prev@example.org>", "<prev@example.org>"))
        self.assertEqual(message["X-Mindform-Node"], "mail")
        _, message, recipients = second[3]
        self.assertEqual((recipients, message["Cc"]), (["owner@example.org", "c@team.example"], "c@team.example"))

    async def test_without_smtp_user_the_mailbox_user_logs_in(self):
        await self.make(env={"MAIL_PASSWORD": "pw"}, user="agent-login").send({"to": "owner@example.org", "body": "b"})
        await self.make(env={"MAIL_PASSWORD": "pw"}).send({"to": "owner@example.org", "body": "b"})
        self.assertEqual([c[2] for c in FakeSMTP.connections], [("login", "agent-login", "pw"), ("login", "agent@example.org", "pw")])
        self.assertIsNone(FakeSMTP.connections[0][3][1]["Cc"])  # no cc, no header

    async def test_every_recipient_must_be_allowed_and_an_address(self):
        mail = self.make()
        for bad, kind in (
            ({"to": "owner@example.org", "cc": "stranger@example.net"}, "PermissionError"),
            ({"to": "owner@example.org", "cc": ["a@team.example", "nobody"]}, "ValueError"),
            ({"to": "owner@example.org", "cc": [3]}, "ValueError"),
            ({"cc": "a@team.example"}, "ValueError"),
        ):
            await mail.send(bad)
            self.assertTrue(self.of("error")[-1]["error"].startswith(kind), (bad, self.of("error")[-1]))
            self.assertEqual(self.of("error")[-1]["request"], bad)
        self.assertEqual(len(self.of("error")), 4)
        self.assertEqual(FakeSMTP.connections, [])
        self.assertIn("stranger@example.net", self.of("error")[0]["error"])

    async def test_readonly_refuses_send_and_act(self):
        mail = self.make(readonly=True)
        uid = self.box.add("From: a@b.c\nSubject: s\n\nbody\n")
        await mail.send({"to": "owner@example.org", "body": "b"})
        await mail.act({"uid": uid, "action": "seen"})
        self.assertEqual([e["error"].split(":")[0] for e in self.of("error")], ["PermissionError", "PermissionError"])
        self.assertEqual((FakeSMTP.connections, self.box.connections, self.of("done")), ([], 0, []))

    async def test_act_requests_are_checked(self):
        mail = self.make()
        uid = self.box.add("From: a@b.c\nSubject: s\n\nbody\n")
        for bad in ("trash it", {"uid": uid}, {"action": "trash"}, {"uid": "five", "action": "seen"}):
            await mail.act(bad)
        self.assertEqual(self.box.connections, 0)  # refused before the mailbox is opened
        await mail.act({"uid": uid, "action": "delete"})
        await mail.act({"uid": uid, "action": "move"})
        await mail.act({"uid": uid + 1, "action": "trash"})
        errors = [e["error"] for e in self.of("error")]
        self.assertEqual(len(errors), 7)
        self.assertIn("unknown action 'delete'", errors[4])
        self.assertIn("folder", errors[5])
        self.assertTrue(errors[6].startswith("RuntimeError: no trash folder"), errors[6])
        self.assertEqual(self.of("done"), [])
        self.assertEqual(list(self.box.inbox), [uid])
        self.assertFalse([c for c in self.box.calls if c[0] in ("store", "move", "copy", "expunge")])

    async def test_flags(self):
        mail = self.make()
        uid = self.box.add("From: a@b.c\nSubject: s\n\nbody\n", flags={"\\Seen"})
        for action in ("flag", "unseen"):
            await mail.act({"uid": str(uid), "action": action})
        self.assertEqual(self.box.inbox[uid][1], {"\\Flagged"})
        for action in ("unflag", "seen"):
            await mail.act({"uid": uid, "action": action})
        self.assertEqual(self.box.inbox[uid][1], {"\\Seen"})
        self.assertEqual(self.of("done"), [{"uid": uid, "action": a} for a in ("flag", "unseen", "unflag", "seen")])
        self.assertEqual(self.of("error"), [])
        self.assertIn(("select", "INBOX", False), self.box.calls)

    async def test_moves_to_the_special_folders(self):
        self.box = FakeMailbox(folders=[
            ("\\HasNoChildren", "INBOX"),
            ("\\HasNoChildren", "Trash"),  # named like one, but the server says another is the trash
            ("\\HasNoChildren \\Trash", '"Deleted Items"'),
            ("\\HasNoChildren", "Spam"),
            ("\\HasNoChildren \\Archive", "Old"),
            ("\\HasNoChildren", "Projects"),
        ])  # fmt: skip
        mail = self.make()
        uids = [self.box.add(f"From: a@b.c\nSubject: {n}\n\nbody\n") for n in range(4)]
        for uid, action in zip(uids, ("trash", "junk", "archive")):
            await mail.act({"uid": uid, "action": action})
        await mail.act({"uid": uids[3], "action": "move", "folder": "Projects"})
        self.assertEqual(self.of("error"), [])
        self.assertEqual(self.of("done"), [
            {"uid": uids[0], "action": "trash", "folder": "Deleted Items"},
            {"uid": uids[1], "action": "junk", "folder": "Spam"},
            {"uid": uids[2], "action": "archive", "folder": "Old"},
            {"uid": uids[3], "action": "move", "folder": "Projects"},
        ])  # fmt: skip
        self.assertEqual(self.box.inbox, {})
        self.assertEqual({k: v for k, v in self.box.folders.items() if v}, {"Deleted Items": [uids[0]], "Spam": [uids[1]], "Old": [uids[2]], "Projects": [uids[3]]})
        moved = [c[2] for c in self.box.calls if c[0] == "move"]
        self.assertTrue(all(name.startswith('"') and name.endswith('"') for name in moved), moved)  # imaplib does not quote
        self.assertFalse([c for c in self.box.calls if c[0] in ("copy", "expunge")])

    async def test_folders_in_the_settings_come_first(self):
        self.box = FakeMailbox(folders=[("\\HasNoChildren", "INBOX"), ("\\HasNoChildren", "Junk"), ("\\HasNoChildren", "Quarantine")])
        mail = self.make(folders={"junk": "Quarantine"})
        uid = self.box.add("From: a@b.c\nSubject: s\n\nbody\n")
        await mail.act({"uid": uid, "action": "junk"})
        await mail.act({"uid": uid, "action": "junk"})  # gone already
        self.assertEqual(self.of("done"), [{"uid": uid, "action": "junk", "folder": "Quarantine"}])
        self.assertEqual(self.box.folders, {"INBOX": [], "Junk": [], "Quarantine": [uid]})
        self.assertTrue(self.of("error")[0]["error"].startswith(f"LookupError: no message with uid {uid}"))

    async def test_without_move_only_that_message_is_copied_and_expunged(self):
        self.box = FakeMailbox(capabilities=("IMAP4REV1", "UIDPLUS"), folders=[("\\HasNoChildren", "INBOX"), ("\\Trash", "Trash")])
        mail = self.make()
        doomed = self.box.add("From: a@b.c\nSubject: s\n\nbody\n", flags={"\\Deleted"})  # marked by someone else
        uid = self.box.add("From: a@b.c\nSubject: s\n\nbody\n")
        await mail.act({"uid": uid, "action": "trash"})
        self.assertEqual(self.of("done"), [{"uid": uid, "action": "trash", "folder": "Trash"}])
        self.assertEqual(list(self.box.inbox), [doomed])
        self.assertEqual(self.box.folders["Trash"], [uid])
        acted = [c for c in self.box.calls if c[0] in ("copy", "store", "expunge", "move")]
        self.assertEqual(acted, [("copy", str(uid), '"Trash"'), ("store", str(uid), "+FLAGS", "(\\Deleted)"), ("expunge", str(uid))])

    async def test_without_move_or_uidplus_nothing_moves(self):
        self.box = FakeMailbox(capabilities=("IMAP4REV1",), folders=[("\\HasNoChildren", "INBOX"), ("\\Trash", "Trash")])
        mail = self.make()
        uid = self.box.add("From: a@b.c\nSubject: s\n\nbody\n")
        await mail.act({"uid": uid, "action": "trash"})
        self.assertIn("neither MOVE nor UIDPLUS", self.of("error")[0]["error"])
        self.assertEqual((list(self.box.inbox), self.of("done")), ([uid], []))

    def fetch_twice(self, mail):
        """The first fetch only notes where the mailbox stands; the second brings what came since."""
        self.assertEqual(mail.fetch(), [])
        self.assertEqual(mail.state, {"uidvalidity": 7, "last_uid": 0})
        self.box.add("From: owner@example.org\nSubject: one\n\nbody\n")
        self.box.add("From: stranger@example.net\nSubject: two\n\nbody\n")
        return mail.fetch()

    async def test_fetch_marks_delivered_mail_as_seen(self):
        mail = self.make(env={"MAIL_WORK_PASSWORD": "pw"}, password_env="MAIL_WORK_PASSWORD", accept_from=["owner@example.org"])
        fetched = self.fetch_twice(mail)
        self.assertEqual([(uid, payload and payload["subject"]) for uid, payload in fetched], [(1, "one"), (2, None)])
        self.assertEqual(fetched[0][1]["uid"], 1)
        self.assertEqual((self.box.inbox[1][1], self.box.inbox[2][1]), ({"\\Seen"}, set()))  # a stranger's mail stays unread
        self.assertIn(("select", "INBOX", False), self.box.calls)
        self.assertIn(("login", "agent@example.org", "pw"), self.box.calls)

    async def test_with_mark_seen_false_the_mailbox_is_only_examined(self):
        mail = self.make(mark_seen=False)
        fetched = self.fetch_twice(mail)
        self.assertEqual([payload["subject"] for _, payload in fetched], ["one", "two"])
        self.assertEqual((self.box.inbox[1][1], self.box.inbox[2][1]), (set(), set()))
        self.assertEqual({c for c in self.box.calls if c[0] == "select"}, {("select", "INBOX", True)})
        self.assertFalse([c for c in self.box.calls if c[0] == "store"])


if __name__ == "__main__":
    unittest.main()
