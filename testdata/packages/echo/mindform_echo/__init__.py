"""The `echo` package: a request-response environment for the module host tests. Besides echoing it can emit,
crash, print raw bytes to its stdout or stderr (breaking the protocol, leaking a secret) and, when its `signature`
configuration value is set, report that object as its signature (a malformed signature)."""

from __future__ import annotations

import os
import sys
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, schema
from mindform.genome import Tunable
from mindform.perception import StreamSpec, Trust


class EchoEnv(Env):
    """Repeats what it is told."""

    name = "echo"

    def __init__(self, prefix: str = "", signature: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.prefix = prefix
        self.level = 1
        self.calls = 0
        self.fake_signature = signature

    def signature(self) -> Any:
        if self.fake_signature is None:
            return super().signature()
        fake = self.fake_signature

        class _Fake:
            @staticmethod
            def to_dict() -> dict[str, Any]:
                return fake

        return _Fake()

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
            ActionSpec(
                "print",
                "Write text (repeated) and a newline to stdout or stderr, outside the protocol.",
                schema({**text, "repeat": {"type": "integer"}, "where": {"type": "string"}}),
                self._print,
            ),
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

    async def _print(self, args: dict[str, Any]) -> str:
        stream = sys.stderr if args.get("where") == "stderr" else sys.stdout
        stream.write(str(args["text"]) * int(args.get("repeat", 1)) + "\n")
        stream.flush()
        return "printed"


def make(args: Any) -> EchoEnv:
    signature = args.get("signature")
    return EchoEnv(str(args.get("prefix", "")), signature if isinstance(signature, dict) else None)
