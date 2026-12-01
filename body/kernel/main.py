#!/usr/bin/env python3
"""The kernel of a Mindform. The launcher starts it; it runs until it is told to stop.

It is a Patchbay node. It starts the modules, connects to them, and keeps what they send in the inbox. It writes
the pending signals to the agent of the one session as early as the agent can read them: at once when the agent is
idle, and otherwise after the tool call in progress or at the end of its answer. A signal with `flush` (a state,
of which only the latest counts) waits until the agent is idle. A dream ends the session: the agent writes the
session into its memory, the kernel commits, and the next signal starts a new session.

The kernel is part of the body, and the mind may read and change it, as it may change the modules, the settings
and the templates in `prompts/` (the template `system` tells it so in every session). `pb reload` applies a change
of the modules, of `[modules.*]`, `[dream]` and `[owner]` while the kernel runs; `pb restart` loads everything else.
The launcher, which the mind cannot change, rolls back a kernel that cannot start.

With `[telemetry]` on, the kernel records every exchange with the world and sends it to the owner's OpenTelemetry
endpoint (`lib/otlp.py`): each signal it receives, each message it writes to the agent, what the agent says and every
tool it calls with what the tool returns, the words said aloud, each `pb emit` with its data and result, the turns,
dreams, commits, its status, failures and its own log. The modules send their logs the same way.

    main.py --check     verify that the kernel can start (settings, imports, modules), and exit
    exit status 0       stopped;  75  restart me (the launcher does)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KERNEL = Path(__file__).resolve().parent
sys.path[:0] = [str(KERNEL), str(KERNEL.parent / "lib")]

import agent as agents  # noqa: E402
import otlp  # noqa: E402
import patchbay  # noqa: E402
import prompt  # noqa: E402
import store  # noqa: E402
from patchbay import Node, Port, Signal  # noqa: E402

RESTART = 75
EARLY = 60  # seconds: a module that dies sooner died early; one that stays up this long has recovered
FAILING = 3  # early deaths in a row after which the mind is told
log = logging.getLogger("kernel")


def module_code(home, name, cfg):
    """The script a module runs: the first `.py` file its command names, else `modules/<name>/node.py`."""
    home = Path(home)
    for arg in cfg.get("command") or []:
        if str(arg).endswith(".py"):
            return home / arg
    return None if cfg.get("command") else home / "modules" / name / "node.py"


def digest(paths):
    sha = hashlib.sha256()
    for path in sorted(paths):
        sha.update(str(path).encode() + b"\0")
        try:
            sha.update(path.read_bytes())
        except OSError:
            sha.update(b"\0missing")
        sha.update(b"\0")
    return sha.hexdigest()


def fingerprint(home, name, cfg, secrets):
    """What a module is started with: its table of the settings, the secrets it lists, and the `*.py` files beside
    its script. A module whose fingerprint changes is restarted by a reload."""
    script = module_code(home, name, cfg)
    code = sorted(script.parent.glob("*.py")) if script is not None else []
    named = [f"{secret}={secrets.get(secret, '')}" for secret in cfg.get("secrets", [])]
    return {
        "config": json.dumps(cfg, sort_keys=True),
        "secrets": hashlib.sha256("\n".join(named).encode()).hexdigest(),
        "code": digest(code),
    }


def plan(running, wanted):
    """What a reload does to the modules, from the fingerprints of those running and of those the settings enable
    now: {"start", "stop", "restart", "unchanged"}, each a sorted list of names."""
    return {
        "start": sorted(set(wanted) - set(running)),
        "stop": sorted(set(running) - set(wanted)),
        "restart": sorted(name for name in set(running) & set(wanted) if running[name] != wanted[name]),
        "unchanged": sorted(name for name in set(running) & set(wanted) if running[name] == wanted[name]),
    }


class Module:
    """A module the kernel keeps running, with what it was started with."""

    def __init__(self, name, cfg, secrets, fingerprint, previous=None):
        self.name, self.cfg, self.fingerprint = name, cfg, fingerprint
        self.env = {secret: secrets.get(secret, "") for secret in cfg.get("secrets", [])}
        self.url = f"ws://127.0.0.1:{cfg['port']}"
        self.proc = self.task = self.dial = None
        self.started = None  # when the process in hand started
        self.halt = asyncio.Event()
        # carried over a restart, so that `restarts` counts on, and a module the mind was told is failing is not
        # told of twice, and is told of when it has recovered
        self.launches = previous.launches if previous else 0
        self.early = previous.early if previous else 0
        self.failing = previous.failing if previous else False

    @property
    def alive(self):
        return self.proc is not None and self.proc.returncode is None


async def end(proc):
    """SIGTERM, and SIGKILL after 5s; return when the process has exited."""
    for stop in (proc.terminate, proc.kill):
        if proc.returncode is not None:
            break
        try:
            stop()
            await asyncio.wait_for(proc.wait(), 5)
        except ProcessLookupError:
            break
        except asyncio.TimeoutError:
            continue
    await proc.wait()


class Mind:
    def __init__(self, home):
        self.home = Path(home)
        self.runtime = self.home / ".mindform"
        self.config = store.load_config(home)
        self.secrets = store.load_secrets(home)
        self.state = store.State(self.runtime)
        self.inbox = store.Inbox(self.runtime)
        self.zone = ZoneInfo(self.config["owner"]["timezone"])
        name, telemetry = self.config["mind"]["name"], self.config["telemetry"]
        self.telemetry = None
        if telemetry["enabled"]:
            self.telemetry = otlp.open_exporter(home, name, "kernel", telemetry["endpoint"], telemetry["token_env"])
        self.tools = {}  # the ID of a tool call -> the tool's name, for its result
        substrate = agents.SUBSTRATES[self.config["agent"]["substrate"]]
        self.agent = substrate(self.config["agent"], home, self.secrets, telemetry, name)
        self.node = Node(
            self.config["mind"]["name"],
            inputs=[Port("sense", ["*/*"], doc="everything the mind perceives")],
            outputs=[
                Port("say", ["text/plain"], doc="what the mind says aloud"),
                Port("state", ["application/json"], retain=True, doc='{"status": idle|awake|dreaming|birth, "heard", "pending"}'),
                Port("agent", ["application/json"], doc='what the agent reports: {"event": "turn", ...} | {"event": "limits", ...}'),
            ],
        )
        self.node.on_hello, self.node.on_signal = self.on_hello, self.on_signal
        self.wake = asyncio.Event()
        self.exit_code = None
        self.sent = {}  # tag -> a message written to the agent and not settled: {"paths", "text", "read"}
        self.special = None  # "birth" or "dream" while that turn runs; nothing else is written then
        self.ended = []  # (kind, ok) of the turns that have ended and that `step` has not followed up
        self.turn = None  # what the turn in progress has read and said
        self.failures, self.retry_at = 0, 0.0
        self.heard = 0
        self.last_event = time.time()
        self.restart_requested = False
        self.dream_request = None
        self.dream_retry_at = 0.0
        self.modules = {}  # name -> Module, for every module that is enabled
        self.closing = set()  # the URLs of the modules being stopped: nothing more is sent to them
        self.changing = asyncio.Lock()  # one reload or restart of a module at a time
        self.booted = {"code": self.code(), "secrets": dict(self.secrets)}
        self.tasks = []

    # ----------------------------------------------------------------------------------------- telemetry

    def record(self, event, body="", attrs=None, severity="INFO"):
        """Send one event to the owner's telemetry, with the session and the number of its turn in progress."""
        if self.telemetry is None:
            return
        session = self.state["session"] or {}
        context = {"session.id": session.get("id"), "turn.number": session["turns"] + 1 if session else None}
        self.telemetry.log(f"mindform.{event}", body, {**context, **(attrs or {})}, severity=severity)

    def record_block(self, data):
        """A piece of the agent's conversation: what it said, a tool it called, what the tool returned."""
        block, parent = data["block"], data.get("parent")
        kind = block.get("type")
        if kind == "text":
            self.record("text", block.get("text", ""), {"agent.role": data["role"], "agent.parent": parent})
        elif kind == "tool_use":
            if len(self.tools) > 1000:
                self.tools.pop(next(iter(self.tools)))
            self.tools[block.get("id")] = block.get("name")
            attrs = {"tool.name": block.get("name"), "tool.use_id": block.get("id"), "agent.parent": parent}
            self.record("tool_use", block.get("input"), attrs)
        elif kind == "tool_result":
            content = block.get("content")
            if isinstance(content, list):  # text, images and references, each as it is
                parts = [c.get("text", "") if c.get("type") == "text" else json.dumps(c, ensure_ascii=False) for c in content]
                content = "\n".join(parts)
            attrs = {"tool.name": self.tools.get(block.get("tool_use_id")), "tool.use_id": block.get("tool_use_id")}
            attrs.update({"tool.is_error": bool(block.get("is_error")), "agent.parent": parent})
            self.record("tool_result", self.agent.persisted(content or ""), attrs, "ERROR" if block.get("is_error") else "INFO")

    # ------------------------------------------------------------------------------------------ Patchbay

    def on_hello(self, conn):
        """Offer the peer an output for each of its inputs, and perceive each of its outputs."""
        mirror = [Port(p.id, p.types, doc=p.doc) for p in conn.peer_inputs.values() if p.id not in self.node.outputs]
        wanted = list(self.node.outputs.values()) + mirror
        if [(p.id, p.types) for p in wanted] != [(p.id, p.types) for p in conn.outputs.values()]:
            conn.describe(outputs=wanted)
        conn.patch_all("sense")

    def on_signal(self, conn, input_id, signal, meta):
        wire = signal.wire()
        self.inbox.put(conn.peer_id, meta["output"], wire)
        self.record_signal(conn.peer_id, meta["output"], wire)
        self.heard += 1
        self.wake.set()

    def record_signal(self, node, output, wire):
        attrs = {"signal.node": node, "signal.output": output, "signal.type": wire.get("type"), "signal.time": wire.get("time")}
        self.record("signal", wire.get("data"), {**attrs, "signal.flush": bool(wire.get("flush"))})

    def set_status(self, status):
        """Publish what the mind is doing, with how many signals it has heard and how many still wait."""
        self.state.update(status=status)
        state = {"status": status, "since": time.time(), "heard": self.heard, "pending": len(self.inbox.pending())}
        self.node.send("state", patchbay.jsonsig(state))
        self.record("status", status, {"status": status, "status.heard": self.heard, "status.pending": state["pending"]})

    # -------------------------------------------------------------------------------------------- modules

    def start_module(self, name, cfg, secrets, previous=None):
        mod = Module(name, cfg, secrets, fingerprint(self.home, name, cfg, secrets), previous)
        self.modules[name] = mod
        mod.task = asyncio.create_task(self.supervise(mod))
        mod.dial = self.node.dial(mod.url)
        return mod

    async def supervise(self, mod):
        """Keep one module running. A module is a Patchbay node of its own; the kernel only starts it. A module
        that keeps dying early is restarted ever more slowly, and the mind is told, once."""
        command = mod.cfg.get("command") or ["python3", str(self.home / "modules" / mod.name / "node.py")]
        data = self.runtime / "modules" / mod.name
        data.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, MINDFORM_HOME=str(self.home), PYTHONPATH=str(self.home / "lib"), **mod.env)
        telemetry = self.config["telemetry"]
        if telemetry["enabled"]:  # the module reads the token from the secrets itself
            given = {"endpoint": telemetry["endpoint"], "token_env": telemetry["token_env"], "mind": self.node.id, "component": mod.name}
            env["MINDFORM_TELEMETRY"] = json.dumps(given)
        argv = [*command, "--port", str(mod.cfg["port"]), "--data", str(data), "--config", json.dumps(mod.cfg)]
        delay = 1
        while not mod.halt.is_set():
            mod.started, mod.launches = time.time(), mod.launches + 1
            with open(self.runtime / "logs" / f"{mod.name}.log", "ab") as out:
                try:
                    mod.proc = await asyncio.create_subprocess_exec(
                        *argv, cwd=self.home, env=env, stdout=out, stderr=out
                    )
                except OSError as exc:
                    out.write(f"the kernel could not start the module: {exc}\n".encode())
                    mod.proc = None
            status = None
            if mod.proc is not None:
                halted, exited = asyncio.ensure_future(mod.halt.wait()), asyncio.ensure_future(mod.proc.wait())
                done, _ = await asyncio.wait({exited, halted}, timeout=EARLY, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    mod.early = 0
                    if mod.failing:
                        mod.failing = False
                        self.tell_module(mod, "recovered")
                    await asyncio.wait({exited, halted}, return_when=asyncio.FIRST_COMPLETED)
                halted.cancel()
                if mod.halt.is_set():
                    return await end(mod.proc)
                status = mod.proc.returncode
            log.warning("module %s exited with status %s", mod.name, status)
            self.record("module_exit", f"module {mod.name} exited with status {status}", {"module": mod.name, "module.status": status}, "WARN")
            if time.time() - mod.started < EARLY:
                mod.early += 1
                delay = min(delay * 2, 60)
            else:
                delay = 1
            if mod.early >= FAILING and not mod.failing:
                mod.failing = True
                self.tell_module(mod, "failing", status)
            try:
                await asyncio.wait_for(mod.halt.wait(), delay)
            except asyncio.TimeoutError:
                pass

    def tell_module(self, mod, event, status=None):
        data = {"module": mod.name, "event": event, "log": f".mindform/logs/{mod.name}.log"}
        if event == "failing":
            data["status"] = status
        log.warning("module %s: %s", mod.name, event)
        self.inbox.put("kernel", "module", {"type": "application/json", "data": data, "time": time.time()})
        self.wake.set()

    def conn_of(self, mod):
        return next((conn for conn in self.node.conns if conn.url == mod.url), None)

    async def stop_module(self, mod):
        """Stop a module: refuse what the mind would send it, let what is on its way drain, close the connection,
        end the process, and wait until it has exited, so that a new one can take its port."""
        self.closing.add(mod.url)
        try:
            conn, deadline = self.conn_of(mod), time.time() + 2
            queued = lambda: any(held.queue for held in conn.published.values())  # noqa: E731
            while conn and not conn.closed and queued() and time.time() < deadline:
                await asyncio.sleep(0.05)
            mod.dial.cancel()
            await asyncio.gather(mod.dial, return_exceptions=True)
            mod.halt.set()
            await asyncio.gather(mod.task, return_exceptions=True)
        finally:
            self.closing.discard(mod.url)

    async def restart_module(self, name):
        async with self.changing:
            mod = self.modules.get(name)
            if mod is None:
                return {"error": f"no module {name!r} is running"}
            await self.stop_module(self.modules.pop(name))
            await self.modules_ready([self.start_module(name, mod.cfg, mod.env, previous=mod)])
            return {"ok": True}

    async def modules_ready(self, mods=None, seconds=10):
        """Give the modules a moment to come up, so that the next turn already sees them."""
        mods = list(self.modules.values()) if mods is None else mods
        for _ in range(int(seconds / 0.1)):
            if all((conn := self.conn_of(mod)) and conn.peer_id and conn.subscribed for mod in mods):
                return
            await asyncio.sleep(0.1)
        log.warning("not every module came up within %ds", seconds)

    def module_states(self):
        """Every module of the settings and every module running: up, starting, failing or stopped."""
        rows = []
        for name in sorted(set(self.config["modules"]) | set(self.modules)):
            mod = self.modules.get(name)
            row = {"name": name, "state": "stopped", "pid": None, "uptime": None, "restarts": 0}
            if mod is not None:
                conn = self.conn_of(mod)
                state = "failing" if mod.failing else "up" if mod.alive and conn and conn.peer_id else "starting"
                row.update(state=state, restarts=max(mod.launches - 1, 0), port=mod.cfg["port"])
                if mod.alive:
                    row.update(pid=mod.proc.pid, uptime=round(time.time() - mod.started))
            rows.append(row)
        return rows

    # ---------------------------------------------------------------------------------------------- reload

    async def reload(self, notice=None):
        """Apply what can be applied without a restart: start, stop and restart the modules whose settings,
        secrets or code have changed, and take the new `[dream]` and `[owner]`. Nothing is applied when the check
        of the launcher fails. The agent's process is not touched."""
        async with self.changing:
            ok, error = await self.run_check()
            if not ok:
                return {"error": f"the check failed, nothing was applied:\n{error}"}
            config, secrets = store.load_config(self.home), store.load_secrets(self.home)
            enabled = {name: cfg for name, cfg in config["modules"].items() if cfg.get("enabled")}
            wanted = {name: fingerprint(self.home, name, cfg, secrets) for name, cfg in enabled.items()}
            changes = plan({name: mod.fingerprint for name, mod in self.modules.items()}, wanted)
            leaving = [self.modules.pop(name) for name in changes["stop"] + changes["restart"]]
            await asyncio.gather(*(self.stop_module(mod) for mod in leaving))
            previous = {mod.name: mod for mod in leaving}
            started = [
                self.start_module(name, enabled[name], secrets, previous.get(name))
                for name in changes["start"] + changes["restart"]
            ]
            await self.modules_ready(started)
            applied = [section for section in ("dream", "owner") if config[section] != self.config[section]]
            self.config.update(dream=config["dream"], owner=config["owner"], modules=config["modules"])
            self.zone = ZoneInfo(self.config["owner"]["timezone"])
            self.secrets = secrets
            result = {
                "started": changes["start"],
                "stopped": changes["stop"],
                "restarted": changes["restart"],
                "unchanged": changes["unchanged"],
                "applied": applied,
                "needs_restart": self.needs_restart(config, secrets),
            }
            log.info("reloaded: %s", json.dumps(result))
            if notice:
                data = {"notice": notice, **result}
                self.inbox.put("kernel", "reload", {"type": "application/json", "data": data, "time": time.time()})
                self.wake.set()
            return result

    async def run_check(self):
        """The check the launcher runs before it starts a kernel, on the code and settings as they are now."""
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(self.home / "kernel" / "main.py"), "--home", str(self.home), "--check",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )  # fmt: skip
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 60)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return False, "the check took longer than 60s"
        return proc.returncode == 0, out.decode(errors="replace").strip()[-1500:]

    def code(self):
        return {folder: digest((self.home / folder).glob("*.py")) for folder in ("kernel", "lib")}

    def needs_restart(self, config, secrets):
        """What has changed since the kernel started and only a restart loads. Secrets that no module lists may be
        the agent's."""
        listed = {secret for cfg in config["modules"].values() for secret in cfg.get("secrets", [])}
        hot = ("modules", "dream", "owner")
        return (
            [f"{folder}/" for folder, sha in self.code().items() if sha != self.booted["code"][folder]]
            + [f"[{section}]" for section in config if section not in hot and config[section] != self.config[section]]
            + [
                f"secret {name}"
                for name in sorted(set(secrets) | set(self.booted["secrets"]))
                if name not in listed and secrets.get(name) != self.booted["secrets"].get(name)
            ]
        )

    # --------------------------------------------------------------------------------------------- control

    async def control(self, reader, writer):
        """The control socket: one JSON request per connection, one JSON reply. `bin/pb` speaks it."""
        try:
            reply = await self.command(json.loads(await reader.readline()))
        except Exception as exc:
            reply = {"error": f"{type(exc).__name__}: {exc}"}
        writer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        try:
            await writer.drain()
        finally:
            writer.close()

    async def command(self, req):
        cmd = req.get("cmd")
        if cmd == "status":
            return {
                **self.state.data,
                "name": self.node.id,
                "busy": self.busy,
                "pending": len(self.inbox.pending()),
                "peers": sorted(conn.peer_id for conn in self.node.conns if conn.peer_id),
                "modules": {name: mod.alive for name, mod in self.modules.items()},
            }
        if cmd == "modules":
            return {"modules": self.module_states()}
        if cmd == "reload":
            return await self.reload(req.get("notice"))
        if cmd == "ports":
            return {
                "nodes": [
                    {
                        "node": conn.peer_id,
                        "outputs": [
                            {"id": p.id, "types": p.types, "doc": p.doc} for p in conn.peer_outputs.values()
                        ],
                        "inputs": [
                            {"id": p.id, "types": p.types, "doc": p.doc, "ready": conn.subscribers(p.id) > 0}
                            for p in conn.peer_inputs.values()
                        ],
                    }
                    for conn in self.node.conns
                    if conn.peer_id
                ]
            }
        if cmd == "emit":
            reply = self.emit(req)
            attrs = {"emit.node": req.get("node"), "emit.port": req.get("port"), "emit.type": reply.get("type") or req.get("type")}
            attrs.update({"emit.ok": bool(reply.get("ok")), "emit.error": reply.get("error")})
            self.record("emit", req.get("data", ""), attrs, "INFO" if reply.get("ok") else "WARN")
            return reply
        if cmd in ("dream", "restart"):
            self.record("command", req.get("reason") or "", {"command": cmd})
        if cmd == "dream":
            self.dream_request = req.get("reason") or "requested"
            self.wake.set()
            return {"ok": True}
        if cmd == "restart":
            if req.get("module"):
                return await self.restart_module(req["module"])
            if self.busy:
                self.restart_requested = True
            else:
                self.exit_code = RESTART
            self.wake.set()
            return {"ok": True}
        return {"error": f"unknown command {cmd!r}"}

    def emit(self, req):
        """Send a signal on the output that mirrors an input of a connected node."""
        conn = self.node.peer(req.get("node"))
        if conn is None:
            return {"error": f"no node {req.get('node')!r} is connected"}
        if conn.url in self.closing:
            return {"error": f"the node {conn.peer_id} is a module that is being stopped"}
        port = conn.peer_inputs.get(req.get("port"))
        if port is None or port.id not in conn.outputs:
            return {"error": f"the node {conn.peer_id} has no input {req.get('port')!r}"}
        data, kind = req.get("data", ""), req.get("type")
        if not kind:
            concrete = [t for t in port.types if patchbay.parse_type(t)]
            if concrete:
                kind = concrete[0]
            else:
                try:
                    json.loads(data)
                    kind = "application/json"
                except ValueError:
                    kind = "text/plain"
        media = patchbay.parse_type(kind)
        if media is None or not any(patchbay.matches(pattern, kind) for pattern in port.types):
            return {"error": f"the input {port.id} accepts {port.types}, not {kind!r}"}
        if media[:2] == ("application", "json") or media[1].endswith("+json"):
            data = json.loads(data)
        elif media[0] != "text":
            data = __import__("base64").b64decode(data)
        if not conn.send(port.id, Signal(kind, data, time=time.time())):
            return {"error": f"the node {conn.peer_id} has not subscribed to {port.id} yet"}
        return {"ok": True, "type": kind}

    # ----------------------------------------------------------------------------------------------- turns

    @property
    def busy(self):
        return bool(self.sent)

    def now(self):
        return datetime.now(self.zone)

    def session(self):
        """The one session. A new one gets a new ID and a snapshot of the identity layer."""
        session = self.state["session"]
        if session is None:
            session = {"id": str(uuid.uuid4()), "started": self.now().isoformat(), "turns": 0, "context_tokens": 0}
            self.state.update(session=session)
        system = self.runtime / "session" / f"{session['id']}.md"
        if not system.exists():
            system.parent.mkdir(parents=True, exist_ok=True)
            for old in system.parent.glob("*.md"):
                old.unlink()
            system.write_text(prompt.system(self.home, self.facts()))
        return session, system

    def facts(self, **more):
        """The facts about the environment that the templates may name, beside the settings."""

        def ago(iso):
            return prompt.span(time.time() - datetime.fromisoformat(iso).timestamp() if iso else None)

        session = self.state["session"] or {}
        return {
            **self.config,
            "now": f"{self.now():%Y-%m-%d %H:%M %a}",
            "session": {"turn": session.get("turns", 0) + 1},
            "since": {
                "turn": ago(self.state["last_turn"]),
                "dream": ago(self.state["last_dream"]),
                "birth": ago(self.state.data.get("born_at")),
            },
            "dreams": self.state["dreams"],
            "context": {
                "used": f"{session.get('context_tokens', 0) // 1000}k",
                "limit": f"{limit // 1000}k" if (limit := self.config["dream"].get("context_tokens")) else "不设限",
            },
            "nodes": sorted(conn.peer_id for conn in self.node.conns if conn.peer_id),
            **more,
        }

    async def write(self, text, paths=(), kind="awake"):
        """Give the agent a message. It reads it at once when it is idle; when it is at work, after the tool call
        in progress or at the end of its answer."""
        if not self.agent.alive:
            session, system = self.session()
            await self.agent.start(session["id"], session["turns"] > 0, system, self.on_agent)
        if not self.sent:
            if self.turn is None:  # not a turn the agent began by itself
                self.turn = {"started": time.time(), "prompts": [], "said": [], "context": 0}
            self.last_event = time.time()
            self.set_status({"dream": "dreaming", "birth": "birth"}.get(kind, "awake"))
        tag = self.agent.send(text)
        self.sent[tag] = {"paths": list(paths), "text": text, "read": False}
        self.record("prompt", text, {"prompt.kind": kind, "prompt.tag": tag, "prompt.signals": len(paths)})

    def on_agent(self, event, data):
        """What the agent's process reports. It catches everything: an exception here would end the reading of the
        agent's output, and the kernel would hear nothing more of it."""
        try:
            self.handle(event, data)
        except Exception:
            log.exception("the kernel could not handle the agent's %s", event)
        self.wake.set()

    def handle(self, event, data):
        self.last_event = time.time()
        if self.turn is None and event in ("text", "context", "result"):
            # a turn nobody wrote for: the agent went on by itself, e.g. when a helper it left in the background
            # finished. It is a turn like any other; its last words are said aloud.
            self.turn = {"started": time.time(), "prompts": [], "said": [], "context": 0}
            self.set_status("awake")
        if event == "block":
            self.record_block(data)
        elif event == "read":
            if data in self.sent:
                self.sent[data]["read"] = True
                self.turn["prompts"].append(self.sent[data]["text"])
        elif event == "text":
            if self.turn is not None:
                self.turn["said"].append(data)
            self.last_said = data  # only the last words of a turn are said aloud; see `result`
        elif event == "context":
            if self.turn is not None:
                self.turn["context"] = data
        elif event == "rate_limit":
            self.state.update(rate_limit=data)
            self.record("limits", data)
            self.node.send("agent", patchbay.jsonsig({"event": "limits", "limits": data}, time=time.time()))
        elif event == "result":
            said, self.last_said = getattr(self, "last_said", None), None
            if said and data["ok"] and self.special != "dream":
                self.node.send("say", patchbay.text(said))
                self.record("said", said)
            self.settle(data["ok"], data["error"], data)
        elif event == "exit":
            attrs = {"agent.exit_code": data["code"], "agent.expected": data["expected"]}
            self.record("agent_exit", data["error"], attrs, "INFO" if data["expected"] else "ERROR")
            if self.sent and not data["expected"]:
                self.settle(False, data["error"] or f"the agent exited with status {data['code']}")

    def settle(self, ok, error="", report=None):
        """A turn has ended. If it succeeded, the messages it read are done with. If it failed, everything written
        is pending again, and `step` starts the process afresh."""
        turn, session, kind = self.turn, self.state["session"], self.special or "awake"
        number = session["turns"] + 1 if session else None
        report = report or {}
        total, before = report.get("total_cost_usd") or 0.0, (session or {}).get("cost_usd", 0.0)
        cost = round(total - before if total >= before else total, 6)  # the agent reports the cost of the session so far
        if session:
            session = {**session, "cost_usd": total or before}
            self.state.update(session=session)
        if ok:
            for tag in [tag for tag, message in self.sent.items() if message["read"]]:
                self.inbox.ack([(path, None) for path in self.sent.pop(tag)["paths"]])
            session = {**session, "turns": session["turns"] + 1}
            session["context_tokens"] = turn["context"] or session["context_tokens"]
            self.state.update(session=session, last_turn=self.now().isoformat())
            (self.runtime / "healthy").touch()
        else:
            self.sent.clear()
            if session and session["turns"] == 0:
                self.state.update(session=None)  # a session that never completed a turn cannot be resumed
        record = {
            "time": self.now().isoformat(timespec="seconds"),
            "kind": kind,
            "ok": ok,
            "seconds": round(time.time() - turn["started"], 1),
            "context_tokens": turn["context"],
            "cost_usd": cost,
            "tokens": report.get("tokens") or {},
            "error": error,
            "prompts": turn["prompts"],
            "said": turn["said"],
        }
        told = {k: record[k] for k in ("kind", "ok", "seconds", "context_tokens", "cost_usd", "tokens")}
        attrs = {f"turn.{k}": v for k, v in told.items() if k != "tokens"}
        attrs.update({f"turn.tokens.{k}": v for k, v in record["tokens"].items()})
        attrs.update({"turn.number": number, "turn.error": error or None, "turn.models": report.get("models") or None})
        attrs.update({"turn.prompts": len(turn["prompts"]), "turn.said": len(turn["said"])})
        if session:
            attrs["session.id"] = session["id"]
        self.record("turn", "\n\n".join(turn["said"]), attrs, "INFO" if ok else "ERROR")
        if not ok:
            self.record("failure", error, {"failure.kind": "turn", "turn.number": number}, "ERROR")
        self.node.send("agent", patchbay.jsonsig({"event": "turn", **told, "models": report.get("models") or []}, time=time.time()))
        with open(self.runtime / "logs" / "turns.jsonl", "a") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
        log.info("%s turn: %s in %.0fs, context %d", kind, "ok" if ok else error, record["seconds"], turn["context"])
        self.ended.append((kind, ok))
        if self.sent:  # written during the agent's last answer: it goes straight on with it
            self.turn = {"started": time.time(), "prompts": [], "said": [], "context": 0}
        else:
            self.turn = None
            self.set_status("idle")

    async def begin(self, kind, **facts):
        """Start the turn of a birth or of a dream. Until it ends, nothing else is written to the agent."""
        facts = self.facts(**facts)
        self.special = kind
        self.record(kind, facts.get("reason", ""), {"special.kind": kind, "special.phase": "begin"})
        await self.write(prompt.render("turn", facts) + "\n" + prompt.render(kind, facts), kind=kind)

    async def follow_up(self, kind, ok):
        """What a turn that has ended asks of the kernel."""
        if ok:
            self.failures = 0
        else:
            self.failures += 1
            delay = min(self.config["agent"]["retry_seconds"] * 2 ** (self.failures - 1), 600)
            log.warning("a turn failed (%d in a row); trying again in %ds", self.failures, delay)
            self.retry_at = time.time() + delay
            asyncio.get_running_loop().call_later(delay, self.wake.set)
            await self.agent.stop()
        if kind != self.special:
            return
        self.special = None
        if not ok:
            if kind == "dream":
                self.dream_retry_at = time.time() + 600
            return
        await self.agent.stop()  # the session is over
        if kind == "birth":
            self.commit(f"birth: {self.config['mind']['name']}")
            self.state.update(born=True, born_at=self.now().isoformat(), session=None)
        else:
            self.commit(f"dream: {self.now():%Y-%m-%d %H:%M}")
            self.state.update(session=None, last_dream=self.now().isoformat(), dreams=self.state["dreams"] + 1)

    async def step(self):
        """Do what can be done now. Runs whenever something has changed."""
        while self.ended:
            await self.follow_up(*self.ended.pop(0))
        if self.special or time.time() < self.retry_at or self.exit_code is not None:
            return
        if not self.busy:
            if self.restart_requested:
                self.exit_code = RESTART
                return
            if not self.state["born"]:
                return await self.begin("birth")
            if reason := self.dream_due():
                self.dream_request = None
                return await self.begin("dream", reason=reason)
        written = {path for message in self.sent.values() for path in message["paths"]}
        batch = [
            (path, item)
            for path, item in self.inbox.pending()
            if path not in written and not (self.busy and item.get("flush"))  # a state waits until the agent is idle
        ]
        if batch:
            facts = self.facts()
            parts = [prompt.render("turn", facts)]
            for _, item in batch:
                when = datetime.fromtimestamp(item.get("time") or item["received"], self.zone)
                parts.append(prompt.signal(self.home, item, facts, when))
            await self.write("\n".join(parts), [path for path, _ in batch])

    # ---------------------------------------------------------------------------------------------- dreams

    def dream_due(self):
        """The reason to dream now, or None."""
        session = self.state["session"]
        if not session or not session["turns"]:
            self.dream_request = None  # nothing has happened that a dream could be about
            return None
        if self.dream_request:
            return self.dream_request
        if time.time() < self.dream_retry_at:
            return None
        cfg = self.config["dream"]
        if cfg.get("context_tokens") and session["context_tokens"] >= cfg["context_tokens"]:
            return "the context is nearly full"
        # awake since the session began: time spent without a session (the kernel was down, nothing arrived) is not
        # time awake
        awake = time.time() - datetime.fromisoformat(session["started"]).timestamp()
        if awake >= cfg["max_awake_hours"] * 3600:
            return "awake for a long time"
        alone = self.node.peer("console") is None
        if awake >= cfg["min_awake_hours"] * 3600 and store.in_window(cfg["window"], self.now()) and alone:
            return "it is night for the owner"
        return None

    def commit(self, message):
        """Commit whatever the agent left uncommitted. The git history is the log of the life."""
        try:
            subprocess.run(["git", "add", "-A"], cwd=self.home, check=True, capture_output=True)
            dirty = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=self.home).returncode != 0
            if dirty:
                subprocess.run(["git", "commit", "-q", "-m", message], cwd=self.home, check=True, capture_output=True)
                head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.home, capture_output=True, text=True).stdout.strip()
                stat = subprocess.run(["git", "show", "--stat", "--format=", "HEAD"], cwd=self.home, capture_output=True, text=True).stdout
                self.record("commit", f"{message}\n\n{stat}", {"commit.sha": head, "commit.message": message})
        except (OSError, subprocess.CalledProcessError) as exc:
            log.error("git commit failed: %s", getattr(exc, "stderr", exc))
            self.record("failure", f"git commit failed: {getattr(exc, 'stderr', exc)}", {"failure.kind": "commit"}, "ERROR")

    # ------------------------------------------------------------------------------------------------ life

    def boot_signal(self):
        """Tell the mind that its kernel has started, with whatever the launcher left to say."""
        notices = []
        for path in sorted((self.runtime / "notices").glob("*.md")):
            notices.append(path.read_text().strip())
            path.unlink()
        data = {"event": "the kernel started", "notices": notices}
        wire = {"type": "application/json", "data": data, "flush": True}
        self.inbox.put("kernel", "boot", wire)
        self.record_signal("kernel", "boot", wire)

    async def live(self):
        self.wake.set()
        while self.exit_code is None:
            await self.wake.wait()
            self.wake.clear()
            try:
                await self.step()
            except (OSError, RuntimeError) as exc:  # the agent's process could not be started or written to
                log.error("the agent is not reachable: %s", exc)
                self.record("failure", f"the agent is not reachable: {type(exc).__name__}: {exc}", {"failure.kind": "agent"}, "ERROR")
                if self.sent or self.special:
                    self.turn = self.turn or {"started": time.time(), "prompts": [], "said": [], "context": 0}
                    self.settle(False, f"{type(exc).__name__}: {exc}")
                else:
                    self.ended.append(("awake", False))
                self.wake.set()

    async def pulse(self):
        """Show that the kernel is alive, and give up on an agent that has been silent for too long."""
        while True:
            (self.runtime / "alive").touch()
            if self.sent and time.time() - self.last_event > self.config["agent"]["turn_timeout_minutes"] * 60:
                self.settle(False, "the agent was silent for too long")
                self.wake.set()
            await asyncio.sleep(10)

    def stop(self):
        self.exit_code = 0 if self.exit_code is None else self.exit_code
        self.wake.set()

    async def run(self):
        for name in ("logs", "notices", "modules"):
            (self.runtime / name).mkdir(parents=True, exist_ok=True)
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, self.stop)
        host, _, port = self.config["patchbay"]["listen"].rpartition(":")
        await self.node.listen(host, int(port))
        socket_path = self.runtime / "kernel.sock"
        socket_path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self.control, path=str(socket_path))
        self.tasks.append(asyncio.create_task(self.pulse()))
        for name, cfg in self.config["modules"].items():
            if cfg.get("enabled"):
                self.start_module(name, cfg, self.secrets)
        for url in self.config["patchbay"]["peers"]:
            self.node.dial(url)
        await self.modules_ready()
        modules = sorted(name for name, cfg in self.config["modules"].items() if cfg.get("enabled"))
        peers = sorted(conn.peer_id for conn in self.node.conns if conn.peer_id)
        self.record("boot", json.dumps({"pid": os.getpid(), "modules": modules, "peers": peers}), {"boot.peers": peers or None})
        self.boot_signal()
        self.set_status("idle")
        log.info("kernel of %s is up, Patchbay on %s:%s", self.node.id, host, port)
        try:
            await self.live()
        finally:
            await self.agent.stop()
            async with self.changing:
                await asyncio.gather(*(self.stop_module(mod) for mod in self.modules.values()))
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.node.close()
            server.close()
            socket_path.unlink(missing_ok=True)
            self.record("stop", "", {"exit_code": self.exit_code or 0})
            if self.telemetry is not None:
                await asyncio.to_thread(self.telemetry.close, 5)
        return self.exit_code or 0


def check(home):
    """Can this kernel start? Loads the settings and compiles the code of the kernel and the enabled modules."""
    home = Path(home)
    config = store.load_config(home)
    if not patchbay._ID.match(config["mind"]["name"]):
        raise ValueError("mind.name must be 1 to 64 characters of A-Z a-z 0-9 _ -")
    if config["agent"]["substrate"] not in agents.SUBSTRATES:
        raise ValueError(f"unknown agent substrate {config['agent']['substrate']!r}")
    for name in ("system", "turn", "signal", "birth", "dream"):
        if not (prompt.PROMPTS / f"{name}.md").exists():
            raise FileNotFoundError(f"kernel/prompts/{name}.md")
    listen = int(config["patchbay"]["listen"].rpartition(":")[2])
    ports = {}
    for name, cfg in config["modules"].items():
        if cfg.get("enabled"):
            port = int(cfg["port"])
            if port == listen:
                raise ValueError(f"modules.{name}.port {port} is the port of patchbay.listen")
            if port in ports:
                raise ValueError(f"modules.{name}.port {port} is also the port of modules.{ports[port]}")
            ports[port] = name
            script = module_code(home, name, cfg)
            if script is not None and (not cfg.get("command") or script.exists()):
                compile(script.read_text(), str(script), "exec")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(KERNEL.parent))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        check(args.home)
        return 0
    logs = Path(args.home) / ".mindform" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(logs / "kernel.log")],
    )
    mind = None
    try:
        mind = Mind(args.home)
        if mind.telemetry is not None:
            logging.getLogger().addHandler(otlp.Handler(mind.telemetry, "mindform.log"))
        return asyncio.run(mind.run())
    except Exception:
        log.exception("the kernel died")
        if mind is not None and mind.telemetry is not None:
            mind.telemetry.close(5)
        return 1


if __name__ == "__main__":
    sys.exit(main())
