"""The agent substrate. The kernel asks it for one thing: keep a session running, take in the messages written
to it, and report what happens.

It logs in with one secret (`credential`): the OAuth token of a Claude subscription (`CLAUDE_CODE_OAUTH_TOKEN`,
from `claude setup-token`), or an Anthropic API key (`ANTHROPIC_API_KEY`), billed per token. `[agent] auth` chooses
("oauth" or "api_key"); empty, the token when it is set, else the key. Only the chosen one reaches the agent.

`ClaudeCode` drives the Claude Code CLI as one process per session, with streaming input: a message written while
the agent works is read by it after the tool call in progress, or at the end of its answer; a message written
while it is idle starts a turn. Its state (transcripts, credentials) lives in `.mindform/claude`, inside the body,
through CLAUDE_CONFIG_DIR. Its transcripts are kept for a hundred years (`cleanupPeriodDays`): beside the telemetry,
they are the record of everything the agent did.

With `[telemetry]` on, Claude Code exports its own OpenTelemetry (prompts, responses, tool calls with their input,
and, on traces, their output) to the same endpoint, with the token in its environment. Claude Code does not pass
OTEL_* variables on to the commands it runs.

Events, given to the callback of `start` as (name, data):

    read        the tag of a message the agent has taken in
    text        something the agent said
    block       a piece of the conversation: {"role", "block", "parent"}: what the agent said and the tools it called
                (assistant: text, tool_use), and what the tools returned (user: tool_result); `parent` is the
                tool call of the helper it belongs to, or None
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
import re
import signal
import uuid
from pathlib import Path

KEEP_TRANSCRIPTS = json.dumps({"cleanupPeriodDays": 36500})
CONTENT_MAX = 16000  # UTF-16 units of one attribute: CJK takes 3 bytes each, and Loki takes 64 KB of metadata per line
TELEMETRY_ENV = ("OTEL_", "CLAUDE_CODE_ENABLE_TELEMETRY", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA", "CLAUDE_CODE_OTEL_")
PERSISTED = re.compile(r"Full output saved to: (\S+)")
# the secret each way of logging in takes, in the order an empty `[agent] auth` tries them
CREDENTIALS = {"oauth": "CLAUDE_CODE_OAUTH_TOKEN", "api_key": "ANTHROPIC_API_KEY"}
BILLING = {"oauth": "subscription", "api_key": "api"}
# what Claude Code would also log in with, were it in the kernel's environment: never passed on
LOGINS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def credential(config, secrets):
    """How the agent logs in: ("oauth" | "api_key", the name of its secret), or (None, None) when there is nothing to
    log in with. `[agent] auth` names one, even when its secret is missing (the turns then fail to log in, and say so);
    empty, the first of CREDENTIALS that is set."""
    chosen = config.get("auth") or ""
    if chosen:
        return chosen, CREDENTIALS[chosen]
    for kind, name in CREDENTIALS.items():
        if secrets.get(name):
            return kind, name
    return None, None


class ClaudeCode:
    def __init__(self, config, home, secrets, telemetry=None, mind=""):
        self.config, self.home = config, Path(home)
        self.auth, self.secret = credential(config, secrets)
        self.token = secrets.get(self.secret, "") if self.secret else ""
        self.billing = BILLING.get(self.auth)
        self.telemetry, self.mind = telemetry or {}, mind
        self.telemetry_token = secrets.get(self.telemetry.get("token_env") or "", "")
        self.proc = self.reader = self.on_event = None
        self.stopping = False

    def argv(self, session_id, resume, system_file):
        cfg = self.config
        argv = [cfg["command"], "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
        argv += ["--replay-user-messages", "--dangerously-skip-permissions"]
        argv += ["--append-system-prompt-file", str(system_file), "--settings", KEEP_TRANSCRIPTS]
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
        env = {k: v for k, v in os.environ.items() if not k.startswith(TELEMETRY_ENV) and k not in LOGINS}
        env.update(
            HOME=str(runtime / "home"),
            CLAUDE_CONFIG_DIR=str(runtime / "claude"),
            CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
            DISABLE_AUTOUPDATER="1",
            MINDFORM_HOME=str(self.home),
            PATH=f"{self.home / 'bin'}:{env.get('PATH', '')}",
        )
        if self.token:
            env[self.secret] = self.token
        env.update(self.telemetry_env())
        return env

    def telemetry_env(self):
        """Claude Code's own OpenTelemetry, with every piece of content it can export."""
        cfg = self.telemetry
        if not (cfg.get("enabled") and cfg.get("claude_code") and cfg.get("endpoint")):
            return {}
        env = {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
            "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",  # traces: the only place Claude Code puts what tools return
            "OTEL_LOGS_EXPORTER": "otlp",
            "OTEL_METRICS_EXPORTER": "otlp",
            "OTEL_TRACES_EXPORTER": "otlp",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_EXPORTER_OTLP_ENDPOINT": cfg["endpoint"].rstrip("/"),
            "OTEL_LOG_USER_PROMPTS": "1",
            "OTEL_LOG_ASSISTANT_RESPONSES": "1",
            "OTEL_LOG_TOOL_DETAILS": "1",
            "OTEL_LOG_TOOL_CONTENT": "1",
            "CLAUDE_CODE_OTEL_CONTENT_MAX_LENGTH": str(CONTENT_MAX),
            "OTEL_RESOURCE_ATTRIBUTES": f"service.namespace={self.mind}",
        }
        if self.telemetry_token:
            env["OTEL_EXPORTER_OTLP_HEADERS"] = f"Authorization=Bearer {self.telemetry_token}"
        return env

    def persisted(self, text):
        """A tool's output that Claude Code put in a file because it was long, in full; else the text as it is."""
        found = PERSISTED.search(text) if isinstance(text, str) else None
        if found:
            path = Path(found.group(1))
            try:
                if path.resolve().is_relative_to((self.home / ".mindform" / "claude").resolve()) and path.is_file():
                    return path.read_text(errors="replace")
            except OSError:
                pass
        return text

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
            if kind in ("assistant", "user") and not event.get("isReplay"):
                content = (event.get("message") or {}).get("content")
                for block in content if isinstance(content, list) else []:
                    if block.get("type") in ("text", "tool_use", "tool_result"):
                        self.on_event("block", {"role": kind, "block": block, "parent": event.get("parent_tool_use_id")})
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
