"""`mindform init`, the wizard: from an answers file, from the flags, and in a terminal, with the connection tests
replaced by stand-ins; and the connection tests themselves against stand-ins of the servers."""

import base64
import builtins
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_otlp import Collector  # noqa: E402

loader = SourceFileLoader("mindform_tool", str(REPO / "mindform"))
spec = importlib.util.spec_from_loader("mindform_tool", loader)
mf = importlib.util.module_from_spec(spec)
loader.exec_module(mf)

ANSWERS = """\
[mind]
name = "aoi"

[persona]
called = "葵"
character = "安静，好奇，喜欢把事情理清楚。"
language = "中文；和外国人说英语"
address_owner = "叫主人的名字"
self_reference = "我"
appearance = "银色短发，穿白色连帽衫的小女孩。"
image = "aoi.png"
hopes = "每天早上告诉我今天有什么事。"

[owner]
name = "林"
timezone = "Asia/Shanghai"
addresses = ["lin@example.org"]

[auth]
token_file = "token"

[zulip]
site = "example.zulipchat.com/"
email = "aoi-bot@example.zulipchat.com"
key = "zulip-key-123456"

[mail]
address = "aoi@example.org"
password_file = "mail-password"

[pet]
publish = "0.0.0.0:8716"

[telemetry]
endpoint = "https://telemetry.example.org/"
token = "telemetry-token-123456"
"""


class Wizard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-init-"))
        self.home = self.tmp / "body"
        (self.tmp / "token").write_text("oauth-token-123456\n")
        (self.tmp / "mail-password").write_text("mail-password-123456\n")
        (self.tmp / "aoi.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.tmp / "answers.toml").write_text(ANSWERS)
        self.calls = []
        self.failing = set()
        probes = {name: self.probe(name) for name in ("zulip", "mail", "telemetry")}
        self.patches = [unittest.mock.patch.object(mf, f"probe_{name}", probe) for name, probe in probes.items()]
        self.patches.append(unittest.mock.patch.dict(os.environ, {"HOME": str(self.tmp)}))
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def probe(self, name):
        def probe(*argv):
            self.calls.append((name, argv))
            if name in self.failing:
                raise mf.ProbeError("refused")
            return "fine"

        return probe

    def init(self, *argv, terminal=False, answers=(), secrets=()):
        """Run `mindform init` in this process; in a terminal, `answers` are typed and `secrets` pasted."""
        typed, pasted, out = iter(answers), iter(secrets), io.StringIO()

        def typing(prompt=""):
            answer = next(typed)
            print(prompt + answer, file=out)  # as the terminal would show it
            return answer

        typing = unittest.mock.patch.object(builtins, "input", typing)
        pasting = unittest.mock.patch.object(mf.getpass, "getpass", lambda prompt="": print(prompt, file=out) or next(pasted))
        with unittest.mock.patch.object(mf, "talking", lambda: terminal), typing, pasting:
            with unittest.mock.patch.object(sys, "argv", ["mindform", "init", str(self.home), *argv]), contextlib.redirect_stdout(out):
                try:
                    mf.main()
                    code = 0
                except SystemExit as exc:
                    code = exc.code
        self.transcript = out.getvalue()
        return code

    def config(self):
        with open(self.home / "mindform.toml", "rb") as handle:
            return tomllib.load(handle)

    def secrets(self):
        return dict(line.split("=", 1) for line in (self.home / ".mindform" / "secrets.env").read_text().splitlines())

    def check(self):
        result = subprocess.run(
            [sys.executable, str(self.home / "kernel" / "main.py"), "--home", str(self.home), "--check"], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    # -- tests

    def test_answers_file_makes_a_body_that_can_start(self):
        self.assertEqual(self.init("--answers", str(self.tmp / "answers.toml")), 0, self.transcript)
        self.check()
        config = self.config()
        self.assertEqual(config["mind"]["name"], "aoi")
        self.assertEqual(config["owner"], {"name": "林", "timezone": "Asia/Shanghai", "addresses": ["lin@example.org"]})
        zulip, mail, pet = (config["modules"][name] for name in ("zulip", "mail", "pet"))
        self.assertEqual((zulip["enabled"], zulip["site"], zulip["email"]), (True, "https://example.zulipchat.com", "aoi-bot@example.zulipchat.com"))
        self.assertEqual(zulip["secrets"], ["ZULIP_API_KEY"])
        self.assertEqual((mail["enabled"], mail["address"], mail["imap_host"], mail["smtp_host"]), (True, "aoi@example.org", "imap.example.org", "smtp.example.org"))
        self.assertEqual((mail["smtp_port"], mail["name"]), (587, "葵"))
        self.assertEqual((pet["enabled"], pet["publish"], pet["settle_seconds"]), (True, "0.0.0.0:8716", 300))
        self.assertEqual(config["telemetry"]["endpoint"], "https://telemetry.example.org")
        self.assertTrue(config["telemetry"]["enabled"])
        self.assertIn("# where the owner writes from", (self.home / "mindform.toml").read_text())  # the comments stay
        secrets = self.secrets()
        self.assertEqual(set(secrets), {"CLAUDE_CODE_OAUTH_TOKEN", "ZULIP_API_KEY", "MAIL_PASSWORD", "PET_KEY", "TELEMETRY_TOKEN"})
        self.assertEqual(
            [secrets[name] for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ZULIP_API_KEY", "MAIL_PASSWORD", "TELEMETRY_TOKEN")],
            ["oauth-token-123456", "zulip-key-123456", "mail-password-123456", "telemetry-token-123456"],
        )
        self.assertGreaterEqual(len(secrets["PET_KEY"]), 24)
        self.assertEqual((self.home / ".mindform" / "secrets.env").stat().st_mode & 0o777, 0o600)
        # every connection was tested, with what was answered
        self.assertEqual(
            self.calls,
            [
                ("zulip", ("https://example.zulipchat.com", "aoi-bot@example.zulipchat.com", "zulip-key-123456")),
                ("mail", ({"enabled": True, "address": "aoi@example.org", "imap_host": "imap.example.org", "smtp_host": "smtp.example.org", "smtp_port": 587}, "mail-password-123456")),
                ("telemetry", ("https://telemetry.example.org", "telemetry-token-123456")),
            ],
        )  # fmt: skip
        # the persona is the seed of the birth, in the owner's words; the mind writes its identity from it
        seed = (self.home / "creed" / "identity" / "seed.md").read_text()
        for words in ("你叫 葵。（你的节点和容器的名字是 aoi。）", "安静，好奇", "- 语言：中文；和外国人说英语", "- 称呼主人：叫主人的名字",
                      "银色短发", "`creed/identity/appearance.png`", "每天早上告诉我", "Zulip：你的账号 aoi-bot@example.zulipchat.com", "桌宠"):  # fmt: skip
            self.assertIn(words, seed)
        self.assertEqual((self.home / "creed" / "identity" / "appearance.png").read_bytes(), b"\x89PNG\r\n\x1a\n")
        self.assertEqual(sorted(path.name for path in (self.home / "creed" / "identity").iterdir()), ["appearance.png", "seed.md"])
        self.assertTrue((self.home / "templates" / "duties" / "README.md").exists())
        tracked = subprocess.run(["git", "-C", str(self.home), "ls-files"], capture_output=True, text=True).stdout
        self.assertIn("creed/identity/seed.md", tracked)
        self.assertNotIn(".mindform", tracked)
        for secret in secrets.values():
            self.assertNotIn(secret, self.transcript)
            self.assertNotIn(secret, (self.home / "mindform.toml").read_text())
        self.assertIn("it keeps the default look, a slime", self.transcript)  # the generator cannot read the picture
        self.assertEqual(json.loads((self.home / "look" / "skin.json").read_text())["name"], "Slime")
        self.assertIn("look/skin.json", tracked)  # the look is the Mindform's: in its git
        self.assertTrue((self.home / "modules" / "pet" / "node.py").exists())  # the pet, from MindKit
        self.assertFalse((self.home / "modules" / "pet" / "skin").exists())
        self.assertEqual((config["modules"]["pet"]["embodiment"], config["modules"]["pet"]["skin"]), (True, "look"))
        self.assertIn("ws://THIS-MACHINE:8716/", self.transcript)

    def test_without_the_pet(self):
        self.assertEqual(self.init("--answers", str(self.tmp / "answers.toml"), "--kit", ""), 0, self.transcript)
        self.check()
        self.assertNotIn("pet", self.config()["modules"])
        self.assertFalse((self.home / "modules" / "pet").exists())
        self.assertNotIn("PET_KEY", self.secrets())  # the pet's questions are not asked
        self.assertTrue((self.home / "look" / "skin.json").exists())  # the look is the Mindform's, body or not
        shutil.rmtree(self.home)
        self.assertIn("MindKit has no body 'robot'", self.init("--answers", str(self.tmp / "answers.toml"), "--kit", "pet,robot"))
        self.assertFalse(self.home.exists())

    def test_flags_override_the_answers(self):
        self.assertEqual(self.init("--answers", str(self.tmp / "answers.toml"), "--name", "midori", "--timezone", "Europe/Berlin", "--no-test"), 0)
        self.assertEqual((self.config()["mind"]["name"], self.config()["owner"]["timezone"]), ("midori", "Europe/Berlin"))
        self.assertEqual(self.calls, [])  # --no-test

    def test_a_connection_that_fails_stops_it_before_anything_is_written(self):
        self.failing.add("mail")
        self.assertEqual(self.init("--answers", str(self.tmp / "answers.toml")), "mindform: Mail does not work: refused. (--no-test leaves the connections untested.)")
        self.assertFalse(self.home.exists())

    def test_wrong_answers_are_refused(self):
        answers = self.tmp / "answers.toml"
        answers.write_text(ANSWERS.replace("Asia/Shanghai", "Mars/Olympus"))
        self.assertIn("unknown timezone", self.init("--answers", str(answers)))
        answers.write_text(ANSWERS.replace('name = "aoi"', 'name = "a o i"'))
        self.assertIn("the name must be", self.init("--answers", str(answers)))
        self.assertFalse(self.home.exists())

    def test_only_the_channels_given_are_set_without_a_terminal(self):
        (self.tmp / "seed.md").write_text("你叫 Testa。\n")
        self.assertEqual(self.init("--name", "testa", "--description", str(self.tmp / "seed.md"), "--owner", "测试员"), 0)
        self.check()
        config = self.config()
        self.assertFalse(any(config["modules"][name]["enabled"] for name in ("zulip", "mail", "pet")))
        self.assertFalse(config["telemetry"]["enabled"])
        self.assertEqual(self.calls, [])
        self.assertFalse((self.home / ".mindform" / "secrets.env").exists())
        self.assertIn("Next: mindform -C", self.transcript)
        self.assertIn("你叫 Testa。", (self.home / "creed" / "identity" / "seed.md").read_text())

    def test_in_a_terminal(self):
        answers = [
            "yui",  # the name
            "凛",  # what it is called
            "认真，嘴硬心软。", "喜欢猫。", "",  # the character, ended by an empty line
            "中文", "你", "我",  # language, how it addresses the owner, itself
            "黑色长发，红色缎带。", "",  # the appearance
            "",  # no picture
            "",  # no hopes
            "Alice",  # the owner's name (the default is the login name, which a bare uid does not have)
            "Europe/Berlin",
            "me@example.org, zulip:me",
            "",  # Zulip: yes (the default)
            "yui.zulipchat.com", "yui-bot@yui.zulipchat.com",  # the key is pasted
            "s",  # it fails: skip it
            "y",  # mail
            "yui@example.org", "", "", "",  # the address; the servers and the port as proposed
            "y",  # the pet
            "",  # at 127.0.0.1:8716
            "",  # no telemetry
            "",  # create it
        ]  # fmt: skip
        self.failing.add("zulip")
        code = self.init(terminal=True, answers=answers, secrets=["oauth-token-123456", "zulip-key-123456", "mail-password-123456"])
        self.assertEqual(code, 0, self.transcript)
        self.check()
        config = self.config()
        self.assertEqual((config["mind"]["name"], config["owner"]["timezone"]), ("yui", "Europe/Berlin"))
        self.assertEqual(config["owner"]["addresses"], ["me@example.org", "zulip:me"])
        self.assertFalse(config["modules"]["zulip"]["enabled"])
        self.assertEqual((config["modules"]["mail"]["imap_host"], config["modules"]["mail"]["smtp_port"]), ("imap.example.org", 587))
        self.assertEqual(config["modules"]["pet"]["publish"], "127.0.0.1:8716")
        self.assertEqual(set(self.secrets()), {"CLAUDE_CODE_OAUTH_TOKEN", "MAIL_PASSWORD", "PET_KEY"})
        self.assertEqual([name for name, _ in self.calls], ["zulip", "mail"])
        seed = (self.home / "creed" / "identity" / "seed.md").read_text()
        self.assertIn("认真，嘴硬心软。\n喜欢猫。", seed)
        self.assertNotIn("Zulip", seed)
        for words in ("claude setup-token", "cannot read the subscription's usage API", "Generic bot", "Zulip does not work: refused",
                      "[a]gain, [k]eep it anyway, or [s]kip it", "The console is always there", "Create the body in"):  # fmt: skip
            self.assertIn(words, self.transcript)
        if os.environ.get("SHOW_TRANSCRIPT"):
            print(self.transcript)

    def test_an_api_key_instead_of_the_token(self):
        (self.tmp / "api-key").write_text("sk-ant-api03-test-key\n")
        answers = self.tmp / "answers.toml"
        answers.write_text(ANSWERS.replace('token_file = "token"', 'api_key_file = "api-key"'))
        self.assertEqual(self.init("--answers", str(answers)), 0, self.transcript)
        self.check()
        secrets = self.secrets()
        self.assertEqual(secrets["ANTHROPIC_API_KEY"], "sk-ant-api03-test-key")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", secrets)
        self.assertEqual(self.config()["agent"]["auth"], "")  # empty: whichever is set
        shutil.rmtree(self.home)
        self.assertEqual(self.init("--answers", str(self.tmp / "answers.toml"), "--api-key-file", str(self.tmp / "api-key")), 0)
        self.assertEqual(self.secrets()["ANTHROPIC_API_KEY"], "sk-ant-api03-test-key")  # the flag over the answers' token
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", self.secrets())

    def test_in_a_terminal_a_pasted_api_key_is_known_by_its_prefix(self):
        for pasted, expected in (("sk-ant-api03-abc", ("api_key", "sk-ant-api03-abc")), ("sk-ant-oat01-abc", ("oauth", "sk-ant-oat01-abc")),
                                 ("some-token", ("oauth", "some-token")), ("", None)):  # fmt: skip
            with unittest.mock.patch.object(mf, "talking", lambda: True), unittest.mock.patch.object(mf.getpass, "getpass", lambda prompt="": pasted):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(mf.init_token({}), expected)

    def test_in_a_terminal_ctrl_c_writes_nothing(self):
        def interrupted():
            raise KeyboardInterrupt
            yield

        self.assertEqual(self.init(terminal=True, answers=interrupted(), secrets=[""]), "mindform: stopped; nothing was written")
        self.assertFalse(self.home.exists())


class Skin(unittest.TestCase):
    """The hook to the skin generator: `modules/pet/skin-src/generate.py --description TEXT [--image FILE] --out DIR`,
    whose skin becomes the Mindform's look, `look/`."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="mindform-skin-"))
        (self.home / "look").mkdir(parents=True)
        (self.home / "look" / "skin.json").write_text('{"name": "default"}')
        self.generator = self.home / "modules" / "pet" / "skin-src" / "generate.py"
        self.generator.parent.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def skin(self):
        return json.loads((self.home / "look" / "skin.json").read_text())

    def test_without_a_generator_the_default_stays(self):
        self.generator.parent.rmdir()
        self.assertIn("no skin generator", mf.make_skin(self.home, "银色短发", None, None))
        self.assertEqual(self.skin(), {"name": "default"})

    def test_the_generator_draws_the_skin(self):
        self.generator.write_text(
            "import json, os, sys\n"
            "args = dict(zip(sys.argv[1::2], sys.argv[2::2]))\n"
            "open(os.path.join(args['--out'], 'skin.json'), 'w').write(json.dumps({'args': args, 'token': os.environ.get('CLAUDE_CODE_OAUTH_TOKEN'), 'key': os.environ.get('ANTHROPIC_API_KEY')}))\n"
        )
        image = self.home / "creed" / "identity" / "appearance.png"
        with contextlib.redirect_stdout(io.StringIO()), unittest.mock.patch.dict(os.environ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
            self.assertIn("drawn", mf.make_skin(self.home, "银色短发", image, ("oauth", "tok")))
            skin = self.skin()
            self.assertEqual((skin["args"]["--description"], skin["args"]["--image"], skin["token"], skin["key"]), ("银色短发", str(image), "tok", None))
            mf.make_skin(self.home, "银色短发", None, ("api_key", "sk-ant-api03-k"))
            self.assertEqual((self.skin()["token"], self.skin()["key"]), (None, "sk-ant-api03-k"))

    def test_a_generator_that_fails_leaves_the_default(self):
        self.generator.write_text("import sys\nsys.exit(3)\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIn("failed (exit 3)", mf.make_skin(self.home, "银色短发", None, None))
        self.assertEqual(self.skin(), {"name": "default"})


class Probes(unittest.TestCase):
    """The connection tests, against stand-ins of the servers."""

    def test_zulip(self):
        class Zulip(BaseHTTPRequestHandler):
            def do_GET(self):
                good = "Basic " + base64.b64encode(b"bot@example.org:right-key").decode()
                ok = self.path == "/api/v1/users/me" and self.headers.get("Authorization") == good
                reply = {"result": "success", "full_name": "Aoi", "is_bot": True} if ok else {"result": "error", "msg": "Invalid API key"}
                self.send_response(200 if ok else 401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Zulip)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        site = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            self.assertEqual(mf.probe_zulip(site, "bot@example.org", "right-key"), "logged in as Aoi")
            with self.assertRaisesRegex(mf.ProbeError, "Invalid API key"):
                mf.probe_zulip(site, "bot@example.org", "wrong-key")
        finally:
            server.shutdown()
            server.server_close()
        with self.assertRaisesRegex(mf.ProbeError, "cannot be reached"):
            mf.probe_zulip(site, "bot@example.org", "right-key")

    def test_telemetry(self):
        collector = Collector(token="right-token")
        try:
            self.assertIn("takes records", mf.probe_telemetry(collector.url, "right-token"))
            with self.assertRaisesRegex(mf.ProbeError, "refuses the token"):
                mf.probe_telemetry(collector.url, "wrong-token")
        finally:
            collector.close()

    def test_mail(self):
        mail = {"address": "aoi@example.org", "imap_host": "imap.example.org", "smtp_host": "smtp.example.org", "smtp_port": 587}
        with unittest.mock.patch.object(mf.imaplib, "IMAP4_SSL") as imap, unittest.mock.patch.object(mf.smtplib, "SMTP") as smtp:
            self.assertEqual(mf.probe_mail(mail, "pw"), "IMAP and SMTP accept the login")
            imap.assert_called_once_with("imap.example.org", 993, timeout=20)
            imap.return_value.login.assert_called_once_with("aoi@example.org", "pw")
            smtp.assert_called_once_with("smtp.example.org", 587, timeout=20)
            smtp.return_value.__enter__.return_value.login.assert_called_once_with("aoi@example.org", "pw")
            imap.return_value.login.side_effect = mf.imaplib.IMAP4.error("AUTHENTICATIONFAILED")
            with self.assertRaisesRegex(mf.ProbeError, "IMAP imap.example.org: AUTHENTICATIONFAILED"):
                mf.probe_mail(mail, "pw")


class Root(unittest.TestCase):
    """Started as root, the Mindform runs as the owner of its body: the agent refuses to run as root."""

    def test_the_owner_of_the_body(self):
        home = Path(tempfile.mkdtemp(prefix="mindform-root-"))
        try:
            (home / "mindform.toml").write_text('[mind]\nname = "x"\n')
            body = mf.Body(home)
            self.assertEqual(body.user(), (os.getuid(), os.getgid()))
            with unittest.mock.patch.object(mf.os, "getuid", lambda: 0):
                if os.getuid() != 0:
                    self.assertEqual(body.user(), (home.stat().st_uid, home.stat().st_gid))
                with unittest.mock.patch.object(Path, "stat", lambda self, **kw: os.stat_result((0o40755, 0, 0, 0, 0, 0, 0, 0, 0, 0))):
                    with self.assertRaisesRegex(SystemExit, "belongs to root"):
                        body.user()
        finally:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
