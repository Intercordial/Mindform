"""The mind runtime: trust gate, inbox, wake scheduling, sessions, interruptions, and episodes.

A wake is one activation: a tool loop started by perceptions. Conversation (the interactive route) runs in a
session whose transcript continues across activations until the organizer's policy reorganizes it; the owner's new
words reach a running conversation between steps, and make a background activation yield.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.codec import apply_codec, make_codec
from mindform.config import MindConfig
from mindform.env.base import Module, ModuleContext
from mindform.env.compose import Composite, CompositionError
from mindform.env.context import ContextModule
from mindform.genome import Genome, GenomeError, GenomeStore
from mindform.harness import WakeOutcome, run_wake
from mindform.history import Episode, History
from mindform.journal import Journal, dumps
from mindform.llm.base import EffortTurn, LLMBackend, LLMParams, Segment, ToolSpec, Turn, UserTurn
from mindform.modules_view import write_snapshot
from mindform.ontology import ORGANIZER_PATH, MindHome
from mindform.organizer import Organizer, Policy, WakeInput, session_delta
from mindform.perception import Modality, Perception, StreamSpec, Trust, new_id
from mindform.rx import Buffer, Stream, make_buffer
from mindform.session import Session, reorganize_reason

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
# cost cap of one activation per (parameter) route, unless llm.activation_budget_usd.<route> says otherwise
ACTIVATION_BUDGET_USD = {"interactive": 1.0, "voice": 0.5, "background": 0.1}
EPISODE_TEXT_CHARS = 2000  # per thought / text kept in an episode
FLUSH_TEXT = (
    "My context will be reorganized before my next wake; anything that lives only in this conversation should go "
    "into my files now (notes, diary, goals). No need to speak."
)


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
        self._triggers: set[int] = set()
        self.wake_event = asyncio.Event()

    def set_streams(self, streams: dict[str, StreamSpec]) -> int:
        """Follow a change of the composition: new streams get buffers, removed ones are dropped (returns how
        many buffered perceptions were lost with them)."""
        lost = 0
        for q in [q for q in self.buffers if q not in streams]:
            lost += len(self.buffers.pop(q))
            self._dropped_at_drain.pop(q, None)
        for q, spec in streams.items():
            if q not in self.buffers:
                self.buffers[q] = make_buffer(spec.overflow)
                self._dropped_at_drain[q] = 0
        return lost

    def put(self, p: Perception, wake: bool, trigger: bool | None = None) -> None:
        """Buffer a perception; `wake` starts a wake now, `trigger` (default: `wake`) marks it as a cause of the
        wake that handles it rather than context that was merely queued."""
        q = f"{p.source}.{p.stream}"
        seq = next(self._seq)
        self.buffers[q].push((seq, p))
        if wake if trigger is None else trigger:
            self._triggers.add(seq)
        if wake:
            self.wake_event.set()

    def pending_count(self) -> int:
        return sum(len(b) for b in self.buffers.values())

    def has_trigger(self, pred: Callable[[Perception], bool]) -> bool:
        """Whether a buffered perception that will cause a wake satisfies `pred`."""
        return any(seq in self._triggers and pred(p) for buf in self.buffers.values() for seq, p in buf)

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
        triggers = [p for seq, p in items if seq in self._triggers]
        self._triggers.clear()
        return WakeInput(wake_id, [p for _, p in items], coalesced, dropped, triggers)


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


class EnvFactory:
    """Builds modules by name for hot-plugging (provided by the assembly)."""

    names: frozenset[str] = frozenset()

    def __call__(self, name: str) -> Module | None:  # None: not available in this run (e.g. no shared world)
        raise NotImplementedError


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
        env_factory: EnvFactory | None = None,
        without: list[str] | None = None,
    ) -> None:
        self.home = home
        self.config = config
        self.name = config.name
        self.reorganize_requested: str | None = None  # set through context@1; the session reads and clears it
        if env.get("context") is None:  # the organizer is a kernel module of every composition (context@1)
            env = Composite([*env.modules, ContextModule(self)])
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
        max_steps = config.get("llm.max_steps")  # optional: by default activations end on their own or by guards
        self.max_steps: int | None = int(max_steps) if max_steps else None
        self.session: Session | None = None  # the conversation session (interactive route), in memory only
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
        self.wake_listeners: list[Callable[[Episode], None]] = [self._write_snapshot]
        # hot-plug and the genome (M6): modules change only at wake boundaries
        self.env_factory = env_factory
        self.without = list(without or [])
        self.genomes = GenomeStore(home.ontology.root)
        try:
            self.genome = self.genomes.current()
        except (GenomeError, ValueError) as exc:
            log.error("%s: unreadable genome, using the operator's design: %s", self.name, exc)
            self.genome = Genome()
        self._config_mtime = self._mtime()
        self._unavailable: set[str] = set()
        self._failed_plan: tuple[tuple[str, ...], int] | None = None
        self._tuned: dict[str, object] = {}
        self._applied_genome = self.genome

    # ---- lifecycle -------------------------------------------------------------
    def _make_ctx(self, module: Any) -> ModuleContext:
        state = self.home.state_dir / module.name
        state.mkdir(parents=True, exist_ok=True)
        return ModuleContext(
            mind=self.name,
            emit=self.perceive,
            clock=self.clock,
            state_dir=state,
            log=logging.getLogger(f"mindform.env.{module.name}"),
            current_wake=lambda: self.current_batch,
        )

    def _attach(self, module: Module) -> None:
        attach = getattr(module, "attach", None)
        if callable(attach):
            attach(self.events)  # e.g. the world mirrors thinking and computer use

    async def start(self) -> None:
        self.home.ensure_dirs()
        self._restore_inbox()
        try:
            await self.env.start(self._make_ctx)
        except BaseException:
            await self.env.stop()  # stop the modules that did start
            raise
        for m in self.env.modules:
            self._attach(m)
        for problem in self._apply_tunables():
            log.warning("%s: %s", self.name, problem)
        self.journal.event("start", envs=[m.name for m in self.env.modules], genome=self.genome.version)
        self._task = asyncio.create_task(self._loop(), name=f"mind:{self.name}")
        self._write_snapshot()

    # ---- hot-plug ------------------------------------------------------------------
    def _mtime(self) -> float:
        try:
            return self.home.config_path.stat().st_mtime
        except OSError:
            return 0.0

    def _reload_config(self) -> None:
        """The operator may edit mind.toml while the mind runs: modules and parameters follow at the next
        wake (backends need a restart)."""
        mtime = self._mtime()
        if mtime == self._config_mtime:
            return
        self._config_mtime = mtime
        try:
            config = MindConfig.load(self.home.config_path)
        except Exception as exc:  # noqa: BLE001 - a broken edit must not stop the mind
            log.error("%s: mind.toml could not be reloaded, keeping the running config: %s", self.name, exc)
            return
        if self.without:
            config.data.setdefault("envs", {})["enabled"] = [e for e in config.envs if e not in self.without]
        self.config = config
        if self.env_factory is not None and hasattr(self.env_factory, "config"):
            self.env_factory.config = config  # modules built from now on use the new settings
        self.journal.event("config_reloaded")

    def planned_envs(self, genome: Genome | None = None) -> list[str]:
        """The module names a genome yields under the operator's current config."""
        available = [e for e in self.config.get("envs.available", []) if e not in self.without]
        return (genome or self.genome).effective_envs(self.config.envs, available)

    def codec_name(self) -> str:
        """How actions are encoded on the wire: the genome's choice once it has one, else the operator's."""
        if self.genome.version:
            return self.genome.codec
        return str(self.config.get("llm.tools", "native"))

    def tunables(self) -> dict[str, Any]:
        return {t.key: t for m in self.env.modules for t in m.tunables()}

    def _apply_tunables(self) -> list[str]:
        """Apply the genome's tunables, each checked against the bounds the modules declare now (the operator may
        have tightened them since the genome was written). Returns problems; on a failure nothing is changed."""
        plan: list[tuple[Module, Any, Any]] = []
        problems: list[str] = []
        for key, t in self.tunables().items():
            value = self.genome.tunables.get(key, t.default)
            try:
                value = t.check(value)
            except GenomeError as exc:
                problems.append(f"{exc}; using {t.default}")
                value = t.default
            module = self.env.get(t.env)
            if module is not None and self._tuned.get(key) != value:
                plan.append((module, t, value))
        done: list[tuple[Module, Any, Any]] = []
        try:
            for module, t, value in plan:
                old = self._tuned.get(t.key, t.default)
                module.tune(t.name, value)
                done.append((module, t, old))
                self._tuned[t.key] = value
        except (KeyError, ValueError, TypeError) as exc:
            for module, t, old in reversed(done):  # all or nothing
                with contextlib.suppress(KeyError, ValueError, TypeError):
                    module.tune(t.name, old)
                self._tuned[t.key] = old
            problems.append(f"tunables could not be applied: {exc}")
            return problems
        return problems

    def adopt_genome(self, genome: Genome, organizer: str | None = None) -> Genome:
        """Store a (checked) genome as the next version and make it current; it applies at the next wake.
        `organizer` replaces organizer.toml (validated by the caller); the version keeps a copy of the policy."""
        from mindform.ontology import ORGANIZER_PATH

        if organizer is not None:
            if not self.genomes.versions():  # keep the operator's original policy, to return to it if needed
                self.genomes.save_baseline(self.home.ontology.read_or(ORGANIZER_PATH) or None)
            self.home.ontology.write(ORGANIZER_PATH, organizer)
        saved = self.genomes.save(genome, self.home.ontology.read_or(ORGANIZER_PATH) or None)
        self.genome = saved
        self.journal.event("genome", version=saved.version, reason=saved.reason)
        return saved

    def _revert_genome(self, why: str) -> str | None:
        """A genome that could not be applied falls back to the last one that was (as a new version)."""
        if self.genome.version == self._applied_genome.version:
            return None
        failed = self.genome.version
        back = replace(self._applied_genome, reason=f"automatic rollback: v{failed} could not be applied")
        if self._applied_genome.version:
            _, organizer = self.genomes.load(self._applied_genome.version)
        else:
            organizer = self.genomes.baseline()
        saved = self.adopt_genome(back, organizer)
        self._applied_genome = saved
        return (
            f"your design v{failed} could not be applied ({why}); you are back on the previous design "
            f"(v{saved.version})"
        )

    def _tell_self(self, text: str) -> None:
        me = self.env.get("self")
        if me is not None and me.ctx is not None and "self.changed" in self.streams:
            me.emit("changed", "event", {"text": text})

    async def replan(self) -> list[str]:
        """Bring the composition in line with the operator's config and the genome. Runs between wakes only, so
        one wake always sees one fixed set of tools and streams. Returns notes (also told to the mind)."""
        self._reload_config()
        notes: list[str] = []
        if self.env_factory is not None:
            notes, ok = await self._replug()
            if not ok and (back := self._revert_genome(notes[-1] if notes else "refused")):
                notes.append(back)
                more, _ = await self._replug()
                notes += more
        problems = self._apply_tunables()
        failed = [x for x in problems if x.startswith("tunables could not be applied")]
        if failed and (back := self._revert_genome(failed[0])):
            problems += [back, *self._apply_tunables()]
        notes += problems
        if self.genome.version != self._applied_genome.version:
            notes.append(f"design version {self.genome.version} is in effect: {self.genome.reason}")
            self._applied_genome = self.genome
        for n in notes:
            self._tell_self(n)
        if notes:
            self._write_snapshot()
        return notes

    async def _replug(self) -> tuple[list[str], bool]:
        """(notes, ok): ok is False when a wanted change was refused or failed."""
        assert self.env_factory is not None
        target = [n for n in self.planned_envs() if n not in self._unavailable]
        current = [m.name for m in self.env.modules]
        add = [n for n in target if n not in current]
        remove = [n for n in current if n not in target and n in self.env_factory.names]
        if not add and not remove:
            return [], True
        plan = (tuple(target), int(self._config_mtime * 1000) + self.genome.version)
        if plan == self._failed_plan:
            return [], True  # already tried and refused; wait for the next change
        notes: list[str] = []
        added: list[Module] = []
        try:
            for name in add:
                module = self.env_factory(name)
                if module is None:
                    self._unavailable.add(name)
                    notes.append(f"module {name} is not available in this run")
                    continue
                added.append(module)
            keep = [m for m in self.env.modules if m.name not in remove]
            new = Composite([*keep, *added])
        except (CompositionError, ValueError, KeyError) as exc:
            self._failed_plan = plan
            log.error("%s: module change refused: %s", self.name, exc)
            self.journal.event("replan_failed", add=add, remove=remove, error=str(exc))
            change = f"add {add or '-'}, remove {remove or '-'}"
            return [*notes, f"the module change ({change}) was refused: {exc}"], False
        started: list[Module] = []  # every module whose start was attempted (a failing start may have half-started)
        try:
            for m in new.modules:  # dependency order
                if m in added:
                    started.append(m)
                    await m.start(self._make_ctx(m))
        except BaseException as exc:
            for m in reversed(started):
                with contextlib.suppress(Exception):
                    await m.stop()
            with contextlib.suppress(CompositionError):
                Composite(self.env.modules)  # restore the running modules' bindings
            if not isinstance(exc, Exception):
                raise  # cancelled (the mind is stopping): cleaned up, now let it through
            self._failed_plan = plan
            log.exception("%s: an added module failed to start", self.name)
            self.journal.event("replan_failed", add=add, remove=remove, error=str(exc))
            return [*notes, f"attaching {', '.join(m.name for m in added)} failed: {exc}"], False
        for m in reversed(self.env.modules):
            if m.name in remove:
                with contextlib.suppress(Exception):
                    await m.stop()
        self.env = new
        self.organizer.env = new
        self.streams = new.streams()
        self.gate.streams = self.streams
        lost = self.inbox.set_streams(self.streams)
        for m in started:
            self._attach(m)
        done_add = [m.name for m in started]
        self.journal.event("replan", added=done_add, removed=remove, lost=lost)
        for m in started:
            notes.append(f"module {m.name} attached" + (f": {m.instructions()}" if m.instructions() else ""))
        for name in remove:
            notes.append(f"module {name} detached" + (f" ({lost} buffered perceptions dropped)" if lost else ""))
        return notes, True

    # ---- context@1 (the kernel's context module is backed by the mind) -----------------------------
    def request_reorganize(self, reason: str) -> None:
        """Ask for a fresh context: the next conversational activation reorganizes instead of continuing."""
        self.reorganize_requested = reason
        self.journal.event("reorganize_requested", reason=reason)

    def session_info(self) -> dict[str, Any] | None:
        session = getattr(self, "session", None)
        return session.info() if session is not None else None

    def _write_snapshot(self, *_: Any) -> None:
        """state/modules.json for `mindform modules` (at start, after a change, after every activation)."""
        try:
            write_snapshot(self)
        except Exception:  # noqa: BLE001 - a diagnostic view must never disturb the mind
            log.exception("%s: modules snapshot failed", self.name)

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
            causes = {id(p) for p in batch.causes}
            lines = [dumps({**p.to_json(), "_trigger": id(p) in causes}) + "\n" for p in batch.perceptions]
            tmp.write_text("".join(lines), encoding="utf-8")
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
                data = json.loads(line)
                trigger = bool(data.pop("_trigger", True))
                p = Perception.from_json(data)
            except (ValueError, KeyError, TypeError, AttributeError):
                bad += 1
                continue
            if f"{p.source}.{p.stream}" in self.inbox.buffers:
                self.inbox.put(p, wake=True, trigger=trigger)
        if bad:
            log.warning("%s: %d unreadable buffered perceptions kept in inbox.jsonl.bad", self.name, bad)
            path.replace(path.with_suffix(".jsonl.bad"))
        else:
            path.unlink()

    # ---- perception -------------------------------------------------------------
    def perceive(self, p: Perception) -> Decision:
        decision, retry = self.gate.decide(p)
        if decision in (Decision.WAKE, Decision.QUEUE):
            # a rate-limited waking perception still causes the (deferred) wake that handles it
            self.inbox.put(p, wake=decision == Decision.WAKE, trigger=decision == Decision.WAKE or retry > 0)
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

    def _requeue(self, perceptions: list[Perception], causes: list[Perception]) -> None:
        """Put perceptions back (keeping whether each one causes a wake) and retry with backoff."""
        self._failures += 1
        cause_ids = {id(p) for p in causes}
        for p in perceptions:
            if f"{p.source}.{p.stream}" in self.inbox.buffers:
                self.inbox.put(p, wake=False, trigger=id(p) in cause_ids)
        if not self._stopping:
            self._wake_later(min(60.0 * 2 ** (self._failures - 1), 1800.0))

    def _give_back(
        self,
        batch: WakeInput,
        interruptions: list[tuple[int, WakeInput]],
        steps: int,
        everything: bool,
        housekeeping: set[int],
    ) -> bool:
        """Requeue what an activation did not handle: everything when it failed before acting, else the
        perceptions of interruptions that the model never saw (delivered after its last successful response).
        Housekeeping perceptions (a flush's note) are never requeued. Returns whether anything was."""
        if everything:
            items, causes = batch.perceptions, batch.causes
        else:
            unseen = [more for seen_after, more in interruptions if steps <= seen_after]
            items = [p for more in unseen for p in more.perceptions]
            causes = [p for more in unseen for p in more.causes]
        items = [p for p in items if id(p) not in housekeeping]
        if items:
            self._requeue(items, causes)
        return bool(items)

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
            try:
                await self.replan()  # a wake boundary: module and genome changes apply here
            except Exception:  # noqa: BLE001
                log.exception("%s: replan failed", self.name)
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

    def _is_owner_conversation(self, p: Perception) -> bool:
        spec = self.streams.get(f"{p.source}.{p.stream}")
        return spec is not None and spec.interactive and p.trust == Trust.OWNER

    def _route(self, batch: WakeInput) -> str:
        return "interactive" if any(self._is_owner_conversation(p) for p in batch.perceptions) else "background"

    def _owner_waiting(self) -> bool:
        """The owner said something on a conversation stream that has not reached an activation yet."""
        return self.inbox.has_trigger(self._is_owner_conversation)

    def activation_budget(self, route: str) -> float | None:
        """The cost cap of one activation on this (parameter) route."""
        value = self.config.get(f"llm.activation_budget_usd.{route}", ACTIVATION_BUDGET_USD.get(route))
        return None if value is None else float(value)

    def _interrupter(
        self, batch: WakeInput, policy: Policy, outcome: WakeOutcome, delivered: list[tuple[int, WakeInput]]
    ) -> Callable[[], Awaitable[UserTurn | None]]:
        """Between the steps of a conversation activation: when the owner said something meanwhile, everything
        waiting in the inbox joins this activation (as a user turn after the step's tool results) instead of
        waiting for the next one. Each delivery is recorded in `delivered` with the number of successful model
        calls before it (the model has seen it once a later call succeeded)."""

        async def interrupt() -> UserTurn | None:
            if not self._owner_waiting():
                return None
            more = self.inbox.drain(batch.wake_id)
            delivered.append((outcome.steps, more))
            causes = list(batch.causes)  # before extending: `causes` may be `perceptions` itself
            batch.perceptions.extend(more.perceptions)  # the running wake's provenance includes the new causes
            batch.triggers = causes + more.causes
            for total, extra in ((batch.coalesced, more.coalesced), (batch.dropped, more.dropped)):
                for q, k in extra.items():
                    total[q] = total.get(q, 0) + k
            self.gate.owner_limiter.consume({"owner"})
            self.journal.event("interrupt", wake_id=batch.wake_id, perceptions=[p.id for p in more.perceptions])
            return UserTurn([self.organizer.interruption(more, policy)])

        return interrupt

    def _session_turns(
        self,
        fresh: list[Segment],
        policy: Policy,
        backend: LLMBackend,
        codec_name: str,
        tools: list[ToolSpec],
        params: LLMParams,
        now: float,
        flush: bool,
    ) -> tuple[Session, str | None, dict[str, Any]]:
        """The session this conversation activation runs in, why it is new (None: continued), and the run_wake
        arguments for it. A flush continues the current session whatever its size."""
        fresh_session = Session.begin(
            backend=backend.name,
            codec=codec_name,
            params=params,
            segments=fresh,
            tools=tools,
            policy_text=self.home.ontology.read_or(ORGANIZER_PATH),
            day=self.clock.local(now).date().isoformat(),
            now=now,
        )
        current = self.session
        reason = None
        if not (flush and current is not None):
            reason = reorganize_reason(current, fresh_session, policy.session, self.reorganize_requested)
        if reason is not None or current is None:
            self.session = fresh_session
            self.reorganize_requested = None
            return fresh_session, reason, {"anchor": True}
        first: list[Turn] = []
        if not flush and params.effort and params.effort != current.current_effort:
            first.append(EffortTurn(params.effort))  # e.g. typed after spoken: the cached prefix stays valid
            current.current_effort = params.effort
        meanwhile = self.organizer.meanwhile(current.last_active)
        first.append(UserTurn(session_delta(fresh, policy, current.shown, meanwhile)))
        return (
            current,
            None,
            {
                "segments": current.segments,
                "params": current.pin(params),
                "prefix": current.turns,
                "first": first,
                "anchor": True,
            },
        )

    async def wake(self, batch: WakeInput) -> Episode:
        """One activation for a drained batch; when it left the conversation too long, a flush activation follows
        on the same session (its own episode) before the context is reorganized."""
        ep, flush = await self._activate(batch, self._route(batch))
        if flush:
            note = Perception(
                "context", "reorganize", "reorganize", {"text": FLUSH_TEXT}, trust=Trust.SYSTEM, ts=self.clock.now()
            )
            await self._activate(WakeInput(new_id("w"), [note]), "interactive", flush=True)
        return ep

    async def _activate(self, batch: WakeInput, route: str, *, flush: bool = False) -> tuple[Episode, bool]:
        """Run one activation. Returns its episode and whether a flush activation should follow."""
        self.busy = True
        self.current_batch = batch
        self._set_status("thinking")
        started = self.clock.now()
        backend = self.router.pick(route)
        if not flush:  # (a flush is the mind's own housekeeping: no rate limit applies)
            if any(p.trust == Trust.OWNER for p in batch.perceptions):
                self.gate.owner_limiter.consume({"owner"})  # owner conversations don't use up the shared bounds
            else:
                self.gate.limiter.consume({rate_key(p) for p in batch.perceptions})
        outcome = WakeOutcome(model=backend.name)
        error: str | None = None
        failed_before_acting = False
        interruptions: list[tuple[int, WakeInput]] = []
        housekeeping = {id(p) for p in batch.perceptions} if flush else set()  # a flush's note is never requeued
        session: Session | None = None
        reorganized: str | None = None
        policy: Policy | None = None
        try:
            codec = make_codec(self.codec_name())
            policy = self.organizer.policy()
            segments = apply_codec(self.organizer.organize(batch, policy, count=True), self.env, codec)
            tools = codec.tools(self.env)
            params_route = self._params_route(batch, route)
            run: dict[str, Any] = {"segments": segments, "params": self.config.params(params_route)}
            if route == "interactive":
                run["interrupt"] = self._interrupter(batch, policy, outcome, interruptions)
                if policy.session.enabled:
                    session, reorganized, more = self._session_turns(
                        segments, policy, backend, codec.name, tools, run["params"], started, flush
                    )
                    run.update(more)
                else:
                    self.session = None
            else:
                run["should_yield"] = self._owner_waiting
            self.journal.event(
                "wake_start",
                wake_id=batch.wake_id,
                route=route,
                backend=backend.name,
                perceptions=[p.id for p in batch.perceptions],
                session=session.id if session else None,
                reorganized=reorganized,
            )

            def on_step(kind: str, data: Any) -> None:
                self.events.publish({"type": kind, "mind": self.name, "data": data})

            outcome = await run_wake(
                backend=backend,
                tools=tools,
                codec=codec,
                env=self.env,
                journal=self.journal,
                ledger=self.ledger,
                wake_id=batch.wake_id,
                mind=self.name,
                max_steps=self.max_steps,
                budget_usd=self.activation_budget(params_route),
                session=session.id if session else None,
                on_step=on_step,
                out=outcome,
                **run,
            )
            if outcome.budget_exceeded:
                self.paused_reason = outcome.error
                log.error("%s: %s", self.name, outcome.error)
            # nothing was done (e.g. the provider was down): give the perceptions back and try again later
            # (also on budget exhaustion: the perceptions wait in the inbox while the mind is paused)
            failed_before_acting = bool(outcome.error) and not outcome.actions
        except asyncio.CancelledError:
            error = "interrupted (the mind was stopped during this wake)"
            failed_before_acting = not outcome.actions
            raise
        except Exception as exc:  # noqa: BLE001 - recorded in the episode, the mind keeps running
            log.exception("%s: wake %s crashed", self.name, batch.wake_id)
            error = f"internal error: {type(exc).__name__}: {exc}"
            failed_before_acting = not outcome.actions
        finally:
            # what the model never got to handle goes back to the inbox (interruptions it did not see included)
            requeue = self._give_back(batch, interruptions, outcome.steps, failed_before_acting, housekeeping)
            ended = self.clock.now()
            if session is not None:
                if error or outcome.error:
                    session.ended_early = error or outcome.error  # the next conversation starts a new session
                else:
                    session.turns.extend(outcome.turns)
                    if session.activations == 0 and outcome.first_usage is not None:
                        session.base_tokens = outcome.first_usage.total_input
                    session.activations += 1
                    session.last_active = ended
                    if outcome.last_usage is not None:
                        session.last_input_tokens = outcome.last_usage.total_input
            ep = Episode(
                wake_id=batch.wake_id,
                started=started,
                ended=ended,
                route=route,
                model=backend.name,
                perceptions=[p.to_json() for p in batch.perceptions],
                actions=outcome.actions,
                thoughts=[t[:EPISODE_TEXT_CHARS] for t in outcome.thoughts],
                usage=outcome.usage.to_json(),
                cost_usd=outcome.cost_usd,
                steps=outcome.steps,
                error=_describe_error(error or outcome.error, requeue),
                coalesced=batch.coalesced,
                dropped=batch.dropped,
                texts=[t[:EPISODE_TEXT_CHARS] for t in outcome.texts],
                session=session.id if session else None,
                reorganized=reorganized,
                yielded=outcome.yielded,
                interrupts=outcome.interrupts,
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
                yielded=ep.yielded,
                interrupts=ep.interrupts,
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
        flush_next = (
            not flush
            and session is not None
            and policy is not None
            and session.ended_early is None
            and policy.session.flush
            and session.oversized(policy.session)
            and not self._stopping
            and not self.paused_reason
        )
        return ep, flush_next
