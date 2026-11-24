"""The modules, each run as its own process and reached over Patchbay as any node would reach it."""

import asyncio
import email
import email.policy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LIB = REPO / "body" / "lib"
sys.path.insert(0, str(LIB))

from patchbay import Node, Port, jsonsig  # noqa: E402

PORT = 19700


def load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_node", REPO / "body" / "modules" / name / "node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        await self.start_module()

    async def start_module(self):
        env = dict(os.environ, PYTHONPATH=str(LIB), **self.secrets)
        self.proc = subprocess.Popen(
            [sys.executable, str(REPO / "body" / "modules" / self.module / "node.py"), "--port", str(self.port), "--data", self.data, "--config", json.dumps(self.config)],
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
        self.assertEqual(json.loads((Path(self.data) / "alarms.json").read_text()), {})

    async def test_alarm_at_a_time_repeats(self):
        at = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() - 3 * 3600 - 10))
        self.peer.send("set", jsonsig({"id": "hourly", "at": at[:-2] + ":" + at[-2:], "repeat": "hourly"}))
        await self.until(lambda: self.of("alarm"))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.of("alarm")), 1)  # a repeating alarm that is long due rings once, not once per period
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

    async def test_malformed_requests_are_ignored(self):
        for bad in ({"in": 1}, {"id": "x", "at": "yesterday-ish"}, {"id": "x", "in": "soon"}, "text"):
            self.peer.send("set", jsonsig(bad))
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("alarm"), [])
        self.assertIsNone(self.proc.poll())


def turn(cost=1.0, output=100, ago=0):
    tokens = {"input": 10, "output": output, "cache_read": 1000, "cache_write": 50}
    return jsonsig({"event": "turn", "kind": "awake", "ok": True, "seconds": 3, "cost_usd": cost, "tokens": tokens, "models": ["m"]}, time=time.time() - ago)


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


class FakeZulip(BaseHTTPRequestHandler):
    """Enough of the Zulip API: users/me, register, events (long-poll), messages, flags and presence.

    Like a server that hides addresses, it shows the account bot@example.org as user7@zulip.example."""

    events, sent, registered, forget_queue, read, presence = [], [], 0, False, [], []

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
        if self.headers["Authorization"] != "Basic Ym90QGV4YW1wbGUub3JnOnNlY3JldA==":  # bot@example.org:secret
            return self.reply({"result": "error", "msg": "Invalid API key"}, 401)
        if self.path.endswith("/register"):
            cls.registered += 1
            return self.reply({"result": "success", "queue_id": f"q{cls.registered}", "last_event_id": -1})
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
        if "/users/me" in self.path:
            return self.reply({"result": "success", "user_id": 7, "email": "user7@zulip.example", "delivery_email": "bot@example.org"})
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


def message(event_id, sender, content, kind="private", flags=(), channel="general", topic="hello", sender_id=3):
    recipient = [{"email": sender}, {"email": "user7@zulip.example"}] if kind == "private" else channel
    return {
        "type": "message",
        "id": event_id,
        "flags": list(flags),
        "message": {"id": 1000 + event_id, "type": kind, "sender_email": sender, "sender_id": sender_id, "sender_full_name": sender.split("@")[0],
                    "display_recipient": recipient, "subject": topic, "content": content},
    }  # fmt: skip


class Zulip(ModuleCase):
    module = "zulip"
    secrets = {"ZULIP_API_KEY": "secret"}

    async def asyncSetUp(self):
        FakeZulip.events, FakeZulip.sent, FakeZulip.registered, FakeZulip.forget_queue = [], [], 0, False
        FakeZulip.read, FakeZulip.presence = [], []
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

    async def test_registers_again_when_the_queue_is_forgotten(self):
        await self.until(lambda: FakeZulip.registered == 1)
        FakeZulip.forget_queue = True
        await self.until(lambda: FakeZulip.registered == 2)
        FakeZulip.events.append(message(0, "ann@example.org", "还在吗"))
        await self.until(lambda: self.of("message"))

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


if __name__ == "__main__":
    unittest.main()
