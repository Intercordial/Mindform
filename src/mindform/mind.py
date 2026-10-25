"""The mind runtime: trust gate, inbox, wake scheduling, and episodes."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.base import EnvContext
from mindform.env.compose import Composite
from mindform.harness import WakeOutcome, run_wake, tool_specs
from mindform.history import Episode, History
from mindform.journal import Journal, dumps
from mindform.llm.base import LLMBackend
from mindform.ontology import MindHome
from mindform.organizer import Organizer, WakeInput
from mindform.perception import Modality, Perception, StreamSpec, Trust, new_id
from mindform.rx import Buffer, Stream, make_buffer

log = logging.getLogger("mindform.mind")


class Decision(StrEnum):
    WAKE = "wake"  # buffer and trigger a wake
    QUEUE = "queue"  # buffer; seen at the next wake but does not trigger one
    PENDING = "pending"  # strangers: parked, never enters context automatically
    QUARANTINE = "quarantine"  # suspicious: parked separately
    DROP = "drop"  # unknown stream


class RateLimiter:
    """Sliding one-hour window of wakes, per source key and global.

    `retry_after` only checks; `consume` records one wake for each key that caused it, so a burst of
    perceptions merged into a single wake costs one slot, not one per perception.
    """

    def __init__(self, per_key: int, global_limit: int, clock: Clock) -> None:
        self.per_key = per_key
        self.global_limit = global_limit
        self.clock = clock
        self._keys: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def _prune(self, now: float) -> None:
        for d in (self._all, *self._keys.values()):
            while d and now - d[0] > 3600:
                d.popleft()

    def retry_after(self, key: str | None) -> float:
        """0 if a wake is allowed now, else the seconds until a slot frees up."""
        now = self.clock.now()
        self._prune(now)
        waits = [0.0]
        if len(self._all) >= self.global_limit:
            waits.append(self._all[0] + 3600 - now)
        q = self._keys.get(key) if key is not None else None
        if q is not None and len(q) >= self.per_key:
            waits.append(q[0] + 3600 - now)
        return max(waits)

    def consume(self, keys: set[str | None]) -> None:
        now = self.clock.now()
        self._all.append(now)
        for k in keys:
            if k is not None:
                self._keys.setdefault(k, deque()).append(now)


PARK_MAX_LINES = 1000  # per parking file (pending / quarantine)
PARK_PER_SENDER_PER_HOUR = 20
PARK_GLOBAL_PER_HOUR = 200


OWNER_WAKES_PER_HOUR = 600  # a safety bound only (e.g. a broken client); the budget cap bounds the owner's cost


def rate_key(p: Perception) -> str | None:
    """System perceptions (heartbeats, alarms) only count against the global limit."""
    return None if p.trust == Trust.SYSTEM else f"{p.source}:{p.sender or ''}"


class TrustGate:
    def __init__(self, streams: dict[str, StreamSpec], limiter: RateLimiter) -> None:
        self.streams = streams
        self.limiter = limiter
        # the owner talking to the mind is never throttled like other sources, only bounded against runaways
        self.owner_limiter = RateLimiter(OWNER_WAKES_PER_HOUR, OWNER_WAKES_PER_HOUR, limiter.clock)

    def decide(self, p: Perception) -> tuple[Decision, float]:
        """Returns the decision and, for rate-limited perceptions, when a wake becomes possible."""
        spec = self.streams.get(f"{p.source}.{p.stream}")
        if spec is None:
            return Decision.DROP, 0.0
        if p.trust == Trust.SUSPICIOUS:
            return Decision.QUARANTINE, 0.0
        if p.trust == Trust.STRANGER:
            return Decision.PENDING, 0.0
        if not spec.wake:
            return Decision.QUEUE, 0.0
        if p.trust == Trust.OWNER:
            wait = self.owner_limiter.retry_after("owner")
        else:
            wait = self.limiter.retry_after(rate_key(p))
        return (Decision.WAKE, 0.0) if wait <= 0 else (Decision.QUEUE, wait)


class Inbox:
    """One overflow-policy buffer per stream; drained all at once per wake, in arrival order."""

    def __init__(self, streams: dict[str, StreamSpec]) -> None:
        self.buffers: dict[str, Buffer[tuple[int, Perception]]] = {
            q: make_buffer(s.overflow) for q, s in streams.items()
        }
        self._dropped_at_drain: dict[str, int] = {q: 0 for q in streams}
        self._seq = itertools.count()
        self.wake_event = asyncio.Event()

    def put(self, p: Perception, wake: bool) -> None:
        q = f"{p.source}.{p.stream}"
        self.buffers[q].push((next(self._seq), p))
        if wake:
            self.wake_event.set()

    def pending_count(self) -> int:
        return sum(len(b) for b in self.buffers.values())

    def drain(self, wake_id: str) -> WakeInput:
        items: list[tuple[int, Perception]] = []
        coalesced: dict[str, int] = {}
        dropped: dict[str, int] = {}
        for q, buf in self.buffers.items():
            items.extend(buf.drain())
            lost = buf.dropped - self._dropped_at_drain[q]
            self._dropped_at_drain[q] = buf.dropped
            if lost:
                # "latest"-style streams merge by design; others report genuine loss
                if buf.policy == "latest":
                    coalesced[q] = lost
                else:
                    dropped[q] = lost
        self.wake_event.clear()
        items.sort(key=lambda sp: sp[0])
        return WakeInput(wake_id, [p for _, p in items], coalesced, dropped)


def _describe_error(error: str | None, requeued: bool) -> str | None:
    if error and requeued:
        return error + " — perceptions requeued"
    return error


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
        self._deferred: asyncio.Task | None = None
        self._failures = 0  # consecutive wakes that failed before acting (for retry backoff)
        self.current_batch: WakeInput | None = None
        self._parked: dict[str, int] = {}
        self._park_dropped = 0
        self._park_limiter = RateLimiter(PARK_PER_SENDER_PER_HOUR, PARK_GLOBAL_PER_HOUR, self.clock)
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
                current_wake=lambda: self.current_batch,
            )

        self._restore_inbox()
        try:
            await self.env.start(make_ctx)
        except BaseException:
            await self.env.stop()  # stop the modules that did start
            raise
        self.journal.event("start", envs=[m.name for m in self.env.modules])
        self._task = asyncio.create_task(self._loop(), name=f"mind:{self.name}")

    async def stop(self) -> None:
        self._stopping = True
        for t in (self._task, self._deferred):
            if t:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
        await self.env.stop()
        self._persist_inbox()
        self.journal.event("stop")

    async def run_forever(self) -> None:
        await self.start()
        try:
            assert self._task is not None
            await self._task
        finally:
            await self.stop()

    def _inbox_path(self):
        return self.home.state_dir / "inbox.jsonl"

    def _persist_inbox(self) -> None:
        """Perceptions still buffered at shutdown (e.g. a fired alarm) are handed to the next run."""
        batch = self.inbox.drain("persist")
        if batch.perceptions:
            tmp = self._inbox_path().with_suffix(".tmp")
            tmp.write_text("".join(dumps(p.to_json()) + "\n" for p in batch.perceptions), encoding="utf-8")
            tmp.replace(self._inbox_path())

    def _restore_inbox(self) -> None:
        path = self._inbox_path()
        if not path.exists():
            return
        bad = 0
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                p = Perception.from_json(json.loads(line))
            except (ValueError, KeyError, TypeError):
                bad += 1
                continue
            if f"{p.source}.{p.stream}" in self.inbox.buffers:
                self.inbox.put(p, wake=True)
        if bad:
            log.warning("%s: %d unreadable buffered perceptions kept in inbox.jsonl.bad", self.name, bad)
            path.replace(path.with_suffix(".jsonl.bad"))
        else:
            path.unlink()

    # ---- perception -------------------------------------------------------------
    def perceive(self, p: Perception) -> Decision:
        decision, retry = self.gate.decide(p)
        if decision in (Decision.WAKE, Decision.QUEUE):
            self.inbox.put(p, wake=decision == Decision.WAKE)
            if retry > 0:
                self._wake_later(retry)
        elif decision in (Decision.PENDING, Decision.QUARANTINE):
            if not self._park(decision, p):
                decision = Decision.DROP
        record = p.to_json()
        if decision != Decision.WAKE and decision != Decision.QUEUE:
            record["payload"] = {k: (v[:500] if isinstance(v, str) else v) for k, v in p.payload.items()}
        self.journal.event("perception", decision=str(decision), perception=record)
        return decision

    def _park(self, decision: Decision, p: Perception) -> bool:
        """Store a stranger/suspicious perception, within flood limits (per sender, global, file size)."""
        path = self.home.state_dir / f"{decision}.jsonl"
        if str(decision) not in self._parked:
            self._parked[str(decision)] = (
                sum(1 for _ in path.open(encoding="utf-8", errors="replace")) if path.exists() else 0
            )
        if self._parked[str(decision)] >= PARK_MAX_LINES and path.exists():  # entries may have been read since
            self._parked[str(decision)] = sum(1 for _ in path.open(encoding="utf-8", errors="replace"))
        if self._parked[str(decision)] >= PARK_MAX_LINES or self._park_limiter.retry_after(rate_key(p)) > 0:
            self._park_dropped += 1
            if self._park_dropped in (1, 10, 100) or self._park_dropped % 1000 == 0:
                log.warning("%s: dropped %d parked perceptions (flood limit)", self.name, self._park_dropped)
            return False
        self._park_limiter.consume({rate_key(p)})
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(dumps(p.to_json()) + "\n")
        self._parked[str(decision)] += 1
        return True

    def _requeue(self, batch: WakeInput) -> None:
        """Put a batch back (front of the queue order is kept by arrival sequence) and retry with backoff."""
        self._failures += 1
        for p in batch.perceptions:
            if f"{p.source}.{p.stream}" in self.inbox.buffers:
                self.inbox.put(p, wake=False)
        if not self._stopping:
            self._wake_later(min(60.0 * 2 ** (self._failures - 1), 1800.0))

    def _wake_later(self, delay: float) -> None:
        """A rate-limited perception still gets handled: wake once the limit allows."""
        if self._deferred is not None and not self._deferred.done():
            return

        async def later() -> None:
            await self.clock.sleep(delay + 1)
            if self.inbox.pending_count():
                self.inbox.wake_event.set()

        self._deferred = asyncio.create_task(later(), name=f"mind:{self.name}:deferred")

    # ---- wake loop -------------------------------------------------------------
    def _set_status(self, status: str) -> None:
        self.status = status
        self.events.publish({"type": "status", "mind": self.name, "status": status})

    async def _loop(self) -> None:
        while not self._stopping:
            await self.inbox.wake_event.wait()
            await self.clock.sleep(self.coalesce_seconds)
            if self.paused_reason:
                self._set_status("paused")
                await self.clock.sleep(60)
                continue
            batch = self.inbox.drain(new_id("w"))
            if not batch.perceptions:
                continue
            try:
                await self.wake(batch)
            except Exception:  # noqa: BLE001 - the loop must survive anything a wake does
                log.exception("%s: wake %s failed", self.name, batch.wake_id)

    def _params_route(self, batch: WakeInput, route: str) -> str:
        """Spoken conversation may use its own parameters (e.g. lower effort for latency), same backend."""
        if route == "interactive" and self.config.get("llm.params.voice"):
            if any(p.modality == Modality.AUDIO and p.trust == Trust.OWNER for p in batch.perceptions):
                return "voice"
        return route

    def _route(self, batch: WakeInput) -> str:
        for p in batch.perceptions:
            spec = self.streams.get(f"{p.source}.{p.stream}")
            if spec is not None and spec.interactive and p.trust == Trust.OWNER:
                return "interactive"
        return "background"

    async def wake(self, batch: WakeInput) -> Episode:
        self.busy = True
        self.current_batch = batch
        self._set_status("thinking")
        started = self.clock.now()
        route = self._route(batch)
        backend = self.router.pick(route)
        if any(p.trust == Trust.OWNER for p in batch.perceptions):
            self.gate.owner_limiter.consume({"owner"})  # owner conversations don't use up the shared bounds
        else:
            self.gate.limiter.consume({rate_key(p) for p in batch.perceptions})
        outcome = WakeOutcome(model=backend.name)
        error: str | None = None
        requeue = False
        try:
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

            outcome = await run_wake(
                backend=backend,
                segments=segments,
                tools=tool_specs(self.env),
                act=self.env.act,
                params=self.config.params(self._params_route(batch, route)),
                journal=self.journal,
                ledger=self.ledger,
                wake_id=batch.wake_id,
                mind=self.name,
                max_steps=self.max_steps,
                on_step=on_step,
                out=outcome,
            )
            if outcome.budget_exceeded:
                self.paused_reason = outcome.error
                log.error("%s: %s", self.name, outcome.error)
            # nothing was done (e.g. the provider was down): give the perceptions back and try again later
            # (also on budget exhaustion: the perceptions wait in the inbox while the mind is paused)
            requeue = bool(outcome.error) and not outcome.actions
        except asyncio.CancelledError:
            error = "interrupted (the mind was stopped during this wake)"
            requeue = not outcome.actions
            raise
        except Exception as exc:  # noqa: BLE001 - recorded in the episode, the mind keeps running
            log.exception("%s: wake %s crashed", self.name, batch.wake_id)
            error = f"internal error: {type(exc).__name__}: {exc}"
            requeue = not outcome.actions
        finally:
            if requeue:
                self._requeue(batch)
            ep = Episode(
                wake_id=batch.wake_id,
                started=started,
                ended=self.clock.now(),
                route=route,
                model=backend.name,
                perceptions=[p.to_json() for p in batch.perceptions],
                actions=outcome.actions,
                thoughts=outcome.thoughts,
                usage=outcome.usage.to_json(),
                cost_usd=outcome.cost_usd,
                steps=outcome.steps,
                error=_describe_error(error or outcome.error, requeue),
                coalesced=batch.coalesced,
                dropped=batch.dropped,
            )
            if not requeue:
                self._failures = 0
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
            self.current_batch = None
            self._set_status("paused" if self.paused_reason else "idle")
        for fn in list(self.wake_listeners):
            try:
                fn(ep)
            except Exception:  # noqa: BLE001
                log.exception("wake listener failed")
        return ep
