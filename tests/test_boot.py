"""The boot tool and Docker: where the image comes from (pulled or built), how the agent logs in, and what keeps two
Mindforms on one host apart. Docker is a stand-in (`Docker`) that the boot tool reaches through its `run`; git is
real."""

import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from importlib.machinery import SourceFileLoader
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

loader = SourceFileLoader("mindform_boot", str(REPO / "mindform"))
mf = importlib.util.module_from_spec(importlib.util.spec_from_loader("mindform_boot", loader))
loader.exec_module(mf)


def git(cwd, *argv):
    return subprocess.run(["git", "-C", str(cwd), *argv], capture_output=True, text=True, check=True).stdout.strip()


class Docker:
    """Docker as the boot tool sees it: local images, a registry, containers. Each call is kept in `calls`."""

    REVISION = '{{index .Config.Labels "org.opencontainers.image.revision"}}'

    def __init__(self):
        self.images = {}  # name -> labels
        self.registry = {}  # name -> labels
        self.containers = {}  # name -> {"status", "labels", "ports": {"8716/tcp": [{"HostIp", "HostPort"}]}}
        self.calls = []
        self.real = mf.run

    def __call__(self, *argv, check=True, capture=False, **kw):
        if argv[0] != "docker":
            return self.real(*argv, check=check, capture=capture, **kw)
        self.calls.append(list(argv[1:]))
        code, out, err = self.handle(list(argv[1:]))
        if check and code:
            mf.die(f"`{' '.join(argv[:3])} …` failed:\n{err}")
        return subprocess.CompletedProcess(argv, code, out, err)

    def handle(self, argv):
        verb = argv[0]
        if verb == "version":
            return 0, "29.4\n", ""
        if verb == "pull":
            name = argv[-1]
            if name not in self.registry:
                return 1, "", f"Error response from daemon: manifest for {name} not found: manifest unknown"
            self.images[name] = dict(self.registry[name])
            return 0, name + "\n", ""
        if verb == "build":
            self.images[argv[argv.index("-t") + 1]] = {}
            return 0, "", ""
        if verb == "tag":
            self.images[argv[2]] = dict(self.images[argv[1]])
            return 0, "", ""
        if verb == "image" and argv[1] == "inspect":
            name = argv[-1]
            if name not in self.images:
                return 1, "", f"Error: No such image: {name}"
            if self.REVISION in argv:
                return 0, self.images[name].get("org.opencontainers.image.revision", "") + "\n", ""
            return 0, "[]\n", ""
        if verb == "inspect":
            name, form = argv[-1], argv[argv.index("-f") + 1]
            box = self.containers.get(name)
            if box is None:
                return 1, "", f"Error: No such object: {name}"
            value = {
                "{{.State.Status}}": box["status"],
                "{{json .Config.Labels}}": json.dumps(box.get("labels", {})),
                "{{json .HostConfig.PortBindings}}": json.dumps(box.get("ports", {})),
            }[form]
            return 0, value + "\n", ""
        if verb == "ps":
            rows = [
                {"name": name, "home": box.get("labels", {}).get("mindform.home", ""), "ports": box.get("ports", {})}
                for name, box in self.containers.items()
                if box["status"] == "running" or "-a" in argv
            ]
            return 0, "".join(json.dumps(row) + "\n" for row in rows), ""
        if verb == "run":
            name = argv[argv.index("--name") + 1]
            labels = dict(argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "--label")
            ports = {}
            for i, a in enumerate(argv):
                if a == "-p":
                    host, _, inner = argv[i + 1].rpartition(":")
                    address, _, port = host.rpartition(":")
                    ports.setdefault(f"{inner}/tcp", []).append({"HostIp": address.strip("[]"), "HostPort": port})
            self.containers[name] = {"status": "running", "labels": labels, "ports": ports}
            return 0, "abc123\n", ""
        if verb in ("start", "stop"):
            self.containers[argv[-1]]["status"] = "running" if verb == "start" else "exited"
            return 0, "", ""
        if verb == "rm":
            self.containers.pop(argv[-1], None)
            return 0, "", ""
        raise AssertionError(f"the stand-in does not know `docker {' '.join(argv)}`")


class WithDocker(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-boot-test-"))
        self.docker = Docker()
        which = shutil.which
        patches = [
            unittest.mock.patch.object(mf, "run", self.docker),
            unittest.mock.patch.object(mf.shutil, "which", lambda name, **kw: "/usr/bin/docker" if name == "docker" else which(name, **kw)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def quietly(self, call, *args):
        """-> (what it printed, the SystemExit's message or None)"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                call(*args)
            except SystemExit as exc:
                return out.getvalue(), str(exc.code)
        return out.getvalue(), None


class Image(WithDocker):
    """`mindform build`: the published image of this commit, else of this version when it is made of the same files,
    else a build here."""

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        for path, text in (("VERSION", "9.9.9\n"), ("system/Dockerfile", "FROM scratch\n"), ("body/kernel/main.py", "1\n"),
                           ("body/creed/README.md", "memories\n"), ("mindkit/pet/module/node.py", "1\n"), ("mindkit/pet/macos/App.swift", "1\n")):  # fmt: skip
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text)
        git(self.repo, "init", "-q", "-b", "main")
        self.commit("one")
        for name, value in (("REPO", self.repo), ("VERSION", "9.9.9"), ("IMAGE", "mindform:9.9.9"), ("REGISTRY", "ghcr.io/example/mindform")):
            patch = unittest.mock.patch.object(mf, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def commit(self, message):
        git(self.repo, "add", "-A")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def publish(self, tag, commit):
        self.docker.registry[f"ghcr.io/example/mindform:{tag}"] = {"org.opencontainers.image.revision": commit}

    def build(self, **flags):
        return self.quietly(mf.cmd_build, argparse.Namespace(**{"local": False, "pull": False, **flags}))

    def built_here(self):
        return any(call[0] == "build" for call in self.docker.calls)

    def test_the_image_of_this_commit(self):
        head = git(self.repo, "rev-parse", "HEAD")
        self.publish(f"sha-{head[:7]}", head)
        self.publish("9.9.9", "0" * 40)  # of another commit: not looked at
        out, error = self.build()
        self.assertIsNone(error)
        self.assertIn(f"mindform:9.9.9 is ghcr.io/example/mindform:sha-{head[:7]} (commit {head[:12]})", out)
        self.assertEqual(self.docker.images["mindform:9.9.9"]["org.opencontainers.image.revision"], head)
        self.assertFalse(self.built_here())
        self.assertNotIn(["pull", "-q", "ghcr.io/example/mindform:9.9.9"], self.docker.calls)

    def test_the_image_of_this_version_when_it_is_made_of_the_same(self):
        first = git(self.repo, "rev-parse", "HEAD")
        self.publish("9.9.9", first)
        (self.repo / "body" / "creed" / "README.md").write_text("other memories\n")  # not in the image
        (self.repo / "mindkit" / "pet" / "macos" / "App.swift").write_text("2\n")  # a front end: not in the image
        self.commit("two")
        out, error = self.build()
        self.assertIsNone(error)
        self.assertIn(f"is ghcr.io/example/mindform:9.9.9 (commit {first[:12]})", out)
        self.assertFalse(self.built_here())

    def test_built_here_when_the_published_image_differs(self):
        first = git(self.repo, "rev-parse", "HEAD")
        self.publish("9.9.9", first)
        (self.repo / "mindkit" / "pet" / "module" / "node.py").write_text("2\n")  # in the image
        self.commit("two")
        out, error = self.build()
        self.assertIsNone(error)
        self.assertIn("whose image differs from this checkout's", out)
        self.assertTrue(self.built_here())
        self.publish("9.9.9", "f" * 40)  # a commit this clone does not have
        self.docker.calls.clear()
        out, _ = self.build()
        self.assertIn(f"made from {'f' * 12}", out)
        self.assertTrue(self.built_here())

    def test_built_here_with_changes_not_committed(self):
        head = git(self.repo, "rev-parse", "HEAD")
        self.publish(f"sha-{head[:7]}", head)
        (self.repo / "system" / "Dockerfile").write_text("FROM scratch\nRUN true\n")
        out, error = self.build()
        self.assertIsNone(error)
        self.assertIn("this checkout has changes to what goes into the image", out)
        self.assertTrue(self.built_here())
        self.assertFalse(any(call[0] == "pull" for call in self.docker.calls))
        _, error = self.build(pull=True)
        self.assertIn("no published image to pull", error)

    def test_nothing_published(self):
        out, error = self.build()
        self.assertIsNone(error)
        self.assertIn("manifest unknown", out)
        self.assertTrue(self.built_here())
        self.docker.calls.clear()
        _, error = self.build(pull=True)
        self.assertIn("no published image to pull", error)
        self.assertFalse(self.built_here())

    def test_local_and_no_registry(self):
        head = git(self.repo, "rev-parse", "HEAD")
        self.publish(f"sha-{head[:7]}", head)
        self.build(local=True)
        self.assertEqual([call[0] for call in self.docker.calls], ["build"])
        self.docker.calls.clear()
        with unittest.mock.patch.object(mf, "REGISTRY", ""):
            out, _ = self.build()
        self.assertIn("MINDFORM_REGISTRY is empty", out)
        self.assertEqual([call[0] for call in self.docker.calls], ["build"])

    def test_not_a_git_checkout(self):
        shutil.rmtree(self.repo / ".git")
        self.publish("9.9.9", "a" * 40)
        out, error = self.build()
        self.assertIsNone(error)
        self.assertIn("is ghcr.io/example/mindform:9.9.9", out)
        self.assertEqual(self.docker.calls[0], ["pull", "-q", "ghcr.io/example/mindform:9.9.9"])


class Bodies(WithDocker):
    """Bodies made with `mindform init`, and the boot tool's commands on them."""

    def boot(self, *argv):
        """-> (what it printed, the SystemExit's message or None)"""
        with unittest.mock.patch.object(mf.sys, "argv", ["mindform", *argv]), unittest.mock.patch.object(mf, "talking", lambda: False):
            return self.quietly(mf.main)

    def make(self, name, *argv):
        (self.tmp / "seed.md").write_text(f"你叫 {name}。\n")
        home = self.tmp / name
        out, error = self.boot("init", str(home), "--name", name, "--description", str(self.tmp / "seed.md"), "--owner", "Aki", "--timezone", "UTC", *argv)
        self.assertIsNone(error, out)
        return home

    def secrets(self, home):
        return dict(line.split("=", 1) for line in (home / ".mindform" / "secrets.env").read_text().splitlines())

    def config(self, home):
        return mf.Body(home).config


class Auth(Bodies):
    """`mindform auth [--api-key]`: the one stored last is the one the agent logs in with, and no secret is shown."""

    TOKEN, KEY = "sk-ant-oat01-the-token", "sk-ant-api03-the-key"

    def setUp(self):
        super().setUp()
        (self.tmp / "token").write_text(self.TOKEN + "\n")
        (self.tmp / "key").write_text(self.KEY + "\n")

    def test_the_last_one_stored_is_used(self):
        home = self.make("aki", "--oauth-token-file", str(self.tmp / "token"))
        self.assertEqual(self.config(home)["agent"]["auth"], "")
        out, error = self.boot("-C", str(home), "auth", "--api-key", "--token-file", str(self.tmp / "key"))
        self.assertIsNone(error)
        self.assertIn('agent.auth = "api_key"', out)
        self.assertIn("The OAuth token (a Claude subscription) stays; `mindform config set agent.auth oauth` goes back to it.", out)
        self.assertEqual(self.secrets(home), {"CLAUDE_CODE_OAUTH_TOKEN": self.TOKEN, "ANTHROPIC_API_KEY": self.KEY})
        self.assertEqual(self.config(home)["agent"]["auth"], "api_key")
        self.assertIn("# how it logs in", (home / "mindform.toml").read_text())  # the comment stays
        out, _ = self.boot("-C", str(home), "auth", "--token-file", str(self.tmp / "token"))
        self.assertEqual(self.config(home)["agent"]["auth"], "oauth")
        self.assertIn("The API key (billed per token) stays", out)
        notices = "".join(path.read_text() for path in sorted((home / ".mindform" / "notices").glob("*.md")))
        self.assertIn("the API key the agent logs in with", notices)
        self.assertIn("the OAuth token the agent logs in with", notices)
        for text in (out, notices):
            self.assertNotIn(self.KEY, text)
            self.assertNotIn(self.TOKEN, text)

    def test_one_alone_needs_no_choice(self):
        home = self.make("aki", "--api-key-file", str(self.tmp / "key"))
        self.assertEqual(self.secrets(home), {"ANTHROPIC_API_KEY": self.KEY})
        self.assertEqual(self.config(home)["agent"]["auth"], "")
        out, _ = self.boot("-C", str(home), "auth", "--api-key", "--token-file", str(self.tmp / "key"))
        self.assertNotIn("agent.auth", out)
        self.assertEqual(self.config(home)["agent"]["auth"], "")

    def test_the_wrong_kind_is_refused(self):
        home = self.make("aki")
        _, error = self.boot("-C", str(home), "auth", "--api-key", "--token-file", str(self.tmp / "token"))
        self.assertIn("that is an OAuth token (sk-ant-oat…), not the API key: `mindform auth` without --api-key", error)
        _, error = self.boot("-C", str(home), "auth", "--token-file", str(self.tmp / "key"))
        self.assertIn("that is an API key (sk-ant-api…), not the OAuth token: `mindform auth --api-key`", error)
        self.assertFalse((home / ".mindform" / "secrets.env").exists())

    def test_doctor_status_and_start_say_how_it_logs_in(self):
        home = self.make("aki", "--api-key-file", str(self.tmp / "key"))
        out, _ = self.boot("-C", str(home), "doctor")
        self.assertIn("ok    the agent logs in with the API key (billed per token)", out)
        self.assertIn("ok    the body's kernel knows API keys", out)
        out, _ = self.boot("-C", str(home), "status")
        self.assertIn("login      the API key (billed per token)", out)
        agent = home / "kernel" / "agent.py"  # a kernel from before API keys
        agent.write_text(agent.read_text().replace("ANTHROPIC_API_KEY", "SOMETHING_ELSE"))
        out, _ = self.boot("-C", str(home), "doctor")
        self.assertIn("FAIL  the body's kernel knows API keys (else `mindform upgrade`)", out)
        mf.write_setting(mf.Body(home), "agent.auth", "oauth")
        out, _ = self.boot("-C", str(home), "doctor")
        self.assertIn('FAIL  agent.auth is "oauth", and its secret CLAUDE_CODE_OAUTH_TOKEN is not set: `mindform auth`', out)
        _, error = self.boot("-C", str(home), "start")
        self.assertIn("its secret CLAUDE_CODE_OAUTH_TOKEN is not set", error)
        (home / ".mindform" / "secrets.env").unlink()
        mf.write_setting(mf.Body(home), "agent.auth", "")
        out, _ = self.boot("-C", str(home), "status")
        self.assertIn("login      PROBLEM: nothing for the agent to log in with", out)
        _, error = self.boot("-C", str(home), "start")
        self.assertIn("nothing for the agent to log in with: `mindform auth` (a Claude subscription's token) or `mindform auth --api-key`", error)
        self.assertFalse(any(call[0] == "run" for call in self.docker.calls))
        for text in (out, error):
            self.assertNotIn(self.KEY, text)


if __name__ == "__main__":
    unittest.main()
