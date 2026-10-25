"""Runs several minds and the local relay in one process (`mindform up`)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from mindform.assembly import build_mind
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.base import Env
from mindform.env.user import Frontend
from mindform.journal import Journal
from mindform.llm.base import LLMBackend
from mindform.mind import Mind
from mindform.ontology import MindHome
from mindform.relay import RelayServer
from mindform.world import World

log = logging.getLogger("mindform.house")

MAX_RESIDENT_MINDS = 3


@dataclass
class House:
    homes: list[MindHome]
    profile: str | None = None
    relay_host: str = "127.0.0.1"
    relay_port: int = 8771
    start_relay: bool = True
    heartbeat_seconds: float | None = None
    clock: Clock | None = None
    frontends: dict[str, list[Frontend]] = field(default_factory=dict)
    backends: dict[str, dict[str, LLMBackend]] | None = None  # mind -> route -> backend (tests)
    journals: dict[str, Journal] | None = None
    ledger: object | None = None
    extra_envs: dict[str, list[Env]] = field(default_factory=dict)
    relay: RelayServer | None = None
    world_port: int | None = None  # serve the shared world on this port (None: minds run without "world")
    world_host: str = "127.0.0.1"
    world: World | None = None
    minds: dict[str, Mind] = field(default_factory=dict)
    _started: list[Mind] = field(default_factory=list)

    async def start(self) -> None:
        """Start the relay and all minds; if anything fails, stop what already started and re-raise."""
        try:
            await self._start()
        except BaseException:
            await self.stop()
            raise

    async def _start(self) -> None:
        if len(self.homes) > MAX_RESIDENT_MINDS:
            raise ValueError(f"at most {MAX_RESIDENT_MINDS} resident minds")
        relay_url = f"ws://{self.relay_host}:{self.relay_port}/relay"
        if self.start_relay:
            self.relay = RelayServer(self.relay_host, self.relay_port, names=[h.name for h in self.homes])
            await self.relay.start()
            relay_url = self.relay.url
        configs = {h.name: MindConfig.load(h.config_path) for h in self.homes}
        if self.world_port is not None and any("world" in c.envs for c in configs.values()):
            owner = next(iter(configs.values())).owner
            self.world = World.load(clock=self.clock or Clock(), host=self.world_host, port=self.world_port,
                                    owner=owner)  # fmt: skip
            await self.world.start()
        for home in self.homes:
            mind = build_mind(
                home,
                profile=self.profile,
                frontends=self.frontends.get(home.name, []),
                backends=(self.backends or {}).get(home.name),
                clock=self.clock,
                heartbeat_seconds=self.heartbeat_seconds,
                journal=(self.journals or {}).get(home.name),
                ledger=self.ledger,
                extra_envs=self.extra_envs.get(home.name),
                relay_url=relay_url,
                world=self.world,
                without=None if self.world is not None else ["world"],
            )
            self.minds[home.name] = mind
        for mind in self.minds.values():
            await mind.start()
            self._started.append(mind)

    async def stop(self) -> None:
        for mind in reversed(self._started):
            await mind.stop()
        self._started.clear()
        if self.relay:
            await self.relay.stop()
            self.relay = None
        if self.world:
            await self.world.stop()
            self.world = None

    async def run_forever(self) -> None:
        await self.start()
        try:
            await asyncio.Event().wait()
        finally:
            await self.stop()
