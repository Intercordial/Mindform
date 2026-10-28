"""The module host: an environment package run in a child process (design M11 §6, [S-13]).

`python -m mindform.modhost <package dir>` loads the package (manifest, entry class, the restated signature
checked against the real class), then talks JSON lines over stdio with the parent (`env/remote.py`):

    parent -> child   {"type": "start", "id": n, "now": t, "ctx": {"mind", "state_dir", "name", "config"}}
                      {"type": "signature" | "instructions" | "observe", "id": n, "now": t}
                      {"type": "act", "id": n, "now": t, "action": "...", "args": {...}}
                      {"type": "tune", "id": n, "now": t, "name": "...", "value": ...}
                      {"type": "stop", "id": n, "now": t}
    child -> parent   {"type": "reply", "id": n, "result": ...} | {"type": "reply", "id": n, "error": "..."}
                      {"type": "emit", "stream", "kind", "payload", "trust", "modality"}

`start` constructs the instance (the manifest's `make`, with the instance name and the declared configuration
values the parent read for it) and starts it; a signature mismatch or a failing constructor is an error reply
and the host exits. Every parent message carries `now`, and the child's `ctx.clock.now()` is the latest value
received: v1 supports request-response environments only (no alarms, no sleep). Messages are handled one at a
time. The child's stderr is the parent's log. Only the parent's messages reach the module; the module's trust
is capped on the parent side.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mindform.clock import Clock
from mindform.env.base import ActionError, Env
from mindform.module import ModuleContext, check_name
from mindform.packages import PackageError, entry_class, make_of, read_manifest, signature_mismatch
from mindform.perception import Perception

LIMIT = 16 * 1024 * 1024  # bytes of one line, either way
log = logging.getLogger("mindform.modhost")


class HostError(Exception):
    """A request the host cannot serve (reported to the parent as an error reply)."""


class _Stop(Exception):
    """The parent said stop."""


class HostClock(Clock):
    """The parent's time, as of the last message received; nothing in the child can wait on it."""

    def __init__(self) -> None:
        super().__init__("UTC")
        self.t = 0.0

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        raise NotImplementedError("the module host v1 has no sleep or alarms (request-response environments only)")


@dataclass(frozen=True)
class HostArgs:
    """What the functor gets in the child: the instance name and the manifest's configuration values, which the
    parent read from the mind's configuration (`catalog.Args.get`)."""

    name: str
    functor: str
    config: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        value = self.config.get(key)
        return default if value is None else value


class Host:
    def __init__(self, package: Path) -> None:
        self.package = Path(package)
        self.clock = HostClock()
        self.env: Env | None = None
        self.loaded: tuple[Any, type[Env], Any] | None = None
        self.load_error: str | None = None

    # ---- loading ------------------------------------------------------------------------------------------------
    def load(self) -> None:
        """Read the manifest, import the entry and check the restated signature; the result or the reason."""
        try:
            manifest = read_manifest(self.package)
            cls = entry_class(manifest, self.package)
            if (why := signature_mismatch(manifest, cls)) is not None:
                raise PackageError(f"{manifest.id}: {why}")
            if not issubclass(cls, Env):
                raise PackageError(f"{manifest.id}: entry {manifest.entry!r} is not an environment")
            make = make_of(manifest, cls, self.package)
        except PackageError as exc:
            self.load_error = str(exc)
        except Exception as exc:  # noqa: BLE001 - whatever the import raised is the reason
            self.load_error = f"{type(exc).__name__}: {exc}"
        else:
            self.loaded = (manifest, cls, make)

    # ---- the protocol -------------------------------------------------------------------------------------------
    async def serve(self) -> int:
        self.load()
        readline = await _stdin_lines()
        while True:
            try:
                line = await readline()
            except ValueError:  # a line over the limit
                log.error("a message from the parent is too long; stopping")
                await self._stop_env()
                return 1
            if not line:  # the parent is gone
                await self._stop_env()
                return 0
            try:
                msg = json.loads(line)
            except ValueError:
                log.error("not JSON from the parent: %r", line[:200])
                continue
            if not isinstance(msg, dict):
                log.error("not a message from the parent: %r", line[:200])
                continue
            mid = msg.get("id")
            if isinstance(msg.get("now"), int | float):
                self.clock.t = float(msg["now"])
            try:
                result = await self.handle(msg)
            except _Stop:
                self.reply(mid, None)
                return 0
            except (HostError, ActionError, PackageError, KeyError, TypeError, ValueError) as exc:
                self.reply(mid, error=str(exc) if isinstance(exc, HostError) else f"{type(exc).__name__}: {exc}")
            except Exception as exc:  # noqa: BLE001 - the module's trouble is an error reply, the host goes on
                log.exception("handling %s", msg.get("type"))
                self.reply(mid, error=f"{type(exc).__name__}: {exc}")
            else:
                self.reply(mid, result)
                continue
            if msg.get("type") == "start" and self.env is None:
                return 1  # a module that cannot start has nothing more to say

    async def handle(self, msg: dict[str, Any]) -> Any:
        t = msg.get("type")
        if t == "start":
            return await self._start(msg.get("ctx") or {})
        if t == "stop":
            await self._stop_env()
            raise _Stop
        if self.env is None:
            raise HostError(f"{t!r} before start")
        env = self.env
        if t == "signature":
            return env.signature().to_dict()
        if t == "instructions":
            return env.instructions()
        if t == "observe":
            return env.observe()
        if t == "act":
            r = await env.act(str(msg.get("action")), dict(msg.get("args") or {}))
            return {"content": r.content, "is_error": r.is_error, "data": r.data}
        if t == "tune":
            env.tune(str(msg.get("name")), msg.get("value"))
            return None
        raise HostError(f"unknown message type {t!r}")

    async def _start(self, ctx: dict[str, Any]) -> dict[str, Any]:
        if self.env is not None:
            raise HostError("already started")
        if self.loaded is None:
            raise HostError(self.load_error or "the package did not load")
        manifest, cls, make = self.loaded
        name = str(ctx.get("name") or manifest.id)
        config = ctx.get("config") or {}
        if not isinstance(config, dict):
            raise HostError("ctx.config must be an object")
        env = make(HostArgs(name, manifest.id, dict(config)))
        if env is None:
            raise HostError(f"{manifest.id}: the functor yielded nothing")
        if not isinstance(env, cls):
            raise HostError(f"{manifest.id}: the functor built a {type(env).__name__}, not {cls.__name__}")
        if env.name != name:
            env.name = check_name("env", name)
        await env.start(
            ModuleContext(
                mind=str(ctx.get("mind") or ""),
                emit=self.emit,
                clock=self.clock,
                state_dir=Path(str(ctx.get("state_dir") or ".")),
                log=logging.getLogger(f"mindform.modhost.{name}"),
            )
        )
        self.env = env
        return {"ok": True, "id": manifest.id, "version": manifest.version}

    async def _stop_env(self) -> None:
        env, self.env = self.env, None
        if env is not None:
            try:
                await env.stop()
            except Exception:  # noqa: BLE001
                log.exception("stopping %s", env.name)

    # ---- the pipe to the parent ---------------------------------------------------------------------------------
    def emit(self, p: Perception) -> None:
        self.write(
            {
                "type": "emit",
                "stream": p.stream,
                "kind": p.kind,
                "payload": p.payload,
                "trust": str(p.trust),
                "modality": str(p.modality),
            }
        )

    def reply(self, mid: Any, result: Any = None, *, error: str | None = None) -> None:
        msg: dict[str, Any] = {"type": "reply", "id": mid}
        if error is not None:
            msg["error"] = error
        else:
            msg["result"] = result
        self.write(msg)

    @staticmethod
    def write(msg: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()


async def _stdin_lines() -> Any:
    """An async `readline()` over stdin: the pipe the parent gives us, or (a file, when driven by hand) blocking
    reads wrapped in the default executor."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=LIMIT)
    try:
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    except ValueError:  # not a pipe
        buffer = sys.stdin.buffer

        async def from_file() -> bytes:
            return await loop.run_in_executor(None, buffer.readline)

        return from_file
    return reader.readline


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m mindform.modhost <package dir>", file=sys.stderr)
        return 2
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    return asyncio.run(Host(Path(argv[0])).serve())


if __name__ == "__main__":
    sys.exit(main())
