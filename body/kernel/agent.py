"""The agent substrate. The kernel asks it for one thing: keep a session running, take in the messages written
to it, and report what happens.

`ClaudeCode` drives the Claude Code CLI as one process per session, with streaming input: a message written while
the agent works is read by it after the tool call in progress, or at the end of its answer; a message written
while it is idle starts a turn. Its state (transcripts, credentials) lives in `.mindform/claude`, inside the body,
through CLAUDE_CONFIG_DIR.

Events, given to the callback of `start` as (name, data):

    read        the tag of a message the agent has taken in
    text        something the agent said
    context     the size of the session's context, in tokens
    rate_limit  what the provider says about the limits of the account, as it is
    result      a turn ended: {"ok", "error", "total_cost_usd", "tokens", "models"}; the cost is that of the
                whole session so far, at list price
    exit        the process ended: {"code", "error", "expected"}
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import uuid
from pathlib import Path


class ClaudeCode:
    def __init__(self, config, home, secrets):
        self.config, self.home = config, Path(home)
        self.token = secrets.get("CLAUDE_CODE_OAUTH_TOKEN", "")
        self.proc = self.reader = self.on_event = None
        self.stopping = False

    def argv(self, session_id, resume, system_file):
        cfg = self.config
        argv = [cfg["command"], "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
        argv += ["--replay-user-messages", "--dangerously-skip-permissions"]
        argv += ["--append-system-prompt-file", str(system_file)]
        if cfg["model"]:
            argv += ["--model", cfg["model"]]
        if cfg["effort"]:
            argv += ["--effort", cfg["effort"]]
        if cfg["disallowed_tools"]:
            argv += ["--disallowed-tools", ",".join(cfg["disallowed_tools"])]
        argv += ["--resume", session_id] if resume else ["--session-id", session_id]
        return argv

    def env(self):
        runtime = self.home / ".mindform"
        env = dict(os.environ)
        env.update(
            HOME=str(runtime / "home"),
            CLAUDE_CONFIG_DIR=str(runtime / "claude"),
            CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
            DISABLE_AUTOUPDATER="1",
            MINDFORM_HOME=str(self.home),
            PATH=f"{self.home / 'bin'}:{env.get('PATH', '')}",
        )
        if self.token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = self.token
        return env

    @property
    def alive(self):
        return self.proc is not None and self.proc.returncode is None

    async def start(self, session_id, resume, system_file, on_event):
        """Start the process of a session: a new one, or one that is resumed."""
        for name in ("home", "claude"):
            (self.home / ".mindform" / name).mkdir(parents=True, exist_ok=True)
        self.on_event, self.stopping = on_event, False
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv(session_id, resume, system_file),
            cwd=self.home,
            env=self.env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
            start_new_session=True,
        )
        self.reader = asyncio.create_task(self._read(self.proc))

    def send(self, text):
        """Write a message to the agent. Returns its tag, which comes back in a `read` event."""
        tag = str(uuid.uuid4())
        message = {"type": "user", "uuid": tag, "message": {"role": "user", "content": text}}
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        return tag

    async def _read(self, proc):
        stderr = asyncio.create_task(proc.stderr.read())
        async for line in proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            self.on_event("alive", None)  # any output, a helper's included, shows the agent is still working
            if kind == "user" and event.get("isReplay"):
                self.on_event("read", event.get("uuid"))
            elif kind == "assistant" and not event.get("parent_tool_use_id"):
                message = event.get("message", {})
                usage = message.get("usage") or {}
                context = sum(
                    usage.get(key) or 0
                    for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                )
                if context:
                    self.on_event("context", context)
                for block in message.get("content", []):
                    if block.get("type") == "text" and block.get("text", "").strip():
                        self.on_event("text", block["text"])
            elif kind == "rate_limit_event":
                self.on_event("rate_limit", event.get("rate_limit_info"))
            elif kind == "result":
                ok = not event.get("is_error")
                error = "" if ok else str(event.get("result") or event.get("subtype") or "error")[:600]
                usage = event.get("usage") or {}
                tokens = {
                    "input": usage.get("input_tokens") or 0,
                    "output": usage.get("output_tokens") or 0,
                    "cache_read": usage.get("cache_read_input_tokens") or 0,
                    "cache_write": usage.get("cache_creation_input_tokens") or 0,
                }
                report = {"ok": ok, "error": error, "total_cost_usd": event.get("total_cost_usd") or 0.0}
                self.on_event("result", {**report, "tokens": tokens, "models": sorted(event.get("modelUsage") or {})})
        code = await proc.wait()
        error = (await stderr).decode(errors="replace").strip()[-600:]
        self.on_event("exit", {"code": code, "error": error, "expected": self.stopping})

    async def stop(self):
        """End the process: let it finish by closing its input, and after a while make it."""
        proc = self.proc
        if proc is None:
            return
        self.stopping = True
        if proc.returncode is None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            for signum in (None, signal.SIGTERM, signal.SIGKILL):
                if signum is not None:
                    try:
                        os.killpg(proc.pid, signum)
                    except ProcessLookupError:
                        pass
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                    break
                except asyncio.TimeoutError:
                    continue
        if self.reader is not None:
            await asyncio.gather(self.reader, return_exceptions=True)
        self.proc = self.reader = None


SUBSTRATES = {"claude-code": ClaudeCode}
