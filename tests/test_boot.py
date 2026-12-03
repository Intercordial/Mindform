"""The boot tool and Docker: where the image comes from (pulled or built), how the agent logs in, and what keeps two
Mindforms on one host apart. Docker is a stand-in (`Docker`) that the boot tool reaches through its `run`; git is
real."""

import argparse
import ast
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
        self.fail_run = None  # what `docker run` fails with, after it made the container (as Docker does)
        self.daemon = None  # what `docker version` complains of: None (it answers), or what Docker says
        self.lock_probe = 1  # how the lock probe in a running container exits: 0 the launcher holds the lock, 1 not
        self.kernel = []  # the requests the kernel in the container was sent, on its control socket
        self.reply = {"started": [], "stopped": [], "restarted": [], "applied": [], "needs_restart": []}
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
            return (1, "", self.daemon) if self.daemon else (0, "29.4\n", "")
        if verb == "exec":
            rest = argv[1:]
            while rest[0].startswith("-"):
                rest = rest[2:] if rest[0] == "--user" else rest[1:]
            name, command = rest[0], rest[1:]
            if self.containers.get(name, {}).get("status") != "running":
                return 1, "", f"Error response from daemon: container {name} is not running"
            if command[:3] == ["python3", "-c", mf.LOCK_PROBE]:
                assert command[3] == "/mind/.mindform/lock", command
                return self.lock_probe, "", "" if self.lock_probe in (0, 1) else "OCI runtime exec failed"
            if command[:3] == ["python3", "-c", mf.CONTROL]:
                self.kernel.append(json.loads(command[4]))
                return 0, json.dumps(self.reply) + "\n", ""
            return 0, json.dumps({"status": "idle", "born": True}) + "\n", ""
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
            form = argv[argv.index("-f") + 1]
            names = argv[argv.index("-f") + 2 :]
            if any(name not in self.containers for name in names):
                return 1, "", f"Error: No such object: {names[0]}"
            lines = []
            for name in names:
                box = self.containers[name]
                labels, ports = json.dumps(box.get("labels", {})), json.dumps(box.get("ports", {}))
                lines.append({
                    "{{.State.Status}} {{json .Config.Labels}}": f"{box['status']} {labels}",
                    "{{json .Config.Labels}}": labels,
                    "{{json .HostConfig.PortBindings}}": ports,
                }.get(form) or form.replace("{{json .Name}}", json.dumps("/" + name)).replace("{{json .Config.Labels}}", labels)
                    .replace("{{json .State.Status}}", json.dumps(box["status"])).replace("{{json .HostConfig.PortBindings}}", ports))  # fmt: skip
            return 0, "".join(line + "\n" for line in lines), ""
        if verb == "ps":
            assert argv[1:] == ["-aq", "--filter", "label=mindform.home"], argv
            return 0, "".join(name + "\n" for name, box in self.containers.items() if "mindform.home" in box.get("labels", {})), ""
        if verb == "run":
            name = argv[argv.index("--name") + 1]
            if name in self.containers:
                return 125, "", f'Error response from daemon: Conflict. The container name "/{name}" is already in use'
            if self.fail_run:
                self.containers[name] = {"status": "created", "labels": {}}
                return 125, "", self.fail_run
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
        self.reach = {}  # the addresses `doctor` cannot reach -> why
        patches = [
            unittest.mock.patch.object(mf, "run", self.docker),
            unittest.mock.patch.object(mf.shutil, "which", lambda name, **kw: "/usr/bin/docker" if name == "docker" else which(name, **kw)),
            unittest.mock.patch.object(mf, "reachable", lambda url, timeout=6: self.reach.get(url)),
            unittest.mock.patch.object(mf, "MAC", False),
            unittest.mock.patch.dict(os.environ),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("MINDFORM_HOME", None)
        mf.docker_problem.cache_clear()  # asked once per run of the tool: once per test
        self.addCleanup(mf.docker_problem.cache_clear)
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
        mf.docker_problem()  # asked once, before the calls these tests look at
        self.docker.calls.clear()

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
        self.boot_out = out
        return home

    def box(self, name, home, status="running", ports=(), **labels):
        """A container of a Mindform, as `mindform start` makes it: ports as ("127.0.0.1", 8716)."""
        bindings = {}
        for address, port in ports:
            bindings.setdefault(f"{port}/tcp", []).append({"HostIp": address, "HostPort": str(port)})
        self.docker.containers[name] = {"status": status, "labels": {"mindform.home": str(home), **labels}, "ports": bindings}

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


class TwoOnOneHost(Bodies):
    """Two Mindforms on one host: each its own container, and its own ports on the host."""

    def setUp(self):
        super().setUp()
        (self.tmp / "token").write_text("sk-ant-oat01-t\n")
        self.listening = []
        self.addCleanup(lambda: [sock.close() for sock in self.listening])

    def make(self, name, *argv, pet=None):
        argv = [*argv, "--oauth-token-file", str(self.tmp / "token")]
        if pet is not None:
            answers = self.tmp / f"{name}.toml"
            answers.write_text("[pet]\n" + (f'publish = "{pet}"\n' if pet else ""))
            argv += ["--answers", str(answers)]
        else:
            argv += ["--kit", ""]
        return super().make(name, *argv)

    def listen(self):
        """A port of this host that something listens on."""
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        self.listening.append(sock)
        return sock.getsockname()[1]

    def free(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def runs(self):
        return [call for call in self.docker.calls if call[0] == "run"]

    def test_a_name_another_mindform_has(self):
        aki = self.make("aki")
        self.boot("-C", str(aki), "start")
        copy = self.tmp / "copy"
        shutil.copytree(aki, copy)  # the same name: a copy, say, to make a second Mindform from
        _, error = self.boot("-C", str(copy), "start")
        self.assertIn(f"the container mindform-aki belongs to another Mindform, in {aki}", error)
        self.assertIn("mindform config set mind.container mindform-aki-2", error)
        out, _ = self.boot("-C", str(copy), "status")
        self.assertIn("container  foreign", out)
        out, _ = self.boot("-C", str(copy), "stop")
        self.assertIn("is not running: the container mindform-aki belongs to another Mindform", out)
        self.assertEqual(self.docker.containers["mindform-aki"]["status"], "running")  # the other one is left alone
        _, error = self.boot("-C", str(copy), "say", "hello")
        self.assertIn("belongs to another Mindform", error)
        out, _ = self.boot("-C", str(copy), "doctor")
        self.assertIn("FAIL  the container mindform-aki belongs to another Mindform", out)
        self.boot("-C", str(copy), "config", "set", "mind.container", "mindform-aki-2")
        out, error = self.boot("-C", str(copy), "start")
        self.assertIsNone(error, out)
        self.assertEqual(self.docker.containers["mindform-aki-2"]["labels"]["mindform.home"], str(copy))
        self.assertEqual(self.runs()[-1][self.runs()[-1].index("--hostname") + 1], "aki")

    def test_a_body_that_was_moved_gets_a_new_container(self):
        port = self.listen()  # the old container, still up, holds the pet's port
        home = self.make("aki", pet=f"127.0.0.1:{port}")
        self.box("mindform-aki", self.tmp / "gone", ports=[("127.0.0.1", port)], **{"mindform.root": "1"})
        out, error = self.boot("-C", str(home), "start")
        self.assertIsNone(error, out)
        self.assertIn(f"was made for {self.tmp / 'gone'}, where this body is no longer: a new one is made", out)
        self.assertEqual(self.docker.containers["mindform-aki"]["labels"]["mindform.home"], str(home))
        self.assertIn("MINDFORM_ROOT=1", self.runs()[-1])  # what the owner granted stays
        self.assertIn(["rm", "-f", "mindform-aki"], self.docker.calls)

    def test_a_port_another_mindform_publishes(self):
        port = self.free()
        aki = self.make("aki", pet=f"127.0.0.1:{port}")
        self.box("mindform-aki", aki, ports=[("127.0.0.1", port)])
        alice = self.make("alice", pet=f"0.0.0.0:{port}")  # all addresses meet 127.0.0.1
        _, error = self.boot("-C", str(alice), "start")
        self.assertIn(f"modules.pet.publish = '0.0.0.0:{port}': the Mindform in {aki} (container mindform-aki) publishes it", error)
        self.assertRegex(error, rf"Another port: mindform config set modules.pet.publish 0\.0\.0\.0:{port + 1}\d*")
        self.assertEqual(self.runs(), [])
        out, _ = self.boot("-C", str(alice), "doctor")
        self.assertIn(f"FAIL  modules.pet.publish 0.0.0.0:{port}: the Mindform in {aki}", out)
        self.docker.containers["mindform-aki"]["status"] = "exited"  # stopped, it takes the port back when it starts
        _, error = self.boot("-C", str(alice), "start")
        self.assertIn("(container mindform-aki, exited) publishes it", error)
        del self.docker.containers["mindform-aki"]["ports"][f"{port}/tcp"]  # its container does not, its settings do
        _, error = self.boot("-C", str(alice), "start")
        self.assertIn("(container mindform-aki, exited) by its settings publishes it", error)

    def test_a_port_something_else_listens_on(self):
        port = self.listen()
        home = self.make("aki", pet=f"127.0.0.1:{port}")
        self.assertIn(f"Note: 127.0.0.1:{port} is taken (something on this host listens on 127.0.0.1:{port})", self.boot_out)
        _, error = self.boot("-C", str(home), "start")
        self.assertIn(f"modules.pet.publish = '127.0.0.1:{port}': something on this host listens on 127.0.0.1:{port}", error)
        self.assertEqual(self.runs(), [])
        self.boot("-C", str(home), "config", "set", "patchbay.publish", f"127.0.0.1:{port}")  # and the node on the same
        self.listening.pop().close()
        _, error = self.boot("-C", str(home), "start")
        self.assertIn(f"modules.pet.publish = '127.0.0.1:{port}': patchbay.publish publishes it too", error)
        self.boot("-C", str(home), "config", "set", "patchbay.publish", f"127.0.0.1:{self.free()}")
        out, error = self.boot("-C", str(home), "start")
        self.assertIsNone(error, out)
        self.assertEqual(len(self.runs()), 1)
        out, _ = self.boot("-C", str(home), "doctor")  # its own container holds them: that is no conflict
        self.assertIn("ok    the host ports it publishes are free, or its own", out)

    def test_the_wizard_takes_a_free_port_for_the_pet(self):
        aki = self.make("aki", pet=f"127.0.0.1:8716")
        self.box("mindform-aki", aki, ports=[("127.0.0.1", 8716)])
        alice = self.make("alice", pet="")  # the default
        publish = self.config(alice)["modules"]["pet"]["publish"]
        self.assertNotEqual(publish, "127.0.0.1:8716")
        self.assertTrue(publish.startswith("127.0.0.1:87"), publish)

    def test_a_port_taken_while_the_container_is_made(self):
        home = self.make("aki")
        self.docker.fail_run = "Error response from daemon: driver failed programming external connectivity: Bind for 127.0.0.1:8716 failed: port is already allocated"
        _, error = self.boot("-C", str(home), "start")
        self.assertIn("the container could not be made:\nError response from daemon: driver failed", error)
        self.assertNotIn("mindform-aki", self.docker.containers)  # not left behind, half made

    def test_the_host_side_of_a_binding(self):
        self.assertEqual(mf.host_side("127.0.0.1:8716:8716"), ("127.0.0.1", 8716))
        self.assertEqual(mf.host_side("8717:8716"), ("0.0.0.0", 8717))
        self.assertEqual(mf.host_side("[::]:9000:8700"), ("::", 9000))
        self.assertTrue(mf.overlap(("0.0.0.0", 1), ("100.64.0.1", 1)))
        self.assertTrue(mf.overlap(("::", 1), ("127.0.0.1", 1)))
        self.assertFalse(mf.overlap(("127.0.0.1", 1), ("100.64.0.1", 1)))
        self.assertFalse(mf.overlap(("127.0.0.1", 1), ("127.0.0.1", 2)))


class OldPython(unittest.TestCase):
    """A Python older than 3.11 hears which it needs, and how to get it, before anything fails."""

    def test_it_says_what_it_needs(self):
        path = str(REPO / "mindform")
        code = ("import sys\nsys.version_info = (3, 9, 6, 'final', 0)\nsys.argv = ['./mindform', 'doctor']\n"
                f"exec(compile(open({path!r}).read(), {path!r}, 'exec'), {{'__name__': '__main__', '__file__': {path!r}}})\n")  # fmt: skip
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("mindform: this tool needs Python 3.11 or newer, and this is Python 3.9", result.stderr)
        self.assertIn("brew install python", result.stderr)
        self.assertIn("python3.11 ./mindform", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_an_old_python_can_read_it(self):
        """The guard runs only if the whole file parses: no syntax newer than 3.9's (macOS's)."""
        ast.parse((REPO / "mindform").read_text(), feature_version=(3, 9))
        head = (REPO / "mindform").read_text().split("import argparse")[0]
        self.assertIn("if sys.version_info < (3, 11):", head)
        self.assertNotIn("tomllib", head.replace("(tomllib is 3.11's)", ""))


class DockerProblems(Bodies):
    """No docker, a daemon that is down, or one the user may not use: each said plainly, before anything is done."""

    def setUp(self):
        super().setUp()
        (self.tmp / "token").write_text("sk-ant-oat01-t\n")
        self.home = self.make("aki", "--oauth-token-file", str(self.tmp / "token"), "--kit", "")
        mf.docker_problem.cache_clear()

    def test_no_docker(self):
        with unittest.mock.patch.object(mf.shutil, "which", lambda name, **kw: None):
            for command in ("start", "stop", "build", "chat", "dream"):
                _, error = self.boot("-C", str(self.home), command)
                self.assertIn("Docker is not installed, or `docker` is not on your PATH: install Docker Engine", error)
            out, _ = self.boot("-C", str(self.home), "status")
            self.assertIn("container  unknown: Docker is not installed", out)
            self.assertIn("kernel     not running", out)
            out, error = self.boot("-C", str(self.home), "doctor")
            self.assertIn("FAIL  Docker is not installed", out)
            self.assertEqual(error, "1")
            with unittest.mock.patch.object(mf, "MAC", True):
                mf.docker_problem.cache_clear()
                self.assertIn("install Docker Desktop", mf.docker_problem())
        self.assertEqual(self.docker.calls, [])
        with self.assertRaises(SystemExit) as raised:
            self.docker.real("docker-that-is-not-there-9", check=False)
        self.assertIn("`docker-that-is-not-there-9` is not installed", str(raised.exception.code))

    def test_a_daemon_that_is_down(self):
        self.docker.daemon = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"
        _, error = self.boot("-C", str(self.home), "start")
        self.assertIn("Docker is not running (Cannot connect to the Docker daemon", error)
        self.assertIn("sudo systemctl start docker", error)
        self.assertEqual([call[0] for call in self.docker.calls], ["version"])  # no build that fails after
        with unittest.mock.patch.object(mf, "MAC", True):
            self.assertIn("Open Docker Desktop", mf.docker_said(self.docker.daemon))

    def test_a_daemon_the_user_may_not_use(self):
        self.docker.daemon = ("permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock: "
                              "Get \"http://%2Fvar%2Frun%2Fdocker.sock/v1.47/version\": dial unix /var/run/docker.sock: connect: permission denied")  # fmt: skip
        _, error = self.boot("-C", str(self.home), "build")
        self.assertIn("you may not use Docker", error)
        self.assertIn("sudo usermod -aG docker $USER", error)
        out, _ = self.boot("-C", str(self.home), "doctor")
        self.assertIn("FAIL  you may not use Docker", out)

    def test_the_build_fails(self):
        def failing(*argv, **kw):
            if argv[:2] == ("docker", "build"):
                return subprocess.CompletedProcess(argv, 1, "", "")
            return self.docker(*argv, **kw)

        with unittest.mock.patch.object(mf, "run", failing), unittest.mock.patch.object(mf, "REGISTRY", ""):
            out, error = self.boot("-C", str(self.home), "start")
        self.assertIn(f"There is no image {mf.IMAGE} yet: getting it", out)
        self.assertIn("failed (the error is above). Most often the network", error)


class Doctor(Bodies):
    """`mindform doctor` before `init`: this machine, and what to do next."""

    def doctor(self, *argv, cwd=None):
        with unittest.mock.patch.object(mf.os, "getcwd", lambda: str(cwd or self.tmp)):
            return self.boot(*argv, "doctor")

    def test_before_init(self):
        out, error = self.doctor()
        self.assertEqual(error, "0")
        self.assertIn("ok    Python 3.", out)
        self.assertIn("ok    Docker runs, and you may use it", out)
        self.assertIn(f"WARN  the image {mf.IMAGE} is not there yet: `mindform build` pulls it from", out)
        self.assertIn("ok    Claude's API (api.anthropic.com) can be reached from here", out)
        self.assertIn(f"There is no body of a Mindform in {self.tmp}. `mindform init DIR` makes one", out)
        self.assertNotIn("FAIL", out)

    def test_what_cannot_be_reached(self):
        self.reach[mf.registry_url(mf.REGISTRY)] = "timed out"
        self.reach[mf.CLAUDE_API] = "Name or service not known"
        out, _ = self.doctor()
        self.assertIn("is not there yet, and ghcr.io/intercordial/mindform cannot be reached (timed out): `mindform build` builds it here", out)
        self.assertIn("WARN  Claude's API (api.anthropic.com) cannot be reached from here (Name or service not known)", out)
        self.docker.images[mf.IMAGE] = {}
        out, _ = self.doctor()
        self.assertIn(f"ok    Docker runs, and you may use it; the image {mf.IMAGE} is there", out)

    def test_a_folder_named_that_is_no_body(self):
        out, error = self.doctor("-C", str(self.tmp / "nowhere"))
        self.assertIn(f"FAIL  {self.tmp / 'nowhere'} is not the body of a Mindform (no mindform.toml)", out)
        self.assertEqual(error, "1")

    def test_with_a_body(self):
        (self.tmp / "token").write_text("sk-ant-oat01-t\n")
        home = self.make("aki", "--oauth-token-file", str(self.tmp / "token"), "--kit", "")
        out, error = self.doctor("-C", str(home))
        self.assertIn("ok    Docker runs", out)
        self.assertIn(f"FAIL  the image {mf.IMAGE} is not there yet", out)  # needed now
        self.assertIn("ok    the agent logs in with", out)
        self.assertNotIn("There is no body", out)
        self.assertEqual(error, "1")
        self.docker.images[mf.IMAGE] = {}
        out, error = self.doctor("-C", str(home))
        self.assertEqual(error, "0", out)
        with unittest.mock.patch.object(mf, "MAC", True), unittest.mock.patch.object(mf, "MAC_SHARED", ("/Users", "/Volumes")):
            out, error = self.doctor("-C", str(home))
        self.assertIn(f"WARN  Docker Desktop shares /Users, /Volumes by default; {home} is elsewhere: add it in Settings", out)
        self.assertEqual(error, "0")


class ImageName(Bodies):
    """MINDFORM_IMAGE: the image that build makes, start runs and doctor looks for, so that a rehearsal leaves the
    image of a live Mindform alone."""

    def test_from_the_environment(self):
        code = "import importlib.util, sys\nfrom importlib.machinery import SourceFileLoader\n" \
               f"l = SourceFileLoader('m', {str(REPO / 'mindform')!r})\nm = importlib.util.module_from_spec(importlib.util.spec_from_loader('m', l))\n" \
               "l.exec_module(m)\nprint(m.IMAGE)\n"  # fmt: skip
        env = dict(os.environ, MINDFORM_IMAGE="mindform:rehearsal")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.strip(), "mindform:rehearsal")
        env.pop("MINDFORM_IMAGE")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.strip(), f"mindform:{mf.VERSION}")
        env["MINDFORM_IMAGE"] = "Not An Image"
        result = subprocess.run([sys.executable, str(REPO / "mindform"), "doctor"], env=env, capture_output=True, text=True)
        self.assertIn("MINDFORM_IMAGE='Not An Image' is not a name for an image", result.stderr)

    def test_used_by_build_start_and_doctor(self):
        (self.tmp / "token").write_text("sk-ant-oat01-t\n")
        home = self.make("aki", "--oauth-token-file", str(self.tmp / "token"), "--kit", "")
        with unittest.mock.patch.object(mf, "IMAGE", "mindform:rehearsal"), unittest.mock.patch.object(mf, "REGISTRY", ""):
            self.boot("-C", str(home), "start")
            out, _ = self.boot("-C", str(home), "doctor")
        self.assertIn(["build", "-t", "mindform:rehearsal"], [call[:3] for call in self.docker.calls])
        run = next(call for call in self.docker.calls if call[0] == "run")
        self.assertEqual(run[-1], "mindform:rehearsal")
        self.assertIn("the image mindform:rehearsal is there", out)
        self.assertNotIn(f"mindform:{mf.VERSION}", self.docker.images)


class IsItRunning(Bodies):
    """Whether the mind runs, for status, go, the hot reload after config set, secret set and kit, and upgrade. The
    launcher's lock is tried inside a running container, where it was taken: on Docker Desktop (a Mac) a lock taken in
    Docker's VM is not seen on the Mac. Here: no lock is seen from the host, as there."""

    def setUp(self):
        super().setUp()
        (self.tmp / "token").write_text("sk-ant-oat01-t\n")
        self.home = self.make("aki", "--oauth-token-file", str(self.tmp / "token"), "--kit", "")
        self.box("mindform-aki", self.home)

    def notices(self):
        return list((self.home / ".mindform" / "notices").glob("*.md"))

    def test_held_in_the_container_unseen_from_here(self):
        self.docker.lock_probe = 0
        self.assertFalse(mf.Body(self.home).locked())  # as on a Mac
        self.assertEqual(mf.Body(self.home).kernel_runs(), "container")
        out, _ = self.boot("-C", str(self.home), "status")
        self.assertIn("kernel     running, in its container", out)
        out, error = self.boot("-C", str(self.home), "config", "set", "dream.window", "01:00-06:00")
        self.assertIsNone(error, out)
        self.assertIn("The running kernel reloaded; nothing of it needed applying.", out)
        self.assertEqual(self.docker.kernel[-1]["cmd"], "reload")
        self.assertEqual(self.notices(), [])
        self.docker.reply = {"here": "pet@mbp", "moved": True}
        out, _ = self.boot("-C", str(self.home), "go", "pet@mbp")
        self.assertIn("aki is in pet@mbp", out)
        self.assertEqual(self.docker.kernel[-1], {"cmd": "go", "to": "pet@mbp", "by": "owner"})

    def test_free_in_the_container(self):
        self.docker.lock_probe = 1  # the container runs, its launcher does not hold the lock (yet)
        self.assertIsNone(mf.Body(self.home).kernel_runs())
        out, _ = self.boot("-C", str(self.home), "config", "set", "dream.window", "01:00-06:00")
        self.assertIn("It takes effect when the kernel starts.", out)
        self.assertEqual(len(self.notices()), 1)
        _, error = self.boot("-C", str(self.home), "go")
        self.assertIn("aki is not running", error)
        self.assertEqual(self.docker.kernel, [])

    def test_seen_from_here(self):
        (self.home / ".mindform" / "lock").touch()
        with open(self.home / ".mindform" / "lock") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.docker.lock_probe = 126  # the probe could not run: what is seen from here counts
            self.assertEqual(mf.Body(self.home).kernel_runs(), "here")
            del self.docker.containers["mindform-aki"]  # a launcher started by hand, no container
            self.assertEqual(mf.Body(self.home).kernel_runs(), "here")
            out, _ = self.boot("-C", str(self.home), "status")
            self.assertIn("kernel     running, on this machine", out)
        self.assertIsNone(mf.Body(self.home).kernel_runs())


class Credentials(Bodies):
    """What `auth` takes: a cheap look at its shape, and with --check Claude's API asked. The secret is never shown."""

    TOKEN = "sk-ant-oat01-" + "Ab3_-" * 19
    KEY = "sk-ant-api03-" + "Zy9-_" * 19

    def setUp(self):
        super().setUp()
        self.home = self.make("aki", "--kit", "")
        self.asked = []
        self.answer = (200, {"data": []})
        test = self

        class API(BaseHTTPRequestHandler):
            def do_GET(self):
                test.asked.append((self.path, {key.lower(): value for key, value in self.headers.items()}))
                code, body = test.answer
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), API)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        patch = unittest.mock.patch.object(mf, "CLAUDE_API", f"http://127.0.0.1:{server.server_port}/v1/models")
        patch.start()
        self.addCleanup(patch.stop)

    def auth(self, value, *argv):
        (self.tmp / "secret").write_text(value + "\n")
        return self.boot("-C", str(self.home), "auth", "--token-file", str(self.tmp / "secret"), *argv)

    def stored(self):
        path = self.home / ".mindform" / "secrets.env"
        return path.read_text() if path.exists() else ""

    def test_the_shape(self):
        self.assertEqual(mf.credential_doubts("oauth", self.TOKEN), [])
        self.assertEqual(mf.credential_doubts("api_key", self.KEY), [])
        out, error = self.auth("sk-ant-oat01-short")
        self.assertIsNone(error)
        self.assertIn("Warning: the OAuth token looks odd: it is 18 characters long, and an OAuth token is about 100: is it whole?", out)
        self.assertIn("It is stored all the same; `mindform auth --check`", out)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-short", self.stored())
        out, _ = self.auth("my token " + "x" * 80, "--api-key")
        self.assertIn("it has spaces or line breaks inside", out)
        self.assertIn("it does not begin as an API key does (sk-ant-api…)", out)
        out, _ = self.auth(self.TOKEN)
        self.assertNotIn("Warning", out)
        self.assertEqual(self.asked, [])  # not without --check
        for text in (out,):
            self.assertNotIn(self.TOKEN, text)

    def test_checked_online(self):
        out, error = self.auth(self.KEY, "--api-key", "--check")
        self.assertIsNone(error)
        self.assertIn("Claude's API takes it.", out)
        path, headers = self.asked[-1]
        self.assertEqual((path, headers.get("x-api-key"), headers.get("anthropic-version")), ("/v1/models", self.KEY, "2023-06-01"))
        self.assertNotIn("authorization", headers)
        out, _ = self.auth(self.TOKEN, "--check")
        path, headers = self.asked[-1]
        self.assertEqual((headers.get("authorization"), headers.get("anthropic-beta")), (f"Bearer {self.TOKEN}", "oauth-2025-04-20"))
        self.assertNotIn("x-api-key", headers)
        self.assertIn(f"CLAUDE_CODE_OAUTH_TOKEN={self.TOKEN}", self.stored())

        other = "sk-ant-oat01-" + "Qq" * 48
        self.answer = (401, {"type": "error", "error": {"type": "authentication_error", "message": f"invalid x-api-key {other}"}})
        out, error = self.auth(other, "--check")
        self.assertIn("Claude's API refuses it (HTTP 401: invalid x-api-key …): it is wrong, expired or revoked. Nothing was stored.", error)
        self.assertNotIn(other, out + error + self.stored())
        self.answer = (403, {"type": "error", "error": {"type": "permission_error", "message": "not allowed"}})
        out, error = self.auth(other, "--check")
        self.assertIsNone(error)
        self.assertIn("does not let it list the models (HTTP 403: not allowed). It is stored all the same.", out)
        self.assertIn(other, self.stored())
        self.answer = (401, {"type": "error", "error": {"type": "authentication_error", "message": "OAuth authentication is currently not supported."}})
        self.assertIsNone(mf.check_credential("oauth", other)[0])
        with unittest.mock.patch.object(mf, "CLAUDE_API", "http://127.0.0.1:1/v1/models"):
            ok, said = mf.check_credential("oauth", other)
        self.assertIsNone(ok)
        self.assertIn("cannot be reached from here", said)


class Timezone(unittest.TestCase):
    """The owner's time zone, as the wizard offers it: on macOS /etc/localtime is a link outside /usr/share/zoneinfo."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-tz-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "etc").mkdir()

    def link(self, target):
        (self.tmp / "etc" / "localtime").symlink_to(target)
        return str(self.tmp / "etc" / "localtime")

    def test_macos(self):
        data = self.tmp / "usr" / "share" / "zoneinfo.default" / "Asia"
        data.mkdir(parents=True)
        (data / "Shanghai").write_bytes(b"TZif")
        db = self.tmp / "var" / "db" / "timezone"
        db.mkdir(parents=True)
        (db / "zoneinfo").symlink_to(self.tmp / "usr" / "share" / "zoneinfo.default")
        localtime = self.link(db / "zoneinfo" / "Asia" / "Shanghai")
        self.assertEqual(mf.local_timezone(localtime, {}), "Asia/Shanghai")
        self.assertEqual(mf.local_timezone(localtime, {"TZ": "Europe/Berlin"}), "Europe/Berlin")
        self.assertEqual(mf.local_timezone(localtime, {"TZ": "not/a-zone"}), "Asia/Shanghai")

    def test_linux(self):
        self.assertEqual(mf.local_timezone(self.link("/usr/share/zoneinfo/Europe/Berlin"), {}), "Europe/Berlin")
        self.assertEqual(mf.zone_in_path("/usr/share/zoneinfo/posix/America/New_York"), "America/New_York")
        (self.tmp / "etc" / "localtime").unlink()
        (self.tmp / "etc" / "localtime").write_bytes(b"TZif")  # a copy, not a link: Debian's /etc/timezone says
        self.assertIsNone(mf.local_timezone(str(self.tmp / "etc" / "localtime"), {}))
        (self.tmp / "etc" / "timezone").write_text("Asia/Tokyo\n")
        self.assertEqual(mf.local_timezone(str(self.tmp / "etc" / "localtime"), {}), "Asia/Tokyo")
        self.assertIsNone(mf.local_timezone(str(self.tmp / "nothing"), {}))


class Picture(Bodies):
    """The picture the wizard takes for the look: a PNG, or another kind turned into one when this machine can."""

    def setUp(self):
        super().setUp()
        (self.tmp / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 a jpeg")
        (self.tmp / "fake.png").write_bytes(b"\xff\xd8\xff\xe0 a jpeg named png")
        (self.tmp / "answers.toml").write_text('[persona]\nappearance = "silver hair"\nimage = "photo.jpg"\n')
        self.drawn = []
        patch = unittest.mock.patch.object(mf, "make_skin", lambda home, appearance, image, login: self.drawn.append(image and Path(image).read_bytes()) or "drawn")
        patch.start()
        self.addCleanup(patch.stop)

    def test_nothing_to_convert_with(self):
        with unittest.mock.patch.object(mf, "png_converter", lambda: None):
            self.assertIn("is not a PNG, and nothing on this machine turns it into one (Pillow, sips, ImageMagick): convert it to PNG first",
                          mf.image_problem(self.tmp / "photo.jpg"))
            (self.tmp / "seed.md").write_text("你叫 aki。\n")
            _, error = self.boot("init", str(self.tmp / "aki"), "--name", "aki", "--description", str(self.tmp / "seed.md"), "--owner", "Aki",
                                 "--timezone", "UTC", "--kit", "", "--answers", str(self.tmp / "answers.toml"))  # fmt: skip
        self.assertIn("convert it to PNG first", error)
        self.assertFalse((self.tmp / "aki").exists())
        self.assertIn("is not a PNG inside", mf.image_problem(self.tmp / "fake.png"))
        self.assertIn("is not an image file", mf.image_problem(self.tmp / "answers.toml"))

    def test_converted(self):
        def convert(source, target):
            Path(target).write_bytes(mf.PNG + Path(source).read_bytes())

        with unittest.mock.patch.object(mf, "png_converter", lambda: convert):
            self.assertIsNone(mf.image_problem(self.tmp / "photo.jpg"))
            home = self.make("aki", "--kit", "", "--answers", str(self.tmp / "answers.toml"))
        identity = home / "creed" / "identity"
        self.assertEqual((identity / "appearance.jpg").read_bytes(), b"\xff\xd8\xff\xe0 a jpeg")  # as given, for the mind
        self.assertEqual(self.drawn, [mf.PNG + b"\xff\xd8\xff\xe0 a jpeg"])  # the look from the PNG
        self.assertFalse((identity / "appearance.png").exists())


if __name__ == "__main__":
    unittest.main()
