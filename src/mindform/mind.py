"""The mind runtime: trust gate, inbox, wake scheduling, and episodes."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from mindform.budget import BudgetExceeded, Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.base import EnvContext
from mindform.env.compose import Composite
from mindform.harness import run_wake, tool_specs
from mindform.history import Episode, History
from mindform.journal import Journal
from mindform.llm.base import LLMBackend
from mindform.ontology import MindHome
from mindform.organizer import Organizer, WakeInput
from mindform.perception import Perception, StreamSpec, Trust, new_id
from mindform.rx import Buffer, Stream, make_buffer

log = logging.getLogger("mindform.mind")


class Decision(StrEnum):
    WAKE = "wake"  # buffer and trigger a wake
    QUEUE = "queue"  # buffer; seen at the next wake but does not trigger one
    PENDING = "pending"  # strangers: parked, never enters context automatically
    QUARANTINE = "quarantine"  # suspicious: parked separately
    DROP = "drop"  # unknown stream


class RateLimiter:
    """Sliding one-hour window of wake decisions, per key and global."""

    def __init__(self, per_key: int, global_limit: int, clock: Clock) -> None:
        self.per_key = per_key
        self.global_limit = global_limit
        self.clock = clock
        self._keys: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def allow(self, key: str) -> bool:
        now = self.clock.now()
        q = self._keys.setdefault(key, deque())
        for d in (q, self._all):
            while d and now - d[0] > 3600:
                d.popleft()
        if len(q) >= self.per_key or len(self._all) >= self.global_limit:
            return False
        q.append(now)
        self._all.append(now)
        return True


class TrustGate:
    def __init__(self, streams: dict[str, StreamSpec], limiter: RateLimiter) -> None:
        self.streams = streams
        self.limiter = limiter

    def decide(self, p: Perception) -> Decision:
        spec = self.streams.get(f"{p.source}.{p.stream}")
        if spec is None:
            return Decision.DROP
        if p.trust == Trust.SUSPICIOUS:
            return Decision.QUARANTINE
        if p.trust == Trust.STRANGER:
            return Decision.PENDING
        if not spec.wake:
            return Decision.QUEUE
        if p.trust == Trust.SYSTEM and p.source in ("time",):
            return Decision.WAKE  # heartbeats/alarms are already bounded by their own schedule
        key = f"{p.source}:{p.sender or ''}"
        return Decision.WAKE if self.limiter.allow(key) else Decision.QUEUE


class Inbox:
    """One overflow-policy buffer per stream; drained all at once per wake."""

    def __init__(self, streams: dict[str, StreamSpec]) -> None:
        self.buffers: dict[str, Buffer[Perception]] = {q: make_buffer(s.overflow) for q, s in streams.items()}
        self._pushed: dict[str, int] = {q: 0 for q in streams}
        self._dropped_at_drain: dict[str, int] = {q: 0 for q in streams}
        self.wake_event = asyncio.Event()

    def put(self, p: Perception, wake: bool) -> None:
        q = f"{p.source}.{p.stream}"
        self.buffers[q].push(p)
        self._pushed[q] += 1
        if wake:
            self.wake_event.set()

    def pending_count(self) -> int:
        return sum(len(b) for b in self.buffers.values())

    def drain(self, wake_id: str) -> WakeInput:
        perceptions: list[Perception] = []
        coalesced: dict[str, int] = {}
        dropped: dict[str, int] = {}
        for q, buf in self.buffers.items():
            items = buf.drain()
            lost = buf.dropped - self._dropped_at_drain[q]
            self._dropped_at_drain[q] = buf.dropped
            perceptions.extend(items)
            if lost:
                # "latest"-style streams merge by design; others report genuine loss
                if buf.policy == "latest":
                    coalesced[q] = lost
                else:
                    dropped[q] = lost
            self._pushed[q] = 0
        self.wake_event.clear()
        perceptions.sort(key=lambda p: p.ts)
        return WakeInput(wake_id, perceptions, coalesced, dropped)


@dataclass
class Router:
    """Chooses a backend per wake: interactive (owner conversation) or background."""

    backends: dict[str, LLMBackend]  # route -> backend

    def pick(self, route: str) -> LLMBackend:
        return self.backends[route]


class Mind:
    def __init__(
        self,
        home: MindHome,
        config: MindConfig,
        env: Composite,
        router: Router,
        *,
        clock: Clock | None = None,
        journal: Journal | None = None,
        ledger: Ledger | None = None,
    ) -> None:
        self.home = home
        self.config = config
        self.name = config.name
        self.env = env
        self.router = router
        self.clock = clock or Clock(config.timezone)
        self.journal = journal or Journal(self.name)
        self.ledger = ledger if ledger is not None else Ledger()
        self.history = History(home.history_dir)
        self.organizer = Organizer(home.ontology, env, self.history, self.clock)
        self.streams = env.streams()
        self.inbox = Inbox(self.streams)
        self.gate = TrustGate(
            self.streams,
            RateLimiter(
                int(config.get("gate.per_source_wakes_per_hour", 30)),
                int(config.get("gate.global_wakes_per_hour", 60)),
                self.clock,
            ),
        )
        self.coalesce_seconds = float(config.get("gate.coalesce_seconds", 0.5))
        self.max_steps = int(config.get("llm.max_steps", 12))
        self.events: Stream[dict[str, Any]] = Stream()  # status/thought/action events for presentation layers
        self.status = "idle"
        self.busy = False
        self.wakes = 0
        self.paused_reason: str | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False
        self.wake_listeners: list[Callable[[Episode], None]] = []

    # ---- lifecycle -------------------------------------------------------------
    async def start(self) -> None:
        self.home.ensure_dirs()

        def make_ctx(module: Any) -> EnvContext:
            state = self.home.state_dir / module.name
            state.mkdir(parents=True, exist_ok=True)
            return EnvContext(
                mind=self.name,
                emit=self.perceive,
                clock=self.clock,
                state_dir=state,
                log=logging.getLogger(f"mindform.env.{module.name}"),
            )

        await self.env.start(make_ctx)
        self.journal.event("start", envs=[m.name for m in self.env.modules])
        self._task = asyncio.create_task(self._loop(), name=f"mind:{self.name}")

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self.env.stop()
        self.journal.event("stop")

    async def run_forever(self) -> None:
        await self.start()
        try:
            assert self._task is not None
            await self._task
        finally:
            await self.stop()

    # ---- perception -------------------------------------------------------------
    def perceive(self, p: Perception) -> Decision:
        decision = self.gate.decide(p)
        if decision in (Decision.WAKE, Decision.QUEUE):
            self.inbox.put(p, wake=decision == Decision.WAKE)
        elif decision in (Decision.PENDING, Decision.QUARANTINE):
            path = self.home.state_dir / f"{decision}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(p.to_json(), ensure_ascii=False, sort_keys=True) + "\n")
        self.journal.event("perception", decision=str(decision), perception=p.to_json())
        return decision

    # ---- wake loop -------------------------------------------------------------
    def _set_status(self, status: str) -> None:
        self.status = status
        self.events.publish({"type": "status", "mind": self.name, "status": status})

    async def _loop(self) -> None:
        while not self._stopping:
            await self.inbox.wake_event.wait()
            await self.clock.sleep(self.coalesce_seconds)
            if self.paused_reason:
                await self.clock.sleep(60)
                continue
            batch = self.inbox.drain(new_id("w"))
            if not batch.perceptions:
                continue
            await self.wake(batch)

    def _route(self, batch: WakeInput) -> str:
        for p in batch.perceptions:
            spec = self.streams.get(f"{p.source}.{p.stream}")
            if spec is not None and spec.interactive and p.trust == Trust.OWNER:
                return "interactive"
        return "background"

    async def wake(self, batch: WakeInput) -> Episode:
        self.busy = True
        self._set_status("thinking")
        started = self.clock.now()
        route = self._route(batch)
        backend = self.router.pick(route)
        segments = self.organizer.organize(batch)
        self.journal.event(
            "wake_start",
            wake_id=batch.wake_id,
            route=route,
            backend=backend.name,
            perceptions=[p.id for p in batch.perceptions],
        )

        def on_step(kind: str, data: Any) -> None:
            self.events.publish({"type": kind, "mind": self.name, "data": data})

        error = None
        try:
            outcome = await run_wake(
                backend=backend,
                segments=segments,
                tools=tool_specs(self.env),
                act=self.env.act,
                params=self.config.params(route),
                journal=self.journal,
                ledger=self.ledger,
                wake_id=batch.wake_id,
                mind=self.name,
                max_steps=self.max_steps,
                on_step=on_step,
            )
        except BudgetExceeded as exc:
            self.paused_reason = str(exc)
            log.error("%s: %s", self.name, exc)
            outcome = None
            error = str(exc)
        ep = Episode(
            wake_id=batch.wake_id,
            started=started,
            ended=self.clock.now(),
            route=route,
            model=backend.name,
            perceptions=[p.to_json() for p in batch.perceptions],
            actions=outcome.actions if outcome else [],
            thoughts=outcome.thoughts if outcome else [],
            usage=outcome.usage.to_json() if outcome else {},
            cost_usd=outcome.cost_usd if outcome else 0.0,
            steps=outcome.steps if outcome else 0,
            error=(outcome.error if outcome else error),
            coalesced=batch.coalesced,
            dropped=batch.dropped,
        )
        self.history.append(ep)
        self.wakes += 1
        self.journal.event(
            "wake_end",
            wake_id=batch.wake_id,
            steps=ep.steps,
            cost_usd=ep.cost_usd,
            error=ep.error,
            duration_s=round(ep.ended - ep.started, 3),
        )
        self.busy = False
        self._set_status("idle")
        for fn in list(self.wake_listeners):
            try:
                fn(ep)
            except Exception:
                log.exception("wake listener failed")
        return ep
