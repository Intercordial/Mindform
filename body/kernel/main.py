#!/usr/bin/env python3
"""The kernel of a Mindform. The launcher starts it; it runs until it is told to stop.

It is a Patchbay node. It starts the modules, connects to them, and keeps what they send in the inbox. One at a
time, it gives the pending signals to the agent as a turn of the one session. A dream ends the session: the agent
writes the session into its memory, the kernel commits, and the next turn starts a new session.

The kernel is part of the body, and the mind may read and change it, as it may change the modules, the settings
and the templates in `prompts/` (the template `system` tells it so in every session). `pb restart` loads a change.
The launcher, which the mind cannot change, rolls back a kernel that cannot start.

    main.py --check     verify that the kernel can start (settings, imports, modules), and exit
    exit status 0       stopped;  75  restart me (the launcher does)
"""

from __future__ import annotations

import argparse
import asyncio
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
import patchbay  # noqa: E402
import prompt  # noqa: E402
import store  # noqa: E402
from patchbay import Node, Port, Signal  # noqa: E402

RESTART = 75
log = logging.getLogger("kernel")


class Mind:
    def __init__(self, home):
        self.home = Path(home)
        self.runtime = self.home / ".mindform"
        self.config = store.load_config(home)
        self.secrets = store.load_secrets(home)
        self.state = store.State(self.runtime)
        self.inbox = store.Inbox(self.runtime)
        self.zone = ZoneInfo(self.config["owner"]["timezone"])
        self.agent = agents.SUBSTRATES[self.config["agent"]["substrate"]](self.config["agent"], home, self.secrets)
        self.node = Node(
            self.config["mind"]["name"],
            inputs=[Port("sense", ["*/*"], doc="everything the mind perceives")],
            outputs=[
                Port("say", ["text/plain"], doc="what the mind says aloud"),
                Port("state", ["application/json"], retain=True, doc='{"status": idle|awake|dreaming|birth}'),
            ],
        )
        self.node.on_hello, self.node.on_signal = self.on_hello, self.on_signal
        self.wake = asyncio.Event()
        self.exit_code = None
        self.busy = False
        self.restart_requested = False
        self.dream_request = None
        self.dream_retry_at = 0.0
        self.processes = {}
        self.tasks = []

    # ------------------------------------------------------------------------------------------ Patchbay

    def on_hello(self, conn):
        """Offer the peer an output for each of its inputs, and perceive each of its outputs."""
        mirror = [Port(p.id, p.types, doc=p.doc) for p in conn.peer_inputs.values() if p.id not in self.node.outputs]
        wanted = list(self.node.outputs.values()) + mirror
        if [(p.id, p.types) for p in wanted] != [(p.id, p.types) for p in conn.outputs.values()]:
            conn.describe(outputs=wanted)
        conn.patch_all("sense")

    def on_signal(self, conn, input_id, signal, meta):
        self.inbox.put(conn.peer_id, meta["output"], signal.wire())
        self.wake.set()

    def set_status(self, status):
        self.state.update(status=status)
        self.node.send("state", patchbay.jsonsig({"status": status, "since": time.time()}))

    # -------------------------------------------------------------------------------------------- modules

    async def run_module(self, name, cfg):
        """Keep one module running. A module is a Patchbay node of its own; the kernel only starts it."""
        command = cfg.get("command") or ["python3", str(self.home / "modules" / name / "node.py")]
        data = self.runtime / "modules" / name
        data.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, MINDFORM_HOME=str(self.home), PYTHONPATH=str(self.home / "lib"))
        for secret in cfg.get("secrets", []):
            env[secret] = self.secrets.get(secret, "")
        argv = [*command, "--port", str(cfg["port"]), "--data", str(data), "--config", json.dumps(cfg)]
        delay = 1
        while self.exit_code is None:
            started = time.time()
            with open(self.runtime / "logs" / f"{name}.log", "ab") as out:
                proc = await asyncio.create_subprocess_exec(*argv, cwd=self.home, env=env, stdout=out, stderr=out)
                self.processes[name] = proc
                status = await proc.wait()
            if self.exit_code is not None:
                return
            log.warning("module %s exited with status %s", name, status)
            delay = 1 if time.time() - started > 60 else min(delay * 2, 60)
            await asyncio.sleep(delay)

    async def modules_ready(self, seconds=10):
        """Give the enabled modules a moment to come up, so that the first turn already sees them."""
        wanted = sum(1 for cfg in self.config["modules"].values() if cfg.get("enabled"))
        for _ in range(int(seconds / 0.1)):
            if sum(1 for conn in self.node.conns if conn.peer_id and conn.subscribed) >= wanted:
                return
            await asyncio.sleep(0.1)
        log.warning("not every module came up within %ds", seconds)

    # --------------------------------------------------------------------------------------------- control

    async def control(self, reader, writer):
        """The control socket: one JSON request per connection, one JSON reply. `bin/pb` speaks it."""
        try:
            reply = self.command(json.loads(await reader.readline()))
        except Exception as exc:
            reply = {"error": f"{type(exc).__name__}: {exc}"}
        writer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        try:
            await writer.drain()
        finally:
            writer.close()

    def command(self, req):
        cmd = req.get("cmd")
        if cmd == "status":
            return {
                **self.state.data,
                "name": self.node.id,
                "busy": self.busy,
                "pending": len(self.inbox.pending()),
                "peers": sorted(conn.peer_id for conn in self.node.conns if conn.peer_id),
                "modules": {name: proc.returncode is None for name, proc in self.processes.items()},
            }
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
            return self.emit(req)
        if cmd == "dream":
            self.dream_request = req.get("reason") or "requested"
            self.wake.set()
            return {"ok": True}
        if cmd == "restart":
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
                "limit": f"{self.config['dream']['context_tokens'] // 1000}k",
            },
            "nodes": sorted(conn.peer_id for conn in self.node.conns if conn.peer_id),
            **more,
        }

    async def run_agent(self, text, status):
        """One turn of the agent in the session. What it says goes out on `say`, except in a dream."""
        session, system = self.session()
        self.busy = True
        self.set_status(status)
        started = time.time()
        speak = None if status == "dreaming" else lambda words: self.node.send("say", patchbay.text(words))
        try:
            turn = await self.agent.run(text, session["id"], session["turns"] > 0, system, speak)
        except Exception as exc:
            log.exception("the agent could not run")
            turn = agents.Turn(error=f"{type(exc).__name__}: {exc}")
        finally:
            self.busy = False
        if self.exit_code is not None:
            turn.ok, turn.error = False, turn.error or "interrupted"
        if turn.ok:
            session = {**session, "turns": session["turns"] + 1}
            session["context_tokens"] = turn.context_tokens or session["context_tokens"]
            self.state.update(session=session, last_turn=self.now().isoformat())
            (self.runtime / "healthy").touch()
        elif session["turns"] == 0:
            self.state.update(session=None)  # a session that never completed a turn cannot be resumed
        if turn.rate_limit:
            self.state.update(rate_limit=turn.rate_limit)
        record = {
            "time": self.now().isoformat(timespec="seconds"),
            "kind": status,
            "ok": turn.ok,
            "seconds": round(time.time() - started, 1),
            "context_tokens": turn.context_tokens,
            "cost_usd": turn.cost_usd,
            "error": turn.error,
            "prompt": text,
            "said": turn.text,
        }
        with open(self.runtime / "logs" / "turns.jsonl", "a") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
        log.info("%s turn: %s in %.0fs, context %d", status, "ok" if turn.ok else turn.error, record["seconds"], turn.context_tokens)
        self.set_status("idle")
        return turn

    async def wake_turn(self, batch):
        facts = self.facts()
        parts = [prompt.render("turn", facts)]
        for _, item in batch:
            when = datetime.fromtimestamp(item.get("time") or item["received"], self.zone)
            parts.append(prompt.signal(self.home, item, facts, when))
        turn = await self.run_agent("\n".join(parts), "awake")
        if turn.ok:
            self.inbox.ack(batch)
        return turn.ok

    async def birth(self):
        """The first turn of a life: the agent reads its seed and writes its own identity layer."""
        facts = self.facts()
        text = prompt.render("turn", facts) + "\n" + prompt.render("birth", facts)
        turn = await self.run_agent(text, "birth")
        if not turn.ok:
            return False
        self.commit(f"birth: {self.config['mind']['name']}")
        self.state.update(born=True, born_at=self.now().isoformat(), session=None)
        return True

    # ---------------------------------------------------------------------------------------------- dreams

    def dream_due(self):
        """The reason to dream now, or None."""
        session = self.state["session"]
        if not session or not session["turns"]:
            self.dream_request = None
            return None
        if self.dream_request:
            return self.dream_request
        if time.time() < self.dream_retry_at:
            return None
        cfg = self.config["dream"]
        if session["context_tokens"] >= cfg["context_tokens"]:
            return "the context is nearly full"
        since = self.state["last_dream"] or self.state.data.get("born_at") or session["started"]
        awake = time.time() - datetime.fromisoformat(since).timestamp()
        if awake >= cfg["max_awake_hours"] * 3600:
            return "awake for a long time"
        alone = self.node.peer("console") is None
        if awake >= cfg["min_awake_hours"] * 3600 and store.in_window(cfg["window"], self.now()) and alone:
            return "it is night for the owner"
        return None

    async def dream(self, reason):
        self.dream_request = None
        facts = self.facts(reason=reason)
        text = prompt.render("turn", facts) + "\n" + prompt.render("dream", facts)
        turn = await self.run_agent(text, "dreaming")
        if not turn.ok:
            self.dream_retry_at = time.time() + 600
            return False
        self.commit(f"dream: {self.now():%Y-%m-%d %H:%M}")
        self.state.update(session=None, last_dream=self.now().isoformat(), dreams=self.state["dreams"] + 1)
        return True

    def commit(self, message):
        """Commit whatever the agent left uncommitted. The git history is the log of the life."""
        try:
            subprocess.run(["git", "add", "-A"], cwd=self.home, check=True, capture_output=True)
            dirty = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=self.home).returncode != 0
            if dirty:
                subprocess.run(["git", "commit", "-q", "-m", message], cwd=self.home, check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            log.error("git commit failed: %s", getattr(exc, "stderr", exc))

    # ------------------------------------------------------------------------------------------------ life

    def boot_signal(self):
        """Tell the mind that its kernel has started, with whatever the launcher left to say."""
        notices = []
        for path in sorted((self.runtime / "notices").glob("*.md")):
            notices.append(path.read_text().strip())
            path.unlink()
        data = {"event": "the kernel started", "notices": notices}
        self.inbox.put("kernel", "boot", {"type": "application/json", "data": data, "flush": True})

    async def live(self):
        failures = 0
        while self.exit_code is None:
            self.wake.clear()
            if not self.state["born"]:
                ok = await self.birth()
            elif reason := self.dream_due():
                ok = await self.dream(reason)
            elif batch := self.inbox.pending():
                ok = await self.wake_turn(batch)
            else:
                await self.wake.wait()
                continue
            if self.restart_requested and self.exit_code is None:
                self.exit_code = RESTART
            if ok:
                failures = 0
            elif self.exit_code is None:
                failures += 1
                delay = min(self.config["agent"]["retry_seconds"] * 2 ** (failures - 1), 600)
                log.warning("turn failed (%d in a row); trying again in %ds", failures, delay)
                try:
                    await asyncio.wait_for(self.stopped.wait(), delay)
                except asyncio.TimeoutError:
                    pass

    async def pulse(self):
        while True:
            (self.runtime / "alive").touch()
            await asyncio.sleep(10)

    def stop(self):
        self.exit_code = 0 if self.exit_code is None else self.exit_code
        self.agent.stop()
        self.stopped.set()
        self.wake.set()

    async def run(self):
        for name in ("logs", "notices", "modules"):
            (self.runtime / name).mkdir(parents=True, exist_ok=True)
        self.stopped = asyncio.Event()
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
                self.tasks.append(asyncio.create_task(self.run_module(name, cfg)))
                self.node.dial(f"ws://127.0.0.1:{cfg['port']}")
        for url in self.config["patchbay"]["peers"]:
            self.node.dial(url)
        await self.modules_ready()
        self.boot_signal()
        self.set_status("idle")
        log.info("kernel of %s is up, Patchbay on %s:%s", self.node.id, host, port)
        try:
            await self.live()
        finally:
            for task in self.tasks:
                task.cancel()
            for proc in self.processes.values():
                if proc.returncode is None:
                    proc.terminate()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.node.close()
            server.close()
            socket_path.unlink(missing_ok=True)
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
    for name, cfg in config["modules"].items():
        if cfg.get("enabled"):
            int(cfg["port"])
            if not cfg.get("command"):
                path = home / "modules" / name / "node.py"
                compile(path.read_text(), str(path), "exec")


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
    try:
        return asyncio.run(Mind(args.home).run())
    except Exception:
        log.exception("the kernel died")
        return 1


if __name__ == "__main__":
    sys.exit(main())
