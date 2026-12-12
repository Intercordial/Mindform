"""The agent substrate. The kernel asks it for one thing: keep a session running, take in the messages written
to it, and report what happens. `[agent] substrate` chooses it: "claude-code" (`ClaudeCode`) or "codex" (`Codex`).

It logs in one way (`credential`), which `[agent] auth` chooses among those of the substrate. Claude Code: the OAuth
token of a Claude subscription ("oauth": `CLAUDE_CODE_OAUTH_TOKEN`, from `claude setup-token`), or an Anthropic API
key ("api_key": `ANTHROPIC_API_KEY`), billed per token; empty, the token when it is set, else the key. Codex: a
ChatGPT subscription ("chatgpt": no secret, but the `auth.json` that `codex login` leaves in CODEX_HOME, which Codex
renews by itself), or an OpenAI API key ("openai_api_key": `OPENAI_API_KEY`), billed per token; empty, the
subscription when its `auth.json` is there, else the key. Only the chosen one reaches the agent.

`ClaudeCode` drives the Claude Code CLI as one process per session, with streaming input: a message written while
the agent works is read by it after the tool call in progress, or at the end of its answer; a message written
while it is idle starts a turn. Its state (transcripts, credentials) lives in `.mindform/claude`, inside the body,
through CLAUDE_CONFIG_DIR. Its transcripts are kept for a hundred years (`cleanupPeriodDays`): beside the telemetry,
they are the record of everything the agent did.

`Codex` drives `codex app-server`, also one process per session, speaking JSON-RPC over its input and output: a
session is a thread of Codex (which of its threads, `.mindform/codex-threads.json` says); a message written while
the agent is idle starts a turn (`turn/start`), one written while it works is put into the turn in progress
(`turn/steer`), or, when Codex does not take it, waits and starts the next turn. Its state (threads, `auth.json`)
lives in `.mindform/codex`, through CODEX_HOME. No approvals, no sandbox: the container is the boundary, as with
Claude Code. What it does not do yet is said at the class.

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
import collections
import json
import logging
import os
import re
import signal
import uuid
from pathlib import Path

log = logging.getLogger("kernel")

KEEP_TRANSCRIPTS = json.dumps({"cleanupPeriodDays": 36500})
CONTENT_MAX = 16000  # UTF-16 units of one attribute: CJK takes 3 bytes each, and Loki takes 64 KB of metadata per line
TELEMETRY_ENV = ("OTEL_", "CLAUDE_CODE_ENABLE_TELEMETRY", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA", "CLAUDE_CODE_OTEL_")
PERSISTED = re.compile(r"Full output saved to: (\S+)")
# the secret each way of logging in takes, in the order an empty `[agent] auth` tries them: Claude Code's, and, by
# substrate, everyone's (a ChatGPT subscription has no secret: Codex keeps its login in CODEX_HOME/auth.json)
CREDENTIALS = {"oauth": "CLAUDE_CODE_OAUTH_TOKEN", "api_key": "ANTHROPIC_API_KEY"}
WAYS = {"claude-code": CREDENTIALS, "codex": {"chatgpt": None, "openai_api_key": "OPENAI_API_KEY"}}
BILLING = {"oauth": "subscription", "api_key": "api", "chatgpt": "subscription", "openai_api_key": "api"}
# what Claude Code or Codex would also log in with, were it in the kernel's environment: never passed on
LOGINS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN")  # fmt: skip
ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Codex names a window of a subscription by its length in minutes; the resource module and the alerts of the
# settings name it as Claude Code does
WINDOWS = {300: "five_hour", 10080: "seven_day"}
# `[agent] effort` goes to Codex as it is: its models advertise their own efforts (`model/list`), and those of today
# have the names Claude Code uses (low, medium, high, xhigh, max). A name that differs one day goes here.
EFFORTS = {}


def codex_home(home):
    return Path(home) / ".mindform" / "codex"


def credential(config, secrets, home=None):
    """How the agent logs in: (the way, the name of its secret or None), or (None, None) when there is nothing to
    log in with. `[agent] auth` names one, even when its secret is missing (the turns then fail to log in, and say so);
    empty, the first of the substrate's ways that is set: a secret, or for "chatgpt" the `auth.json` in the body
    (`home`)."""
    ways = WAYS.get(config.get("substrate") or "claude-code", CREDENTIALS)
    chosen = config.get("auth") or ""
    if chosen:
        return chosen, ways.get(chosen)
    for kind, name in ways.items():
        if secrets.get(name) if name else home is not None and (codex_home(home) / "auth.json").is_file():
            return kind, name
    return None, None


async def end(proc):
    """End a process: let it finish by closing its input, and after a while make it."""
    if proc.returncode is not None:
        return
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


def codex_limits(snapshot, known):
    """What Codex reports of the limits of a ChatGPT subscription (`RateLimitSnapshot`: `primary` and `secondary`,
    each {"usedPercent", "windowDurationMins", "resetsAt"}), in the shape of Claude Code's `rate_limit_info`, which
    the kernel and the resource module read: {"status": "allowed" | "rejected", "unifiedWindows": {name:
    {"utilization": 0..1, "resetsAt": epoch, "status"}}}, and for a limit that is reached "rateLimitType" and
    "resetsAt". A window is named by its length (`WINDOWS`; another length: "<minutes>_minutes"). `known` holds the
    windows reported before: a report may leave one out."""
    for slot in ("primary", "secondary"):
        window = snapshot.get(slot)
        if not isinstance(window, dict) or not isinstance(window.get("usedPercent"), (int, float)):
            continue
        minutes = window.get("windowDurationMins")
        name = WINDOWS.get(minutes) or (f"{minutes}_minutes" if minutes else slot)
        used = window["usedPercent"] / 100
        known[name] = {"utilization": used, "status": "rejected" if used >= 1 else "allowed"}
        if isinstance(window.get("resetsAt"), (int, float)):
            known[name]["resetsAt"] = window["resetsAt"]
    reached = [name for name, window in known.items() if window["status"] == "rejected"]
    info = {"status": "rejected" if reached or snapshot.get("rateLimitReachedType") else "allowed", "unifiedWindows": dict(known)}
    if reached:
        resets = [known[name]["resetsAt"] for name in reached if "resetsAt" in known[name]]
        info.update({"rateLimitType": reached[0]}, **({"resetsAt": max(resets)} if resets else {}))
    for key in ("planType", "rateLimitReachedType"):
        if snapshot.get(key):
            info[key] = snapshot[key]
    return info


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
        await end(proc)
        if self.reader is not None:
            await asyncio.gather(self.reader, return_exceptions=True)
        self.proc = self.reader = None


THREADS = 50  # sessions whose thread of Codex is remembered: only the last one is ever resumed
TOKENS = ("inputTokens", "cachedInputTokens", "outputTokens", "cacheWriteInputTokens")
# the items of a Codex turn that are tool calls: the tool's name and input, then what it returned and whether it failed
TOOLS = {
    "commandExecution": lambda item: ("shell", {"command": item.get("command"), "cwd": item.get("cwd")}),
    "fileChange": lambda item: ("apply_patch", {"changes": item.get("changes")}),
    "mcpToolCall": lambda item: (f"mcp__{item.get('server')}__{item.get('tool')}", item.get("arguments")),
    "dynamicToolCall": lambda item: (str(item.get("tool")), item.get("arguments")),
    "webSearch": lambda item: ("web_search", {"query": item.get("query")}),
}


def codex_returned(item):
    """What a tool call of Codex returned, and whether it failed."""
    kind, status = item.get("type"), item.get("status")
    failed = status in ("failed", "declined")
    if kind == "commandExecution":
        return item.get("aggregatedOutput") or "", failed or item.get("exitCode") not in (None, 0)
    if kind == "fileChange":
        changes = [f"{(change.get('kind') or {}).get('type')} {change.get('path')}" for change in item.get("changes") or []]
        return "\n".join([str(status), *changes]), failed
    if kind == "mcpToolCall":
        if item.get("error"):
            return str(item["error"].get("message") or ""), True
        return (item.get("result") or {}).get("content") or "", failed
    if kind == "dynamicToolCall":
        return item.get("contentItems") or "", failed or item.get("success") is False
    return str(status or ""), failed


def codex_error(error):
    """The error of a turn of Codex, as one line: its message, and what kind Codex says it is, in words (the kernel
    tells the causes of a failure apart by the words: "usage limit exceeded", "unauthorized")."""
    if not isinstance(error, dict):
        return ""
    info = error.get("codexErrorInfo")
    name = info if isinstance(info, str) else next(iter(info), "") if isinstance(info, dict) else ""
    words = re.sub(r"(?<!^)([A-Z])", r" \1", name).lower()
    return (str(error.get("message") or "") + (f" ({words})" if words and words != "other" else "")).strip()


class Codex:
    """Codex, through `codex app-server` (JSON-RPC, one line a message; the methods and fields are those of
    `codex app-server generate-json-schema`, codex-cli 0.177.3).

    Not as with Claude Code, in this first version: the helpers Codex starts are threads of their own, and what they
    do is not reported (no block has a `parent`); Codex reads its own skills (not `.claude/skills/`) and AGENTS.md
    (not CLAUDE.md: see `instructions`); none of its own telemetry is exported, only what the kernel records;
    it tells no cost, so `total_cost_usd` is 0 and only the tokens are counted; `[agent] disallowed_tools` names
    tools of Claude Code and is ignored."""

    def __init__(self, config, home, secrets, telemetry=None, mind=""):
        self.config, self.home = config, Path(home)
        self.auth, self.secret = credential(config, secrets, home)
        self.token = secrets.get(self.secret, "") if self.secret else ""
        self.billing = BILLING.get(self.auth)
        self.proc = self.reader = self.on_event = None
        self.stopping = False

    def argv(self):
        """An API key is given to Codex over the protocol and kept in its memory (`ephemeral`), never in a file or
        in the environment, where the commands the agent runs would find it. A subscription's login is the file
        `auth.json` in CODEX_HOME."""
        store = "ephemeral" if self.auth == "openai_api_key" else "file"
        return [self.config["command"], "app-server", "-c", f'cli_auth_credentials_store="{store}"']

    def env(self):
        runtime = self.home / ".mindform"
        env = {k: v for k, v in os.environ.items() if not k.startswith(TELEMETRY_ENV) and k not in LOGINS}
        env.update(
            HOME=str(runtime / "home"),
            CODEX_HOME=str(codex_home(self.home)),
            MINDFORM_HOME=str(self.home),
            PATH=f"{self.home / 'bin'}:{env.get('PATH', '')}",
        )
        return env

    def instructions(self, system_file):
        """The developer instructions of the thread: the session's system prompt, and the manual. Codex reads
        AGENTS.md by itself, not CLAUDE.md: a body without an AGENTS.md has its CLAUDE.md put here, as it is when the
        session starts. (A link AGENTS.md -> CLAUDE.md would do it too, but the kernel would be writing a file into
        the part of the body that is the mind's own, and under git. A mind that makes an AGENTS.md takes over.)"""
        text = Path(system_file).read_text()
        manual = self.home / "CLAUDE.md"
        if manual.is_file() and not (self.home / "AGENTS.md").exists():
            text += f"\n\n## CLAUDE.md\n\n{manual.read_text()}"
        return text

    def persisted(self, text):
        return text

    def threads(self):
        """The thread of Codex of each session: {session ID: thread ID}."""
        try:
            known = json.loads((self.home / ".mindform" / "codex-threads.json").read_text())
            return known if isinstance(known, dict) else {}
        except (OSError, ValueError):
            return {}

    def remember(self, session_id, thread):
        known = self.threads()
        known.pop(session_id, None)
        known[session_id] = thread
        path = self.home / ".mindform" / "codex-threads.json"
        path.write_text(json.dumps(dict(list(known.items())[-THREADS:]), indent=1) + "\n")

    @property
    def alive(self):
        return self.proc is not None and self.proc.returncode is None

    async def start(self, session_id, resume, system_file, on_event):
        """Start the process of a session, and ask it for the session's thread: a new one, or the one to resume. A
        session to resume whose thread is not known (it began on another substrate) goes on in a new thread."""
        for name in ("home", "codex"):
            (self.home / ".mindform" / name).mkdir(parents=True, exist_ok=True)
        self.on_event, self.stopping, self.session_id = on_event, False, session_id
        self.thread = self.turn = self.ended = self.fatal = self.total = self.base = self.limit_id = None
        self.starting = False  # a `turn/start` is on its way
        self.queue, self.held, self.unread = [], [], {}  # messages: to write, waiting for the turn to end, written and not read
        self.calls, self.serial, self.items, self.models, self.windows = {}, 0, set(), [], {}
        params = {"cwd": str(self.home), "approvalPolicy": "never", "sandbox": "danger-full-access"}
        params["developerInstructions"] = self.instructions(system_file)
        if self.config["model"]:
            params["model"] = self.config["model"]
        known = self.threads().get(session_id) if resume else None
        self.opening = ("thread/resume", {**params, "threadId": known, "excludeTurns": True}) if known else ("thread/start", params)
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv(),
            cwd=self.home,
            env=self.env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
            start_new_session=True,
        )
        self.reader = asyncio.create_task(self._read(self.proc))
        self._call("initialize", {"clientInfo": {"name": "mindform", "title": "Mindform", "version": "1"}}, "initialize")

    def send(self, text):
        """Write a message to the agent. Returns its tag, which comes back in a `read` event."""
        tag = str(uuid.uuid4())
        self.queue.append((tag, text))
        self._pump()
        return tag

    def _pump(self):
        """Write what waits: into the turn in progress, else as a new turn (one message; the rest follows into it)."""
        while self.thread and self.queue and (self.turn or not self.starting):
            tag, text = self.queue.pop(0)
            self.unread[tag] = text
            params = {"threadId": self.thread, "input": [{"type": "text", "text": text}], "clientUserMessageId": tag}
            if self.turn:
                self._call("turn/steer", {**params, "expectedTurnId": self.turn}, "steer", (tag, text, self.turn))
            else:
                if self.config["effort"]:
                    params["effort"] = EFFORTS.get(self.config["effort"], self.config["effort"])
                self.starting = True
                self._call("turn/start", params, "turn", tag)

    def _write(self, message):
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        except (OSError, RuntimeError):
            pass  # the process is ending: its exit is reported

    def _call(self, method, params, kind, about=None):
        self.serial += 1
        self.calls[self.serial] = (kind, about)
        self._write({"id": self.serial, "method": method, **({} if params is None else {"params": params})})

    def _fail(self, error):
        """The session cannot be: end the process, which is reported as its exit, with this error."""
        self.fatal = error[:600]
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    async def _read(self, proc):
        tail = collections.deque(maxlen=20)

        async def errors():
            async for line in proc.stderr:
                tail.append(ANSI.sub("", line.decode(errors="replace")).rstrip())

        stderr = asyncio.create_task(errors())
        async for line in proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            self.on_event("alive", None)  # any output shows the agent is still working
            try:
                if "method" not in message:
                    self._answered(message)
                elif "id" in message:
                    self._asked(message)
                else:
                    self._told(message["method"], message.get("params") or {})
            except Exception:  # a message that is not as expected must not end the reading of those after it
                log.exception("the kernel could not take in what Codex wrote: %s", line[:300])
        code = await proc.wait()
        await asyncio.gather(stderr, return_exceptions=True)
        error = self.fatal or "\n".join(tail).strip()[-600:]
        self.on_event("exit", {"code": code, "error": error, "expected": self.stopping})

    def _asked(self, message):
        """Codex asks the client something. Nothing needs approval (`approvalPolicy` is "never"); an approval asked
        for all the same is given, and anything else is refused, so that the turn does not wait for ever."""
        if message["method"] in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            self._write({"id": message["id"], "result": {"decision": "accept"}})
        else:
            self._write({"id": message["id"], "error": {"code": -32601, "message": f"mindform does not answer {message['method']}"}})

    def _answered(self, message):
        kind, about = self.calls.pop(message.get("id"), (None, None))
        error, result = message.get("error"), message.get("result") or {}
        said = str((error or {}).get("message") or error)
        if kind in ("initialize", "login", "thread") and error:
            self._fail(f"codex {self.opening[0] if kind == 'thread' else kind}: {said}")
        elif kind == "initialize":
            self._write({"method": "initialized"})
            if self.auth == "openai_api_key" and self.token:
                self._call("account/login/start", {"type": "apiKey", "apiKey": self.token}, "login")
            else:
                self._call(*self.opening, "thread")
        elif kind == "login":
            self._call(*self.opening, "thread")
        elif kind == "thread":
            self.thread = result["thread"]["id"]
            self.remember(self.session_id, self.thread)
            self.models = [result["model"]] if result.get("model") else []
            if self.billing == "subscription":
                self._call("account/rateLimits/read", None, "limits")
            self._pump()
        elif kind == "limits":
            if not error and isinstance(result.get("rateLimits"), dict):
                self.limit_id = result["rateLimits"].get("limitId")
                self._limits(result["rateLimits"])
        elif kind == "turn":
            if error:  # the turn did not begin
                self.starting = False
                self.queue, self.held, self.unread = [], [], {}
                self.on_event("result", {"ok": False, "error": said[:600], "total_cost_usd": 0.0, "tokens": self._spent(), "models": []})
            else:
                self._began((result.get("turn") or {}).get("id"))
        elif kind == "steer" and error and about[0] in self.unread:
            # Codex did not take it into the turn (the turn has just ended, or is one that takes nothing: a review,
            # a compaction): it waits for the turn's end, and starts the next
            tag, text, turn = about
            del self.unread[tag]
            if turn == self.turn:
                self.held.append((tag, text))
            else:
                self.queue.insert(0, (tag, text))
                self._pump()

    def _began(self, turn):
        if turn and turn != self.ended and turn != self.turn:
            self.turn, self.starting, self.base = turn, False, self.total
        self._pump()

    def _told(self, method, params):
        if method == "account/rateLimits/updated":
            self._limits(params.get("rateLimits"))
        elif params.get("threadId") not in (None, self.thread):
            pass  # a helper's thread
        elif method == "turn/started":
            self._began((params.get("turn") or {}).get("id"))
        elif method in ("item/started", "item/completed"):
            self._item(params.get("item") or {}, method == "item/completed")
        elif method == "thread/tokenUsage/updated":
            usage = params.get("tokenUsage") or {}
            total, last = usage.get("total") or {}, usage.get("last") or {}
            if self.total is None and self.base is None:  # the first report of this process: a resumed thread has a past
                self.base = {key: (total.get(key) or 0) - (last.get(key) or 0) for key in TOKENS}
            self.total = total
            if last.get("inputTokens"):
                self.on_event("context", last["inputTokens"])
        elif method == "model/rerouted":
            self.models.append(params.get("toModel"))
        elif method == "turn/completed":
            self._ended(params.get("turn") or {})

    def _item(self, item, done):
        kind, ident = item.get("type"), item.get("id")
        if kind == "userMessage":
            if item.get("clientId") in self.unread:  # the message is in the turn: the agent has it
                del self.unread[item["clientId"]]
                self.on_event("read", item["clientId"])
        elif kind == "agentMessage":
            if done and (item.get("text") or "").strip():
                self.on_event("block", {"role": "assistant", "block": {"type": "text", "text": item["text"]}, "parent": None})
                self.on_event("text", item["text"])
        elif kind in TOOLS:
            if ident not in self.items:
                self.items.add(ident)
                name, given = TOOLS[kind](item)
                self.on_event("block", {"role": "assistant", "block": {"type": "tool_use", "id": ident, "name": name, "input": given}, "parent": None})
            if done:
                self.items.discard(ident)
                content, failed = codex_returned(item)
                block = {"type": "tool_result", "tool_use_id": ident, "content": content, "is_error": failed}
                self.on_event("block", {"role": "user", "block": block, "parent": None})

    def _spent(self):
        """The tokens of the turn: what the thread has used in all, less what it had used when the turn began."""
        total, base = self.total or {}, self.base or {}
        spent = {key: max((total.get(key) or 0) - (base.get(key) or 0), 0) for key in TOKENS}
        return {
            "input": max(spent["inputTokens"] - spent["cachedInputTokens"], 0),  # Codex counts the cached ones in
            "output": spent["outputTokens"],
            "cache_read": spent["cachedInputTokens"],
            "cache_write": spent["cacheWriteInputTokens"],
        }

    def _limits(self, snapshot):
        if isinstance(snapshot, dict) and (not self.limit_id or snapshot.get("limitId") in (None, self.limit_id)):
            self.on_event("rate_limit", codex_limits(snapshot, self.windows))

    def _ended(self, turn):
        ok = turn.get("status") == "completed"
        error = "" if ok else codex_error(turn.get("error")) or f"the turn was {turn.get('status')}"
        report = {"ok": ok, "error": error[:600], "total_cost_usd": 0.0, "tokens": self._spent()}
        report["models"] = sorted({model for model in self.models if model})
        # what was written and not read goes into the next turn; after a failure the kernel writes everything again
        self.queue = [*self.held, *self.unread.items(), *self.queue] if ok else []
        self.held, self.unread = [], {}
        self.turn, self.ended, self.starting, self.base = None, turn.get("id"), False, self.total
        self.on_event("result", report)
        self._pump()

    async def stop(self):
        """End the process: let it finish by closing its input, and after a while make it."""
        proc = self.proc
        if proc is None:
            return
        self.stopping = True
        await end(proc)
        if self.reader is not None:
            await asyncio.gather(self.reader, return_exceptions=True)
        self.proc = self.reader = None


SUBSTRATES = {"claude-code": ClaudeCode, "codex": Codex}
