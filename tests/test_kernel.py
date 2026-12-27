"""The boot tool, the launcher and the kernel, with a stand-in for the agent (tests/fake_claude.py; for the Codex
substrate, tests/fake_codex.py).

Each test creates a body with `mindform init`, runs the launcher on it as the container would, and talks to the
mind through the console and the control socket.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "body" / "kernel"), str(REPO / "body" / "lib")]

import store  # noqa: E402

PORT = 18700


class Body(unittest.TestCase):
    """A body made by `mindform init`, its launcher, and the ways to talk to the mind in it."""

    AGENT = "fake_claude.py"

    def setUp(self):
        global PORT
        PORT += 10
        self.port = PORT
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-test-"))
        self.home = self.tmp / "body"
        self.env = dict(os.environ, MINDFORM_FACTORY=str(REPO / "body"), HOME=str(self.tmp), MINDFORM_HOME=str(self.home))
        (self.tmp / "seed.md").write_text("你叫 Testa。你的主人是测试员。\n")
        (self.tmp / "token").write_text("test-token\n")
        self.boot(
            "init", str(self.home), "--name", "testa", "--description", str(self.tmp / "seed.md"), "--owner", "测试员",
            "--owner-address", "owner@example.org", "--timezone", "Europe/Berlin", "--oauth-token-file", str(self.tmp / "token"),
        )  # fmt: skip
        self.set("agent.command", str(REPO / "tests" / self.AGENT))
        self.set("agent.retry_seconds", 1)
        self.set("patchbay.listen", f"127.0.0.1:{self.port}")
        self.set("modules.time.port", self.port + 1)
        self.set("modules.time.heartbeat_minutes", 600)
        self.set("modules.resource.port", self.port + 2)
        self.launcher = None

    def tearDown(self):
        self.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers

    def boot(self, *argv, check=True):
        result = subprocess.run([sys.executable, str(REPO / "mindform"), *argv], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def set(self, key, value):
        self.boot("-C", str(self.home), "config", "set", key, json.dumps(value))

    def start(self):
        self.launcher = subprocess.Popen(
            [sys.executable, str(REPO / "system" / "launcher.py"), str(self.home)],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )  # fmt: skip
        return self.launcher

    def stop(self):
        if self.launcher and self.launcher.poll() is None:
            self.launcher.send_signal(signal.SIGTERM)
            try:
                self.launcher.wait(15)
            except subprocess.TimeoutExpired:
                self.launcher.kill()
        if self.launcher and self.launcher.stdout:
            self.launcher.stdout.close()

    def state(self):
        # The kernel replaces state.json by renaming the old one to state.json.bak, then the new one into place:
        # between the two renames there is only the backup. A read that falls there waits a moment for the new one.
        path = self.home / ".mindform" / "state.json"
        for _ in range(200):
            try:
                return json.loads(path.read_text())
            except FileNotFoundError:
                if not path.with_name("state.json.bak").exists():
                    return {}
                time.sleep(0.01)
        return {}

    def calls(self):
        path = self.home / ".mindform" / "fake-calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def until(self, condition, seconds=30, what="condition"):
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                if condition():
                    return
            except (OSError, ValueError, KeyError, TypeError):
                pass
            time.sleep(0.1)
        log = self.home / ".mindform" / "logs" / "kernel.log"
        self.fail(f"timed out waiting for {what}\n" + (log.read_text()[-3000:] if log.exists() else ""))

    def idle_after(self, turns):
        """Wait until the agent has read `turns` messages in all and the kernel is idle again."""
        self.until(lambda: len(self.calls()) >= turns and self.state()["status"] == "idle" and not self.pb("status")["busy"], what=f"{turns} turns")

    def pb(self, *argv):
        result = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), *argv], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if argv[0] == "status" else result.stdout

    def control(self, request):
        """One request on the kernel's control socket, as `bin/pb` makes it; the reply."""
        import socket

        with socket.socket(socket.AF_UNIX) as sock:
            sock.connect(str(self.home / ".mindform" / "kernel.sock"))
            sock.sendall(json.dumps(request).encode() + b"\n")
            return json.loads(sock.makefile().readline())

    def modules(self):
        return {row["name"]: row for row in self.control({"cmd": "modules"})["modules"]}

    def edit(self, old, new):
        """Change mindform.toml by hand, as the mind does; the boot tool would reload by itself."""
        path = self.home / "mindform.toml"
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))

    def say(self, text):
        result = subprocess.run(
            [sys.executable, str(REPO / "system" / "console.py"), "--url", f"ws://127.0.0.1:{self.port}", "--once", text, "--timeout", "30"],
            env=self.env, capture_output=True, text=True,
        )  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def git_log(self):
        return subprocess.run(["git", "-C", str(self.home), "log", "--format=%s"], capture_output=True, text=True).stdout.splitlines()

    def born(self):
        """Start, and wait for the birth turn and the first waking turn (the boot signal)."""
        self.start()
        self.idle_after(2)

    def say_without_waiting(self, text):
        return subprocess.Popen(
            [sys.executable, str(REPO / "system" / "console.py"), "--url", f"ws://127.0.0.1:{self.port}", "--once", text, "--timeout", "30"],
            env=self.env, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip

    def turns(self):
        return [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]


class Life(Body):
    def test_init_makes_a_body(self):
        config = store.load_config(self.home)
        self.assertEqual(config["mind"]["name"], "testa")
        self.assertEqual(config["owner"]["addresses"], ["owner@example.org"])
        self.assertEqual((config["modules"]["mail"]["accept_from"], config["modules"]["mail"]["allow_to"]), (["*"], ["*"]))
        self.assertEqual(config["modules"]["time"]["port"], self.port + 1)
        pet = {"enabled": False, "embodiment": True, "standby": True, "port": 8715, "face_listen": "0.0.0.0:8716", "publish": "", "skin": "look", "pocket_seconds": 43200,
               "public_url": "", "trusted_proxies": [], "fail_limit": 5, "secrets": ["PET_KEY"]}
        self.assertEqual(config["modules"]["pet"], pet)
        self.assertIn("Testa", (self.home / "creed" / "identity" / "seed.md").read_text())
        self.assertIn("testa 的手册", (self.home / "CLAUDE.md").read_text())
        self.assertEqual(self.git_log(), ["genesis: the body of testa"])
        secrets = self.home / ".mindform" / "secrets.env"
        self.assertEqual(secrets.stat().st_mode & 0o777, 0o600)
        tracked = subprocess.run(["git", "-C", str(self.home), "ls-files"], capture_output=True, text=True).stdout
        self.assertNotIn(".mindform", tracked)
        self.assertEqual(self.boot("init", str(self.home), "--name", "x", "--description", str(self.tmp / "seed.md"), check=False).returncode, 1)

    def test_config_set_keeps_the_file_valid(self):
        self.set("dream.window", "01:00-06:00")
        self.set("modules.mail.allow_to", ["@example.org"])
        self.set("extra.flag", True)
        config = store.load_config(self.home)
        self.assertEqual(config["dream"]["window"], "01:00-06:00")
        self.assertEqual(config["modules"]["mail"]["allow_to"], ["@example.org"])
        self.assertIn("# when the owner sleeps", (self.home / "mindform.toml").read_text())
        self.assertEqual(self.boot("-C", str(self.home), "config", "get", "dream.window").stdout.strip(), '"01:00-06:00"')

    def test_birth_then_first_waking(self):
        self.born()
        birth, first = self.calls()[:2]
        self.assertIn("[诞生]", birth["prompt"])
        self.assertIn("你叫 Testa", birth["system"])  # before birth the identity layer is the seed
        self.assertIn("--session-id", birth["argv"])
        self.assertEqual((birth["token"], birth["api_key"]), ("test-token", None))
        self.assertEqual(birth["config_dir"], str(self.home / ".mindform" / "claude"))
        self.assertIn("birth: testa", self.git_log())
        # the first waking is a new session, with the identity the mind wrote for itself
        self.assertIn("--session-id", first["argv"])
        self.assertNotEqual(first["argv"][first["argv"].index("--session-id") + 1], birth["argv"][birth["argv"].index("--session-id") + 1])
        self.assertIn("我是测试里出生的", first["system"])
        self.assertIn("你叫 Testa", first["system"])  # every file of the identity layer is loaded; the seed is one
        self.assertIn("kernel/boot", first["prompt"])
        self.assertIn("session 的第 1 个回合", first["prompt"])
        self.assertIn("上次做梦 never", first["prompt"])
        self.assertIn("The owner changed a setting with the boot tool: modules.time.heartbeat_minutes = 600", first["prompt"])
        # the session is told who the mind and its owner are; nothing of the memory is put into the prompt
        self.assertIn("你的名字是 testa。你的主人是 测试员，时区 Europe/Berlin；主人的地址：owner@example.org。", first["system"])
        self.assertIn("都是你的一部分，你可以阅读和修改", first["system"])  # the mind is told it may change itself
        self.assertIn("## creed/identity/core.md", first["system"])
        self.assertNotIn("creed/semantic", first["prompt"])
        state = self.state()
        self.assertTrue(state["born"])
        self.assertEqual(state["session"]["turns"], 1)

    def test_console_talk_and_one_session(self):
        self.born()
        out = self.say("SAY: 想一想\nSPEAK: 你好，测试员")
        self.assertIn("testa: 你好，测试员", out)  # what it says with `pb say`
        self.assertNotIn("想一想", out)  # what it writes is its own thinking
        self.assertIn("[testa 没有说话]", self.say("第二句"))  # it writes, and says nothing
        third, fourth = self.calls()[2:4]
        self.assertIn("── console/text · ", third["prompt"])
        # someone talks to it: the template `asked` reminds it how to answer
        self.assertIn("]\n有人在对你说话。要回答，用 `pb say", third["prompt"])
        self.assertNotIn("有人在对你说话", self.calls()[1]["prompt"])  # the boot is nobody talking
        self.assertIn("连着的节点：console, resource, time]", third["prompt"])
        self.assertIn("session 的第 2 个回合", third["prompt"])
        sid = self.state()["session"]["id"]
        first = self.calls()[1]
        for call in (third, fourth):  # one session, and one process for it
            self.assertEqual(call["argv"][call["argv"].index("--session-id") + 1], sid)
            self.assertEqual(call["pid"], first["pid"])
        self.assertEqual(self.state()["session"]["turns"], 3)

    def test_console_conversation(self):
        self.born()
        console = subprocess.Popen(
            [sys.executable, str(REPO / "system" / "console.py"), "--url", f"ws://127.0.0.1:{self.port}"],
            env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        console.stdin.write("SPEAK: 第一句的回答\n")
        console.stdin.flush()
        seen = ""
        while "第一句的回答" not in seen:
            line = console.stdout.readline()
            self.assertTrue(line, f"the console closed early:\n{seen}")
            seen += line
        self.assertIn("你在和 testa 说话", seen)
        self.assertIn("[testa 醒着]", seen)
        console.stdin.close()
        self.assertEqual(console.wait(10), 0)
        console.stdout.close()

    def test_ports_emit_and_alarm(self):
        self.born()
        ports = self.pb("ports")
        self.assertIn("time", ports)
        self.assertIn("in  set", ports)
        self.assertNotIn("not subscribed", ports)
        out = self.say('RUN: pb say "$(date +%z)" && pb emit time set \'{"id": "tea", "in": 1, "note": "看看茶"}\'')
        berlin = datetime.now(ZoneInfo("Europe/Berlin"))
        self.assertIn(f"{berlin:%z}", out)  # the agent's local time is the owner's, not the container's
        self.idle_after(4)
        alarm = self.calls()[3]["prompt"]
        self.assertIn("time/alarm", alarm)
        self.assertIn("看看茶", alarm)
        rung = json.loads(alarm[alarm.index("── time/alarm"):].split("\n", 1)[1].split("\n──")[0])
        self.assertEqual(datetime.fromisoformat(rung["at"]).utcoffset(), berlin.utcoffset())  # so is a module's
        bad = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), "emit", "time", "nope", "{}"], env=self.env, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("has no input", bad.stderr)

    def test_telemetry_records_what_goes_in_and_out(self):
        import fake_otlp

        collector = fake_otlp.Collector(token="tele-token-0123456789")
        self.addCleanup(collector.close)
        self.set("telemetry.enabled", True)
        self.set("telemetry.endpoint", collector.url)
        with open(self.home / ".mindform" / "secrets.env", "a") as out:
            out.write("TELEMETRY_TOKEN=tele-token-0123456789\nMAIL_PASSWORD=hunter2-very-secret\n")
        self.born()
        self.say("RUN: echo 密码是 hunter2-very-secret\nSAY: 好的\nSPEAK: 说出口的话")
        self.say('RUN: pb emit time set \'{"id": "tea", "in": 600, "note": "看看茶"}\'')
        self.until(lambda: collector.events("mindform.emit") and len(collector.events("mindform.turn")) >= 4, what="the records")
        sid = self.state()["session"]["id"]
        kernel = [r for r in collector.records() if r["resource"].get("service.instance.id") == "kernel"]
        self.assertTrue(kernel)
        self.assertEqual({(r["resource"]["service.name"], r["resource"]["service.namespace"]) for r in kernel}, {("mindform", "testa")})
        by_event = {}
        for record in kernel:
            by_event.setdefault(record["attrs"]["event.name"], []).append(record)
        for event in ("boot", "signal", "prompt", "text", "tool_use", "tool_result", "said", "turn", "emit", "status", "birth"):
            self.assertIn(f"mindform.{event}", by_event)
        heard = [r for r in by_event["mindform.signal"] if r["attrs"]["signal.node"] == "console"]
        self.assertEqual(heard[0]["attrs"]["signal.output"], "text")
        self.assertIn("RUN: echo 密码是", heard[0]["body"])
        use = [r for r in by_event["mindform.tool_use"] if "echo" in r["body"]][0]
        self.assertEqual((use["attrs"]["tool.name"], use["attrs"]["session.id"]), ("Bash", sid))
        result = [r for r in by_event["mindform.tool_result"] if r["attrs"]["tool.use_id"] == use["attrs"]["tool.use_id"]][0]
        self.assertEqual(result["body"], "密码是 <secret:MAIL_PASSWORD>")
        self.assertEqual(result["attrs"]["tool.name"], "Bash")
        self.assertEqual([r["body"] for r in by_event["mindform.said"]], ["说出口的话"])  # what it writes is not said
        turn = [r for r in by_event["mindform.turn"] if "好的" in r["body"]][0]
        self.assertEqual((turn["attrs"]["turn.kind"], turn["attrs"]["turn.ok"], turn["attrs"]["session.id"]), ("awake", True, sid))
        self.assertEqual((turn["attrs"]["turn.number"], turn["attrs"]["turn.tokens.output"]), (2, 5))
        self.assertIn("turn.cost_usd", turn["attrs"])
        emit = by_event["mindform.emit"][0]
        self.assertEqual((emit["attrs"]["emit.node"], emit["attrs"]["emit.port"], emit["attrs"]["emit.ok"]), ("time", "set", True))
        self.assertEqual(json.loads(emit["body"])["note"], "看看茶")
        self.assertEqual(emit["attrs"]["turn.number"], 3)
        everything = json.dumps([r for _, _, r in collector.requests], ensure_ascii=False)
        self.assertNotIn("hunter2-very-secret", everything)
        self.assertNotIn("tele-token-0123456789", everything)
        # Claude Code's own telemetry, with the token; its transcripts are kept
        call = self.calls()[-1]
        self.assertEqual(call["telemetry"]["OTEL_EXPORTER_OTLP_HEADERS"], "Authorization=Bearer tele-token-0123456789")
        self.assertEqual(call["telemetry"]["OTEL_EXPORTER_OTLP_ENDPOINT"], collector.url)
        self.assertEqual(call["telemetry"]["OTEL_RESOURCE_ATTRIBUTES"], "service.namespace=testa")
        settings = json.loads(call["argv"][call["argv"].index("--settings") + 1])
        self.assertEqual(settings["cleanupPeriodDays"], 36500)
        # the modules have it too
        modules = [pid for pid in os.listdir("/proc") if pid.isdigit() and b"modules/time/node.py" in Path(f"/proc/{pid}/cmdline").read_bytes() and str(self.home).encode() in Path(f"/proc/{pid}/cmdline").read_bytes()]
        environ = Path(f"/proc/{modules[0]}/environ").read_bytes().split(b"\0")
        given = json.loads([line for line in environ if line.startswith(b"MINDFORM_TELEMETRY=")][0].split(b"=", 1)[1])
        self.assertEqual(given, {"endpoint": collector.url, "token_env": "TELEMETRY_TOKEN", "mind": "testa", "component": "time"})
        self.assertFalse(any(line.startswith(b"TELEMETRY_TOKEN=") for line in environ))

    def test_without_telemetry_nothing_is_set(self):
        self.born()
        call = self.calls()[-1]
        self.assertEqual(call["telemetry"], {})
        self.assertIn("--settings", call["argv"])  # the transcripts are kept all the same
        self.assertFalse((self.home / ".mindform" / "telemetry").exists())

    def test_the_resource_module_accounts_for_the_agent(self):
        self.born()
        self.say("RUN: pb emit resource ask '{}'")
        asked, answer = self.calls()[2:4]
        self.assertTrue(answer["injected"])  # the answer came back within the turn that asked
        self.assertIn("── resource/usage · ", answer["prompt"])
        usage = json.loads(answer["prompt"].split("── resource/usage · ")[1].split("\n", 1)[1])
        self.assertEqual(usage["limits"]["unifiedWindows"]["seven_day"]["utilization"], 0.1)
        self.assertEqual(usage["limits"]["status"], "allowed")
        self.assertEqual(usage["own"]["last_hour"]["turns"], 2)  # the birth and the first waking; the asking turn is not over
        self.assertEqual(usage["own"]["last_hour"]["output"], 10)
        self.assertAlmostEqual(usage["own"]["last_hour"]["cost_usd"], 0.02)  # each turn's own cost, not the session's total
        self.assertEqual(sorted(usage["alerts"]), ["five-hour", "week"])  # the alerts of the settings
        turns = [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]
        self.assertEqual([turn["cost_usd"] for turn in turns], [0.01, 0.01, 0.01])
        self.assertEqual(turns[0]["tokens"], {"input": 10, "output": 5, "cache_read": 1000, "cache_write": 100})

    def test_an_alert_of_the_resource_module_wakes_the_mind(self):
        self.born()
        (self.home / ".mindform" / "fake-limits.json").write_text(json.dumps({"status": "allowed_warning", "seven_day": 0.85}))
        self.say("SAY: 这个回合里限额变了")
        self.until(lambda: sum("resource/alert" in call["prompt"] for call in self.calls()) >= 1 and not self.pb("status")["busy"], what="the alerts")
        alerts = "\n".join(call["prompt"] for call in self.calls() if "resource/alert" in call["prompt"])
        self.assertIn('"id": "week"', alerts)
        self.assertIn('"value": 0.85', alerts)
        self.assertIn('"id": "status"', alerts)
        self.assertIn('"status": "allowed_warning"', alerts)
        self.assertNotIn('"id": "five-hour"', alerts)

    def test_the_gate_module_between_the_mind_and_a_relay(self):
        """The owner and the mind talk over Nostr: through the kernel, so everything is recorded, and no key shows."""
        import asyncio
        import threading

        import fake_otlp
        import nostr
        import test_gate

        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, daemon=True).start()
        self.addCleanup(loop.call_soon_threadsafe, loop.stop)
        on_loop = lambda coroutine: asyncio.run_coroutine_threadsafe(coroutine, loop).result(15)  # noqa: E731

        async def make_relay():
            relay = test_gate.relay_mod.Relay()  # in the loop's thread, where its database lives
            return relay, await relay.listen()

        relay, relay_port = on_loop(make_relay())
        url = f"ws://127.0.0.1:{relay_port}"
        collector = fake_otlp.Collector(token="tele-token-0123456789")
        self.addCleanup(collector.close)
        self.set("telemetry.enabled", True)
        self.set("telemetry.endpoint", collector.url)
        with open(self.home / ".mindform" / "secrets.env", "a") as out:
            out.write("TELEMETRY_TOKEN=tele-token-0123456789\n")
        self.env["MINDFORM_OWNER_KEY"] = str(self.tmp / "owner.nsec")
        self.boot("-C", str(self.home), "identity", "init")
        self.set("modules.gate.enabled", True)
        self.set("modules.gate.port", self.port + 5)
        self.set("modules.gate.relays", [url])
        owner = nostr.decode_nsec((self.tmp / "owner.nsec").read_text().strip()).hex()
        mind = nostr.decode_nsec(store.load_secrets(self.home)["MINDFORM_NSEC"]).hex()
        self.born()
        self.until(lambda: "gate" in self.pb("ports") and any(c["subs"] for c in on_loop(asyncio.sleep(0, relay.clients)).values()), what="the gate")

        request = json.dumps({"to": nostr.npub(nostr.public_key(owner)), "text": "主人，我在 Nostr 上了"}, ensure_ascii=False)
        self.say(f"RUN: pb emit gate send '{request}'")

        async def for_owner():
            return [nostr.unwrap(owner, g)["content"] for g in relay.store.query({"kinds": [1059], "#p": [nostr.public_key(owner)]})]

        self.until(lambda: on_loop(for_owner()), what="the message on the relay")
        self.assertEqual(json.loads(on_loop(for_owner())[0])["text"], "主人，我在 Nostr 上了")
        self.assertEqual(json.loads(on_loop(for_owner())[0])["cert"]["pubkey"], nostr.public_key(owner))  # it shows its certificate

        async def owner_says(text):
            client = await test_gate.Client.connect(url)
            inner = nostr.rumor(nostr.public_key(owner), 14, json.dumps({"v": 1, "type": "chat", "text": text}), [["p", nostr.public_key(mind)]])
            await client.ask(["EVENT", nostr.wrap(owner, nostr.public_key(mind), inner)])
            await client.ws.close()

        on_loop(owner_says("早，Testa"))
        self.until(lambda: any("gate/message" in call["prompt"] and "早，Testa" in call["prompt"] for call in self.calls()), what="the owner's message")
        message = next(call["prompt"] for call in self.calls() if "gate/message" in call["prompt"])
        self.assertIn('"tier": "master"', message)
        self.until(lambda: any("gate/ack" in call["prompt"] for call in self.calls()), what="the ack")
        self.until(lambda: any(r["attrs"].get("signal.node") == "gate" for r in collector.events("mindform.signal")) and collector.events("mindform.emit"), what="the records")
        heard = [r["body"] for r in collector.events("mindform.signal") if r["attrs"]["signal.node"] == "gate"]
        self.assertTrue(any("早，Testa" in body for body in heard))
        emitted = [r for r in collector.events("mindform.emit") if r["attrs"]["emit.node"] == "gate"]
        self.assertIn("主人，我在 Nostr 上了", emitted[0]["body"])
        everything = json.dumps([r for _, _, r in collector.requests], ensure_ascii=False) + json.dumps(self.calls(), ensure_ascii=False)
        for key in (owner, mind):
            self.assertNotIn(key, everything)
            self.assertNotIn(nostr.nsec(key), everything)

    def test_the_pet_module_between_the_mind_and_a_face(self):
        import asyncio

        import test_pet  # the skin and the face of the module's own tests
        from patchbay import jsonsig, text

        self.set("modules.pet.enabled", True)
        (self.tmp / "key").write_text("a key+for/faces\n")
        self.boot("-C", str(self.home), "secret", "set", "PET_KEY", "--file", str(self.tmp / "key"))
        self.set("modules.pet.port", self.port + 3)
        self.set("modules.pet.face_listen", f"127.0.0.1:{self.port + 4}")
        self.set("modules.pet.poll_seconds", 0.2)
        shutil.rmtree(self.home / "look", ignore_errors=True)
        test_pet.write_skin(self.home / "look")
        self.born()
        self.until(lambda: "happy (开心), shy;" in self.pb("ports"), what="the expressions in `pb ports`")

        async def owner():
            face = test_pet.face_node()
            face.dial(f"ws://127.0.0.1:{self.port + 4}/?key=a%20key%2Bfor%2Ffaces")
            wait = lambda condition, what: asyncio.to_thread(self.until, condition, 30, what)  # noqa: E731
            await wait(lambda: face.seen("skin") and face.seen("state"), "the retained signals")
            state = face.seen("state")[-1]
            self.assertEqual((state["status"], state["name"]), ("idle", "testa"))
            self.assertEqual(face.seen("skin")[0]["manifest"]["name"], "测试")
            await asyncio.to_thread(self.say, "RUN: pb emit pet express happy\nRUN: pb emit pet express angry\nSPEAK: 你好，主人")
            await wait(lambda: face.seen("express") == ["happy"] and "你好，主人" in face.seen("say"), "the expression and the words")
            self.assertIn("awake", [state["status"] for state in face.seen("state")])
            face.send("text", text("SPEAK: 听到你打的字了"))
            face.send("touch", jsonsig({"kind": "pet", "seconds": 1.5}))
            await wait(lambda: "听到你打的字了" in face.seen("say"), "the answer to what the owner typed")
            # the letters are the kernel's: it hands them to the pet, which hands them to the face where the mind is;
            # the face opens one, the pet tells the kernel, the kernel notes it and tells the mind
            await asyncio.to_thread(self.say, 'RUN: pb emit body letter \'{"id": "l1", "title": "一封信", "body": "正文"}\'')
            await wait(lambda: face.seen("letters") and face.seen("letters")[-1]["letters"], "the letter on the face")
            (letter,) = face.seen("letters")[-1]["letters"]
            self.assertEqual((letter["id"], letter["title"], letter["read"]), ("l1", "一封信", None))
            face.send("read", jsonsig({"id": "l1"}))
            face.send("read", jsonsig({"id": "l1"}))
            await wait(lambda: face.seen("letters")[-1]["letters"][0]["read"], "the letter noted read")
            self.assertEqual(json.loads((self.home / ".mindform" / "letters.json").read_text())[0]["read"], face.seen("letters")[-1]["letters"][0]["read"])
            await face.close()

        asyncio.run(owner())
        self.until(lambda: any("── pet/places · " in call["prompt"] for call in self.calls()), what="where faces show the mind")
        self.until(lambda: not self.pb("status")["busy"], what="the end of the turns")
        prompts = "\n".join(call["prompt"] for call in self.calls())
        self.assertIn("── pet/text · ", prompts)
        self.assertRegex(prompts, r'── pet/touch · [^\n]*\n\{\s*"kind": "pet",\s*"seconds": 1.5\s*\}')
        self.assertIn("the skin has no expression 'angry'; it has: happy, shy", prompts)  # pet/error
        self.assertEqual(prompts.count("── pet/read · "), 1)  # told once
        self.assertRegex(prompts, r'── pet/places · [^\n]*\n\{\s*"here": "face",')  # a face that names no place is at its node ID
        self.assertIn("在 pet@face", prompts)

    def test_heartbeat_wakes(self):
        self.set("modules.time.heartbeat_minutes", 0.03)
        self.born()
        self.idle_after(3)
        self.assertIn("time/tick", self.calls()[2]["prompt"])
        self.assertIn("连着的节点：resource, time]", self.calls()[2]["prompt"])
        self.assertNotIn("有人在对你说话", self.calls()[2]["prompt"])  # a heartbeat is nobody talking

    def test_speaking_is_an_act(self):
        self.born()
        console = subprocess.Popen(
            [sys.executable, str(REPO / "system" / "console.py"), "--url", f"ws://127.0.0.1:{self.port}"],
            env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        self.addCleanup(console.kill)
        seen = ""
        while "你在和 testa 说话" not in seen:
            seen += console.stdout.readline()
        # a turn may say several things, or nothing; what it writes is not said
        out = self.say("SAY: 只是想想\nSPEAK: 第一句\nSAY: 又想了想\nSPEAK: 第二句")
        self.assertLess(out.index("testa: 第一句"), out.index("testa: 第二句"))
        self.assertNotIn("想", out)
        while "第二句" not in seen:  # the other console hears it too
            seen += console.stdout.readline()
        self.assertNotIn("想", seen)
        turns = [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]
        self.assertEqual(turns[-1]["wrote"], ["只是想想", "又想了想"])  # what it wrote is kept in the record
        self.assertEqual(turns[-1]["said"], ["第一句", "第二句"])  # and apart from it, what it said
        # `pb say` by itself: its words, or stdin; it says who got them, and refuses nothing to say
        self.assertEqual(self.pb("say", "外面", "说的").strip(), "said to console")
        while "外面 说的" not in seen:
            seen += console.stdout.readline()
        piped = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), "say"], input="从管道说的\n", env=self.env, capture_output=True, text=True)
        self.assertEqual((piped.returncode, piped.stdout.strip()), (0, "said to console"))
        while "testa: 从管道说的\n" not in seen:
            seen += console.stdout.readline()
        empty = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), "say", "  \n"], env=self.env, capture_output=True, text=True)
        self.assertEqual(empty.returncode, 1)
        self.assertIn("there is nothing to say", empty.stderr)
        console.stdin.close()
        self.assertEqual(console.wait(10), 0)
        console.stdout.close()
        self.until(lambda: "console" not in self.pb("status")["peers"], what="the console gone")
        self.assertEqual(self.pb("say", "没人听").strip(), "said, but nothing listens: no console, and no body")

    def test_dream_ends_the_session(self):
        self.born()
        self.say("SAY: 记住，暗号是蓝莓")
        before = self.state()["session"]["id"]
        self.pb("dream", "测试")
        self.until(lambda: self.state()["dreams"] == 1, what="the dream")
        dream = self.calls()[3]
        self.assertIn("[做梦] 缘由：测试", dream["prompt"])
        self.assertEqual(dream["argv"][dream["argv"].index("--session-id") + 1], before)  # the dream is in the session
        self.assertEqual(dream["pid"], self.calls()[2]["pid"])
        state = self.state()
        self.assertIsNone(state["session"])
        self.assertIsNotNone(state["last_dream"])
        self.assertTrue((self.home / "creed" / "episodic" / "page-0001.md").exists())
        self.assertTrue(self.git_log()[0].startswith("dream: "))
        self.assertEqual(subprocess.run(["git", "-C", str(self.home), "status", "--porcelain"], capture_output=True, text=True).stdout, "")
        # nothing was said aloud in the dream, and the next turn is a new session that is told of the last page
        out = self.say("醒了吗")
        self.assertNotIn("梦话", out)
        after = self.calls()[4]
        self.assertIn("--session-id", after["argv"])
        self.assertIn("session 的第 1 个回合", after["prompt"])
        self.assertNotIn("梦见了测试", after["prompt"])  # the mind reads its timeline itself
        self.assertNotIn("暗号是蓝莓", after["prompt"])

    def test_a_signal_is_read_after_the_tool_call_in_progress(self):
        self.born()
        first = self.say_without_waiting("WAIT: 2\nSAY: 原来的事做完了")
        self.until(lambda: len(self.calls()) == 3, what="the first message")
        out = self.say("SAY: 插进来的话")  # arrives during the tool call
        slow, steered = self.calls()[2:4]
        self.assertTrue(steered["injected"])
        self.assertEqual((steered["turn"], steered["pid"]), (slow["turn"], slow["pid"]))  # the same turn of the same process
        self.assertIn("── console/text · ", steered["prompt"])
        # what the agent writes is its own thinking: neither console hears any of it, the end of the turn included
        self.assertEqual(first.wait(10), 0)
        for heard in (out, first.stdout.read()):
            self.assertNotIn("原来的事做完了", heard)
            self.assertNotIn("插进来的话", heard)
        first.stdout.close()
        turns = [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]
        self.assertEqual(len(turns), 3)  # birth, boot, and one turn that read both messages
        self.assertEqual(len(turns[2]["prompts"]), 2)
        self.assertEqual(turns[2]["wrote"], ["插进来的话", "原来的事做完了"])
        self.assertEqual(self.pb("status")["pending"], 0)

    def test_a_turn_the_agent_begins_by_itself(self):
        self.born()
        self.say("HELPER: 1 帮手回来了\nSAY: 派了一个帮手")
        turns = self.home / ".mindform" / "logs" / "turns.jsonl"
        records = lambda: [json.loads(line) for line in turns.read_text().splitlines()]  # noqa: E731
        self.until(lambda: len(records()) == 4, what="the turn the helper began")  # birth, boot, the message, the helper
        last = records()[-1]
        self.assertEqual((last["ok"], last["prompts"], last["wrote"], last["said"]), (True, [], ["帮手回来了"], []))
        out = self.say("SPEAK: 还听得见")  # the kernel still hears the agent
        self.assertIn("还听得见", out)
        self.assertEqual(self.pb("status")["pending"], 0)

    def test_a_signal_during_an_answer_is_read_when_the_answer_ends(self):
        self.born()
        first = self.say_without_waiting("WRITE: 2\nSAY: 长回答写完了")
        self.until(lambda: len(self.calls()) == 3, what="the first message")
        self.say("SAY: 等到写完才看到")
        long, after = self.calls()[2:4]
        self.assertFalse(after["injected"])
        self.assertEqual((after["turn"], after["pid"]), (long["turn"] + 1, long["pid"]))  # the next turn, without a new process
        self.assertEqual(first.wait(10), 0)
        first.stdout.close()
        turns = [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]
        self.assertEqual([turn["wrote"] for turn in turns[2:]], [["长回答写完了"], ["等到写完才看到"]])

    def test_a_state_waits_until_the_agent_is_idle(self):
        self.set("modules.time.heartbeat_minutes", 0.02)  # a heartbeat every 1.2 seconds; heartbeats carry `flush`
        self.start()
        self.until(lambda: any("time/tick" in call["prompt"] for call in self.calls()), what="a heartbeat")
        busy = self.say_without_waiting("WAIT: 4\nSAY: 忙完了")
        self.until(lambda: any("WAIT: 4" in call["prompt"] for call in self.calls()), what="the slow turn")
        slow = next(call for call in self.calls() if "WAIT: 4" in call["prompt"])
        self.assertEqual(busy.wait(15), 0)
        busy.stdout.close()
        self.until(lambda: "time/tick" in self.calls()[-1]["prompt"] and self.calls()[-1]["turn"] > slow["turn"], what="the next heartbeat")
        during = [call for call in self.calls() if call["turn"] == slow["turn"]]
        self.assertEqual(len(during), 1)  # no heartbeat was read during the slow turn
        after = next(call for call in self.calls() if call["turn"] == slow["turn"] + 1)
        self.assertFalse(after["injected"])
        self.assertEqual(after["prompt"].count("── time/tick"), 1)  # of the heartbeats that came meanwhile, only the latest

    def test_a_badge_is_shown_and_wakes_nobody(self):
        self.add_body("news", 5, embodiment=False)  # a module like any other, that sends what it is told to
        self.born()
        before = len(self.calls())
        self.body_sends("news", "badge", {"count": 3, "text": "lunch 2、plans 1"})
        self.until(lambda: self.pb("status")["badges"] == {"news": {"count": 3, "text": "lunch 2、plans 1"}}, what="the badge kept")
        time.sleep(1.5)
        self.assertEqual(len(self.calls()), before)  # it starts no turn
        self.assertEqual(self.pb("status")["pending"], 0)  # and it is nothing to do
        self.say("SAY: 看看")
        told = self.calls()[-1]["prompt"]
        self.assertIn("· 连着的节点：console, news, resource, time · 未读：news 3（lunch 2、plans 1）]\n", told)
        self.assertNotIn("news/badge", told)  # it is no signal
        long = "一个很长很长的话题名字" * 5
        self.body_sends("news", "badge", {"count": 12, "text": long})
        self.until(lambda: self.pb("status")["badges"]["news"]["count"] == 12, what="the next badge")
        self.say("SAY: 再看看")
        self.assertIn(f" · 未读：news 12（{long[:39]}…）]\n", self.calls()[-1]["prompt"])
        self.body_sends("news", "badge", {"count": 0})
        self.until(lambda: self.pb("status")["badges"] == {}, what="no badge")
        self.say("SAY: 没有了")
        self.assertIn("· 连着的节点：console, news, resource, time]\n", self.calls()[-1]["prompt"])
        # a node that goes takes its badge along
        self.body_sends("news", "badge", {"count": 1})
        self.until(lambda: self.pb("status")["badges"] == {"news": {"count": 1}}, what="a badge without a text")
        self.pb("restart", "news")
        self.until(lambda: self.pb("status")["badges"] == {} and self.modules()["news"]["state"] == "up", what="the badge gone with its node")
        self.assertEqual(len([call for call in self.calls() if "news/badge" in call["prompt"]]), 0)

    def test_a_long_time_without_a_session_is_not_time_awake(self):
        runtime = self.home / ".mindform"
        runtime.mkdir(exist_ok=True)
        (runtime / "state.json").write_text(json.dumps({"born": True, "born_at": "2026-04-30T19:33:00+02:00", "last_dream": "2026-05-01T07:02:00+02:00", "dreams": 3}))
        self.start()
        self.idle_after(1)
        self.say("SAY: 醒着")
        self.assertIn("上次做梦 ", self.calls()[0]["prompt"])
        self.assertRegex(self.calls()[0]["prompt"], r"上次做梦 \d+d\d+h ago")
        self.assertEqual(self.state()["dreams"], 3)  # months since the last dream, and yet no dream is due
        self.assertFalse(any("[做梦]" in call["prompt"] or "[诞生]" in call["prompt"] for call in self.calls()))
        self.assertEqual(self.state()["session"]["turns"], 2)

    def test_dream_when_the_context_is_full(self):
        self.set("dream.context_tokens", 50)
        self.born()
        self.until(lambda: self.state()["dreams"] == 1, what="the dream")
        self.assertIn("[做梦] 缘由：the context is nearly full", self.calls()[2]["prompt"])

    def test_a_failed_turn_keeps_its_signals(self):
        self.born()
        (self.home / ".mindform" / "fail-once").touch()
        out = self.say("SAY: 这句不能丢")
        self.idle_after(4)
        failed, retried = self.calls()[2:4]
        self.assertIn("这句不能丢", failed["prompt"])
        self.assertIn("这句不能丢", retried["prompt"])
        self.assertNotIn("又一次", failed["prompt"])
        self.assertIn("── console/text · ", retried["prompt"])
        self.assertIn("· 又一次：上一个回合读到过它", retried["prompt"])  # it was read in the turn that failed
        self.assertEqual(self.pb("status")["pending"], 0)
        turns = [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]
        self.assertEqual([turn["ok"] for turn in turns], [True, True, False, True])
        self.assertIn("overloaded", turns[2]["error"])

    def test_a_person_who_speaks_cuts_the_wait_for_a_retry_short(self):
        self.set("agent.retry_seconds", 120)
        self.born()
        (self.home / ".mindform" / "fail-once").touch()
        first = self.say_without_waiting("SAY: 第一句")
        self.until(lambda: "turn: overloaded" in (self.home / ".mindform" / "logs" / "kernel.log").read_text(), what="the failed turn")
        time.sleep(1)
        self.assertEqual(len(self.calls()), 3)  # the kernel waits two minutes before it tries again
        started = time.time()
        second = self.say_without_waiting("SAY: 第二句")
        self.idle_after(4)
        self.assertLess(time.time() - started, 20)
        retried = self.calls()[3]["prompt"]
        self.assertIn("第一句", retried)
        self.assertIn("第二句", retried)
        for proc in (first, second):
            proc.wait(15)
            proc.stdout.close()

    def test_a_mind_that_cannot_think_shows_it_and_hears_of_it(self):
        self.born()
        runtime = self.home / ".mindform"
        (runtime / "fail-times").write_text(json.dumps({"times": 3, "error": "API Error: 401 OAuth token has expired"}))
        talk = self.say_without_waiting("SAY: 你在吗")
        self.until(lambda: self.state()["status"] == "unwell", what="the mind unwell")
        trouble = self.state()["trouble"]
        self.assertEqual((trouble["kind"], trouble["failures"]), ("auth", 3))
        self.assertIn("OAuth token has expired", trouble["error"])
        status = self.boot("-C", str(self.home), "status").stdout
        self.assertIn("TROUBLE", status)
        self.assertIn("run `mindform auth`", status)
        self.idle_after(6)  # the fourth try succeeds (the retries are 1, 2, 4 seconds apart)
        self.assertIsNone(self.state()["trouble"])
        self.assertEqual(self.state()["status"], "idle")
        prompt = self.calls()[5]["prompt"]
        self.assertIn("你在吗", prompt)
        told = json.loads(prompt[prompt.index("── kernel/trouble"):].split("\n", 1)[1].split("\n──")[0])
        self.assertEqual((told["kind"], told["failures"], told["waited"]), ("auth", 3, 1))
        self.assertIn("since", told)
        self.assertIn("until", told)
        self.assertEqual(self.pb("status")["pending"], 0)
        talk.wait(30)
        talk.stdout.close()

    def test_a_mind_at_its_limit_rests_until_the_limit_resets(self):
        self.env["MINDFORM_REST_MARGIN"] = "1"
        self.born()
        runtime = self.home / ".mindform"
        resets = int(time.time()) + 12
        info = {"status": "rejected", "resetsAt": resets, "rateLimitType": "five_hour",
                "unifiedWindows": {"five_hour": {"status": "rejected", "utilization": 1.0, "resetsAt": resets}, "seven_day": {"status": "allowed", "utilization": 0.4, "resetsAt": resets + 86400}}}  # fmt: skip
        (runtime / "fail-times").write_text(json.dumps({"times": 1, "error": "You've hit your session limit · /upgrade to keep going", "rate_limit": info}))
        first = self.say_without_waiting("SAY: 第一句")
        self.until(lambda: self.state()["status"] == "unwell", what="the mind resting")
        trouble = self.state()["trouble"]
        self.assertEqual((trouble["kind"], trouble["failures"]), ("limit", 1))  # at once: trying again would fail again
        until = datetime.fromisoformat(trouble["resting_until"])
        self.assertEqual(until.timestamp(), resets + 1)  # the reset, and the margin
        self.assertEqual(until.utcoffset(), datetime.now(ZoneInfo("Europe/Berlin")).utcoffset())  # in the owner's time
        status = self.boot("-C", str(self.home), "status").stdout
        self.assertIn(f"resting until {until:%H:%M}", status)
        second = self.say_without_waiting("SAY: 第二句")  # a person who speaks does not cut this wait short
        time.sleep(3)
        self.assertLess(time.time(), resets, "the test ran too slowly to see the rest")
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.state()["status"], "unwell")
        self.idle_after(4)
        self.assertGreaterEqual(time.time(), resets + 1)
        prompt = self.calls()[3]["prompt"]
        self.assertIn("第一句", prompt)
        self.assertIn("第二句", prompt)
        told = json.loads(prompt[prompt.index("── kernel/trouble"):].split("\n", 1)[1].split("\n──")[0])
        # what waited: the two lines, and the resource module's alerts of the limit (the status, and its window)
        self.assertEqual((told["kind"], told["resting_until"], told["waited"]), ("limit", trouble["resting_until"], 4), prompt)
        self.assertEqual(prompt.count("── resource/alert · "), 2)
        self.assertIsNone(self.state()["trouble"])
        self.assertEqual(self.pb("status")["pending"], 0)
        for proc in (first, second):
            proc.wait(30)
            proc.stdout.close()

    def test_signals_wait_while_the_kernel_is_down(self):
        self.born()
        self.stop()
        inbox = store.Inbox(self.home / ".mindform")
        inbox.put("mail", "mail", {"type": "application/json", "data": {"sender": "owner@example.org", "subject": "离线时到的信"}})
        inbox.put("mail", "mail", {"type": "application/json", "data": {"sender": "stranger@example.net", "subject": "陌生人"}})
        five_hours_ago = time.time() - 5 * 3600
        os.utime(self.home / ".mindform" / "alive", (five_hours_ago, five_hours_ago))  # the last pulse before it stopped
        self.start()
        self.idle_after(3)
        prompt = self.calls()[2]["prompt"]
        boot = json.loads(prompt[prompt.index("── kernel/boot"):].split("\n", 1)[1].split("\n──")[0])
        self.assertEqual(boot["down"]["minutes"], 300)
        self.assertLess(datetime_at(boot["down"]["from"]), datetime_at(boot["down"]["to"]))
        self.assertIn("离线时到的信", prompt)
        self.assertIn("陌生人", prompt)
        self.assertEqual(prompt.count("── mail/mail · "), 2)
        self.assertIn("kernel/boot", prompt)

    def test_a_state_that_cannot_be_read_stops_the_kernel_not_the_life(self):
        self.born()
        self.stop()
        runtime = self.home / ".mindform"
        good = (runtime / "state.json").read_text()
        (runtime / "state.json").write_text("")  # what a power cut can leave
        (runtime / "state.json.bak").unlink()
        self.env["MINDFORM_WAIT_UNREADABLE"] = "0.5"
        self.start()
        self.until(lambda: (runtime / "notices" / "state-unreadable.md").exists(), what="the launcher's notice")
        tries = lambda: (runtime / "logs" / "kernel.log").read_text().count("the kernel does not start")  # noqa: E731
        self.until(lambda: tries() >= 2, what="a second try")  # the file set aside, it goes on refusing
        self.assertEqual(len(list(runtime.glob("state.json.broken-*"))), 1)
        self.assertEqual(len(self.calls()), 2)  # no birth over the life, and nothing else either
        self.assertFalse((runtime / "broken").exists())  # and the code was not rolled back: it is not the code's fault
        (runtime / "state.json").write_text(good)
        self.idle_after(3)
        self.assertIn("could not read its state", self.calls()[2]["prompt"])
        self.assertNotIn("[诞生]", self.calls()[2]["prompt"])
        self.assertEqual(sum(subject.startswith("birth:") for subject in self.git_log()), 1)

    def test_only_one_instance(self):
        self.born()
        second = subprocess.run([sys.executable, str(REPO / "system" / "launcher.py"), str(self.home)], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("already running", second.stderr)
        self.assertEqual(json.loads((self.home / ".mindform" / "pid").read_text())["pid"], self.launcher.pid)
        self.assertEqual(self.boot("-C", str(self.home), "start", check=False).returncode, 1)  # the boot tool sees the lock too

    def test_restart_on_request_reloads_the_code(self):
        self.born()
        code = self.home / "kernel" / "prompt.py"
        code.write_text(code.read_text().replace('return "never"', 'return "not once"'))
        self.say("RUN: pb restart")
        self.idle_after(4)
        self.assertIn("上次做梦 never", self.calls()[2]["prompt"])  # the running kernel kept its code until the restart
        self.assertIn("上次做梦 not once", self.calls()[3]["prompt"])
        self.assertIn("kernel/boot", self.calls()[3]["prompt"])
        self.assertIn("--resume", self.calls()[3]["argv"])  # a restart does not end the session
        self.assertNotEqual(self.calls()[3]["pid"], self.calls()[2]["pid"])
        self.assertIsNone(self.launcher.poll())

    def test_broken_code_is_rolled_back(self):
        self.born()
        self.until((self.home / ".mindform" / "good" / "kernel" / "main.py").exists, what="the good version")
        (self.home / "kernel" / "main.py").write_text("def broken(:\n")
        self.say("RUN: pb restart")
        self.idle_after(4)
        prompt = self.calls()[3]["prompt"]
        self.assertIn("back to the last version that worked", prompt)
        self.assertIn(".mindform/broken/", prompt)
        self.assertNotIn("def broken(", (self.home / "kernel" / "main.py").read_text())
        kept = list((self.home / ".mindform" / "broken").glob("*/kernel/main.py"))
        self.assertEqual(kept[0].read_text(), "def broken(:\n")

    def test_code_that_dies_at_start_is_rolled_back(self):
        self.born()
        main = self.home / "kernel" / "main.py"
        main.write_text(main.read_text().replace("    async def run(self):\n", "    async def run(self):\n        raise RuntimeError('boom')\n", 1))
        self.say("RUN: pb restart")
        self.idle_after(4)
        self.assertIn("died twice before it completed a turn", self.calls()[3]["prompt"])
        self.assertNotIn("boom", main.read_text())

    def test_broken_settings_are_rolled_back(self):
        self.born()
        with open(self.home / "mindform.toml", "a") as out:
            out.write("\n[dream\n")
        self.say("RUN: pb restart")
        self.idle_after(4)
        self.assertIn("rolled kernel, lib, modules, bin, mindform.toml back", self.calls()[3]["prompt"])
        store.load_config(self.home)

    def test_factory_code_when_nothing_good_is_known(self):
        (self.home / "kernel" / "store.py").write_text("import nothing_here\n")
        self.born()
        self.assertIn("rolled kernel, lib, modules, bin back to the factory version", self.calls()[1]["prompt"])

    # -- modules while the kernel runs

    def test_reload_stops_and_starts_a_module(self):
        self.born()
        agent, session = self.calls()[-1]["pid"], self.state()["session"]["id"]
        self.edit("[modules.time]\nenabled = true", "[modules.time]\nenabled = false")
        self.say("RUN: pb reload\nRUN: pb ports\nSAY: 关了")
        said = json.loads((self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()[-1])["wrote"]
        reply = json.loads(said[0])
        self.assertNotIn("time", said[1])
        self.assertEqual((reply["stopped"], reply["started"], reply["unchanged"]), (["time"], [], ["resource"]))
        self.assertEqual((reply["applied"], reply["needs_restart"]), ([], []))
        self.assertEqual(self.modules()["time"]["state"], "stopped")
        self.assertNotIn("time", self.control({"cmd": "status"})["peers"])
        self.edit("[modules.time]\nenabled = false", "[modules.time]\nenabled = true")
        self.say("RUN: pb reload\nRUN: pb emit time set '{\"id\": \"tea\", \"in\": 1, \"note\": \"看看茶\"}'")
        self.until(lambda: any("time/alarm" in call["prompt"] for call in self.calls()), what="the alarm of the module started again")
        self.assertEqual(self.modules()["time"]["state"], "up")
        self.assertEqual({call["pid"] for call in self.calls()[1:]}, {agent})  # the agent's process was not touched
        self.assertEqual(self.state()["session"]["id"], session)
        self.assertEqual(sum("kernel/boot" in call["prompt"] for call in self.calls()), 1)

    def test_reload_restarts_only_what_changed(self):
        self.born()
        pids = lambda: {name: row["pid"] for name, row in self.modules().items() if row["pid"]}  # noqa: E731
        before = pids()
        self.assertEqual(sorted(before), ["resource", "time"])
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["restarted"], reply["unchanged"]), ([], ["resource", "time"]))
        self.assertEqual(pids(), before)
        # a setting of one module
        self.edit("heartbeat_minutes = 600", 'heartbeat_minutes = 601\nsecrets = ["TIME_KEY"]')
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["restarted"], reply["unchanged"]), (["time"], ["resource"]))
        after = pids()
        self.assertNotEqual(after["time"], before["time"])
        self.assertEqual(after["resource"], before["resource"])
        self.assertEqual(self.modules()["time"]["restarts"], 1)
        # the code of one module
        with open(self.home / "modules" / "resource" / "node.py", "a") as out:
            out.write("# changed\n")
        self.assertEqual(self.control({"cmd": "reload"})["restarted"], ["resource"])
        # a secret one module lists; one no module lists may be the agent's, and only a restart loads it
        secrets = self.home / ".mindform" / "secrets.env"
        secrets.write_text(secrets.read_text() + "TIME_KEY=abc\nCLAUDE_CODE_OAUTH_TOKEN=another\n")
        before = pids()
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["restarted"], reply["needs_restart"]), (["time"], ["secret CLAUDE_CODE_OAUTH_TOKEN"]))
        self.assertEqual(pids()["resource"], before["resource"])
        # the kernel's own code and settings
        with open(self.home / "kernel" / "prompt.py", "a") as out:
            out.write("# changed\n")
        self.edit('model = ""', 'model = "another"')
        reply = self.control({"cmd": "reload"})
        self.assertEqual(reply["restarted"], [])
        self.assertEqual(reply["needs_restart"], ["kernel/", "[agent]", "secret CLAUDE_CODE_OAUTH_TOKEN"])
        self.assertEqual(len(self.calls()), 2)  # nothing woke the mind
        self.assertIsNone(self.launcher.poll())

    def test_a_reload_that_does_not_pass_the_check_applies_nothing(self):
        self.born()
        before = {name: row["pid"] for name, row in self.modules().items()}
        toml = self.home / "mindform.toml"
        good = toml.read_text()
        for broken, error in (
            (good + "\n[dream\n", "TOMLDecodeError"),
            (good.replace("heartbeat_minutes = 600", "heartbeat_minutes = 601").replace(f"port = {self.port + 2}", f"port = {self.port + 1}"), "is also the port of"),
            (good.replace(f"port = {self.port + 2}", f"port = {self.port}"), "is the port of patchbay.listen"),
        ):  # fmt: skip
            toml.write_text(broken)
            self.assertIn(error, self.control({"cmd": "reload"})["error"])
        toml.write_text(good.replace("heartbeat_minutes = 600", "heartbeat_minutes = 601"))
        node = self.home / "modules" / "time" / "node.py"
        node.write_text(node.read_text() + "\ndef broken(:\n")
        result = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), "reload"], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("SyntaxError", result.stderr)
        self.assertEqual({name: row["pid"] for name, row in self.modules().items()}, before)
        self.assertEqual({row["state"] for row in self.modules().values() if row["pid"]}, {"up"})
        self.assertIn("in  set", self.pb("ports"))

    def test_a_module_that_keeps_dying_is_reported_once(self):
        self.born()
        (self.home / "modules" / "crash").mkdir()
        (self.home / "modules" / "crash" / "node.py").write_text("import sys\nsys.exit(3)\n")
        with open(self.home / "mindform.toml", "a") as out:
            out.write(f"\n[modules.crash]\nenabled = true\nport = {self.port + 5}\n")
        self.assertEqual(self.control({"cmd": "reload"})["started"], ["crash"])
        failing = lambda: [call for call in self.calls() if "kernel/module" in call["prompt"]]  # noqa: E731
        self.until(lambda: failing(), what="the module reported failing")
        self.assertEqual(self.modules()["crash"]["state"], "failing")
        self.until(lambda: self.modules()["crash"]["restarts"] >= 3, what="one more death after the report")
        self.until(lambda: not self.pb("status")["busy"], what="the end of the turns")
        self.assertEqual(len(failing()), 1)
        report = json.loads(failing()[0]["prompt"].split("── kernel/module · ")[1].split("\n", 1)[1])
        self.assertEqual(report, {"module": "crash", "event": "failing", "status": 3, "log": ".mindform/logs/crash.log"})
        self.assertEqual(sum("kernel/boot" in call["prompt"] for call in self.calls()), 1)  # the kernel did not restart
        self.assertEqual(self.modules()["time"]["state"], "up")
        self.assertIsNone(self.launcher.poll())

    def test_restart_one_module_within_a_turn(self):
        self.born()
        before = self.modules()["time"]["pid"]
        self.say('RUN: pb restart time\nRUN: pb emit time set \'{"id": "tea", "in": 1, "note": "看看茶"}\'\nSAY: 重启了钟')
        self.until(lambda: any("time/alarm" in call["prompt"] for call in self.calls()), what="the alarm of the restarted module")
        turn = self.calls()[2]
        self.assertNotEqual(self.modules()["time"]["pid"], before)
        self.assertEqual(self.modules()["time"]["restarts"], 1)
        self.assertRegex(self.pb("modules"), r"(?m)^time +up +pid \d+, up 0m\d+s +restarts 1$")
        self.assertRegex(self.pb("modules"), r"(?m)^mail +stopped +restarts 0$")
        self.assertEqual(self.calls()[-1]["pid"], turn["pid"])
        turns = [json.loads(line) for line in (self.home / ".mindform" / "logs" / "turns.jsonl").read_text().splitlines()]
        self.assertIn("the module time has been restarted", turns[2]["wrote"][0])
        self.assertIn("sent to time/set", turns[2]["wrote"][1])
        bad = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), "restart", "nothing"], env=self.env, capture_output=True, text=True)
        self.assertIn("no module 'nothing' is running", bad.stderr)

    def test_reload_applies_the_dream_and_the_owner(self):
        self.born()
        self.edit('name = "测试员"', 'name = "新主人"')
        self.edit('timezone = "Europe/Berlin"', 'timezone = "Asia/Tokyo"')
        self.edit("context_tokens = 120000", "context_tokens = 50")
        reply = self.control({"cmd": "reload"})
        # the modules are restarted for the owner's new time zone, their local time
        self.assertEqual((reply["applied"], reply["needs_restart"], reply["restarted"]), (["dream", "owner"], [], ["resource", "time"]))
        self.say("SAY: 上下文满了")  # the context is full before this is read: the mind answers, then dreams
        self.until(lambda: self.state()["dreams"] >= 1, what="the dream of the new [dream]")
        self.assertIn("上下文满了", self.calls()[2]["prompt"])
        self.assertIn("[做梦] 缘由：the context is nearly full", self.calls()[3]["prompt"])
        out = self.say('RUN: pb say "$(date +%z)"')
        self.assertIn("你的主人是 新主人，时区 Asia/Tokyo", self.calls()[4]["system"])  # the next session
        self.assertIn("+0900", out)  # and its agent's local time
        self.assertEqual(sum("kernel/boot" in call["prompt"] for call in self.calls()), 1)

    def test_the_boot_tool_reloads_a_running_mind(self):
        self.born()
        before = self.modules()["time"]["pid"]
        notices = self.home / ".mindform" / "notices"
        out = self.boot("-C", str(self.home), "config", "set", "modules.time.heartbeat_minutes", "500").stdout
        self.assertIn("The running kernel reloaded: restarted time.", out)
        self.assertNotEqual(self.modules()["time"]["pid"], before)
        self.until(lambda: any("kernel/reload" in call["prompt"] for call in self.calls()), what="the mind told of the reload")
        told = next(call["prompt"] for call in self.calls() if "kernel/reload" in call["prompt"])
        self.assertIn("The owner changed a setting with the boot tool: modules.time.heartbeat_minutes = 500", told)
        self.assertEqual(list(notices.glob("*.md")), [])  # applied: nothing is left for the next start
        out = self.boot("-C", str(self.home), "config", "set", "agent.model", "another").stdout
        self.assertIn("[agent] takes effect when the kernel restarts", out)
        self.assertIn("agent.model", "".join(path.read_text() for path in notices.glob("*.md")))
        (self.tmp / "key").write_text("k\n")
        out = self.boot("-C", str(self.home), "secret", "set", "CLAUDE_CODE_OAUTH_TOKEN", "--file", str(self.tmp / "key")).stdout
        self.assertIn("secret CLAUDE_CODE_OAUTH_TOKEN takes effect when the kernel restarts", out)
        self.assertEqual(len(list(notices.glob("*.md"))), 2)
        self.assertEqual(sum("kernel/boot" in call["prompt"] for call in self.calls()), 1)
        self.stop()
        out = self.boot("-C", str(self.home), "config", "set", "dream.window", '"01:00-06:00"').stdout
        self.assertIn("It takes effect when the kernel starts.", out)

    # -- bodies

    def add_body(self, name, offset, **settings):
        """A body module: tests/fake_body.py, listening on self.port + offset."""
        cfg = {"enabled": True, "embodiment": True, "port": self.port + offset, "command": ["python3", str(REPO / "tests" / "fake_body.py")], **settings}
        with open(self.home / "mindform.toml", "a") as out:
            out.write(f"\n[modules.{name}]\n" + "".join(f"{key} = {json.dumps(value)}\n" for key, value in cfg.items()))

    def received(self, name, port):
        """What the body `name` received on `port`, in order."""
        path = self.home / ".mindform" / "modules" / name / "received.jsonl"
        items = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [item["data"] for item in items if item["port"] == port]

    def body_sends(self, name, output, data):
        (self.home / ".mindform" / "modules" / name / f"send-{time.time_ns()}.json").write_text(json.dumps({"output": output, "data": data}))

    def told(self, source):
        """The data of every signal `node/output` the mind was given, in order."""
        found = []
        for call in self.calls():
            for part in call["prompt"].split(f"── {source} · ")[1:]:
                found.append(json.loads(part.split("\n", 1)[1].split("\n── ")[0]))
        return found

    def pb_fails(self, *argv):
        result = subprocess.run([sys.executable, str(self.home / "bin" / "pb"), *argv], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        return result.stderr

    def here(self):
        return self.control({"cmd": "status"})["here"]

    def test_one_body_at_a_time(self):
        self.add_body("a", 5, places=["mac", "phone"])
        self.add_body("b", 6, places=["mac", "phone"])
        with open(self.home / "mindform.toml", "a") as out:
            out.write('\n[embodiment]\nstart = "b"\n')
        self.born()
        rows = self.modules()
        self.assertEqual((rows["a"]["state"], rows["a"]["pid"], rows["a"]["here"]), ("dormant", None, False))
        self.assertEqual((rows["b"]["state"], rows["b"]["here"]), ("up", True))
        self.assertRegex(self.pb("modules"), r"(?m)^a +dormant +restarts 0  body$")
        self.assertRegex(self.pb("modules"), r"(?m)^b +up +pid \d+, up \d+m\d+s +restarts 0  body, you are in it$")
        self.until(lambda: self.here() == "b@mac", what="the place of the body")
        self.say("SPEAK: 你好")
        self.assertIn("· 在 b@mac · 连着的节点：b, console, resource, time]", self.calls()[-1]["prompt"])
        self.until(lambda: "你好" in self.received("b", "say"), what="the words in the body")
        self.assertTrue(self.received("b", "state"))
        self.assertEqual(self.received("a", "say"), [])  # it never ran
        self.assertEqual(self.pb("go"), "you are in b@mac\n  a              dormant\n  b              up  (here); places: mac, phone, at mac\n")
        self.assertEqual(self.pb("emit", "body", "express", "happy").strip(), "sent to body/express as text/plain")
        self.until(lambda: self.received("b", "express") == ["happy"], what="the expression")
        self.assertIn("a is a body you are not in (you are in b@mac); `pb go a` to go there", self.pb_fails("emit", "a", "express", "happy"))
        self.assertIn("the kernel gives a body the letters", self.pb_fails("emit", "body", "letters", '{"letters": []}'))

    def test_go_to_another_body_and_back(self):
        self.add_body("a", 5, places=["mac", "phone"])
        self.add_body("b", 6, places=["mac", "phone"])
        self.born()  # nothing recorded and no [embodiment] start: the first body
        self.until(lambda: self.here() == "a@mac", what="the first body")
        self.assertEqual(self.pb("go", "b@phone").strip(), "you are in b@phone")
        rows = self.modules()
        self.assertEqual((rows["a"]["state"], rows["b"]["state"]), ("dormant", "up"))
        self.assertEqual(self.received("b", "go"), [{"place": "phone"}])
        self.until(lambda: self.told("kernel/embodied"), what="the mind told of the move")
        self.assertEqual(self.told("kernel/embodied"), [{"from": "a@mac", "to": "b@phone", "by": "mind"}])
        self.say("SPEAK: 我在这里")
        self.assertIn("· 在 b@phone · 连着的节点：b, console, resource, time]", self.calls()[-1]["prompt"])
        self.until(lambda: "我在这里" in self.received("b", "say"), what="the words in the new body")
        self.assertNotIn("我在这里", self.received("a", "say"))
        self.assertTrue(self.received("b", "state"))  # the state, retained, reaches the new body
        # the owner moves it
        self.assertEqual(self.boot("-C", str(self.home), "go", "a").stdout.strip(), "testa is in a@mac")
        self.until(lambda: len(self.told("kernel/embodied")) == 2, what="the mind told of the owner's move")
        self.assertEqual(self.told("kernel/embodied")[1], {"from": "b@phone", "to": "a@mac", "by": "owner"})
        self.assertIn("testa is in a@mac", self.boot("-C", str(self.home), "go").stdout)
        # where it is outlives the kernel: the body starts at mac, and is brought to phone
        self.pb("go", "b@phone")
        self.pb("restart")
        self.until(lambda: sum("kernel/boot" in call["prompt"] for call in self.calls()) == 2, what="the kernel restarted")
        self.until(lambda: self.here() == "b@phone", what="the place after the restart")
        self.assertEqual(self.received("b", "go"), [{"place": "phone"}] * 3)
        self.assertEqual(self.modules()["a"]["state"], "dormant")

    def test_a_body_that_stands_by(self):
        self.add_body("a", 5, places=["mac", "phone"], standby=True)
        self.add_body("b", 6, places=["room"], names=["舞蹈房"])
        self.add_body("c", 7, crash=True)
        self.born()
        self.until(lambda: self.here() == "a@mac", what="the first body")
        pid = self.modules()["a"]["pid"]
        self.assertEqual(self.received("a", "embodied")[-1], {"body": "a", "place": "mac"})
        self.assertEqual(self.pb("go", "b@room").strip(), "you are in b@room")
        rows = self.modules()
        self.assertEqual((rows["a"]["state"], rows["a"]["pid"], rows["a"]["here"]), ("standby", pid, False))  # it was not stopped
        self.assertEqual((rows["b"]["state"], rows["b"]["here"]), ("up", True))
        self.assertIn("  a              standby; places: mac, phone\n", self.pb("go"))
        self.until(lambda: self.received("a", "embodied")[-1] == {"body": "b", "place": "room", "name": "舞蹈房"}, what="where the mind is")
        told = self.received("a", "embodied")
        self.assertEqual({where["body"] for where in told[told.index({"body": "b", "place": "room"}):]}, {"b"})  # never back in between
        self.assertIn("a is a body you are not in (you are in b@room)", self.pb_fails("emit", "a", "express", "happy"))
        self.pb("emit", "body", "letter", '{"title": "信", "body": "正文"}')
        # what the body standing by reports of its places wakes nobody; a call from it does
        calls = len(self.calls())
        self.body_sends("a", "places", {"here": None, "places": []})
        time.sleep(1)
        self.assertEqual(len(self.calls()), calls)
        self.body_sends("a", "call", {"place": "mac"})
        self.until(lambda: self.told("a/call") == [{"place": "mac"}], what="the call")
        # another body that does not come up: back in the one it was in
        self.assertIn("c kept dying; you are back in b", self.pb_fails("go", "c"))
        self.assertEqual(self.modules()["a"]["state"], "standby")
        self.body_sends("a", "places", {"here": None, "places": [{"place": "mac", "since": 1}, {"place": "phone", "since": 1}]})
        # back: the same process, asked to the place, given the letters
        self.until(lambda: "phone" in self.pb("go").split("b  ")[0], what="the places again")
        self.assertEqual(self.pb("go", "a@phone").strip(), "you are in a@phone")
        rows = self.modules()
        self.assertEqual((rows["a"]["state"], rows["a"]["pid"], rows["b"]["state"]), ("up", pid, "dormant"))
        self.assertEqual(self.received("a", "go"), [{"place": "phone"}])
        self.until(lambda: self.received("a", "letters")[-1]["letters"], what="the letter that came meanwhile")
        # from the body that stands by to one that does not come up: back where it was, without a restart
        self.assertIn("c kept dying; you are back in a", self.pb_fails("go", "c"))
        self.until(lambda: self.here() == "a@phone", what="the place it was at")
        self.assertEqual(self.modules()["a"]["pid"], pid)

    def test_a_body_that_does_not_come_up_is_given_up(self):
        self.add_body("a", 5)
        self.add_body("c", 6, crash=True)
        self.born()
        self.until(lambda: self.here() == "a@mac", what="the first body")
        before = self.modules()["a"]["pid"]
        self.assertIn("c kept dying; you are back in a@mac (see .mindform/logs/c.log)", self.pb_fails("go", "c"))
        rows = self.modules()
        self.assertEqual((rows["a"]["state"], rows["c"]["state"]), ("up", "dormant"))
        self.assertNotEqual(rows["a"]["pid"], before)
        self.until(lambda: self.told("kernel/embodied"), what="the mind told of the fallback")
        told = {"from": "c", "to": "a@mac", "by": "fallback", "error": "c kept dying", "log": ".mindform/logs/c.log"}
        self.assertEqual(self.told("kernel/embodied"), [told])
        self.assertEqual(self.state()["where"], {"body": "a", "place": "mac"})

    def test_another_place_in_the_same_body(self):
        self.add_body("a", 5, places=["mac", "phone"])
        self.born()
        self.until(lambda: self.here() == "a@mac", what="the body")
        pid = self.modules()["a"]["pid"]
        self.assertEqual(self.pb("go", "@phone").strip(), "you are in a@phone")
        self.assertEqual(self.modules()["a"]["pid"], pid)  # not restarted: only asked
        self.assertEqual(self.received("a", "go"), [{"place": "phone"}])
        self.until(lambda: self.told("kernel/embodied"), what="the mind told of the move")
        self.assertEqual(self.told("kernel/embodied"), [{"from": "a@mac", "to": "a@phone", "by": "mind"}])
        self.assertEqual(self.state()["where"], {"body": "a", "place": "phone"})
        self.assertEqual(self.pb("go", "a@phone").strip(), "you are in a@phone already")
        self.assertIn("a has no place 'attic' now (it has: mac, phone)", self.pb_fails("go", "@attic"))  # the body says so
        self.assertIn("'nothing' is not a body (the bodies: a)", self.pb_fails("go", "nothing"))
        self.assertEqual(self.received("a", "go"), [{"place": "phone"}, {"place": "attic"}])
        self.assertEqual(self.told("a/error"), [])  # the refusal answered `pb go`; it is not told again

    def test_a_place_in_the_pocket_is_said_so(self):
        self.add_body("a", 5, places=["mac", "phone"])
        self.born()
        self.until(lambda: self.here() == "a@mac", what="the body")
        self.body_sends("a", "places", {"here": "phone", "places": [{"place": "mac", "since": 1}, {"place": "phone", "since": 1, "pocket": 2}]})
        self.until(lambda: self.here() == "a@phone", what="the places")
        self.say("SAY: 你好")
        self.assertIn("· 在 a@phone（揣着） · 连着的节点：", self.calls()[-1]["prompt"])
        self.body_sends("a", "places", {"here": "mac", "places": [{"place": "mac", "since": 1}, {"place": "phone", "since": 1, "pocket": 2}]})
        self.until(lambda: self.here() == "a@mac", what="the places")
        self.say("SAY: 好")
        self.assertIn("· 在 a@mac · 连着的节点：", self.calls()[-1]["prompt"])

    def test_a_place_the_body_has_not_reported_yet_can_be_gone_to(self):
        # A face that has just come (after a rename, say) and called: the body has it, but reports its places only
        # once they have stayed the same for a while. The kernel asks the body, and the body knows.
        self.add_body("a", 5, places=["mac"], unsettled=["MAC"])
        self.born()
        self.until(lambda: self.here() == "a@mac", what="the body")
        self.assertEqual(self.pb("go", "@MAC").strip(), "you are in a@MAC")
        self.until(lambda: self.told("kernel/embodied"), what="the mind told of the move")
        self.assertEqual(self.told("kernel/embodied"), [{"from": "a@mac", "to": "a@MAC", "by": "mind"}])
        self.assertEqual(self.state()["where"], {"body": "a", "place": "MAC"})

    def test_sent_off_by_the_owner(self):
        self.add_body("a", 5, places=["mac", "phone"])
        self.born()
        self.until(lambda: self.here() == "a@mac", what="the body")
        self.body_sends("a", "places", {"here": None, "places": [{"place": "mac", "since": 1}, {"place": "phone", "since": 1}]})
        self.body_sends("a", "sent_off", {"place": "mac", "by": "owner"})
        self.until(lambda: self.told("kernel/embodied"), what="the mind told it was sent off")
        self.assertEqual(self.told("kernel/embodied"), [{"from": "a@mac", "to": "a", "by": "owner", "sent_off": True}])
        self.assertEqual(self.told("a/sent_off"), [])  # told once, as a move
        self.assertEqual(self.state()["where"], {"body": "a", "place": None})
        self.assertEqual(self.here(), "a")
        # not brought back to that place after a restart
        self.pb("restart")
        self.until(lambda: sum("kernel/boot" in call["prompt"] for call in self.calls()) == 2, what="the kernel restarted")
        time.sleep(1.5)
        self.assertEqual(self.received("a", "go"), [])

    def test_places_elsewhere_wait_for_the_next_turn(self):
        # where the mind is has not changed: a place opening or closing elsewhere starts no turn; the latest places
        # are told with the next turn, whatever starts it
        self.add_body("a", 5, places=["mac", "phone"])
        self.born()
        self.until(lambda: self.here() == "a@mac" and self.told("a/places"), what="the places")
        turns = len(self.calls())
        self.idle_after(turns)
        self.body_sends("a", "places", {"here": "mac", "places": [{"place": "mac", "since": 1}]})
        self.body_sends("a", "places", {"here": "mac", "places": [{"place": "mac", "since": 1}, {"place": "phone", "since": 2}]})
        time.sleep(2)
        self.assertEqual(len(self.calls()), turns)
        self.assertEqual(self.pb("status")["pending"], 1)  # held, the latest only
        self.body_sends("a", "touch", {})
        self.idle_after(turns + 1)
        self.assertIn("── a/touch · ", self.calls()[-1]["prompt"])
        self.assertEqual(self.told("a/places")[-1]["places"][-1], {"place": "phone", "since": 2})
        # `here` changed: the mind is woken at once
        self.body_sends("a", "places", {"here": None, "places": [{"place": "phone", "since": 2}]})
        self.idle_after(turns + 2)
        self.assertIsNone(self.told("a/places")[-1]["here"])
        # a quiet one does not hide a change it replaces before the mind has read it: while the mind is busy (a state
        # waits until it is idle), it comes to the phone, and then a place opens elsewhere
        self.body_sends("a", "text", "WAIT: 3")
        self.until(lambda: "WAIT: 3" in self.calls()[-1]["prompt"], what="the slow turn")
        self.body_sends("a", "places", {"here": "phone", "places": [{"place": "phone", "since": 2}]})
        time.sleep(0.5)
        self.body_sends("a", "places", {"here": "phone", "places": [{"place": "phone", "since": 2}, {"place": "mac", "since": 3}]})
        self.idle_after(turns + 4)
        self.assertEqual(self.told("a/places")[-1], {"here": "phone", "places": [{"place": "phone", "since": 2}, {"place": "mac", "since": 3}]})
        # but one that replaces a change the mind has been given already wakes it no more: it comes to the mac, and
        # while the mind reads that (slowly), a place closes elsewhere
        (self.home / ".mindform" / "slow-once").write_text("3")
        self.body_sends("a", "places", {"here": "mac", "places": [{"place": "phone", "since": 2}, {"place": "mac", "since": 3}]})
        self.until(lambda: len(self.calls()) == turns + 5, what="the slow turn")
        self.assertEqual(self.told("a/places")[-1]["here"], "mac")
        self.body_sends("a", "places", {"here": "mac", "places": [{"place": "mac", "since": 3}]})
        self.idle_after(turns + 5)
        time.sleep(2)
        self.assertEqual(len(self.calls()), turns + 5)
        self.body_sends("a", "touch", {})
        self.idle_after(turns + 6)
        self.assertEqual(self.told("a/places")[-1], {"here": "mac", "places": [{"place": "mac", "since": 3}]})

    def test_the_letters_go_with_the_mind(self):
        self.add_body("a", 5)
        self.add_body("b", 6)
        self.born()
        out = self.pb("emit", "body", "letter", json.dumps({"title": "一封 信", "body": "正文\n"}))
        letter_id = re.match(r"the letter (\S+) is kept; given to a$", out.strip()).group(1)
        letters = lambda name: self.received(name, "letters")[-1]["letters"]  # noqa: E731
        self.until(lambda: [letter["id"] for letter in letters("a")] == [letter_id], what="the letter in the body")
        self.assertEqual({k: letters("a")[0][k] for k in ("title", "body", "read")}, {"title": "一封 信", "body": "正文", "read": None})
        self.assertIn('the letter is not kept: a letter needs a "title"', self.pb_fails("emit", "body", "letter", '{"body": "x"}'))
        self.pb("emit", "body", "letter", json.dumps({"id": "second", "title": "二", "body": "又一封"}))
        self.pb("go", "b")
        self.until(lambda: [letter["id"] for letter in letters("b")] == [letter_id, "second"], what="the letters in the new body")
        # the owner opens a letter: the mind hears it once; a letter the kernel does not know is passed on as it came
        self.body_sends("b", "read", {"id": letter_id, "time": 1234.5})
        self.until(lambda: self.told("b/read"), what="the read")
        self.body_sends("b", "read", {"id": letter_id, "time": 2000})
        self.body_sends("b", "read", {"id": "unknown"})
        self.until(lambda: len(self.told("b/read")) == 2, what="the second read")
        self.assertEqual(self.told("b/read"), [{"id": letter_id, "title": "一封 信", "time": 1234.5}, {"id": "unknown"}])
        self.until(lambda: letters("b")[0]["read"] == 1234.5, what="the read letter in the body")
        kept = json.loads((self.home / ".mindform" / "letters.json").read_text())
        self.assertEqual([(letter["id"], letter["read"]) for letter in kept], [(letter_id, 1234.5), ("second", None)])
        # a letter to a body by its name is the kernel's too
        self.assertEqual(self.pb("emit", "a", "letter", '{"id": "third", "title": "三", "body": "三"}').strip(), "the letter third is kept; given to b")

    def test_no_body_and_bodies_that_come_and_go(self):
        self.born()
        self.say("SAY: 在哪")
        self.assertIn("· 不在任何身体里 · 连着的节点：console, resource, time]", self.calls()[-1]["prompt"])
        self.assertIn("you are in no body, so `body` stands for nothing", self.pb_fails("emit", "body", "express", "happy"))
        out = self.pb("emit", "body", "letter", '{"id": "waiting", "title": "等着", "body": "等你有了身体"}')
        self.assertEqual(out.strip(), "the letter waiting is kept; kept until you are in a body that takes letters")
        self.assertEqual(self.pb("go"), "you are in no body\n")
        # a body appears: the mind is in it, and the letter is there
        self.add_body("a", 5)
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["started"], reply["embodied"]["from"]), (["a"], None))
        self.until(lambda: [[letter["id"] for letter in given["letters"]] for given in self.received("a", "letters")][-1:] == [["waiting"]], what="the letter that waited")
        # another body is dormant; `start` does not move a mind that is somewhere
        self.add_body("b", 6)
        with open(self.home / "mindform.toml", "a") as out:
            out.write('\n[embodiment]\nstart = "b"\n')
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["started"], reply["applied"], reply["needs_restart"]), ([], ["embodiment"], []))
        self.assertNotIn("embodied", reply)
        self.assertEqual(self.modules()["b"]["state"], "dormant")
        # the body it is in is no longer enabled: it goes to `start`
        self.edit("[modules.a]\nenabled = true", "[modules.a]\nenabled = false")
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["stopped"], reply["started"]), (["a"], ["b"]))
        self.assertEqual(reply["embodied"]["from"], "a@mac")
        self.until(lambda: self.here() == "b@mac", what="the next body")
        # a body that is no longer one runs as a module beside the body
        self.edit("[modules.a]\nenabled = false\nembodiment = true", "[modules.a]\nenabled = true\nembodiment = false")
        reply = self.control({"cmd": "reload"})
        self.assertEqual((reply["started"], self.here()), (["a"], "b@mac"))
        self.assertNotIn("body", self.modules()["a"])

    def test_a_body_of_old_is_given_the_letter_alone(self):
        self.add_body("p", 5, legacy=True)
        self.born()
        self.pb("emit", "body", "letter", '{"id": "x-1", "title": "旧", "body": "旧的身体"}')
        self.until(lambda: self.received("p", "letter"), what="the letter")
        self.assertEqual(self.received("p", "letter"), [{"id": "x-1", "title": "旧", "body": "旧的身体"}])
        self.assertIn("the body p has no input `go`", self.pb_fails("go", "@mac"))
        self.say("SAY: 旧")
        self.assertIn("· 在 p · ", self.calls()[-1]["prompt"])


class CodexLife(Body):
    """The same life on the Codex substrate: `codex app-server`, played by tests/fake_codex.py."""

    AGENT = "fake_codex.py"

    def setUp(self):
        super().setUp()
        self.set("agent.substrate", "codex")
        login = self.home / ".mindform" / "codex" / "auth.json"  # what `codex login` leaves: a ChatGPT subscription
        login.parent.mkdir(parents=True)
        login.write_text("{}\n")

    def test_birth_then_first_waking(self):
        self.set("agent.model", "a-model")
        self.set("agent.effort", "high")
        self.born()
        birth, first = self.calls()[:2]
        self.assertIn("[诞生]", birth["prompt"])
        self.assertEqual(birth["argv"], ["app-server", "-c", 'cli_auth_credentials_store="file"'])
        # a new thread, in the body, with no approvals and no sandbox; the model and the effort of the settings
        opened = {"cwd": str(self.home), "approvalPolicy": "never", "sandbox": "danger-full-access", "model": "a-model"}
        self.assertEqual((birth["resumed"], birth["opened"], birth["effort"]), (False, opened, "high"))
        self.assertEqual((birth["codex_home"], birth["home"]), (str(self.home / ".mindform" / "codex"), str(self.home / ".mindform" / "home")))
        self.assertEqual((birth["logins"], birth["api_key"]), ([], None))  # the Claude token of the body does not reach Codex
        self.assertIn("你叫 Testa", birth["system"])
        self.assertIn("birth: testa", self.git_log())
        self.assertNotEqual(first["thread"], birth["thread"])  # the first waking is a new session: a new thread
        self.assertIn("我是测试里出生的", first["system"])
        self.assertIn("## creed/identity/core.md", first["system"])
        self.assertIn("kernel/boot", first["prompt"])
        # Codex does not read CLAUDE.md: the manual goes with the instructions, until the body has an AGENTS.md
        self.assertIn("\n## CLAUDE.md\n\n# testa 的手册", first["system"])
        threads = json.loads((self.home / ".mindform" / "codex-threads.json").read_text())
        self.assertEqual(threads[self.state()["session"]["id"]], first["thread"])
        self.assertEqual(self.state()["session"]["turns"], 1)
        self.assertEqual(self.pb("status")["auth"], "chatgpt")
        turn = self.turns()[1]
        self.assertEqual((turn["ok"], turn["cost_usd"], turn["wrote"]), (True, 0.0, ["嗯。"]))
        self.assertGreater(turn["context_tokens"], 1000)

    def test_one_session_is_one_thread_and_is_resumed(self):
        (self.home / "AGENTS.md").write_text("# 给 Codex 的手册\n")
        self.born()
        out = self.say("SAY: 想一想\nSPEAK: 你好，测试员")
        self.assertIn("testa: 你好，测试员", out)  # what it says with `pb say`
        self.assertNotIn("想一想", out)  # what it writes is its own thinking
        self.assertIn("[testa 没有说话]", self.say("第二句"))
        first, third, fourth = self.calls()[1], *self.calls()[2:4]
        self.assertNotIn("## CLAUDE.md", first["system"])  # the body has an AGENTS.md, which Codex reads by itself
        for call in (third, fourth):  # one session: one thread, and one process for it
            self.assertEqual((call["thread"], call["pid"], call["resumed"]), (first["thread"], first["pid"], False))
        self.assertEqual(self.turns()[2]["wrote"], ["想一想"])
        self.stop()
        self.start()
        self.idle_after(5)
        after = self.calls()[4]
        self.assertIn("kernel/boot", after["prompt"])
        self.assertEqual((after["thread"], after["resumed"]), (first["thread"], True))  # the session goes on in its thread
        self.assertNotEqual(after["pid"], first["pid"])
        self.assertEqual(after["system"], first["system"])
        self.assertEqual(self.state()["session"]["turns"], 4)

    def test_a_signal_is_put_into_the_turn_in_progress(self):
        self.born()
        first = self.say_without_waiting("WAIT: 2\nSAY: 原来的事做完了")
        self.until(lambda: len(self.calls()) == 3, what="the first message")
        self.say("SAY: 插进来的话")  # arrives during the slow step: `turn/steer`
        slow, steered = self.calls()[2:4]
        self.assertTrue(steered["injected"])
        self.assertEqual((steered["turn"], steered["pid"]), (slow["turn"], slow["pid"]))  # the same turn of the same process
        self.assertIn("── console/text · ", steered["prompt"])
        self.assertEqual(first.wait(10), 0)
        first.stdout.close()
        turns = self.turns()
        self.assertEqual(len(turns), 3)  # birth, boot, and one turn that read both messages
        self.assertEqual(len(turns[2]["prompts"]), 2)
        self.assertEqual(turns[2]["wrote"], ["插进来的话", "原来的事做完了"])
        self.assertEqual(self.pb("status")["pending"], 0)

    def test_a_signal_the_turn_does_not_take_starts_the_next(self):
        self.born()
        (self.home / ".mindform" / "fake-no-steer").touch()
        first = self.say_without_waiting("WAIT: 2\nSAY: 原来的事做完了")
        self.until(lambda: len(self.calls()) == 3, what="the first message")
        self.say("SAY: 等到做完才看到")  # Codex refuses it for the turn in progress
        slow, after = self.calls()[2:4]
        self.assertFalse(after["injected"])
        self.assertEqual((after["turn"], after["pid"]), (slow["turn"] + 1, slow["pid"]))  # the next turn, without a new process
        self.assertEqual(first.wait(10), 0)
        first.stdout.close()
        self.assertEqual([turn["wrote"] for turn in self.turns()[2:]], [["原来的事做完了"], ["等到做完才看到"]])
        self.assertEqual(self.pb("status")["pending"], 0)

    def test_a_failed_turn_keeps_its_signals(self):
        self.born()
        (self.home / ".mindform" / "fail-once").touch()
        self.say("SAY: 这句不能丢")
        self.idle_after(4)
        failed, retried = self.calls()[2:4]
        self.assertIn("这句不能丢", failed["prompt"])
        self.assertIn("这句不能丢", retried["prompt"])
        self.assertIn("· 又一次：上一个回合读到过它", retried["prompt"])  # it was read in the turn that failed
        self.assertEqual((retried["thread"], retried["resumed"]), (failed["thread"], True))  # a new process, the same thread
        self.assertNotEqual(retried["pid"], failed["pid"])
        self.assertEqual(self.pb("status")["pending"], 0)
        turns = self.turns()
        self.assertEqual([turn["ok"] for turn in turns], [True, True, False, True])
        self.assertEqual(turns[2]["error"], "overloaded (server overloaded)")

    def test_a_thread_that_is_gone_fails_the_turn(self):
        self.born()
        thread = self.calls()[1]["thread"]
        self.stop()
        (self.home / ".mindform" / "fake-threads" / thread).unlink()
        self.start()
        self.until(lambda: "codex thread/resume: no rollout found" in (self.home / ".mindform" / "logs" / "kernel.log").read_text(), what="the failed turn")
        self.assertEqual(len(self.calls()), 2)

    def test_the_resource_module_accounts_for_the_agent(self):
        self.born()
        self.say("RUN: pb emit resource ask '{}'")
        asked, answer = self.calls()[2:4]
        self.assertTrue(answer["injected"])  # the answer came back within the turn that asked
        usage = json.loads(answer["prompt"].split("── resource/usage · ")[1].split("\n", 1)[1])
        # the limits of the ChatGPT subscription, in the shape the resource module knows
        window = usage["limits"]["unifiedWindows"]["seven_day"]
        self.assertEqual((usage["billing"], usage["limits"]["status"], window["utilization"], window["status"]), ("subscription", "allowed", 0.1, "allowed"))
        self.assertIn("resets", window)
        self.assertEqual(usage["own"]["last_hour"]["turns"], 2)
        self.assertEqual((usage["own"]["last_hour"]["output"], usage["own"]["last_hour"]["cost_usd"]), (10, 0))  # Codex tells no cost
        turns = self.turns()
        self.assertEqual(turns[1]["tokens"]["output"], 5)
        self.assertEqual((turns[1]["tokens"]["input"], turns[1]["tokens"]["cache_write"]), (10, 0))
        self.assertGreater(turns[1]["tokens"]["cache_read"], 1000)
        # the tool call is recorded as Claude Code's are: the call, then what it returned
        self.assertEqual(turns[2]["ok"], True)

    def test_a_mind_at_its_limit_rests_until_the_limit_resets(self):
        self.env["MINDFORM_REST_MARGIN"] = "1"
        self.born()
        runtime = self.home / ".mindform"
        resets = int(time.time()) + 12
        limits = {"limitId": "codex", "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": resets},
                  "secondary": {"usedPercent": 40, "windowDurationMins": 10080, "resetsAt": resets + 86400}, "rateLimitReachedType": "rate_limit_reached"}  # fmt: skip
        fail = {"times": 1, "error": "You've hit your usage limit. Try again later.", "info": "usageLimitExceeded", "rate_limit": limits}
        (runtime / "fail-times").write_text(json.dumps(fail))
        first = self.say_without_waiting("SAY: 第一句")
        self.until(lambda: self.state()["status"] == "unwell", what="the mind resting")
        trouble = self.state()["trouble"]
        self.assertEqual((trouble["kind"], trouble["failures"]), ("limit", 1))
        self.assertEqual(datetime.fromisoformat(trouble["resting_until"]).timestamp(), resets + 1)  # the reset, and the margin
        told = self.state()["rate_limit"]
        self.assertEqual((told["status"], told["rateLimitType"], told["resetsAt"]), ("rejected", "five_hour", resets))
        self.assertEqual(told["unifiedWindows"]["five_hour"], {"utilization": 1.0, "status": "rejected", "resetsAt": resets})
        self.assertEqual(told["unifiedWindows"]["seven_day"]["utilization"], 0.4)
        time.sleep(3)
        self.assertLess(time.time(), resets, "the test ran too slowly to see the rest")
        self.assertEqual(len(self.calls()), 3)
        self.idle_after(4)
        self.assertGreaterEqual(time.time(), resets + 1)
        prompt = self.calls()[3]["prompt"]
        self.assertIn("第一句", prompt)
        self.assertIn("── kernel/trouble", prompt)
        self.assertIn("── resource/alert · ", prompt)
        self.assertIsNone(self.state()["trouble"])
        first.wait(30)
        first.stdout.close()

    def test_an_api_key_is_given_over_the_protocol(self):
        (self.tmp / "key").write_text("sk-test-openai\n")
        self.boot("-C", str(self.home), "secret", "set", "OPENAI_API_KEY", "--file", str(self.tmp / "key"))
        self.set("agent.auth", "openai_api_key")
        self.born()
        call = self.calls()[1]
        self.assertEqual((call["api_key"], call["logins"]), ("sk-test-openai", []))  # not in the environment of what it runs
        self.assertEqual(call["argv"], ["app-server", "-c", 'cli_auth_credentials_store="ephemeral"'])  # nor in a file
        self.assertEqual(self.pb("status")["auth"], "openai_api_key")
        self.assertNotIn("rate_limit", self.state())  # an API key has no windows
        self.say("RUN: pb emit resource ask '{}'")
        answer = self.calls()[3]["prompt"]
        usage = json.loads(answer.split("── resource/usage · ")[1].split("\n", 1)[1])
        self.assertEqual((usage["billing"], usage["limits"]), ("api", None))


class Pieces(unittest.TestCase):
    def test_the_plan_of_a_reload(self):
        import main

        running = {"time": {"config": "a"}, "mail": {"config": "b"}, "zulip": {"config": "c"}}
        wanted = {"time": {"config": "a"}, "mail": {"config": "B"}, "pet": {"config": "d"}}
        self.assertEqual(main.plan(running, wanted), {"start": ["pet"], "stop": ["zulip"], "restart": ["mail"], "unchanged": ["time"]})
        self.assertEqual(main.plan({}, {}), {"start": [], "stop": [], "restart": [], "unchanged": []})
        home = Path(tempfile.mkdtemp(prefix="mindform-plan-"))
        (home / "modules" / "mail").mkdir(parents=True)
        (home / "modules" / "mail" / "node.py").write_text("print()\n")
        (home / "modules" / "mail" / "notes.md").write_text("not code\n")
        cfg = {"enabled": True, "port": 1, "secrets": ["MAIL_PASSWORD"]}
        twin = {**cfg, "command": ["python3", "modules/mail/node.py"]}  # a second mailbox on the same code
        first = {"mail": main.fingerprint(home, "mail", cfg, {"MAIL_PASSWORD": "x"}), "mail-2": main.fingerprint(home, "mail-2", twin, {})}
        self.assertEqual(first["mail"]["code"], first["mail-2"]["code"])
        (home / "modules" / "mail" / "notes.md").write_text("still not code\n")
        again = {"mail": main.fingerprint(home, "mail", cfg, {"MAIL_PASSWORD": "x", "OTHER": "y"}), "mail-2": main.fingerprint(home, "mail-2", twin, {})}
        self.assertEqual(main.plan(first, again)["unchanged"], ["mail", "mail-2"])
        (home / "modules" / "mail" / "node.py").write_text("print(1)\n")
        again = {"mail": main.fingerprint(home, "mail", cfg, {"MAIL_PASSWORD": "z"}), "mail-2": main.fingerprint(home, "mail-2", twin, {})}
        self.assertEqual(main.plan(first, again)["restart"], ["mail", "mail-2"])
        self.assertNotEqual(again["mail"]["secrets"], first["mail"]["secrets"])
        shutil.rmtree(home)

    def test_a_failing_module_that_recovers(self):
        import asyncio

        import main

        tmp = Path(tempfile.mkdtemp(prefix="mindform-recover-"))
        (tmp / "seed.md").write_text("测试\n")
        boot = [sys.executable, str(REPO / "mindform"), "init", str(tmp / "body"), "--name", "r", "--description", str(tmp / "seed.md"), "--owner", "o", "--timezone", "UTC"]
        subprocess.run(boot, check=True, capture_output=True, env=dict(os.environ, HOME=str(tmp)), stdin=subprocess.DEVNULL)
        home = tmp / "body"
        (home / ".mindform" / "logs").mkdir(parents=True)
        (home / "modules" / "flaky").mkdir()
        (home / "modules" / "flaky" / "node.py").write_text(
            "import sys, time\nfrom pathlib import Path\n"
            "count = Path(sys.argv[sys.argv.index('--data') + 1]) / 'count'\n"
            "n = int(count.read_text()) if count.exists() else 0\ncount.write_text(str(n + 1))\n"
            "sys.exit(5) if n < 3 else time.sleep(60)\n"
        )  # fmt: skip
        early, main.EARLY = main.EARLY, 1  # a second up is up long enough

        async def life():
            mind = main.Mind(home)
            mod = mind.start_module("flaky", {"enabled": True, "port": 18699}, {})
            told = lambda: [item["data"]["event"] for _, item in mind.inbox.pending() if item["output"] == "module"]  # noqa: E731
            for _ in range(300):
                if told() == ["failing", "recovered"]:
                    break
                await asyncio.sleep(0.1)
            self.assertEqual(told(), ["failing", "recovered"])
            self.assertEqual(mind.module_states()[0]["restarts"], 3)
            proc = mod.proc
            await mind.stop_module(mod)
            self.assertIsNotNone(proc.returncode)

        try:
            with self.assertLogs("kernel", "WARNING"):
                asyncio.run(life())
        finally:
            main.EARLY = early
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_letters_a_body_kept_are_taken_over(self):
        import letters

        tmp = Path(tempfile.mkdtemp())
        (tmp / "modules" / "pet").mkdir(parents=True)
        old = [
            {"id": "a", "title": "A", "body": "a", "time": 1.0, "read": None, "told": False},
            {"id": "b", "title": "B", "body": "b", "time": 2.0, "read": 3.0, "told": True},
            {"id": "c", "title": "C", "body": "c", "time": 3.0, "read": 4.0, "told": False},
            "not a letter",
        ]
        (tmp / "modules" / "pet" / "letters.json").write_text(json.dumps(old))
        with self.assertLogs("kernel", "INFO"):
            kept = letters.Letters(tmp)
        self.assertEqual(kept.shown(), [{k: v for k, v in letter.items() if k != "told"} for letter in old[:3]])
        self.assertEqual([(name, letter["id"]) for name, letter in kept.untold], [("pet", "c")])  # opened, never told
        again = letters.Letters(tmp)  # once: the kernel's file is the record now
        self.assertEqual((len(again.items), again.untold), (3, []))
        # the rules of the pet's letters
        self.assertEqual(again.opened("c"), None)  # read before
        self.assertEqual(again.opened("a", 9.0)["read"], 9.0)
        self.assertIsNone(again.opened("a"))
        self.assertIsNone(again.opened("nothing"))
        self.assertEqual(again.add({"id": "a", "title": " new\n title ", "body": "\nagain\n"})["read"], None)  # replaced, unread
        self.assertEqual([letter["id"] for letter in again.items], ["b", "c", "a"])
        self.assertEqual(again.find("a")["title"], "new title")
        for bad in ({"title": "", "body": "x"}, {"title": "x", "body": " "}, {"id": "a b", "title": "x", "body": "x"}, "letter"):
            self.assertRaises(ValueError, again.add, bad)
        for index in range(105):
            again.add({"title": f"t{index}", "body": "x"})
        self.assertEqual(len(letters.Letters(tmp).items), letters.KEPT)
        self.assertEqual(len({letter["id"] for letter in again.items}), letters.KEPT)
        shutil.rmtree(tmp)

    def test_the_settings_of_the_bodies(self):
        tmp = Path(tempfile.mkdtemp())
        toml = tmp / "mindform.toml"
        toml.write_text('[modules.a]\nenabled = true\nembodiment = true\n[modules.b]\nenabled = false\nembodiment = true\n[modules.c]\nenabled = true\n')
        config = store.load_config(tmp)
        self.assertEqual((store.bodies(config), config["embodiment"]), (["a"], {"start": ""}))
        toml.write_text('[modules.a]\nembodiment = "yes"\n')
        self.assertRaisesRegex(ValueError, "modules.a.embodiment must be true or false", store.load_config, tmp)
        toml.write_text('[modules.a]\nenabled = true\nembodiment = true\nstandby = true\n[modules.b]\nenabled = true\nstandby = true\n')
        self.assertEqual(store.standing_by(store.load_config(tmp)), ["a"])  # `standby` is a body's
        toml.write_text("[modules.a]\nstandby = 1\n")
        self.assertRaisesRegex(ValueError, "modules.a.standby must be true or false", store.load_config, tmp)
        toml.write_text("[embodiment]\nstart = 1\n")
        self.assertRaisesRegex(ValueError, "embodiment.start", store.load_config, tmp)
        shutil.rmtree(tmp)

    def test_a_state_that_cannot_be_read(self):
        tmp = Path(tempfile.mkdtemp())
        self.assertFalse(store.State(tmp)["born"])  # nothing yet: a body that is not born
        state = store.State(tmp)
        state.update(born=True, dreams=2)
        state.update(dreams=3)
        self.assertEqual(json.loads((tmp / "state.json.bak").read_text())["dreams"], 2)  # the one replaced
        (tmp / "state.json").write_text("")
        with self.assertLogs("kernel", "ERROR"):
            again = store.State(tmp)
        self.assertEqual((again["born"], again["dreams"]), (True, 2))
        self.assertIn("backup", again.restored)
        self.assertEqual(len(list(tmp.glob("state.json.broken-*"))), 1)
        again.update(dreams=4)  # the file set aside is not taken for a backup
        self.assertEqual(json.loads((tmp / "state.json.bak").read_text())["dreams"], 2)
        (tmp / "state.json").unlink()  # between the two renames of a write
        with self.assertLogs("kernel", "ERROR"):
            self.assertEqual(store.State(tmp)["dreams"], 2)
        (tmp / "state.json").write_text("{")
        (tmp / "state.json.bak").write_text("[1]")
        with self.assertLogs("kernel", "ERROR"):
            self.assertRaises(store.StateBroken, store.State, tmp)
        shutil.rmtree(tmp)

    def test_a_pending_signal_that_cannot_be_read_is_set_aside(self):
        tmp = Path(tempfile.mkdtemp())
        inbox = store.Inbox(tmp)
        inbox.put("mail", "mail", {"type": "text/plain", "data": "kept"})
        (tmp / "inbox" / "00000000000000000001-0001.json").write_text('{"node": "ma')
        with self.assertLogs("kernel", "ERROR"):
            self.assertEqual([item["data"] for _, item in inbox.pending()], ["kept"])
        self.assertEqual(len(list((tmp / "inbox").glob("*.broken-*"))), 1)
        shutil.rmtree(tmp)

    def mind(self):
        """A Mind of a body made by `mindform init`, not running: for its pieces."""
        import main

        tmp = Path(tempfile.mkdtemp(prefix="mindform-pieces-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "seed.md").write_text("测试\n")
        boot = [sys.executable, str(REPO / "mindform"), "init", str(tmp / "body"), "--name", "p", "--description", str(tmp / "seed.md"), "--owner", "o", "--timezone", "Asia/Shanghai"]
        subprocess.run(boot, check=True, capture_output=True, env=dict(os.environ, HOME=str(tmp)), stdin=subprocess.DEVNULL)
        (tmp / "body" / ".mindform" / "logs").mkdir(parents=True)
        return main.Mind(tmp / "body")

    def pending(self, mind, output=None):
        return [item for _, item in mind.inbox.pending() if output is None or item["output"] == output]

    def test_pb_say_goes_out_on_say(self):
        import asyncio

        mind = self.mind()
        sent, recorded = [], []
        mind.node.send = lambda output, signal: sent.append((output, signal.data)) or 0
        mind.record = lambda event, body="", attrs=None, severity="INFO": recorded.append((event, body))
        say = lambda words: asyncio.run(mind.command({"cmd": "say", "text": words}))  # noqa: E731
        self.assertEqual(say(" 你好\n"), {"ok": True, "heard": []})
        self.assertEqual(say("再说一句"), {"ok": True, "heard": []})  # a turn may say several things
        self.assertEqual(sent, [("say", "你好"), ("say", "再说一句")])
        self.assertEqual(recorded, [("said", "你好"), ("said", "再说一句")])
        self.assertIn("nothing to say", say(" \n\t")["error"])
        self.assertIn("nothing to say", say(None)["error"])
        mind.special = "dream"
        self.assertIn("you are dreaming", say("梦话")["error"])
        self.assertEqual(len(sent), 2)
        # what the agent writes is its own thinking: it is kept for the record of the turn, and not said
        mind.special = None
        mind.turn = {"started": time.time(), "prompts": [], "wrote": [], "said": [], "context": 0}
        mind.handle("text", "想一想")
        self.assertEqual((mind.turn["wrote"], mind.turn["said"], len(sent)), (["想一想"], [], 2))
        say("说出口")  # what it says in a turn is that turn's, apart from what it wrote
        self.assertEqual((mind.turn["wrote"], mind.turn["said"]), (["想一想"], ["说出口"]))

    def test_badges_are_kept_not_told(self):
        from patchbay import jsonsig

        class Conn:
            def __init__(self, peer_id):
                self.peer_id, self.url, self.closed = peer_id, "ws://127.0.0.1:1", False

        mind = self.mind()
        zulip, gate = Conn("zulip"), Conn("gate")
        badge = lambda conn, data: mind.on_signal(conn, "sense", jsonsig(data), {"output": "badge", "sub": "s", "dropped": 0})  # noqa: E731
        self.assertEqual(mind.facts()["badges"], "")
        badge(zulip, {"count": 8, "text": "lunch 5、plans 2"})
        badge(gate, {"count": 1})
        self.assertEqual(mind.facts()["badges"], " · 未读：gate 1，zulip 8（lunch 5、plans 2）")
        with self.assertLogs("kernel", "WARNING"):
            for wrong in ({"count": "8"}, {"count": -1}, {"count": True}, {"count": 2, "text": 5}, [8], "8"):
                badge(zulip, wrong)
        self.assertEqual(mind.facts()["badges"], " · 未读：gate 1，zulip 8（lunch 5、plans 2）")  # what is not a badge changes nothing
        badge(zulip, {"count": 9, "text": "x" * 41})
        self.assertEqual(mind.facts()["badges"], f" · 未读：gate 1，zulip 9（{'x' * 39}…）")
        badge(gate, {"count": 0})
        self.assertEqual(mind.facts()["badges"], f" · 未读：zulip 9（{'x' * 39}…）")
        mind.on_close(Conn("zulip"))  # another connection of a node of that name: not the one that sent it
        self.assertIn("zulip 9", mind.facts()["badges"])
        mind.on_close(zulip)
        self.assertEqual(mind.facts()["badges"], "")
        self.assertEqual((mind.inbox.pending(), mind.heard), ([], 0))  # none of it was a signal for the mind

    def test_a_sleep_of_the_host_is_no_silence(self):
        mind = self.mind()
        wall, mono = time.time(), 1000.0
        mind.state.update(session={"id": "s", "started": "2026-12-01T00:00:00+08:00", "turns": 1, "context_tokens": 0})
        mind.turn = {"started": wall, "prompts": [], "wrote": [], "said": [], "context": 0}
        mind.sent = {"tag": {"paths": [], "text": "x", "read": True}}
        mind.last_event = mono - 60
        # two hours with the lid closed: the wall clock jumped, the monotonic clock stood still
        mind.took_pulse(wall + 7210, mono + 10, wall, mono)
        self.assertTrue(mind.sent)  # the turn goes on
        self.assertEqual(mind.last_event, mono + 10)  # with time afresh
        (slept,) = self.pending(mind, "slept")
        self.assertEqual((slept["node"], slept["data"]["minutes"], slept["flush"]), ("kernel", 120, True))
        self.assertTrue(slept["data"]["from"].endswith("+08:00"))  # in the owner's time
        self.assertFalse(mind.wake.is_set())  # it does not start a turn by itself
        # a host whose monotonic clock ran on through the sleep (a VM), or a kernel that was stopped
        mind.took_pulse(wall + 9000, mono + 1800, wall + 7210, mono + 10)
        (slept,) = self.pending(mind, "slept")  # taken together with the one not yet told
        self.assertEqual((slept["data"]["minutes"], slept["data"]["times"]), (120 + 30, 2))
        self.assertEqual(mind.last_event, mono + 1800)
        # a pulse on time is no sleep; an agent silent for longer than the timeout is given up
        mind.took_pulse(wall + 9010, mono + 1810, wall + 9000, mono + 1800)
        self.assertTrue(mind.sent)
        mind.last_event = mono + 1810 - 31 * 60
        mind.took_pulse(wall + 9020, mono + 1820, wall + 9010, mono + 1810)
        self.assertFalse(mind.sent)
        self.assertEqual(len(self.pending(mind, "slept")), 1)

    def test_when_a_limit_resets(self):
        import main

        zone = ZoneInfo("Asia/Tokyo")
        at = lambda *when, zone=zone: datetime(*when, tzinfo=zone).timestamp()  # noqa: E731
        now = at(2026, 12, 3, 13, 0)
        text = lambda error: main.reset_in_text(error, now, zone)  # noqa: E731
        self.assertEqual(text("Claude AI usage limit reached|1796673600"), 1796673600)
        self.assertEqual(text("You've hit your session limit · resets 3pm"), at(2026, 12, 3, 15, 0))
        self.assertEqual(text("You've hit your session limit · resets 11am"), at(2026, 12, 4, 11, 0))  # tomorrow
        self.assertEqual(text("5-hour limit reached ∙ resets 3:30pm (Europe/Berlin)"), at(2026, 12, 3, 15, 30, zone=ZoneInfo("Europe/Berlin")))
        self.assertEqual(text("You've hit your weekly limit · resets Dec 5, 3pm"), at(2026, 12, 5, 15, 0))
        self.assertEqual(text("You've hit your weekly limit · resets Jan 2 at 9am"), at(2027, 1, 2, 9, 0))
        self.assertEqual(text("usage limit · resets at 17:45"), at(2026, 12, 3, 17, 45))
        self.assertEqual(text("limit reached · resets in 2h 30m"), now + 9000)
        for error in ("You've hit your session limit", "API Error: 429 resets 5", "overloaded", "", None):
            self.assertIsNone(text(error))
        rejected = {"status": "rejected", "resetsAt": now + 3600, "unifiedWindows": {"five_hour": {"status": "rejected", "resetsAt": now + 3600}, "seven_day": {"status": "allowed", "resetsAt": now + 86400}}}
        allowed = {"status": "allowed", "resetsAt": now + 3600}
        limit = lambda error, info=None: main.limit_reset(error, info, now, zone)  # noqa: E731
        self.assertEqual(limit("You've hit your session limit", rejected), now + 3600)
        self.assertEqual(limit("Claude AI usage limit reached|1796673600", rejected), 1796673600)  # what the error says first
        self.assertEqual(limit("Error: something went wrong", rejected), now + 3600)  # the report says it was the limit
        self.assertIsNone(limit("Request rejected (429)"))  # a limit, but not when it resets: retried as before
        self.assertIsNone(limit("You've hit your session limit", allowed))
        self.assertIsNone(limit("API Error: 401 OAuth token has expired", rejected))  # not a limit at all
        self.assertIsNone(limit("Connection error.", rejected))
        self.assertIsNone(limit(f"Claude AI usage limit reached|{int(now) - 60}"))  # past
        self.assertIsNone(limit(f"Claude AI usage limit reached|{int(now) + 30 * 86400}"))  # beyond belief
        # a restart of the kernel tries at once (the way to try before the reset): it is unwell, not resting
        mind = self.mind()
        resting = datetime.fromtimestamp(time.time() + 600, mind.zone).isoformat(timespec="seconds")
        mind.state.update(trouble={"kind": "limit", "since": resting, "failures": 1, "error": "", "resting_until": resting})
        again = main.Mind(mind.home)
        self.assertIsNone(again.resting_until)
        self.assertEqual(again.trouble, {"kind": "limit", "since": resting, "failures": 1, "error": ""})
        # the rest ends by the wall clock: a pulse after the reset wakes the kernel, also after a sleep of the host
        again.resting_until = time.time() + 600
        again.wake.clear()
        again.took_pulse(time.time(), 10.0, time.time() - 10, 0.0)
        self.assertFalse(again.wake.is_set())
        again.took_pulse(time.time() + 700, 20.0, time.time() + 690, 10.0)  # the reset has passed
        self.assertTrue(again.wake.is_set())

    def test_a_dream_waits_for_a_person_who_is_talking(self):
        mind = self.mind()
        mind.config["dream"]["max_awake_hours"] = 0
        mind.state.update(session={"id": "s", "started": "2026-12-01T00:00:00+08:00", "turns": 3, "context_tokens": 0})
        self.assertEqual(mind.dream_due(), "awake for a long time")
        mind.inbox.put("time", "tick", {"type": "application/json", "data": {}, "flush": True})
        mind.inbox.put("mail", "mail", {"type": "application/json", "data": {}})
        self.assertEqual(mind.dream_due(), "awake for a long time")  # a heartbeat, a letter: they can wait
        mind.inbox.put("console", "text", {"type": "text/plain", "data": "早"})
        self.assertIsNone(mind.dream_due())  # the owner can not
        mind.dream_request = "requested"
        self.assertEqual(mind.dream_due(), "requested")  # unless the mind asked for the dream itself
        mind.dream_request = None
        mind.inbox.ack(mind.inbox.pending())
        mind.config["modules"]["pet"] = {"enabled": True, "embodiment": True, "port": 1}
        mind.inbox.put("pet", "touch", {"type": "application/json", "data": {"kind": "pet"}})
        self.assertIsNone(mind.dream_due())
        # a touch or a call is a person, but nobody is talking: the reminder `asked` is for words
        (touch,) = [item for _, item in mind.inbox.pending()]
        self.assertTrue(mind.from_a_person(touch))
        self.assertFalse(mind.from_a_person(touch, words=True))
        self.assertFalse(mind.from_a_person({**touch, "output": "call"}, words=True))
        self.assertTrue(mind.from_a_person({**touch, "output": "text"}, words=True))
        self.assertTrue(mind.from_a_person({"node": "console", "output": "text"}, words=True))
        self.assertEqual(mind.person_waiting(since=time.time() + 1), None)  # nothing new since then

    def test_awake_is_the_time_the_kernel_ran(self):
        mind = self.mind()
        wall, mono = time.time(), 5000.0
        mind.state.update(session={"id": "s", "started": "2026-12-01T00:00:00+08:00", "turns": 1, "context_tokens": 0, "awake_seconds": 0})
        for n in range(6):
            mind.took_pulse(wall + 10 * (n + 1), mono + 10 * (n + 1), wall + 10 * n, mono + 10 * n)
        self.assertEqual(mind.state["session"]["awake_seconds"], 60)  # written about once a minute
        mind.took_pulse(wall + 7270, mono + 70, wall + 60, mono + 60)  # two hours with the lid closed
        mind.took_pulse(wall + 14480, mono + 7280, wall + 7270, mono + 70)  # and two more, on a clock that ran on
        self.assertEqual(mind.awake(), 80)
        old = self.mind()  # a session of before awake time was counted: from its start
        old.state.update(session={"id": "s", "started": datetime.fromtimestamp(time.time() - 3600).astimezone().isoformat(), "turns": 1, "context_tokens": 0})
        self.assertAlmostEqual(old.awake(), 3600, delta=5)

    def test_dreams_of_a_laptop(self):
        from datetime import datetime, timedelta

        import main

        mind = self.mind()  # Asia/Shanghai; the night is 02:00-07:00, at least 8 hours awake, at most 36
        zone, clock = mind.zone, {}
        mind.now = lambda: clock["now"]
        started = (datetime.now(zone) - timedelta(hours=40)).isoformat()
        mind.state.update(session={"id": "s", "started": started, "turns": 3, "context_tokens": 0, "awake_seconds": 10 * 3600})
        clock["now"] = datetime(2026, 12, 3, 14, 0, tzinfo=zone)
        self.assertIsNone(mind.dream_due())  # forty hours since the session began, thirty of them asleep, and it is day
        clock["now"] = datetime(2026, 12, 4, 3, 0, tzinfo=zone)
        self.assertEqual(mind.dream_due(), "it is night for the owner")
        mind.person_at = time.monotonic() - 300  # he spoke (typed, touched) five minutes ago
        self.assertIsNone(mind.dream_due())
        mind.person_at = time.monotonic() - main.QUIET - 1
        self.assertEqual(mind.dream_due(), "it is night for the owner")
        mind.resumed_at = time.monotonic() - 60  # the lid was opened a minute ago, inside the window
        self.assertIsNone(mind.dream_due())
        mind.resumed_at = None
        clock["now"] = datetime(2026, 12, 4, 6, 30, tzinfo=zone)
        mind.config["modules"]["pet"] = {"enabled": True, "embodiment": True, "port": 1}
        mind.inbox.put("pet", "text", {"type": "text/plain", "data": "早"})  # his good morning waits for no dream
        self.assertIsNone(mind.dream_due())
        mind.inbox.ack(mind.inbox.pending())
        # a sleep in the day is no night
        mind.missed_night(datetime(2026, 12, 4, 12, 0, tzinfo=zone).timestamp(), datetime(2026, 12, 4, 13, 0, tzinfo=zone).timestamp())
        self.assertFalse(mind.night_missed)
        # the lid closed from 23:00 to 08:30: the night passed while the host slept
        mind.missed_night(datetime(2026, 12, 4, 23, 0, tzinfo=zone).timestamp(), datetime(2026, 12, 5, 8, 30, tzinfo=zone).timestamp())
        self.assertTrue(mind.night_missed and mind.state["night_missed"])
        clock["now"] = datetime(2026, 12, 5, 9, 0, tzinfo=zone)
        mind.resumed_at, mind.rested_at = time.monotonic() - 30 * 60, time.monotonic() - 5 * 60
        self.assertIsNone(mind.dream_due())  # a turn ended five minutes ago
        mind.rested_at = time.monotonic() - main.SETTLED - 1
        self.assertIsNone(mind.dream_due())  # he spoke sixteen minutes ago: twenty minutes of quiet are wanted
        mind.person_at = time.monotonic() - main.SETTLED - 1
        self.assertEqual(mind.dream_due(), "the night passed while the host slept")  # the first long rest of the day
        mind.resumed_at = time.monotonic() - 60
        self.assertIsNone(mind.dream_due())  # not right after the lid opened
        mind.resumed_at = None
        mind.state.update(session={**mind.state["session"], "awake_seconds": 3 * 3600})
        self.assertIsNone(mind.dream_due())  # not before the mind has been awake for min_awake_hours

    def test_how_long_the_kernel_was_down(self):
        mind = self.mind()
        self.assertIsNone(mind.downtime())  # never started
        alive = mind.runtime / "alive"
        alive.touch()
        self.assertIsNone(mind.downtime())  # a restart
        os.utime(alive, (time.time() - 5 * 3600, time.time() - 5 * 3600))
        self.assertEqual(mind.downtime()["minutes"], 300)

    def test_inbox_flush(self):
        tmp = Path(tempfile.mkdtemp())
        inbox = store.Inbox(tmp)
        for index in range(3):
            inbox.put("time", "tick", {"type": "application/json", "data": index, "flush": True})
        inbox.put("mail", "mail", {"type": "text/plain", "data": "kept"})
        inbox.put("time", "alarm", {"type": "application/json", "data": "kept too"})
        inbox.put("time", "tick", {"type": "application/json", "data": 3, "flush": True})
        items = [item for _, item in inbox.pending()]
        self.assertEqual([(i["node"], i["output"], i["data"]) for i in items], [("mail", "mail", "kept"), ("time", "alarm", "kept too"), ("time", "tick", 3)])
        inbox.ack(inbox.pending())
        self.assertEqual(inbox.pending(), [])
        shutil.rmtree(tmp)

    def test_templates_take_facts_and_leave_the_rest(self):
        import prompt

        facts = {"owner": {"name": "测试员", "addresses": ["a@b.c", "d@e.f"]}, "now": "2026-01-01 03:00 Thu", "session": {"turn": 2},
                 "since": {"turn": prompt.span(125), "dream": prompt.span(None)}, "context": {"used": "3k", "limit": "120k"}, "nodes": ["time"],
                 "where": "在 pet@mac", "badges": "", "asked": ""}  # fmt: skip
        self.assertEqual(
            prompt.render("turn", facts),
            "[2026-01-01 03:00 Thu · session 的第 2 个回合 · 上个回合 2m ago · 上次做梦 never · 上下文 3k/120k · 在 pet@mac · 连着的节点：time]\n",
        )
        facts["badges"] = " · 未读：zulip 8（lunch 5、plans 2）"
        self.assertTrue(prompt.render("turn", facts).startswith("[2026-01-01 03:00 Thu · "))
        self.assertTrue(prompt.render("turn", facts).endswith(" · 连着的节点：time · 未读：zulip 8（lunch 5、plans 2）]\n"))
        facts["badges"] = ""
        facts["asked"] = prompt.render("asked", facts).strip()  # someone talks to the mind
        self.assertTrue(prompt.render("turn", facts).endswith("连着的节点：time]\n有人在对你说话。要回答，用 `pb say \"…\"`；你写出的文字只是你在想，没有人听得见。\n"))
        self.assertIn("主人的地址：a@b.c, d@e.f。", prompt.render("system", facts))
        self.assertIn("{mind.name}", prompt.render("system", facts))  # no such fact: the field stays
        self.assertEqual([prompt.span(s) for s in (5, 3700, 90000)], ["5s ago", "1h1m ago", "1d1h ago"])

    def test_what_the_settings_publish(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("boot_tool", str(REPO / "mindform"))
        boot = importlib.util.module_from_spec(importlib.util.spec_from_loader("boot_tool", loader))
        loader.exec_module(boot)
        config = {"patchbay": {"listen": "127.0.0.1:8700", "publish": ""}, "modules": {"pet": {"enabled": False, "face_listen": "0.0.0.0:8716", "publish": "127.0.0.1:9000"}}}
        self.assertEqual(boot.published(config), [])  # a module that is not enabled publishes nothing
        config["modules"]["pet"]["enabled"] = True
        self.assertEqual(boot.published(config), ["127.0.0.1:9000:8716"])
        config["patchbay"]["publish"] = "127.0.0.1:8700"
        self.assertEqual(boot.published(config), ["127.0.0.1:8700:8700", "127.0.0.1:9000:8716"])
        config["modules"]["pet"]["publish"] = ""
        self.assertEqual(boot.published(config), ["127.0.0.1:8700:8700"])

    def test_window(self):
        from datetime import datetime

        self.assertTrue(store.in_window("02:00-07:00", datetime(2026, 1, 1, 3, 0)))
        self.assertFalse(store.in_window("02:00-07:00", datetime(2026, 1, 1, 7, 0)))
        self.assertTrue(store.in_window("23:00-06:30", datetime(2026, 1, 1, 23, 30)))
        self.assertTrue(store.in_window("23:00-06:30", datetime(2026, 1, 1, 6, 29)))
        self.assertFalse(store.in_window("23:00-06:30", datetime(2026, 1, 1, 12, 0)))


class Telemetry(unittest.TestCase):
    """lib/otlp.py, the agent's environment, and tools/backfill.py, against a fake collector."""

    def setUp(self):
        import fake_otlp
        import otlp

        self.otlp, self.fake = otlp, fake_otlp
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-otlp-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def exporter(self, port, **kw):
        kw.setdefault("spool", self.tmp / "spool.jsonl")
        return self.otlp.Exporter(f"http://127.0.0.1:{port}", {"service.name": "mindform", "service.namespace": "testa"}, **kw)

    def test_records_arrive_with_their_attributes(self):
        collector = self.fake.Collector(token="tok-0123456789")
        self.addCleanup(collector.close)
        exporter = self.exporter(collector.port, token="tok-0123456789")
        exporter.log("mindform.turn", "你好", {"turn.number": 3, "turn.ok": True, "turn.cost_usd": 0.25, "turn.models": ["a", "b"], "none": None}, at=1700000000.5)
        self.assertTrue(exporter.close(10))
        (record,) = collector.records()
        self.assertEqual(record["resource"], {"service.name": "mindform", "service.namespace": "testa"})
        self.assertEqual(record["body"], "你好")
        self.assertEqual(record["attrs"], {"event.name": "mindform.turn", "turn.number": 3, "turn.ok": True, "turn.cost_usd": 0.25, "turn.models": ["a", "b"]})
        self.assertEqual(record["time"], 1700000000.5)
        self.assertEqual(collector.requests[0][1]["Authorization"], "Bearer tok-0123456789")
        self.assertFalse((self.tmp / "spool.jsonl").exists())

    def test_secrets_are_scrubbed_everywhere(self):
        collector = self.fake.Collector()
        self.addCleanup(collector.close)
        secrets = {"MAIL_PASSWORD": 'p"ss word/0123', "ZULIP_API_KEY": "zk-abcdefghijkl", "PIN": "1234"}
        exporter = self.exporter(collector.port, secrets=secrets)
        exporter.log("mindform.signal", {"password": 'p"ss word/0123', "url": "https://x/?k=p%22ss%20word%2F0123"}, {"note": "key zk-abcdefghijkl", "list": ["zk-abcdefghijkl"]})
        exporter.log("mindform.tool_result", "PIN 1234 and zk-abcdefghijkl\n" * 3)
        self.assertTrue(exporter.close(10))
        everything = json.dumps([r for _, _, r in collector.requests], ensure_ascii=False)
        for leaked in ("p\\\"ss word/0123", "p%22ss%20word%2F0123", "zk-abcdefghijkl"):
            self.assertNotIn(leaked, everything)
        first, second = collector.records()
        self.assertEqual(json.loads(first["body"])["password"], "<secret:MAIL_PASSWORD>")
        self.assertEqual(first["attrs"]["note"], "key <secret:ZULIP_API_KEY>")
        self.assertEqual(first["attrs"]["list"], ["<secret:ZULIP_API_KEY>"])
        self.assertIn("PIN 1234 and <secret:ZULIP_API_KEY>", second["body"])  # too short to be told from a word

    def test_offline_the_records_wait_in_the_spool(self):
        port = self.fake.free_port()
        exporter = self.exporter(port, interval=0.1)
        for n in range(5):
            exporter.log("mindform.signal", f"信号 {n}", {"n": n})
        self.assertFalse(exporter.flush(1))
        spool = self.tmp / "spool.jsonl"
        self.assertEqual(len(spool.read_text().splitlines()), 5)
        exporter.close(0.5)  # the process ends with the collector still down
        later = self.exporter(port, interval=0.1)  # the next start
        later.log("mindform.boot", "")
        collector = self.fake.Collector(port)
        self.addCleanup(collector.close)
        self.assertTrue(later.flush(15))
        self.assertEqual([r["body"] for r in collector.records()], [f"信号 {n}" for n in range(5)] + [""])  # in order
        self.assertFalse(spool.exists())
        later.close(1)

    def test_a_refused_token_waits_and_a_malformed_request_is_set_aside(self):
        collector = self.fake.Collector(token="right-token-123")
        self.addCleanup(collector.close)
        exporter = self.exporter(collector.port, token="wrong-token-123", interval=0.1)
        exporter.log("mindform.said", "一")
        self.assertFalse(exporter.flush(1))  # 401: kept for when the token is right
        self.assertTrue((self.tmp / "spool.jsonl").exists())
        exporter.headers["Authorization"] = "Bearer right-token-123"
        self.assertTrue(exporter.flush(15))
        collector.status = 400
        exporter.log("mindform.said", "二")
        self.assertTrue(exporter.flush(10))
        rejected = (self.tmp / "spool.jsonl.rejected").read_text().splitlines()
        self.assertEqual(json.loads(rejected[0])["body"]["stringValue"], "二")
        self.assertEqual([r["body"] for r in collector.records()], ["一"])
        exporter.close(1)

    def test_long_content_is_split_not_cut(self):
        body = "长" * 150_000 + "尾"  # 450 KB of UTF-8: over Loki's line cap
        attrs = {"short": "x", "long": "y" * 10_000}
        records = self.otlp.records("mindform.tool_result", body, attrs)
        self.assertEqual(len(records), 3)
        pieces = [r["body"]["stringValue"] for r in records]
        self.assertEqual("".join(pieces), body)
        self.assertTrue(all(len(p.encode()) <= self.otlp.MAX_LINE for p in pieces))
        found = [{a["key"]: a["value"] for a in r["attributes"]} for r in records]
        self.assertEqual([f["chunk.index"]["intValue"] for f in found], ["0", "1", "2"])
        self.assertEqual(len({f["record.id"]["stringValue"] for f in found}), 1)
        self.assertLessEqual(len(found[0]["long"]["stringValue"].encode()), self.otlp.MAX_ATTR)
        many = {f"a{n}": "z" * 4000 for n in range(20)}  # more metadata than Loki takes on one line
        (one,) = self.otlp.records("mindform.x", "", many)
        size = sum(len(a["key"]) + len(json.dumps(a["value"])) for a in one["attributes"])
        self.assertLess(size, 64 * 1024)
        self.assertIn("attributes.truncated", [a["key"] for a in one["attributes"]])

    def test_module_logs_are_exported(self):
        collector = self.fake.Collector(token="tok-0123456789")
        self.addCleanup(collector.close)
        home = self.tmp / "body"
        (home / ".mindform").mkdir(parents=True)
        (home / ".mindform" / "secrets.env").write_text("TELEMETRY_TOKEN=tok-0123456789\nMAIL_PASSWORD=hunter2-very-secret\n")
        given = {"endpoint": collector.url, "token_env": "TELEMETRY_TOKEN", "mind": "testa", "component": "mail-gmail"}
        env = dict(os.environ, MINDFORM_HOME=str(home), MINDFORM_TELEMETRY=json.dumps(given), PYTHONPATH=str(REPO / "body" / "lib"))
        code = "import logging, otlp; otlp.attach('mail'); logging.getLogger('mail').warning('login failed with hunter2-very-secret')"
        subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=30)
        (record,) = collector.records()
        self.assertEqual(record["resource"]["service.instance.id"], "mail-gmail")
        self.assertEqual((record["attrs"]["event.name"], record["attrs"]["log.logger"], record["severity"]), ("mindform.log", "mail", "WARNING"))
        self.assertEqual(record["body"], "login failed with <secret:MAIL_PASSWORD>")
        for name in ("mail", "zulip", "pet", "time", "resource"):  # every module attaches its logging
            folder = REPO / "body" / "modules" / name
            folder = folder if folder.is_dir() else REPO / "mindkit" / name / "module"  # a body of MindKit
            self.assertIn(f'otlp.attach("{name}")', (folder / "node.py").read_text())

    def test_the_agent_environment(self):
        import agent

        config = store.DEFAULTS["agent"]
        secrets = {"CLAUDE_CODE_OAUTH_TOKEN": "oauth", "TELEMETRY_TOKEN": "tok-0123456789"}
        telemetry = {**store.DEFAULTS["telemetry"], "enabled": True, "endpoint": "https://telemetry.example.org/"}
        with unittest.mock.patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://elsewhere", "CLAUDE_CODE_ENABLE_TELEMETRY": "1"}):
            on = agent.ClaudeCode(config, self.tmp, secrets, telemetry, "testa").env()
            off = agent.ClaudeCode(config, self.tmp, secrets, store.DEFAULTS["telemetry"], "testa").env()
            no_claude = agent.ClaudeCode(config, self.tmp, secrets, {**telemetry, "claude_code": False}, "testa").env()
        expected = {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
            "OTEL_LOGS_EXPORTER": "otlp", "OTEL_METRICS_EXPORTER": "otlp", "OTEL_TRACES_EXPORTER": "otlp",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf", "OTEL_EXPORTER_OTLP_ENDPOINT": "https://telemetry.example.org",
            "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Bearer tok-0123456789",
            "OTEL_LOG_USER_PROMPTS": "1", "OTEL_LOG_ASSISTANT_RESPONSES": "1", "OTEL_LOG_TOOL_DETAILS": "1", "OTEL_LOG_TOOL_CONTENT": "1",
            "CLAUDE_CODE_OTEL_CONTENT_MAX_LENGTH": "16000", "OTEL_RESOURCE_ATTRIBUTES": "service.namespace=testa",
        }  # fmt: skip
        telemetry_keys = agent.TELEMETRY_ENV
        self.assertEqual({k: v for k, v in on.items() if k.startswith(telemetry_keys)}, expected)
        self.assertEqual([k for k in off if k.startswith(telemetry_keys)], [])
        self.assertEqual([k for k in no_claude if k.startswith(telemetry_keys)], [])
        self.assertNotIn("TELEMETRY_TOKEN", on)

    def test_how_the_agent_logs_in(self):
        """One credential reaches the agent: `[agent] auth` names it; empty, the OAuth token when it is set, else
        the API key. None of the kernel's own environment is passed on."""
        import agent

        both = {"CLAUDE_CODE_OAUTH_TOKEN": "oauth-token", "ANTHROPIC_API_KEY": "sk-ant-key"}
        cases = [
            ({}, both, "oauth", "CLAUDE_CODE_OAUTH_TOKEN", "subscription"),
            ({}, {"ANTHROPIC_API_KEY": "sk-ant-key"}, "api_key", "ANTHROPIC_API_KEY", "api"),
            ({"auth": "api_key"}, both, "api_key", "ANTHROPIC_API_KEY", "api"),
            ({"auth": "oauth"}, {"ANTHROPIC_API_KEY": "sk-ant-key"}, "oauth", None, "subscription"),  # chosen, and missing
            ({}, {}, None, None, None),
        ]
        inherited = {"ANTHROPIC_API_KEY": "of-the-container", "ANTHROPIC_AUTH_TOKEN": "x", "CLAUDE_CODE_OAUTH_TOKEN": "y"}
        for given, secrets, auth, passed, billing in cases:
            with self.subTest(given=given, secrets=sorted(secrets)), unittest.mock.patch.dict(os.environ, inherited):
                substrate = agent.ClaudeCode({**store.DEFAULTS["agent"], **given}, self.tmp, secrets, store.DEFAULTS["telemetry"], "testa")
                env = substrate.env()
                self.assertEqual((substrate.auth, substrate.billing), (auth, billing))
                logins = {k: v for k, v in env.items() if k in agent.LOGINS}
                self.assertEqual(logins, {passed: secrets[passed]} if passed else {})
        home = self.tmp / "auth"
        home.mkdir()
        for value, ok in (("", True), ("oauth", True), ("api_key", True), ("apikey", False)):
            (home / "mindform.toml").write_text(f'[agent]\nauth = "{value}"\n')
            if ok:
                self.assertEqual(store.load_config(home)["agent"]["auth"], value)
            else:
                with self.assertRaisesRegex(ValueError, "agent.auth"):
                    store.load_config(home)

    def test_how_codex_logs_in(self):
        """Codex logs in with the `auth.json` of a ChatGPT subscription in its CODEX_HOME, or with an OpenAI API key,
        which never is in its environment."""
        import agent

        home, key = self.tmp / "codex-body", {"OPENAI_API_KEY": "sk-openai", "ANTHROPIC_API_KEY": "sk-ant-key"}
        (home / ".mindform" / "codex").mkdir(parents=True)
        codex = {**store.DEFAULTS["agent"], "substrate": "codex", "command": "codex"}
        inherited = {"OPENAI_API_KEY": "of-the-container", "CODEX_API_KEY": "x", "ANTHROPIC_API_KEY": "y", "OTEL_EXPORTER_OTLP_ENDPOINT": "z"}
        for login, given, secrets, auth, billing, kept in [
            (False, {}, {}, None, None, "file"),
            (False, {}, key, "openai_api_key", "api", "ephemeral"),
            (True, {}, key, "chatgpt", "subscription", "file"),  # the subscription first, as with Claude Code
            (True, {"auth": "openai_api_key"}, key, "openai_api_key", "api", "ephemeral"),
            (False, {"auth": "chatgpt"}, key, "chatgpt", "subscription", "file"),  # chosen, and missing: the turns say so
        ]:
            (home / ".mindform" / "codex" / "auth.json").write_text("{}") if login else (home / ".mindform" / "codex" / "auth.json").unlink(missing_ok=True)
            with self.subTest(login=login, given=given, secrets=sorted(secrets)), unittest.mock.patch.dict(os.environ, inherited):
                substrate = agent.Codex({**codex, **given}, home, secrets, store.DEFAULTS["telemetry"], "testa")
                env = substrate.env()
                self.assertEqual((substrate.auth, substrate.billing), (auth, billing))
                self.assertEqual([k for k in env if k in agent.LOGINS or k.startswith("OTEL_")], [])
                self.assertEqual(env["CODEX_HOME"], str(home / ".mindform" / "codex"))
                self.assertEqual(substrate.argv(), ["codex", "app-server", "-c", f'cli_auth_credentials_store="{kept}"'])
        (home / "mindform.toml").write_text('[agent]\nsubstrate = "codex"\n')
        self.assertEqual(store.load_config(home)["agent"]["command"], "codex")  # the substrate's own command
        for value, ok in (("chatgpt", True), ("openai_api_key", True), ("oauth", False)):
            (home / "mindform.toml").write_text(f'[agent]\nsubstrate = "codex"\nauth = "{value}"\n')
            if ok:
                self.assertEqual(store.load_config(home)["agent"]["auth"], value)
            else:
                with self.assertRaisesRegex(ValueError, 'agent.auth must be "chatgpt" or "openai_api_key"'):
                    store.load_config(home)

    def test_what_codex_reports(self):
        import agent

        known = {}
        both = {"primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1900000000}, "planType": "plus",
                "secondary": {"usedPercent": 60, "windowDurationMins": 10080, "resetsAt": 1900500000}}  # fmt: skip
        info = agent.codex_limits(both, known)
        self.assertEqual(info["status"], "allowed")
        self.assertEqual(info["unifiedWindows"], {"five_hour": {"utilization": 0.25, "status": "allowed", "resetsAt": 1900000000},
                                                  "seven_day": {"utilization": 0.6, "status": "allowed", "resetsAt": 1900500000}})  # fmt: skip
        # a report that leaves a window out keeps what was known of it; a window that is full is the one that refuses
        info = agent.codex_limits({"primary": None, "secondary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": 1900500000}}, known)
        self.assertEqual((info["status"], info["rateLimitType"], info["resetsAt"]), ("rejected", "seven_day", 1900500000))
        self.assertEqual(info["unifiedWindows"]["five_hour"]["utilization"], 0.25)
        import main

        self.assertEqual(main.reset_in_limits(info), 1900500000)  # the kernel reads when it resets
        other = agent.codex_limits({"primary": {"usedPercent": 5, "windowDurationMins": 60}, "rateLimitReachedType": "workspace_owner_credits_depleted"}, {})
        self.assertEqual((other["status"], other["unifiedWindows"]), ("rejected", {"60_minutes": {"utilization": 0.05, "status": "allowed"}}))
        # the error of a turn, in words the kernel tells the causes apart by
        for error, said, kind in [
            ({"message": "You've hit your usage limit.", "codexErrorInfo": "usageLimitExceeded"}, "You've hit your usage limit. (usage limit exceeded)", "limit"),
            ({"message": "unexpected status 401 Unauthorized", "codexErrorInfo": {"httpConnectionFailed": {"httpStatusCode": 401}}}, "unexpected status 401 Unauthorized (http connection failed)", "auth"),
            ({"message": "stream closed", "codexErrorInfo": {"responseStreamDisconnected": {"httpStatusCode": None}}}, "stream closed (response stream disconnected)", "network"),
            ({"message": "boom", "codexErrorInfo": "other"}, "boom", "other"),
            ({"message": "", "codexErrorInfo": "unauthorized"}, "(unauthorized)", "auth"),
        ]:  # fmt: skip
            self.assertEqual((agent.codex_error(error), main.Mind.trouble_kind(agent.codex_error(error))), (said, kind))
        self.assertEqual(agent.codex_returned({"type": "commandExecution", "status": "completed", "aggregatedOutput": "x", "exitCode": 3}), ("x", True))
        self.assertEqual(agent.codex_returned({"type": "fileChange", "status": "completed", "changes": [{"path": "a.md", "kind": {"type": "add"}, "diff": ""}]}), ("completed\nadd a.md", False))
        self.assertEqual(agent.codex_returned({"type": "mcpToolCall", "status": "failed", "error": {"message": "no"}}), ("no", True))

    def test_the_settings(self):
        home = self.tmp / "body"
        home.mkdir()
        (home / "mindform.toml").write_text("")
        self.assertEqual(store.load_config(home)["telemetry"], {"enabled": False, "endpoint": "", "token_env": "TELEMETRY_TOKEN", "claude_code": True})
        (home / "mindform.toml").write_text("[telemetry]\nenabled = true\n")
        with self.assertRaises(ValueError):
            store.load_config(home)  # on, but nowhere to send
        (home / "mindform.toml").write_text('[telemetry]\nenabled = true\nendpoint = "https://t.example.org"\ntoken_env = "not a name"\n')
        with self.assertRaises(ValueError):
            store.load_config(home)
        (home / "mindform.toml").write_text('[telemetry]\nenabled = true\nendpoint = "https://t.example.org"\n')
        self.assertTrue(store.load_config(home)["telemetry"]["enabled"])

    def test_backfill(self):
        home = self.tmp / "body"
        runtime = home / ".mindform"
        project = runtime / "claude" / "projects" / "-mind"
        (project / "s1" / "subagents").mkdir(parents=True)
        (project / "s1" / "tool-results").mkdir(parents=True)
        (runtime / "logs").mkdir(parents=True)
        (home / "mindform.toml").write_text('[mind]\nname = "testa"\n[telemetry]\nendpoint = "http://127.0.0.1:1"\n')
        (runtime / "secrets.env").write_text("MAIL_PASSWORD=hunter2-very-secret\n")
        full = project / "s1" / "tool-results" / "big.txt"
        full.write_text("整个输出 " * 1000)
        prompt = "[2026-11-30 10:00 Mon · session 的第 1 个回合]\n── console/text · 11-30 09:59:58\n你好\n── mail/mail · 11-30 09:59:59\n{\n  \"subject\": \"信\"\n}"
        turns = [
            {"time": "2026-11-30T10:00:05+01:00", "kind": "awake", "ok": True, "seconds": 5.0, "context_tokens": 1000, "cost_usd": 0.1,
             "tokens": {"input": 1, "output": 2}, "error": "", "prompts": [prompt], "said": ["想一想", "你好呀"]},
            {"time": "2026-11-30T10:10:00+01:00", "kind": "awake", "ok": False, "seconds": 1.0, "context_tokens": 0, "cost_usd": 0.0,
             "tokens": {}, "error": "overloaded", "prompts": ["x"], "said": []},
            {"time": "2026-11-30T10:20:00+01:00", "kind": "dream", "ok": True, "seconds": 1.0, "context_tokens": 0, "cost_usd": 0.0,
             "tokens": {}, "error": "", "prompts": [], "said": ["梦里写的"]},  # before `pb say`: a dream said nothing
            {"time": "2026-11-30T10:30:00+01:00", "kind": "awake", "ok": True, "seconds": 2.0, "context_tokens": 0, "cost_usd": 0.0,
             "tokens": {}, "error": "", "prompts": [], "wrote": ["只是想想", "想完了"], "said": ["你好", "再见"]},  # since
        ]  # fmt: skip
        (runtime / "logs" / "turns.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in turns))

        def entry(at, kind, content, **more):
            return json.dumps({"type": kind, "timestamp": at, "sessionId": "s1", "uuid": at, "message": {"role": kind, "content": content}, **more}, ensure_ascii=False)

        call = 'pb emit mail send \'{"to": "a@b.c", "body": "hunter2-very-secret"}\''
        lines = [
            entry("2026-11-30T09:00:00Z", "user", prompt),
            entry("2026-11-30T09:00:01Z", "assistant", [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "想一想"}]),
            entry("2026-11-30T09:00:02Z", "assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": call}}]),
            entry("2026-11-30T09:00:03Z", "user", [{"type": "tool_result", "tool_use_id": "t1", "content": "sent to mail/send as application/json"}]),
            entry("2026-11-30T09:00:04Z", "assistant", [{"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "x"}}]),
            entry("2026-11-30T09:00:04.5Z", "user", [{"type": "tool_result", "tool_use_id": "t2", "content": [{"type": "text", "text": f"Output too large. Full output saved to: /mind/.mindform/claude/projects/-mind/s1/tool-results/big.txt"}]}]),
            entry("2026-11-30T09:00:05Z", "assistant", [{"type": "text", "text": "你好呀"}]),
            json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-11-30T09:00:00Z"}),
        ]  # fmt: skip
        (project / "s1.jsonl").write_text("\n".join(lines) + "\n")
        (project / "s1" / "subagents" / "agent-a.jsonl").write_text(entry("2026-11-30T09:00:02.5Z", "assistant", [{"type": "text", "text": "助手的话"}], isSidechain=True, agentId="a") + "\n")
        tool = REPO / "tools" / "backfill.py"
        dry = subprocess.run([sys.executable, "-I", str(tool), "--home", str(home), "--dry-run"], capture_output=True, text=True, check=True).stdout
        counts = dict(re.findall(r"^  (mindform\.\w+)\s+(\d+)$", dry, re.M))
        expected = {"mindform.emit": "1", "mindform.failure": "1", "mindform.prompt": "2", "mindform.said": "3", "mindform.signal": "2",
                    "mindform.text": "3", "mindform.tool_result": "2", "mindform.tool_use": "2", "mindform.turn": "4"}  # fmt: skip
        self.assertEqual(counts, expected)
        collector = self.fake.Collector()
        self.addCleanup(collector.close)
        subprocess.run([sys.executable, "-I", str(tool), "--home", str(home), "--endpoint", collector.url, "--pause", "0"], capture_output=True, text=True, check=True)
        records = collector.records()
        self.assertEqual(len(records), 20)
        self.assertEqual({r["resource"]["service.instance.id"] for r in records}, {"backfill"})
        self.assertEqual([r["time"] for r in records], sorted(r["time"] for r in records))
        self.assertTrue(all(r["attrs"]["backfill"] for r in records))
        everything = json.dumps([r for _, _, r in collector.requests], ensure_ascii=False)
        self.assertNotIn("hunter2-very-secret", everything)
        signal = [r for r in records if r["attrs"]["event.name"] == "mindform.signal"]
        self.assertEqual([(s["attrs"]["signal.node"], s["body"]) for s in signal], [("console", "你好"), ("mail", '{\n  "subject": "信"\n}')])
        self.assertEqual(signal[0]["time"], datetime_at("2026-11-30T09:59:58+01:00"))
        emit = [r for r in records if r["attrs"]["event.name"] == "mindform.emit"][0]
        self.assertEqual((emit["attrs"]["emit.node"], emit["attrs"]["emit.port"], emit["attrs"]["emit.ok"]), ("mail", "send", True))
        self.assertEqual(json.loads(emit["body"])["body"], "<secret:MAIL_PASSWORD>")
        read = [r for r in records if r["attrs"].get("tool.use_id") == "t2" and r["attrs"]["event.name"] == "mindform.tool_result"][0]
        self.assertEqual(read["body"], "整个输出 " * 1000)  # read back from the file Claude Code put it in
        turn = [r for r in records if r["attrs"]["event.name"] == "mindform.turn"][0]
        self.assertEqual((turn["attrs"]["session.id"], turn["attrs"]["turn.cost_usd"], turn["body"]), ("s1", 0.1, "想一想\n\n你好呀"))
        # before `pb say`, the last piece written was said, unless in a dream; since, `said` is what was said
        self.assertEqual([r["body"] for r in records if r["attrs"]["event.name"] == "mindform.said"], ["你好呀", "你好", "再见"])
        last = [r for r in records if r["attrs"]["event.name"] == "mindform.turn"][-1]
        self.assertEqual((last["body"], last["attrs"]["turn.wrote"], last["attrs"]["turn.said"]), ("只是想想\n\n想完了", 2, 2))
        helper = [r for r in records if r["body"] == "助手的话"][0]
        self.assertTrue(helper["attrs"]["agent.helper"])


def datetime_at(iso):
    from datetime import datetime

    return datetime.fromisoformat(iso).timestamp()

if __name__ == "__main__":
    unittest.main()
