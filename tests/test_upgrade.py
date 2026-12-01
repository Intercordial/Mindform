"""`mindform upgrade`: the repository's new code merged into a body that changed its own.

Each test copies the boot tool and body/ into a repository of its own (a git repository, as a checkout is), makes a
body from it with `mindform init`, then changes the body and the repository and upgrades.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TIME = "modules/time/node.py"
LOOK = "look"
PET = "mindkit/pet/module"  # in the repository; modules/pet in a body
FIRST = '"""The time module: a Patchbay node that keeps time for whoever subscribes.\n'
PORT = 19400


def git(cwd, *argv):
    return subprocess.run(["git", "-C", str(cwd), *argv], capture_output=True, text=True, check=True).stdout.strip()


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-upgrade-test-"))
        self.repo, self.home = self.tmp / "repo", self.tmp / "body"
        self.repo.mkdir()
        shutil.copy2(REPO / "mindform", self.repo / "mindform")
        shutil.copy2(REPO / "VERSION", self.repo / "VERSION")
        shutil.copytree(REPO / "body", self.repo / "body", ignore=shutil.ignore_patterns("__pycache__"))
        for module in (REPO / "mindkit").glob("*/module"):  # the bodies of MindKit, without their front ends
            shutil.copytree(module, self.repo / module.relative_to(REPO), ignore=shutil.ignore_patterns("__pycache__"))
        git(self.repo, "init", "-q", "-b", "main")
        self.commit("v1")
        self.env = dict(os.environ, HOME=str(self.tmp), MINDFORM_FACTORY=str(REPO / "body"), PATH=os.environ["PATH"])
        self.env.pop("MINDFORM_HOME", None)
        (self.tmp / "seed.md").write_text("你叫 Upa。\n")
        (self.tmp / "token").write_text("test-token\n")
        self.boot("init", str(self.home), "--name", "upa", "--description", str(self.tmp / "seed.md"), "--owner", "o",
                  "--timezone", "UTC", "--oauth-token-file", str(self.tmp / "token"))  # fmt: skip
        self.launcher = None

    def tearDown(self):
        if self.launcher and self.launcher.poll() is None:
            self.launcher.send_signal(signal.SIGTERM)
            try:
                self.launcher.wait(15)
            except subprocess.TimeoutExpired:
                self.launcher.kill()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers

    def boot(self, *argv, check=True):
        result = subprocess.run([sys.executable, str(self.repo / "mindform"), *argv], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def upgrade(self, *argv, check=True):
        return self.boot("-C", str(self.home), "upgrade", *argv, check=check)

    def commit(self, message):
        git(self.repo, "add", "-A")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def edit(self, root, path, old, new):
        file = Path(root) / path
        text = file.read_text()
        self.assertIn(old, text)
        file.write_text(text.replace(old, new, 1))

    def base(self):
        return json.loads((self.home / ".mindform" / "base.json").read_text())

    def notices(self):
        return "\n".join(path.read_text() for path in sorted((self.home / ".mindform" / "notices").glob("*.md")))

    def runs(self):
        return sorted((self.home / ".mindform" / "upgrade").iterdir())

    # -- tests

    def test_init_records_the_base(self):
        self.assertEqual(self.base()["commit"], git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(self.base()["version"], (REPO / "VERSION").read_text().strip())
        self.assertEqual((self.home / ".mindform" / "base" / TIME).read_text(), (self.repo / "body" / TIME).read_text())
        self.assertIn("Nothing to take in", self.upgrade().stdout)
        self.assertFalse((self.home / ".mindform" / "upgrade").exists())

    def test_a_clean_merge_of_changes_in_different_places(self):
        self.edit(self.home, TIME, FIRST, FIRST.replace("time module", "time module (mine)"))
        (self.repo / "body" / TIME).write_text((self.repo / "body" / TIME).read_text() + "# from the repository\n")
        self.edit(self.repo, "body/lib/patchbay.py", "from __future__", "# a change only the repository made\nfrom __future__")
        new = self.commit("v2")
        dry = self.upgrade("--dry-run").stdout
        self.assertIn(f"merged    {TIME}", dry)
        self.assertIn("taken     lib/patchbay.py", dry)
        self.assertNotIn("# from the repository", (self.home / TIME).read_text())
        self.assertFalse((self.home / ".mindform" / "upgrade").exists())
        out = self.upgrade().stdout
        self.assertIn("The mind is told when its kernel starts.", out)
        text = (self.home / TIME).read_text()
        self.assertIn("time module (mine)", text)
        self.assertTrue(text.endswith("# from the repository\n"))
        self.assertIn("a change only the repository made", (self.home / "lib" / "patchbay.py").read_text())
        self.assertEqual(self.base()["commit"], new)
        (run,) = self.runs()
        self.assertIn("time module (mine)", (run / "before" / TIME).read_text())
        self.assertNotIn("# from the repository", (run / "before" / TIME).read_text())
        self.assertFalse((run / "stage").exists())
        told = self.notices()
        self.assertIn(f"Merged with your own changes: {TIME}.", told)
        self.assertIn("Taken from the repository (you had not changed them): lib/patchbay.py.", told)
        self.assertIn("your next dream commits it", told)
        self.assertTrue(os.access(self.home / "bin" / "pb", os.X_OK))
        self.assertIn("Nothing to take in", self.upgrade().stdout)  # the base moved on

    def test_a_conflict_leaves_the_body_its_own_version(self):
        line = "    out alarm   application/json"
        self.edit(self.home, TIME, line, "    out alarm   application/json   (the body's words)")
        self.edit(self.repo, f"body/{TIME}", line, "    out alarm   application/json   (the repository's words)")
        self.edit(self.repo, "body/kernel/prompt.py", "import base64", "import base64  # the repository")
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertIn(f"CONFLICT  {TIME} → .mindform/upgrade/", out)
        self.assertIn("(the body's words)", (self.home / TIME).read_text())
        self.assertNotIn("<<<<<<<", (self.home / TIME).read_text())
        (run,) = self.runs()
        beside = (run / TIME).read_text()
        for mark in ("<<<<<<< yours", "||||||| base", "=======", ">>>>>>> repository", "(the body's words)", "(the repository's words)"):
            self.assertIn(mark, beside)
        self.assertIn("import base64  # the repository", (self.home / "kernel" / "prompt.py").read_text())
        told = self.notices()
        self.assertIn(f"- {TIME}: both changed the same lines (1 conflict)", told)
        self.assertNotIn("kernel/ changed", told)  # no kernel ran: it starts with the new code
        self.assertIn("Your kernel and modules start with the new code.", told)
        self.assertIn("Nothing to take in", self.upgrade().stdout)  # what the mind leaves stands

    def test_a_new_module_and_removed_modules(self):
        echo = self.repo / "body" / "modules" / "echo"
        echo.mkdir()
        (echo / "node.py").write_text("print('echo')\n")
        (echo / "README.md").write_text("# echo\n")
        shutil.rmtree(self.repo / "body" / "modules" / "zulip")  # off in the body: it goes
        (self.repo / "body" / TIME).unlink()  # the body runs it: it stays
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertIn("added     modules/echo/node.py", out)
        self.assertIn("removed   modules/zulip/node.py", out)
        self.assertIn(f"kept      {TIME}  (the repository removed it; your settings enable its module)", out)
        self.assertEqual((self.home / "modules" / "echo" / "node.py").read_text(), "print('echo')\n")
        self.assertFalse((self.home / "modules" / "zulip").exists())
        self.assertTrue((self.home / TIME).exists())
        self.assertNotIn("[modules.echo]", (self.home / "mindform.toml").read_text())  # the settings are the mind's
        told = self.notices()
        self.assertIn("New from the repository: modules/echo/README.md, modules/echo/node.py.", told)
        self.assertIn(f"because your settings enable their module: {TIME}.", told)
        self.assertIn("Nothing to take in", self.upgrade().stdout)

    def test_a_body_without_a_recorded_base(self):
        first = self.base()["commit"]
        shutil.rmtree(self.home / ".mindform" / "base")
        (self.home / ".mindform" / "base.json").unlink()
        self.edit(self.home, TIME, FIRST, FIRST.replace("time module", "time module (mine)"))
        self.edit(self.repo, "body/kernel/prompt.py", "import base64", "import base64  # the repository")
        self.commit("v2")
        refused = self.upgrade(check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(f"--base {first[:7]}", refused.stderr)  # the closest commit
        self.assertFalse((self.home / ".mindform" / "base.json").exists())
        out = self.upgrade("--base", first[:7]).stdout
        self.assertIn("taken     kernel/prompt.py", out)
        self.assertIn(f"kept      {TIME}\n", out)  # only the body changed it
        self.assertIn("time module (mine)", (self.home / TIME).read_text())
        self.assertEqual(self.base()["commit"], git(self.repo, "rev-parse", "HEAD"))

    def test_code_that_fails_the_check_is_not_put_in_place(self):
        self.edit(self.repo, "body/kernel/main.py", "def check(home):", "def check(home)")
        self.commit("v2")
        before = self.base()
        result = self.upgrade(check=False)
        self.assertIn("does not pass the launcher's check, so nothing was changed", result.stderr)
        self.assertIn("def check(home):", (self.home / "kernel" / "main.py").read_text())
        self.assertEqual(self.base(), before)
        self.assertEqual(self.notices(), "")

    def test_the_manual_template_is_reported_not_merged(self):
        manual = (self.home / "CLAUDE.md").read_text()
        self.edit(self.repo, "body/CLAUDE.template.md", "# {{name}} 的手册\n", "# {{name}} 的手册\n\n新的一段。\n")
        self.commit("v2")
        self.upgrade()
        self.assertEqual((self.home / "CLAUDE.md").read_text(), manual)
        (run,) = self.runs()
        self.assertIn("+新的一段。", (run / "template.diff").read_text())
        self.assertIn("# upa 的手册", (run / "template.diff").read_text())
        self.assertTrue((run / "template" / "CLAUDE.template.md").exists())
        self.assertIn("The repository's template of a body changed outside the code (CLAUDE.template.md)", self.notices())

    def test_settings_the_body_lacks_are_reported(self):
        text = (self.home / "mindform.toml").read_text()
        start = text.index("[telemetry]")
        (self.home / "mindform.toml").write_text(text[:start] + "[telemetry]\n" + "\n".join(text[start:].splitlines()[2:]) + "\n")  # without enabled
        self.edit(self.repo, "body/kernel/prompt.py", "import base64", "import base64  # the repository")
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertIn("Settings the repository's template has and mindform.toml does not (not added): telemetry.enabled", out)
        self.assertIn("Settings the repository's template has and yours does not: telemetry.enabled.", self.notices())
        self.assertNotIn("enabled", (self.home / "mindform.toml").read_text().split("[telemetry]")[1])

    def test_the_look_is_the_mindforms_own_and_upgrade_leaves_it(self):
        # The body has the look it was born with (the same as the base); the repository draws a new one and changes
        # the code that draws skins, in the pet of MindKit. The code is taken; the look stays as it was, unmentioned.
        before = {p.name: p.read_bytes() for p in sorted((self.home / LOOK).iterdir())}
        self.assertEqual(before, {p.name: p.read_bytes() for p in sorted((self.repo / "body" / LOOK).iterdir())})
        manifest = json.loads((self.repo / "body" / LOOK / "skin.json").read_text())
        manifest["name"] = "Newer"
        (self.repo / "body" / LOOK / "skin.json").write_text(json.dumps(manifest))
        (self.repo / "body" / LOOK / "idle.png").write_bytes((self.repo / "body" / LOOK / "happy.png").read_bytes())
        (self.repo / "body" / LOOK / "extra.png").write_bytes(b"\x89PNG not really")
        self.edit(self.repo, f"{PET}/skin-src/make.py", "SCALE = 4", "SCALE = 4  # the repository")
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertIn("taken     modules/pet/skin-src/make.py", out)
        self.assertNotIn(LOOK + "/", out)
        self.assertEqual({p.name: p.read_bytes() for p in sorted((self.home / LOOK).iterdir())}, before)
        self.assertIn("SCALE = 4  # the repository", (self.home / "modules/pet/skin-src/make.py").read_text())
        self.assertNotIn(LOOK + "/", self.notices())
        (run,) = self.runs()
        self.assertFalse((run / LOOK).exists())  # nothing beside it either
        self.assertFalse((run / "template" / LOOK).exists())  # and it is not a change of the template

        # A look the body drew for itself, with the repository changing its own again: still no conflict.
        (self.home / LOOK / "idle.png").write_bytes(b"mine")
        (self.repo / "body" / LOOK / "idle.png").write_bytes(b"the repository's")
        self.commit("v3")
        self.assertIn("Nothing to take in", self.upgrade().stdout)
        self.assertEqual((self.home / LOOK / "idle.png").read_bytes(), b"mine")

    def test_repair_keeps_the_look_and_puts_back_the_pet(self):
        (self.home / LOOK / "idle.png").write_bytes(b"mine")
        self.edit(self.home, TIME, FIRST, FIRST.replace("time module", "time module (broken)"))
        (self.home / "modules" / "pet" / "node.py").write_text("broken(\n")
        out = self.boot("-C", str(self.home), "repair").stdout
        self.assertIn(f"its own {LOOK}/ stayed", out)
        self.assertEqual((self.home / TIME).read_text(), (self.repo / "body" / TIME).read_text())
        self.assertEqual((self.home / "modules" / "pet" / "node.py").read_text(), (self.repo / PET / "node.py").read_text())
        self.assertEqual((self.home / LOOK / "idle.png").read_bytes(), b"mine")
        self.assertIn(f"your own {LOOK}/ stayed", self.notices())
        self.assertIn("with pet from MindKit", self.notices())
        self.assertIn("Nothing to take in", self.upgrade().stdout)

    def test_the_pet_is_upgraded_from_mindkit(self):
        line = "SKIN_LIMIT = 8 * 1024 * 1024"
        self.edit(self.home, "modules/pet/node.py", "import argparse\n", "import argparse  # the body's own line\n")
        self.edit(self.repo, f"{PET}/node.py", line, line + "  # the repository")
        (self.repo / PET / "extra.py").write_text("# new in the pet\n")
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertIn("merged    modules/pet/node.py", out)
        self.assertIn("added     modules/pet/extra.py", out)
        text = (self.home / "modules" / "pet" / "node.py").read_text()
        self.assertIn("# the body's own line", text)
        self.assertIn(line + "  # the repository", text)
        self.assertIn("Nothing to take in", self.upgrade().stdout)

    def test_a_body_without_the_pet_does_not_get_it(self):
        shutil.rmtree(self.home / "modules" / "pet")
        self.edit(self.repo, f"{PET}/node.py", "SKIN_LIMIT = 8", "SKIN_LIMIT = 8  # the repository\nSKIN_LIMIT = 8")
        self.edit(self.repo, "body/kernel/prompt.py", "import base64", "import base64  # the repository")
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertNotIn("modules/pet", out)
        self.assertFalse((self.home / "modules" / "pet").exists())


class Running(unittest.TestCase):
    """An upgrade while the Mindform runs: modules are reloaded at once, the kernel only when asked."""

    def setUp(self):
        global PORT
        PORT += 10
        Upgrade.setUp(self)
        for key, value in (("agent.command", str(REPO / "tests" / "fake_claude.py")), ("agent.retry_seconds", 1),
                           ("patchbay.listen", f"127.0.0.1:{PORT}"), ("modules.time.port", PORT + 1),
                           ("modules.time.heartbeat_minutes", 600), ("modules.resource.port", PORT + 2)):  # fmt: skip
            self.boot("-C", str(self.home), "config", "set", key, json.dumps(value))
        self.launcher = subprocess.Popen([sys.executable, str(REPO / "system" / "launcher.py"), str(self.home)], env=self.env,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip

    tearDown = Upgrade.tearDown
    boot, upgrade, commit, edit = Upgrade.boot, Upgrade.upgrade, Upgrade.commit, Upgrade.edit

    def calls(self):
        path = self.home / ".mindform" / "fake-calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def control(self, request):
        import socket

        with socket.socket(socket.AF_UNIX) as sock:
            sock.connect(str(self.home / ".mindform" / "kernel.sock"))
            sock.sendall(json.dumps(request).encode() + b"\n")
            return json.loads(sock.makefile().readline())

    def until(self, condition, seconds=30, what="condition"):
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                if condition():
                    return
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.1)
        self.fail(f"timed out waiting for {what}")

    def test_modules_now_the_kernel_when_asked(self):
        self.until(lambda: len(self.calls()) >= 2 and not self.control({"cmd": "status"})["busy"], what="birth and waking")
        before = {row["name"]: row["pid"] for row in self.control({"cmd": "modules"})["modules"]}
        (self.repo / "body" / TIME).write_text((self.repo / "body" / TIME).read_text() + "# v2\n")
        self.edit(self.repo, "body/kernel/prompt.py", "import base64", "import base64  # v2")
        self.commit("v2")
        out = self.upgrade().stdout
        self.assertIn("The running kernel reloaded: restarted time. The mind is told now.", out)
        self.assertIn("kernel/ take effect when the kernel restarts", out)
        after = {row["name"]: row["pid"] for row in self.control({"cmd": "modules"})["modules"]}
        self.assertNotEqual(after["time"], before["time"])
        self.assertEqual(after["resource"], before["resource"])
        self.until(lambda: any("kernel/reload" in call["prompt"] for call in self.calls()), what="the mind told")
        told = next(call["prompt"] for call in self.calls() if "kernel/reload" in call["prompt"])
        self.assertIn("they take effect when your kernel restarts (`pb restart`", told)
        self.assertIn(f"Taken from the repository (you had not changed them): kernel/prompt.py, {TIME}.", told)
        self.assertEqual(list((self.home / ".mindform" / "notices").glob("*.md")), [])
        self.assertEqual(sum("kernel/boot" in call["prompt"] for call in self.calls()), 1)

        self.edit(self.repo, "body/kernel/prompt.py", "import base64  # v2", "import base64  # v3")
        self.commit("v3")
        out = self.upgrade("--restart").stdout
        self.assertIn("The kernel restarts when the current turn ends.", out)
        self.until(lambda: sum("kernel/boot" in call["prompt"] for call in self.calls()) == 2, what="the restarted kernel")
        told = [call["prompt"] for call in self.calls() if "kernel/reload" in call["prompt"]][-1]
        self.assertIn("your kernel restarts after this turn to load them", told)


if __name__ == "__main__":
    unittest.main()
