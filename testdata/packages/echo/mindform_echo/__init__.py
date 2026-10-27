"""The `echo` package: a request-response environment for the module host tests."""

from __future__ import annotations

import os
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, schema
from mindform.genome import Tunable
from mindform.perception import StreamSpec, Trust


class EchoEnv(Env):
    """Repeats what it is told."""

    name = "echo"

    def __init__(self, prefix: str = "") -> None:
        super().__init__()
        self.prefix = prefix
        self.level = 1
        self.calls = 0

    def tunables(self) -> list[Tunable]:
        return [Tunable(self.name, "level", 1, 0, 5, "how many times to repeat")]

    def tune(self, name: str, value: Any) -> None:
        if name != "level":
            raise KeyError(name)
        self.level = int(value)

    def streams(self) -> list[StreamSpec]:
        return [StreamSpec("events", description="what echo was asked to emit")]

    def actions(self) -> list[ActionSpec]:
        text = {"text": {"type": "string"}}
        return [
            ActionSpec("echo", "Repeat the text.", schema(text), self._echo),
            ActionSpec("fail", "Fail with the text.", schema(text), self._fail),
            ActionSpec("emit", "Emit the text with a trust.", schema({**text, "trust": {"type": "string"}}), self._emit),
            ActionSpec("now", "The clock.", schema(), self._now),
            ActionSpec("crash", "Exit the process at once.", schema(), self._crash),
        ]

    def instructions(self) -> str:
        return "Echo repeats what you say."

    def observe(self) -> str | None:
        return f"{self.calls} call(s), level {self.level}" if self.calls else None

    async def _echo(self, args: dict[str, Any]) -> str:
        self.calls += 1
        return " ".join([self.prefix + str(args["text"])] * self.level)

    async def _fail(self, args: dict[str, Any]) -> str:
        self.calls += 1
        raise ActionError(f"failed: {args['text']}")

    async def _emit(self, args: dict[str, Any]) -> str:
        self.calls += 1
        self.emit("events", "note", {"text": str(args["text"])}, Trust(args.get("trust", "system")))
        return "emitted"

    async def _now(self, args: dict[str, Any]) -> str:
        assert self.ctx is not None
        return repr(self.ctx.clock.now())

    async def _crash(self, args: dict[str, Any]) -> str:
        os._exit(3)


def make(args: Any) -> EchoEnv:
    return EchoEnv(str(args.get("prefix", "")))
