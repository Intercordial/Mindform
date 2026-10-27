"""`RemoteEnv`: the mind's side of an environment that runs in a child process (design M11 §6, [S-13]).

The loader (`packages.remote_functor`) makes a subclass per out-of-process package whose static signature is
the manifest's restatement; an instance starts `python -m mindform.modhost <package dir>` and speaks the host
protocol (`modhost.py`) over the child's stdio. Actions, `instructions`, `observe` and `tune` are forwarded;
the child's `emit` becomes this environment's `emit`, with the trust capped at the manifest's declared ceiling
(default `system`, never `owner`). `instructions` is fetched once at start; `observe` is refreshed after the
start, after every action and tune and after every perception the child emits, so the synchronous `observe()`
returns the latest snapshot.

A child that dies fails the actions in flight with error results, is logged and leaves the module stopped; the
mind goes on. The first `observe()` or action after that (the next wake) restarts the child once; if it dies
again the module stays stopped until its configuration changes (a replan rebuilds the instance). `stop()` asks
the child to stop and kills it if it does not. v1 limits: no requires, no alarms or sleep in the child, and no
isolation — the child is the same user on the same machine.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mindform.env.base import ActionError, ActionResult, ActionSpec, Env, ModuleContext
from mindform.genome import Tunable
from mindform.perception import Modality, StreamSpec, Trust

__all__ = ["HostError", "RemoteEnv", "cap_trust"]

LIMIT = 16 * 1024 * 1024  # bytes of one line, either way (as modhost.LIMIT)
START_TIMEOUT_S = 60.0  # start, signature and instructions of a fresh child
STOP_TIMEOUT_S = 5.0
RESTARTS = 1  # how many times a dead child is restarted before the module stays stopped
TRUST_RANK = {Trust.SUSPICIOUS: 0, Trust.STRANGER: 1, Trust.KNOWN: 2, Trust.SYSTEM: 3, Trust.OWNER: 4}
log = logging.getLogger("mindform.env.remote")


class HostError(ActionError):
    """The child could not serve a request (it is dead, or replied with an error): an error action result."""


def cap_trust(trust: Trust, ceiling: Trust) -> Trust:
    """`trust`, lowered to `ceiling` when it ranks above it."""
    return ceiling if TRUST_RANK[trust] > TRUST_RANK[ceiling] else trust


class RemoteEnv(Env):
    """An environment hosted in a child process; the loader subclasses it per package."""

    def __init__(
        self,
        package: Path | str,
        *,
        name: str | None = None,
        config: Mapping[str, Any] | None = None,
        trust: Trust | str = Trust.SYSTEM,
        python: str | None = None,
    ) -> None:
        super().__init__(name)
        self.package = Path(package)
        self.config = dict(config or {})
        self.trust_cap = Trust(trust)
        if self.trust_cap is Trust.OWNER:
            raise ValueError("an out-of-process module can never emit as the owner")
        self.python = python or sys.executable
        self._proc: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next = 0
        self._sig: dict[str, Any] | None = None  # the child's instance signature (`Signature.to_dict()`)
        self._instructions: str | None = None
        self._observed: str | None = None
        self._tasks: set[asyncio.Task[Any]] = set()  # the reader, the stderr logger, observe refreshes
        self._tail: deque[str] = deque(maxlen=20)  # the child's last stderr lines, for the crash log
        self._restarts_left = 0
        self._restarting: asyncio.Task[None] | None = None
        self._stopping = False
        self._stopped_reason: str | None = None  # set when the child died on us

    # ---- state -------------------------------------------------------------------------------------------------
    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def stopped_reason(self) -> str | None:
        return self._stopped_reason

    def _log(self) -> logging.Logger:
        return self.ctx.log if self.ctx is not None else log

    # ---- signature -----------------------------------------------------------------------------------------------
    def actions(self) -> list[ActionSpec]:
        if not self._sig:
            return []
        return [
            ActionSpec(a["name"], a["description"], a["params"], self._handler(a["name"]), bool(a.get("confirm")))
            for a in self._sig.get("actions", [])
        ]

    def streams(self) -> list[StreamSpec]:
        if not self._sig:
            return []
        return [
            StreamSpec(
                s["name"],
                Modality(s.get("modality", "text")),
                s.get("overflow", "keep_all"),
                bool(s.get("wake", True)),
                bool(s.get("interactive", False)),
                s.get("description", ""),
            )
            for s in self._sig.get("streams", [])
        ]

    def tunables(self) -> list[Tunable]:
        if not self._sig:
            return []
        return [
            Tunable(self.name, t["name"], t["default"], t["minimum"], t["maximum"], t.get("description", ""))
            for t in self._sig.get("tunables", [])
        ]

    def tune(self, name: str, value: Any) -> None:
        if name not in {t.name for t in self.tunables()}:
            raise KeyError(name)
        self._spawn(self._tune(name, value))

    async def _tune(self, name: str, value: Any) -> None:
        try:
            await self._call("tune", name=name, value=value)
        except HostError as exc:
            self._log().error("%s: tune %s failed: %s", self.name, name, exc)
            return
        await self._refresh_observe()

    def instructions(self) -> str | None:
        return self._instructions

    def observe(self) -> str | None:
        if self._stopped_reason is not None and not self.alive and not self._stopping:
            if self._restarts_left > 0:
                self._ensure_restarting()
                return f"({self.name}: {self._stopped_reason}; it is being restarted for this wake)"
            return f"({self.name}: {self._stopped_reason}; it stays stopped until its configuration changes)"
        return self._observed

    # ---- lifecycle -------------------------------------------------------------------------------------------------
    async def start(self, ctx: ModuleContext) -> None:
        await super().start(ctx)
        self._stopping = False
        self._restarts_left = RESTARTS
        await self._launch()

    async def stop(self) -> None:
        self._stopping = True
        if self._restarting is not None:
            self._restarting.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._restarting
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._call("stop"), STOP_TIMEOUT_S)
            try:
                await asyncio.wait_for(proc.wait(), STOP_TIMEOUT_S)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        for t in list(self._tasks):
            if not t.done():
                t.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks.clear()
        self._proc = None

    async def _launch(self) -> None:
        """Start a child and bring it up: start, signature, instructions, a first observe."""
        assert self.ctx is not None
        self._proc = proc = await asyncio.create_subprocess_exec(
            self.python,
            "-m",
            "mindform.modhost",
            str(self.package),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=LIMIT,
        )
        self._stopped_reason = None
        self._tail.clear()
        self._spawn(self._read_stdout(proc))
        self._spawn(self._read_stderr(proc))
        ctx = {
            "mind": self.ctx.mind,
            "state_dir": str(self.ctx.state_dir),
            "name": self.name,
            "config": self.config,
        }
        try:
            async with asyncio.timeout(START_TIMEOUT_S):
                await self._call("start", ctx=ctx)
                sig = await self._call("signature")
                if not isinstance(sig, dict) or sig.get("kind") != "env":
                    raise HostError("the child's signature is not an environment's")
                self._sig = sig
                text = await self._call("instructions")
                self._instructions = text if isinstance(text, str) and text else None
                await self._refresh_observe()
        except BaseException as exc:
            self._proc = None  # the reader's exit handling is for a child that died on us, not this one
            self._pending.clear()
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            if isinstance(exc, TimeoutError):
                raise HostError(f"the module host did not start within {START_TIMEOUT_S:g}s") from None
            raise

    def _ensure_restarting(self) -> asyncio.Task[None]:
        if self._restarting is None:
            self._restarting = asyncio.ensure_future(self._restart())
            self._restarting.add_done_callback(self._restarted)
        return self._restarting

    async def _restart(self) -> None:
        self._restarts_left -= 1
        self._log().warning("%s: restarting the module host (%d more restart(s) after this)", self.name,
                            self._restarts_left)  # fmt: skip
        try:
            await self._launch()
        except Exception as exc:
            self._stopped_reason = f"restarting the module host failed: {exc}"
            raise HostError(self._stopped_reason) from exc

    def _restarted(self, task: asyncio.Task[None]) -> None:
        self._restarting = None
        if not task.cancelled() and task.exception() is not None:
            self._log().error("%s: %s", self.name, task.exception())

    async def _ensure_alive(self) -> None:
        if self._restarting is not None:
            await asyncio.shield(self._restarting)
        if self.alive:
            return
        if self._stopping:
            raise HostError(f"{self.name} is stopped")
        if self._restarts_left <= 0 or self._stopped_reason is None:
            raise HostError(self._stopped_reason or f"{self.name} is not running")
        await asyncio.shield(self._ensure_restarting())

    # ---- actions -----------------------------------------------------------------------------------------------
    def _handler(self, action: str):
        async def handler(args: dict[str, Any]) -> ActionResult:
            return await self.remote_act(action, args)

        return handler

    async def remote_act(self, action: str, args: dict[str, Any]) -> ActionResult:
        """Run `action` in the child (HostError when the child cannot: `Env.act` turns it into an error result)."""
        await self._ensure_alive()
        r = await self._call("act", action=action, args=args)
        if not isinstance(r, dict) or not isinstance(r.get("content"), str):
            raise HostError(f"malformed reply to {action} from the module host")
        self._spawn(self._refresh_observe())
        data = r.get("data")
        return ActionResult(r["content"], bool(r.get("is_error")), data if isinstance(data, dict) else None)

    async def _refresh_observe(self) -> None:
        try:
            text = await self._call("observe")
        except HostError:
            return
        self._observed = text if isinstance(text, str) and text else None

    # ---- the pipe to the child ----------------------------------------------------------------------------------
    async def _call(self, type: str, **fields: Any) -> Any:
        proc = self._proc
        if proc is None or proc.returncode is not None or proc.stdin is None:
            raise HostError(self._stopped_reason or f"the module host of {self.name} is not running")
        assert self.ctx is not None
        self._next += 1
        mid = self._next
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        msg = {"type": type, "id": mid, "now": self.ctx.clock.now(), **fields}
        try:
            proc.stdin.write(json.dumps(msg, ensure_ascii=False, default=str).encode("utf-8") + b"\n")
            await proc.stdin.drain()
        except (ConnectionError, OSError, RuntimeError) as exc:
            self._pending.pop(mid, None)
            raise HostError(f"the module host of {self.name} is gone: {exc}") from None
        return await fut

    async def _read_stdout(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                try:
                    line = await proc.stdout.readline()
                except ValueError:
                    self._log().error("%s: a line from the module host is too long; dropping it", self.name)
                    continue
                if not line:
                    break
                self._dispatch(line)
        except asyncio.CancelledError:  # the loop is going down without stop(): do not leave the child behind
            if proc.returncode is None:
                proc.kill()
            raise
        finally:
            await proc.wait()
            self._on_exit(proc)

    async def _read_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        while line := await proc.stderr.readline():
            text = line.decode("utf-8", "replace").rstrip()
            self._tail.append(text)
            self._log().info("%s [host]: %s", self.name, text)

    def _dispatch(self, line: bytes) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            self._log().warning("%s: not JSON from the module host: %r", self.name, line[:200])
            return
        if not isinstance(msg, dict):
            return
        if msg.get("type") == "reply":
            fut = self._pending.pop(msg.get("id"), None)
            if fut is None or fut.done():
                return
            if "error" in msg:
                fut.set_exception(HostError(str(msg["error"])))
            else:
                fut.set_result(msg.get("result"))
        elif msg.get("type") == "emit":
            self._emit_from_child(msg)
        else:
            self._log().warning("%s: unknown message type %r from the module host", self.name, msg.get("type"))

    def _emit_from_child(self, msg: dict[str, Any]) -> None:
        stream, kind, payload = msg.get("stream"), msg.get("kind"), msg.get("payload")
        if not isinstance(stream, str) or not isinstance(kind, str) or not isinstance(payload, dict):
            self._log().warning("%s: malformed emit from the module host", self.name)
            return
        try:
            trust = Trust(msg.get("trust", "system"))
        except ValueError:
            trust = Trust.SUSPICIOUS
        try:
            modality = Modality(msg.get("modality", "text"))
        except ValueError:
            modality = Modality.TEXT
        self.emit(stream, kind, payload, cap_trust(trust, self.trust_cap), modality)
        self._spawn(self._refresh_observe())

    def _on_exit(self, proc: asyncio.subprocess.Process) -> None:
        if proc is not self._proc:
            return
        reason = f"the module host exited with status {proc.returncode}"
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(HostError(reason))
        self._pending.clear()
        if not self._stopping:
            self._stopped_reason = reason
            tail = " | ".join(self._tail) or "(nothing on stderr)"
            self._log().error("%s: %s; the module is stopped. Last output: %s", self.name, reason, tail)

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task
