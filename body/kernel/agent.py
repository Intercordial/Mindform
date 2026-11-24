"""The agent substrate. The kernel asks it for one thing: run a turn of a session and report what happened.

`ClaudeCode` drives the Claude Code CLI in print mode. Its state (transcripts, credentials) lives in
`.mindform/claude`, inside the body, through CLAUDE_CONFIG_DIR.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Turn:
    ok: bool = False
    error: str = ""
    text: list = field(default_factory=list)
    context_tokens: int = 0
    cost_usd: float = 0.0
    rate_limit: dict | None = None


class ClaudeCode:
    def __init__(self, config, home, secrets):
        self.config, self.home = config, Path(home)
        self.token = secrets.get("CLAUDE_CODE_OAUTH_TOKEN", "")
        self.proc = None

    def argv(self, session_id, resume, system_file):
        cfg = self.config
        argv = [cfg["command"], "-p", "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions"]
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

    async def run(self, prompt, session_id, resume, system_file, on_text=None):
        """One turn: the prompt goes in, the agent works until it stops. `on_text` hears what it says."""
        turn = Turn()
        for name in ("home", "claude"):
            (self.home / ".mindform" / name).mkdir(parents=True, exist_ok=True)
        self.proc = proc = await asyncio.create_subprocess_exec(
            *self.argv(session_id, resume, system_file),
            cwd=self.home,
            env=self.env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
            start_new_session=True,
        )
        stderr = asyncio.create_task(proc.stderr.read())
        try:
            proc.stdin.write(prompt.encode())
            await proc.stdin.drain()
            proc.stdin.close()
            timeout = self.config["turn_timeout_minutes"] * 60
            await asyncio.wait_for(self._read(proc, turn, on_text), timeout)
            await proc.wait()
        except asyncio.TimeoutError:
            turn.ok, turn.error = False, "the turn ran out of time"
        finally:
            self.stop()
            await proc.wait()
            self.proc = None
        if not turn.ok and not turn.error:
            tail = (await stderr).decode(errors="replace").strip()[-600:]
            turn.error = tail or f"the agent exited with status {proc.returncode}"
        stderr.cancel()
        return turn

    async def _read(self, proc, turn, on_text):
        async for line in proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "assistant" and not event.get("parent_tool_use_id"):
                message = event.get("message", {})
                usage = message.get("usage") or {}
                context = sum(
                    usage.get(key) or 0
                    for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                )
                if context:
                    turn.context_tokens = context
                for block in message.get("content", []):
                    if block.get("type") == "text" and block.get("text", "").strip():
                        turn.text.append(block["text"])
                        if on_text:
                            on_text(block["text"])
            elif kind == "rate_limit_event":
                turn.rate_limit = event.get("rate_limit_info")
            elif kind == "result":
                turn.ok = not event.get("is_error")
                turn.cost_usd = event.get("total_cost_usd") or 0.0
                if not turn.ok:
                    turn.error = str(event.get("result") or event.get("subtype") or "error")[:600]

    def stop(self):
        """End the running turn, with everything it started."""
        proc = self.proc
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


SUBSTRATES = {"claude-code": ClaudeCode}
