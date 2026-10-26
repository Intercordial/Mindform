"""User module: the owner talking to the mind through pluggable frontends.

Frontends (terminal, test queue, later web) push the owner's messages as
`user.message` perceptions and receive what the mind says with `user.say`.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Module, ModuleContext, schema
from mindform.perception import StreamSpec, Trust


class Frontend:
    name = "frontend"

    async def run(self, on_message: Callable[[str], None]) -> None:
        """Deliver incoming owner messages via `on_message` until cancelled."""

    def deliver(self, speaker: str, text: str) -> None:
        raise NotImplementedError


class StdioFrontend(Frontend):
    name = "cli"

    async def run(self, on_message: Callable[[str], None]) -> None:
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        try:  # a cancellable reader, so stopping never waits for the next Enter
            await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        except (ValueError, OSError):  # stdin is not a pipe/tty (e.g. a file): fall back to a thread
            while line := await loop.run_in_executor(None, sys.stdin.readline):
                if line.strip():
                    on_message(line.strip())
            return
        while raw := await reader.readline():
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                on_message(line)

    def deliver(self, speaker: str, text: str) -> None:
        print(f"\n{speaker}: {text}\n", flush=True)


class QueueFrontend(Frontend):
    """For tests and scripts: send() injects a message; said holds replies."""

    name = "test"

    def __init__(self) -> None:
        self.said: list[str] = []
        self.replies: asyncio.Queue[str] = asyncio.Queue()
        self._on_message: Callable[[str], None] | None = None

    async def run(self, on_message: Callable[[str], None]) -> None:
        self._on_message = on_message
        await asyncio.Event().wait()

    def send(self, text: str) -> None:
        if self._on_message is None:
            raise RuntimeError("frontend not running yet")
        self._on_message(text)

    def deliver(self, speaker: str, text: str) -> None:
        self.said.append(text)
        self.replies.put_nowait(text)

    async def next_reply(self, timeout: float = 30) -> str:
        return await asyncio.wait_for(self.replies.get(), timeout)


class UserEnv(Module):
    name = "user"

    def __init__(
        self, owner: str, mind_display: str, frontends: list[Frontend] | None = None, language: str = "Chinese"
    ) -> None:
        super().__init__()
        self.owner = owner
        self.language = language
        self.mind_display = mind_display
        self.frontends = list(frontends or [])
        self._tasks: list[asyncio.Task] = []
        self.last_message_ts: float | None = None

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec(
                "message", overflow="keep_all:200", wake=True, interactive=True, description="messages from your owner"
            )
        ]

    def actions(self) -> list[ActionSpec]:
        return [
            ActionSpec(
                "say",
                "Say something to your owner in the terminal chat. Plain spoken text, no markdown.",
                schema({"text": {"type": "string"}}),
                self._say,
            )
        ]

    def instructions(self) -> str:
        return (
            f"Your owner {self.owner} speaks {self.language} and chats with you through a terminal. Their messages "
            "arrive as user.message perceptions; answer them with user__say (that is the only way they hear you)."
        )

    def observe(self) -> str:
        names = ", ".join(f.name for f in self.frontends) or "none"
        return f"Chat frontends connected: {names}."

    async def start(self, ctx: ModuleContext) -> None:
        await super().start(ctx)
        for fe in self.frontends:
            self._tasks.append(asyncio.create_task(fe.run(self._incoming), name=f"user:{fe.name}"))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []

    def _incoming(self, text: str) -> None:
        assert self.ctx is not None
        self.last_message_ts = self.ctx.clock.now()
        self.emit("message", "message", {"text": text, "sender": "owner", "sender_name": self.owner}, trust=Trust.OWNER)

    def _say(self, args: dict[str, Any]) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise ActionError("text is empty")
        if not self.frontends:
            raise ActionError("no chat frontend is connected; your owner cannot hear you right now")
        for fe in self.frontends:
            fe.deliver(self.mind_display, text)
        return "said"
