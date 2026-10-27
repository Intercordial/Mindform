"""The `hello` package: a tiny environment with one action, one tunable and an optional requirement."""

from __future__ import annotations

from typing import Any

from mindform.env.base import ActionResult, ActionSpec, Env, Interface, Requirement
from mindform.genome import Tunable

HELLO = Interface("hello", 1)


class HelloEnv(Env):
    """Says hello to whoever asks."""

    name = "hello"
    provides = (*Env.provides, HELLO)
    requires = (Requirement("identity", 1, optional=True),)

    def __init__(self, greeting: str = "hello") -> None:
        super().__init__()
        self.greeting = greeting
        self.times = 1
        self.identity: Any = None

    def bind(self, name: str, provider: Any) -> None:
        super().bind(name, provider)
        if name == "identity":
            self.identity = provider

    def tunables(self) -> list[Tunable]:
        return [Tunable(self.name, "times", 1, 1, 3, "how many times to say it")]

    def tune(self, name: str, value: Any) -> None:
        if name != "times":
            raise KeyError(name)
        self.times = int(value)

    def actions(self) -> list[ActionSpec]:
        return [ActionSpec("greet", "Say hello.", {"type": "object", "properties": {}}, self._greet)]

    async def _greet(self, args: dict[str, Any]) -> ActionResult:
        return ActionResult(" ".join([self.greeting] * self.times))


def make(args: Any) -> HelloEnv:
    """The functor: the greeting comes from `[hello] greeting` of the mind's configuration."""
    return HelloEnv(str(args.get("greeting", "hello")))
