"""Claude Code module: the owner's Claude Code subscription as a contractor for heavy work.

The mind's own thinking runs on its configured backend; for bigger jobs (write a
program, research a topic, draft a long text) it can hand a task to the official
`claude` command-line tool in headless mode (`claude -p`), which works in a
workspace of its own and reports back on the waking `claude_code.result` stream.
The CLI uses the owner's own login (subscription); Mindform never handles that
credential.

Boundaries:
- restricted mode: no tools that run commands or code, the owner's settings,
  hooks and MCP servers are not loaded, file tools are confined to the
  workspace (edits there are accepted, nothing else can be approved);
- a minimal process environment: no API keys or other secrets are passed;
- only wakes involving the owner or the mind's own schedule may start a job
  (a partner's message cannot put the owner's subscription to work);
- one job at a time per mind, a few per hour, a timeout and a turn limit;
  results are capped and quoted as outside text.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import time
from pathlib import Path
from typing import Any, ClassVar

from mindform.env.base import ActionError, ActionSpec, Module, ModuleContext, schema
from mindform.perception import StreamSpec, Trust

BASE_TOOLS = ("Read", "Write", "Edit", "Glob", "Grep")
WEB_TOOLS = ("WebSearch", "WebFetch")
PASS_ENV = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM")
MAX_TASK_CHARS = 4000
MAX_RESULT_CHARS = 4000
MAX_READ_CHARS = 12000
MAX_FILES_SCANNED = 2000
KEEP_JOBS = 30
SYSTEM_NOTE = (
    "You are working as a contractor for {who}, a persistent AI character, who will read your final message. "
    "Work only inside the current directory: put results in files there. You cannot run commands. "
    "Finish with a short summary of what you did and which files hold the results."
)


class ClaudeCodeEnv(Module):
    name = "claude_code"
    _slots: ClassVar[asyncio.Semaphore | None] = None  # jobs running at once across all minds of the process

    def __init__(
        self,
        workspace: Path,
        display: str,
        *,
        binary: str = "claude",
        model: str = "sonnet",
        per_hour: int = 6,
        timeout_s: float = 900,
        max_turns: int = 40,
        web: bool = True,
        max_parallel: int = 2,
    ) -> None:
        super().__init__()
        self.workspace = workspace
        self.display = display
        self.binary = binary
        self.model = model
        self.per_hour = per_hour
        self.timeout_s = timeout_s
        self.max_turns = max_turns
        self.tools = BASE_TOOLS + (WEB_TOOLS if web else ())
        self.max_parallel = max_parallel
        self.jobs: list[dict[str, Any]] = []
        self._started: list[float] = []
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._n = 0
        self._closing = False

    # ---- signature ------------------------------------------------------------------
    def streams(self) -> list[StreamSpec]:
        return [StreamSpec("result", overflow="keep_all:10", wake=True, description="a job you gave Claude Code ended")]

    def actions(self) -> list[ActionSpec]:
        return [
            ActionSpec(
                "ask",
                "Give Claude Code (a strong coding and research assistant) a task. It works on its own in your "
                "contractor workspace (files only; it cannot run programs) and the result wakes you later. "
                "Describe the task completely; continue_job continues an earlier job's conversation ('' = new).",
                schema({"task": {"type": "string"}, "continue_job": {"type": "string"}}, required=["task"]),
                self._ask,
            ),
            ActionSpec("jobs", "List your recent Claude Code jobs.", schema({}), self._jobs),
            ActionSpec("files", "List the files in the contractor workspace.", schema({}), self._files),
            ActionSpec(
                "read", "Read a file from the contractor workspace.", schema({"path": {"type": "string"}}), self._read
            ),  # fmt: skip
            ActionSpec("cancel", "Stop the running job.", schema({}), self._cancel),
        ]

    def instructions(self) -> str:
        web = " and can search and read the web" if WEB_TOOLS[0] in self.tools else ""
        return (
            "Through claude_code you can hire Claude Code, a capable assistant running on your owner's "
            f"subscription, for bigger jobs: writing programs, research, long drafts. It reads and writes files "
            f"in its own workspace{web}, but cannot run programs. One job at a time, at most {self.per_hour} per "
            "hour; use it when the work is worth it, not for small things you can do yourself. Its final report "
            "arrives as claude_code.result; read its files with claude_code__read (copy what you need into your "
            "own notes or computer)."
        )

    def observe(self) -> str | None:
        running = next((j for j in self.jobs if j["status"] == "running"), None)
        if running:
            mins = (time.time() - running["started"]) / 60
            return f"Claude Code is working on {running['id']} for {mins:.0f} min: «{running['task'][:120]}»"
        return None

    # ---- lifecycle --------------------------------------------------------------------
    async def start(self, ctx: ModuleContext) -> None:
        await super().start(ctx)
        if ClaudeCodeEnv._slots is None:
            ClaudeCodeEnv._slots = asyncio.Semaphore(self.max_parallel)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.jobs = self._load()
        for j in self.jobs:
            if j["status"] == "running":  # the process ended with us
                j["status"] = "interrupted"
        self._n = max((int(j["id"][1:]) for j in self.jobs if j["id"][1:].isdigit()), default=0)
        self._save()

    async def stop(self) -> None:
        self._closing = True
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task

    def _state(self) -> Path:
        assert self.ctx is not None
        return self.ctx.state_dir / "jobs.json"

    def _load(self) -> list[dict[str, Any]]:
        try:
            return list(json.loads(self._state().read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return []

    def _save(self) -> None:
        self.jobs = self.jobs[-KEEP_JOBS:]
        tmp = self._state().with_suffix(".tmp")
        tmp.write_text(json.dumps(self.jobs, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._state())

    # ---- policy -------------------------------------------------------------------------
    def _require_allowed(self) -> None:
        wake = self.ctx.current_wake() if self.ctx else None
        if wake is not None and not any(p.trust in (Trust.OWNER, Trust.SYSTEM) for p in wake.causes):
            raise ActionError(
                "refused: this wake was caused only by messages from others; Claude Code works for your owner "
                "and on your own initiative"
            )

    def _snapshot(self) -> dict[str, tuple[float, int]]:
        out: dict[str, tuple[float, int]] = {}
        with contextlib.suppress(OSError):
            for i, p in enumerate(self.workspace.rglob("*")):
                if i >= MAX_FILES_SCANNED:
                    break
                with contextlib.suppress(OSError):  # files may disappear while we look
                    if p.is_file() and not p.is_symlink():
                        st = p.stat()
                        out[p.relative_to(self.workspace).as_posix()] = (st.st_mtime, st.st_size)
        return out

    def command(self, task: str, session: str | None) -> list[str]:
        cmd = [
            self.binary, "-p", task,
            "--restricted", "--strict-mcp-config",
            "--tools", ",".join(self.tools),
            "--permission-mode", "acceptEdits", "--permission-prompts", "none",
            "--model", self.model,
            "--max-turns", str(self.max_turns),
            "--output-format", "json",
            "--append-system-prompt", SYSTEM_NOTE.format(who=self.display),
        ]  # fmt: skip
        if session:
            cmd += ["--resume", session]
        return cmd

    # ---- actions ------------------------------------------------------------------------
    async def _ask(self, args: dict[str, Any]) -> str:
        task = str(args.get("task") or "").strip()
        if not task:
            raise ActionError("the task is empty")
        if len(task) > MAX_TASK_CHARS:
            raise ActionError(f"the task is too long ({len(task)} chars; at most {MAX_TASK_CHARS})")
        self._require_allowed()
        if self._task and not self._task.done():
            raise ActionError("a job is still running; wait for its result or cancel it")
        now = time.time()
        self._started = [t for t in self._started if now - t < 3600]
        if len(self._started) >= self.per_hour:
            raise ActionError(f"at most {self.per_hour} jobs per hour; try again later")
        session = None
        if cont := str(args.get("continue_job") or "").strip():
            old = next((j for j in self.jobs if j["id"] == cont), None)
            if old is None or not old.get("session"):
                raise ActionError(f"no earlier job {cont!r} with a conversation to continue")
            session = old["session"]
        self._n += 1
        job = {"id": f"j{self._n}", "task": task, "status": "running", "started": now, "continues": cont or None}
        self.jobs.append(job)
        self._started.append(now)
        self._save()
        self._task = asyncio.create_task(self._run(job, session), name=f"claude_code:{job['id']}")
        return f"job {job['id']} started; the result will wake you (usually a few minutes)"

    async def _run(self, job: dict[str, Any], session: str | None) -> None:
        status, text, data, changed = "failed", "", {}, []
        try:
            before = self._snapshot()
            status, text, data = await self._execute(job, session)
            changed = sorted(p for p, v in self._snapshot().items() if before.get(p) != v)
        except asyncio.CancelledError:  # cancelled by the mind, or the mind is stopping: no result to report
            job.update(status="interrupted" if self._closing else "cancelled", ended=time.time())
            self._save()
            raise
        except Exception as exc:  # noqa: BLE001 - a job always ends with a recorded status and a report
            status, text = "failed", f"internal error: {type(exc).__name__}: {exc}"
        job.update(
            status=status,
            ended=time.time(),
            session=data.get("session_id") if isinstance(data.get("session_id"), str) else None,
            turns=data.get("num_turns"),
            cost_equiv_usd=data.get("total_cost_usd"),  # list-price equivalent; billed to the subscription
            files=changed[:50],
            result=" ".join(text.split())[:MAX_RESULT_CHARS],
        )
        self._save()
        files = f" Files changed: {', '.join(changed[:20])}." if changed else ""
        report = f"Claude Code job {job['id']} {status}: «{job['result']}»{files}"
        # outside text (it may carry what the contractor read on the web): trust "known", never "system", so a
        # report cannot by itself authorize privileged actions (new jobs, design changes, computer changes)
        self.emit("result", "result", {"text": report, "job": job["id"], "status": status}, trust=Trust.KNOWN)

    async def _execute(self, job: dict[str, Any], session: str | None) -> tuple[str, str, dict[str, Any]]:
        env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
        assert ClaudeCodeEnv._slots is not None
        async with ClaudeCodeEnv._slots:
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *self.command(job["task"], session),
                    cwd=self.workspace,
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,  # its own process group, so a timeout stops everything it started
                )
            except OSError as exc:
                return "failed", f"could not start Claude Code: {exc}", {}
            try:
                out, err = await asyncio.wait_for(self._proc.communicate(), self.timeout_s)
            except TimeoutError:
                return "timeout", f"stopped after {self.timeout_s / 60:.0f} minutes", {}
            finally:
                await self._kill()  # also whatever it left running in its process group
                code, self._proc = (self._proc.returncode if self._proc else None), None
        try:
            data = json.loads(out.decode("utf-8", "replace") or "{}")
        except ValueError:
            data = {}
        if isinstance(data, dict) and data.get("type") == "result":
            return ("failed" if data.get("is_error") else "done"), str(data.get("result") or ""), data
        text = (err.decode("utf-8", "replace") or out.decode("utf-8", "replace")).strip()[-500:]
        return "failed", text or f"exit code {code}", {}

    async def _kill(self) -> None:
        """Stop the job's whole process group: TERM, a grace period, then KILL for anything still there."""
        proc = self._proc
        if proc is None:
            return
        pgid = proc.pid  # start_new_session: the leader's pid is the group id, even after the leader exits
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGTERM)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), 5)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)
        with contextlib.suppress(TimeoutError, ProcessLookupError):
            await asyncio.wait_for(proc.wait(), 5)

    async def _jobs(self, args: dict[str, Any]) -> str:
        if not self.jobs:
            return "no jobs yet"
        lines = []
        for j in self.jobs[-10:]:
            res = f" — «{j['result'][:160]}»" if j.get("result") else ""
            lines.append(f"{j['id']} [{j['status']}] «{j['task'][:100]}»{res}")
        return "\n".join(lines)

    async def _files(self, args: dict[str, Any]) -> str:
        files = sorted(self._snapshot().items())
        if not files:
            return "the workspace is empty"
        return "\n".join(f"{p} ({size} bytes)" for p, (_, size) in files[:200])

    async def _read(self, args: dict[str, Any]) -> str:
        rel = str(args.get("path") or "").strip().lstrip("/")
        root = self.workspace.resolve()
        path = (root / rel).resolve()
        if root not in path.parents or not path.is_file():
            raise ActionError(f"no file {rel!r} in the workspace; claude_code__files lists them")
        text = path.read_text(encoding="utf-8", errors="replace")
        more = f"\n…({len(text)} chars in total)" if len(text) > MAX_READ_CHARS else ""
        return text[:MAX_READ_CHARS] + more

    async def _cancel(self, args: dict[str, Any]) -> str:
        if not self._task or self._task.done():
            return "no job is running"
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self._task
        return "the job was stopped"
