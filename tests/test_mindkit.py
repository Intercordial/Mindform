"""MindKit: `mindform kit`, a body older than MindKit brought into its layout by `upgrade`, and the launcher's roll-back
to the factory version with a body of MindKit installed.

The bodies are made as in test_upgrade.py: a repository of its own (the boot tool, body/ and mindkit/*/module/), and a
body made from it with `mindform init`, which installs the pet.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import importlib.util
from pathlib import Path
from unittest import mock

import test_upgrade
from test_pet import KEY, face_node
from test_upgrade import PET, REPO, git

LOOK = "look"
OLD = "modules/pet/skin"
GENERATE = REPO / PET / "skin-src" / "generate.py"
OWN_LOOK = REPO / PET / "skin-src" / "examples" / "calm-coat.json"  # a look of its own, not the slime


def files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(Path(folder).rglob("*")) if p.is_file()}


class Body(unittest.TestCase):
    """A repository and a body made from it, with the helpers of test_upgrade.Upgrade (but not its tests)."""

    setUp, tearDown = test_upgrade.Upgrade.setUp, test_upgrade.Upgrade.tearDown
    boot, upgrade, commit, edit = test_upgrade.Upgrade.boot, test_upgrade.Upgrade.upgrade, test_upgrade.Upgrade.commit, test_upgrade.Upgrade.edit
    notices, runs = test_upgrade.Upgrade.notices, test_upgrade.Upgrade.runs

    def config(self):
        with open(self.home / "mindform.toml", "rb") as handle:
            return tomllib.load(handle)

    def kit(self, *argv, check=True):
        return self.boot("-C", str(self.home), "kit", *argv, check=check)

    def check(self):
        result = subprocess.run([sys.executable, str(self.home / "kernel" / "main.py"), "--home", str(self.home), "--check"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

class Kit(Body):
    def test_a_new_body_has_the_pet_and_its_look(self):
        self.assertTrue((self.home / "modules" / "pet" / "node.py").exists())
        self.assertEqual(files(self.home / LOOK), files(self.repo / "body" / LOOK))
        self.assertFalse((self.home / OLD).exists())
        pet = self.config()["modules"]["pet"]
        self.assertEqual((pet["embodiment"], pet["enabled"], pet["skin"]), (True, False, "look"))
        self.assertIn("installed, off", self.kit("list").stdout)
        self.assertIn("The desktop pet", self.kit("list").stdout)

    def test_remove_and_add(self):
        (self.home / LOOK / "idle.png").write_bytes(b"mine")
        out = self.kit("remove", "pet").stdout
        self.assertIn("pet is out of upa", out)
        self.assertNotIn("pet", self.config()["modules"])
        self.assertFalse((self.home / "modules" / "pet").exists())
        (kept,) = (self.home / ".mindform" / "removed").iterdir()
        self.assertTrue((kept / "pet" / "node.py").exists())
        self.assertIn("[modules.pet]", (kept / "settings.toml").read_text())
        self.assertEqual((self.home / LOOK / "idle.png").read_bytes(), b"mine")  # the look stays: it is the Mindform's
        self.assertIn("Your look/ stays", self.notices())
        self.check()
        self.assertNotIn("installed", self.kit("list").stdout)
        self.edit(self.repo, f"{PET}/node.py", "SKIN_LIMIT = 8", "SKIN_LIMIT = 8  # v2\nSKIN_LIMIT = 8")
        self.commit("v2")
        self.assertNotIn("modules/pet", self.upgrade().stdout)  # what it does not have, it does not get
        self.assertFalse((self.home / "modules" / "pet").exists())
        self.assertIn("does not have pet", self.kit("remove", "pet", check=False).stderr)

        self.boot("-C", str(self.home), "config", "set", "modules.time.port", "8715")  # the pet's port is taken
        out = self.kit("add", "pet").stdout
        self.assertIn("pet is installed in upa: its module is in modules/pet/; its settings are in [modules.pet]; [modules.pet] enabled = true", out)
        self.assertIn("It needs PET_KEY", out)
        pet = self.config()["modules"]["pet"]
        self.assertEqual((pet["embodiment"], pet["enabled"], pet["skin"], pet["port"]), (True, True, "look", 8716))
        self.assertIn('skin = "look"                  # the Mindform\'s look', (self.home / "mindform.toml").read_text())  # as in defaults.toml
        self.assertLess((self.home / "mindform.toml").read_text().index("[modules.pet]"), (self.home / "mindform.toml").read_text().index("[telemetry]"))
        self.assertEqual((self.home / "modules" / "pet" / "node.py").read_text(), (self.repo / PET / "node.py").read_text())
        self.check()
        self.assertIn("installed, enabled", self.kit("list").stdout)
        self.assertIn("The owner installed the body pet from MindKit", self.notices())
        self.assertIn("Nothing to take in", self.upgrade().stdout)  # what it derives from is the repository's as it is now
        self.assertIn("upa has pet already", self.kit("add", "pet").stdout)
        self.assertIn("MindKit has no body 'robot' (it has: pet)", self.kit("add", "robot", check=False).stderr)


class OldBody(Body):
    """A body made before MindKit: its pet's code in modules/pet/, the look in modules/pet/skin/ (its own, drawn by
    generate.py), [modules.pet] without `embodiment` and with the old default `skin`, and the code it derives from in the
    layout of then."""

    def setUp(self):
        super().setUp()
        self.own = Path(tempfile.mkdtemp(prefix="mindform-own-look-"))
        subprocess.run([sys.executable, str(GENERATE), "--spec", str(OWN_LOOK), "--name", "Aki", "--out", str(self.own)],
                       check=True, capture_output=True)
        shutil.rmtree(self.home / LOOK)
        (self.home / "modules" / "pet" / "defaults.toml").unlink()
        shutil.copytree(self.own, self.home / OLD)
        text = (self.home / "mindform.toml").read_text()
        text = text.replace("embodiment = true              # a body of MindKit: where the Mindform is seen and touched\n", "")
        text = text.replace('skin = "look"                  # the Mindform\'s look, a folder of the body',
                            'skin = "modules/pet/skin"      # the look of the pet, a folder of the body')  # fmt: skip
        (self.home / "mindform.toml").write_text(text)
        self.assertNotIn("embodiment", text)
        base = self.home / ".mindform" / "base"
        (base / "modules" / "pet" / "defaults.toml").unlink()
        shutil.move(str(base / LOOK), str(base / OLD))  # the slime, which it was born with
        git(self.home, "add", "-A")
        git(self.home, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "an old body")

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.own, ignore_errors=True)

    def assert_moved(self):
        self.assertFalse((self.home / OLD).exists())
        self.assertEqual(files(self.home / LOOK), files(self.own))  # unchanged: its own look
        self.assertEqual(json.loads((self.home / LOOK / "skin.json").read_text())["name"], "Aki")
        pet = self.config()["modules"]["pet"]
        self.assertEqual((pet["embodiment"], pet["skin"]), (True, "look"))
        self.assertIn('skin = "look"      # the look of the pet', (self.home / "mindform.toml").read_text())  # its comment stays
        self.check()

    def test_upgrade_moves_the_look_and_marks_the_pet(self):
        dry = self.upgrade("--dry-run").stdout
        self.assertIn("added     modules/pet/defaults.toml", dry)
        self.assertIn("Into MindKit's layout: [modules.pet] embodiment = true (pet is a body of MindKit); modules/pet/skin/ moved to look/", dry)
        self.assertNotIn("modules/pet/skin/", dry.split("Into MindKit's layout")[0])  # the look is not code: not merged, not reported
        self.assertNotIn("modules.pet.embodiment", dry)  # not a missing setting: it is being set
        self.assertTrue((self.home / OLD).exists())
        self.assertFalse((self.home / LOOK).exists())

        out = self.upgrade().stdout
        self.assertIn("Into MindKit's layout", out)
        self.assert_moved()
        self.assertTrue((self.home / "modules" / "pet" / "defaults.toml").exists())
        (run,) = self.runs()
        self.assertFalse((run / "before" / OLD).exists())  # the look went to look/, not away with the code
        told = self.notices()
        self.assertIn("Your body was brought into the layout of MindKit", told)
        self.assertIn('[modules.pet] skin = "look"', told)
        self.assertIn("Into MindKit's layout", (run / "report.md").read_text())

        self.assertIn("Nothing to take in", self.upgrade().stdout)  # once is enough
        self.assert_moved()
        self.assert_the_pet_shows_it()

    def test_upgrade_with_nothing_else_to_take_in(self):
        (self.home / "modules" / "pet" / "defaults.toml").write_bytes((self.repo / PET / "defaults.toml").read_bytes())
        out = self.upgrade().stdout
        self.assertIn("Into MindKit's layout", out)
        self.assert_moved()
        self.assertIn("Nothing to take in", self.upgrade().stdout)

    def test_a_body_without_a_base_in_the_layout_of_then(self):
        # The repository at a commit before MindKit: the pet in body/modules/pet/ with the slime in skin/.
        keep = Path(tempfile.mkdtemp(prefix="mindform-keep-"))
        self.addCleanup(shutil.rmtree, keep, True)
        shutil.move(str(self.repo / "mindkit"), str(keep / "mindkit"))
        shutil.move(str(self.repo / "body" / LOOK), str(keep / LOOK))
        shutil.copytree(keep / "mindkit" / "pet" / "module", self.repo / "body" / "modules" / "pet")
        (self.repo / "body" / "modules" / "pet" / "defaults.toml").unlink()
        shutil.copytree(keep / LOOK, self.repo / "body" / OLD)
        old = self.commit("before MindKit")
        shutil.rmtree(self.repo / "body" / "modules" / "pet")
        shutil.move(str(keep / "mindkit"), str(self.repo / "mindkit"))
        shutil.move(str(keep / LOOK), str(self.repo / "body" / LOOK))
        self.commit("MindKit")
        shutil.rmtree(self.home / ".mindform" / "base")
        (self.home / ".mindform" / "base.json").unlink()

        refused = self.upgrade(check=False)
        self.assertIn(f"--base {old[:7]}", refused.stderr)  # the closest: the pet's code was alike there
        out = self.upgrade("--base", old[:7]).stdout
        self.assertIn("added     modules/pet/defaults.toml", out)
        self.assertNotIn("modules/pet/node.py", out)  # the same then and now, wherever it was kept
        self.assert_moved()
        self.assertIn("Nothing to take in", self.upgrade().stdout)

    def test_a_body_with_both_keeps_both(self):
        shutil.copytree(self.home / OLD, self.home / LOOK)
        (self.home / OLD / "idle.png").write_bytes(b"the old one")
        out = self.upgrade().stdout
        self.assertNotIn("moved to look/", out)
        self.assertEqual((self.home / OLD / "idle.png").read_bytes(), b"the old one")  # not code: not removed
        self.assertEqual(self.config()["modules"]["pet"]["skin"], "modules/pet/skin")  # what it shows is its choice

    def test_repair_brings_it_into_the_layout_too(self):
        out = self.boot("-C", str(self.home), "repair").stdout
        self.assertIn("Into MindKit's layout", out)
        self.assert_moved()
        self.assertIn("Your body was brought into MindKit's layout", self.notices())

    def assert_the_pet_shows_it(self):
        """The pet module, with the body's settings, sends the look to a face."""
        pet = dict(self.config()["modules"]["pet"], face_listen="127.0.0.1:19391", poll_seconds=0.1)
        env = dict(os.environ, PYTHONPATH=str(REPO / "body" / "lib"), PET_KEY=KEY, MINDFORM_HOME=str(self.home))
        data = Path(tempfile.mkdtemp(prefix="mindform-pet-"))
        self.addCleanup(shutil.rmtree, data, True)
        module = subprocess.Popen([sys.executable, str(self.home / "modules" / "pet" / "node.py"), "--port", "19390", "--data", str(data), "--config", json.dumps(pet)],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip

        async def face():
            import urllib.parse

            node = face_node()
            node.dial(f"ws://127.0.0.1:19391/?key={urllib.parse.quote(KEY, safe='')}")
            try:
                for _ in range(200):
                    if node.seen("skin"):
                        return node.seen("skin")[-1]
                    await asyncio.sleep(0.1)
            finally:
                await node.close()

        try:
            skin = asyncio.run(face())
        finally:
            module.terminate()
            module.wait(10)
        self.assertIsNotNone(skin, "no skin came")
        self.assertEqual(skin["manifest"]["name"], "Aki")


def load_launcher():
    spec = importlib.util.spec_from_file_location("mindform_launcher", REPO / "system" / "launcher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RollBack(Body):
    """The launcher's roll-back to the factory version puts back the modules of the bodies of MindKit the body has,
    from mindkit/, and leaves the Mindform's look."""

    def test_the_factory_version_keeps_the_pet_and_the_look(self):
        launcher = load_launcher()
        self.boot("-C", str(self.home), "config", "set", "modules.pet.enabled", "true")
        (self.home / LOOK / "idle.png").write_bytes(b"mine")
        (self.home / "modules" / "pet" / "node.py").write_text("def broken(:\n")
        with mock.patch.object(launcher, "FACTORY", REPO / "body"), mock.patch.object(launcher, "KIT", REPO / "mindkit"):
            starter = launcher.Launcher(self.home)
            self.assertFalse(starter.check()[0])
            self.assertTrue(starter.roll_back("the pet is broken"))
        self.assertEqual((self.home / "modules" / "pet" / "node.py").read_text(), (REPO / PET / "node.py").read_text())
        self.assertEqual((self.home / LOOK / "idle.png").read_bytes(), b"mine")
        self.assertIn("back to the factory version", self.notices())
        (kept,) = (self.home / ".mindform" / "broken").iterdir()
        self.assertEqual((kept / "modules" / "pet" / "node.py").read_text(), "def broken(:\n")
        self.assertFalse((kept / LOOK).exists())  # not code: neither kept nor replaced

    def test_without_the_pet_none_comes(self):
        launcher = load_launcher()
        self.boot("-C", str(self.home), "kit", "remove", "pet")
        (self.home / "kernel" / "store.py").write_text("import nothing_here\n")
        with mock.patch.object(launcher, "FACTORY", REPO / "body"), mock.patch.object(launcher, "KIT", REPO / "mindkit"):
            self.assertTrue(launcher.Launcher(self.home).roll_back("broken"))
        self.assertFalse((self.home / "modules" / "pet").exists())


if __name__ == "__main__":
    unittest.main()
