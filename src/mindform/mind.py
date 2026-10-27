"""The mind runtime: the evaluator of a mind's composition — trust gate, inbox, wake scheduling, episodes.

A mind is one composition (`spec/module.md` [S-5]): the kernel (built here), the
organizer, codec, LLM backends, router and harness (applied from the catalog)
and the environments (from the configuration and the genome). The mind plans
the instance table, applies the functors, forms the composition with its
explicit bindings, starts it in dependency order and runs the wake loop over
it; between wakes it re-plans and hot-plugs any member but the kernel ([S-7]).
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from mindform.budget import Ledger
from mindform.catalog import Args, Catalog, Functor, Services, binds_of, functor_of
from mindform.clock import Clock
from mindform.codec import Codec
from mindform.config import MindConfig
from mindform.env.base import Env
from mindform.env.compose import Binds, Composite, CompositionError
from mindform.genome import Genome, GenomeError, GenomeStore, Tunable
from mindform.harness import Harness, WakeOutcome
from mindform.history import Episode, History
from mindform.journal import Journal, dumps
from mindform.kernel import KERNEL_FUNCTOR, DryRun, Kernel
from mindform.llm.base import LLMBackend, Tier, UserTurn
from mindform.llm.router import Router
from mindform.module import Module, ModuleContext, check_name
from mindform.ontology import MindHome
from mindform.organizer import Organizer, WakeInput, parse_policy
from mindform.perception import Perception, StreamSpec, Trust, new_id
from mindform.rx import Buffer, Stream, make_buffer
from mindform.session import Session

log = logging.getLogger("mindform.mind")

EPISODE_TEXT_CHARS = 2000  # per thought / text kept in an episode
FLUSH_TEXT = (
    "My context will be reorganized before my next wake; anything that lives only in this conversation should go "
    "into my files now (notes, diary, goals). No need to speak."
)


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

    def has_trigger(self, pred: Callable[[Perception], bool]) -> bool:
        """Whether a buffered perception that will cause a wake satisfies `pred`."""
        return any(seq in self._triggers and pred(p) for buf in self.buffers.values() for seq, p in buf)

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
        triggers = [p for seq, p in items if seq in self._triggers]
        self._triggers.clear()
        return WakeInput(wake_id, [p for _, p in items], coalesced, dropped, triggers)


def _describe_error(error: str | None, requeued: bool) -> str | None:
    if error and requeued:
        return error + " — perceptions requeued"
    return error


ROUTES = ("interactive", "background")


def apply_without(config: MindConfig, without: list[str]) -> None:
    """Leave the operator-excluded environments out of both lists of mind.toml (e.g. `xirang` in a run without a
    Xirang deployment), so every plan drawn from the config agrees."""
    if not without:
        return
    envs = config.data.setdefault("envs", {})
    envs["enabled"] = [e for e in config.envs if e not in without]
    envs["available"] = [e for e in config.get("envs.available", []) if e not in without]


def llm_names(keys: list[tuple[str, Any]]) -> dict[str, str]:
    """route -> instance name of its backend, for (route, backend key) pairs in route order: one instance per
    distinct key (the same spec, or the same pre-built object), named `llm` when every route shares it, else
    `llm_<route>` after the first route that uses it."""
    first: dict[Any, str] = {}
    for route, key in keys:
        first.setdefault(key, route)
    if len(first) == 1:
        return {route: "llm" for route, _ in keys}
    return {route: check_name("llm", f"llm_{first[key]}") for route, key in keys}


def _prebuilt(args: Args) -> Module | None:
    raise ValueError("a pre-built member is not applied from the catalog")


Applied = tuple[str, str]  # what an application is: (functor id, its arguments, serialized deterministically)


def _key(a: Args) -> Applied:
    """A member is replaced when its functor or its arguments change (a model, a route table, an override)."""
    return a.functor, json.dumps(a.overrides, sort_keys=True, default=repr)


class Mind:
    """The evaluator of a composition: builds the kernel, plans and applies the members, runs the wake loop."""

    def __init__(
        self,
        home: MindHome,
        config: MindConfig,
        *,
        catalog: Catalog,
        services: Services | None = None,
        clock: Clock | None = None,
        journal: Journal | None = None,
        ledger: Ledger | None = None,
        backends: dict[str, LLMBackend] | None = None,
        extra: list[Module] | None = None,
        profile: str | None = None,
        without: list[str] | None = None,
    ) -> None:
        """`backends` (route -> pre-built backend, e.g. a fake one in tests) replaces the backends the config's
        routes would yield; `extra` are pre-built members that stay through every replan; `profile` picks the
        config's LLM profile; `without` excludes environments the operator named (e.g. `world` without one)."""
        self.home = home
        self.config = config
        self.name = config.name
        self.catalog = catalog
        self.services = services if services is not None else Services()
        self.profile = profile
        self.clock = clock or Clock(config.timezone)
        self.journal = journal or Journal(self.name)
        self.ledger = ledger if ledger is not None else Ledger()
        self.history = History(home.history_dir)
        self.without = list(without or [])
        if config.get("llm.tools") not in (None, "meta"):  # the native codec is gone (R2)
            log.warning(
                "%s: [llm] tools = %r is ignored: actions are always meta-encoded", self.name, config.get("llm.tools")
            )
        apply_without(self.config, self.without)
        self.kernel = Kernel(self)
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
        # the genome (M6): members change only at wake boundaries
        self.genomes = GenomeStore(home.ontology.root)
        try:
            self.genome = self.genomes.current()
        except (GenomeError, ValueError) as exc:
            log.error("%s: unreadable genome, using the operator's design: %s", self.name, exc)
            self.genome = Genome()
        self._config_mtime = self._mtime()
        self._unavailable: set[str] = set()  # planned members whose functor yields nothing in this run
        self._silent_missing: set[str] = set()  # ... that were already reported before the config changed
        self._failed_plan: tuple[Any, float, int] | None = None
        self._tuned: dict[str, object] = {}
        self._applied_genome = self.genome
        self._pending_notes: list[str] = []  # told to the mind at its first wake boundary
        # pre-built members: the operator's extra modules and, when given, the backends (named here)
        self._extra: list[Module] = list(extra or [])
        self._routes: dict[str, str] | None = None
        if backends is not None:
            routes = [*(r for r in ROUTES if r in backends), *sorted(r for r in backends if r not in ROUTES)]
            self._routes = llm_names([(r, id(backends[r])) for r in routes])
            for route in routes:
                b = backends[route]
                b.name = check_name("llm", self._routes[route])
                if not any(b is m for m in self._extra):
                    self._extra.append(b)
        # the composition
        self._applied: dict[str, Applied] = {}  # instance name -> what was applied, for the members the catalog built
        built, missing, self._applied = self._instantiate(self._plan_or_fallback())
        self._unavailable = set(missing)
        self.composition = self._compose(built)
        self.streams = self.env.streams()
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

    # ---- the composition -----------------------------------------------------------
    @property
    def env(self) -> Composite:
        """The environment members, in start order (a view: the organizer's sources, the codecs, the gate)."""
        return Composite.view(m for m in self.composition.modules if isinstance(m, Env))

    @property
    def organizer(self) -> Organizer:
        return self.composition.get("organizer")  # type: ignore[return-value]

    @property
    def codec(self) -> Codec:
        return self.composition.get("codec")  # type: ignore[return-value]

    @property
    def router(self) -> Router:
        return self.composition.get("router")  # type: ignore[return-value]

    @property
    def harness(self) -> Harness:
        return self.composition.get("harness")  # type: ignore[return-value]

    @property
    def events(self) -> Stream[dict[str, Any]]:
        """Status / thought / action events for presentation layers (the kernel's stream)."""
        return self.kernel.events

    @property
    def binds(self) -> Binds:
        return binds_of(self.config)

    def planned_envs(self, genome: Genome | None = None) -> list[str]:
        """The environment names a genome yields under the operator's current config."""
        return self._envs_of(genome, self.config)

    def _envs_of(self, genome: Genome | None, config: MindConfig) -> list[str]:
        available = list(config.get("envs.available", []))
        return (genome if genome is not None else self.genome).effective_envs(config.envs, available)

    def codec_functor(self, genome: Genome | None = None) -> str:
        """How actions are encoded on the wire: the meta codec, the only one since R2."""
        return "meta"

    def plan(self, genome: Genome | None = None) -> dict[str, str]:
        """Instance name -> functor id of every member the catalog builds (the kernel and pre-built members
        excepted), under the current config and `genome` (default: the current one)."""
        return {name: a.functor for name, a in self._plan(genome).items()}

    def static_plan(self, genome: Genome | None = None) -> dict[str, Functor]:
        """The whole plan typed for a static check (`Composite.check` / `Composite.resolve_plan`): the catalog's
        functors for the planned members, the kernel, and the pre-built members typed by their classes — exactly
        what a wake boundary composes."""
        return self._static_plan(self._plan(genome))

    def _args(
        self,
        name: str,
        functor: str,
        overrides: dict[str, Any] | None,
        config: MindConfig,
        plan: Mapping[str, str] | None = None,
    ) -> Args:
        return Args(name, config, self.home, self.services, functor=functor, overrides=dict(overrides or {}),
                    plan=plan)  # fmt: skip

    def _plan(self, genome: Genome | None = None, config: MindConfig | None = None) -> dict[str, Args]:
        """The plan with each application's arguments; sorted by instance name (deterministic). Raises ValueError
        for a malformed instance table or an instance name reserved for a kernel member."""
        config = config if config is not None else self.config
        table: dict[str, Args] = {}
        envs = {name: functor_of(config, name) for name in self._envs_of(genome, config)}
        planned = MappingProxyType({name: functor for name, (functor, _) in envs.items()})
        for name, (functor, overrides) in envs.items():
            table[name] = self._args(name, functor, overrides, config, planned)
        table["organizer"] = self._args("organizer", "organizer", None, config)
        table["codec"] = self._args("codec", self.codec_functor(genome), None, config)
        routes = self._routes
        if routes is None:
            specs = {route: str(config.route_backend(route, self.profile)) for route in ROUTES}
            routes = llm_names([(route, specs[route]) for route in ROUTES])
            for route, name in routes.items():
                kind, _, model = specs[route].partition(":")
                table.setdefault(name, self._args(name, kind, {"model": model} if model else {}, config))
        table["router"] = self._args("router", "router", {"routes": dict(routes)}, config)
        table["harness"] = self._args("harness", "harness", None, config)
        return dict(sorted(table.items()))

    def _static_plan(self, table: dict[str, Args]) -> dict[str, Functor]:
        """The plan typed for a static check: the catalog's functors, the kernel, and the pre-built members
        typed by their classes. Raises ValueError for an unknown functor."""
        plan: dict[str, Functor] = {}
        for name, a in table.items():
            if a.functor not in self.catalog:
                raise ValueError(f"member {name!r}: unknown functor {a.functor!r}")
            plan[name] = self.catalog.get(a.functor)
        plan["kernel"] = KERNEL_FUNCTOR
        for m in self._extra:
            plan.setdefault(m.name, Functor(m.name, type(m), _prebuilt, kind=m.kind))
        return plan

    def _checked_plan(self, genome: Genome | None = None) -> dict[str, Args]:
        """The plan of `genome`, statically checked against the catalog (nothing instantiated). Raises
        CompositionError, ValueError or KeyError."""
        table = self._plan(genome)
        Composite.check(self._static_plan(table), self.binds)
        return table

    def _plan_or_fallback(self) -> dict[str, Args]:
        """The checked plan of the current genome. A stored genome that no longer composes under the operator's
        configuration (e.g. an environment it added was taken out of `envs.available`) falls back to the latest
        stored version that does — the operator's design at last — adopted as a new version; the mind is told
        at its first wake boundary."""
        try:
            return self._checked_plan()
        except (CompositionError, ValueError, KeyError) as exc:
            if not self.genome.version:
                raise
            failed, why = self.genome.version, exc
        log.error("%s: design v%d does not compose under the current configuration: %s", self.name, failed, why)
        for v in [*reversed(self.genomes.versions()), 0]:
            if v == failed:
                continue
            try:
                genome, organizer = self.genomes.load(v)
                table = self._checked_plan(genome)
            except (GenomeError, CompositionError, ValueError, KeyError):
                continue
            reason = f"automatic rollback: v{failed} does not compose under the current configuration"
            self._applied_genome = self.adopt_genome(replace(genome, reason=reason), organizer)
            self.journal.event("genome_fallback", failed=failed, back=v, error=str(why))
            self._pending_notes.append(
                f"your design v{failed} could not be applied at start ({why}); you are back on design "
                f"v{v or 'initial'} (as v{self.genome.version})"
            )
            return table
        raise why

    def _instantiate(self, table: dict[str, Args]) -> tuple[list[Module], list[str], dict[str, Applied]]:
        """Apply the functors of a plan: (the members, the names whose functor yields nothing in this run, what
        was applied by name). Nothing of the mind is changed: the caller adopts the result once it composes."""
        built: list[Module] = []
        missing: list[str] = []
        applied: dict[str, Applied] = {}
        for name, a in table.items():
            if a.functor not in self.catalog:
                raise ValueError(f"member {name!r}: unknown functor {a.functor!r}")
            m = self.catalog.apply(a.functor, a)
            if m is None:
                missing.append(name)
                continue
            applied[name] = _key(a)
            built.append(m)
        return built, missing, applied

    def _compose(self, members: list[Module]) -> Composite:
        return Composite([self.kernel, *self._extra, *members], binds=self.binds)

    def _restore_bindings(self) -> None:
        """Bind the running members again as they were, with the explicit binds in force (not a new config's)."""
        with contextlib.suppress(CompositionError):
            Composite(self.composition.modules, binds=self.composition.binds)

    def _what(self, name: str, kind: str) -> str:
        return f"environment {name}" if kind == "env" else f"the {kind}"

    # ---- lifecycle -------------------------------------------------------------
    def _make_ctx(self, module: Module) -> ModuleContext:
        state = self.home.state_dir / module.name
        if isinstance(module, Env):  # only environments keep state; the kernel members get no directory
            state.mkdir(parents=True, exist_ok=True)
        return ModuleContext(
            mind=self.name,
            emit=self.perceive,
            clock=self.clock,
            state_dir=state,
            log=logging.getLogger(f"mindform.env.{module.name}"),
            current_wake=lambda: self.current_batch,
        )

    async def start(self) -> None:
        self.home.ensure_dirs()
        self._restore_inbox()
        try:
            await self.composition.start(self._make_ctx)
        except BaseException:
            await self.composition.stop()  # stop the modules that did start
            raise
        for problem in self._apply_tunables():
            log.warning("%s: %s", self.name, problem)
        self.journal.event(
            "start",
            envs=[m.name for m in self.env.modules],
            members=[m.name for m in self.composition.modules],
            genome=self.genome.version,
        )
        self._task = asyncio.create_task(self._loop(), name=f"mind:{self.name}")

    # ---- hot-plug ------------------------------------------------------------------
    def _mtime(self) -> float:
        try:
            return self.home.config_path.stat().st_mtime
        except OSError:
            return 0.0

    def _reload_config(self) -> str | None:
        """The operator may edit mind.toml while the mind runs: members and parameters follow at the next wake
        (a changed LLM route replaces the backend and the router). A file that does not load, or whose instance
        or bind tables are malformed, is refused as a whole: the running config is kept and the note returned."""
        mtime = self._mtime()
        if mtime == self._config_mtime:
            return None
        self._config_mtime = mtime
        try:
            config = MindConfig.load(self.home.config_path)
            apply_without(config, self.without)
            binds_of(config)
            self._plan(config=config)  # the instance table of the current genome under the new config
        except Exception as exc:  # noqa: BLE001 - a broken edit must not stop the mind
            log.error("%s: mind.toml could not be reloaded, keeping the running config: %s", self.name, exc)
            self.journal.event("config_refused", error=str(exc))
            return f"the configuration change was refused ({exc}); the running configuration is kept"
        self.config = config  # members built from now on use the new settings
        # a changed configuration may make a member available (a fixed PATH, a new setting): try them again
        self._retry_unavailable()
        self.journal.event("config_reloaded")
        return None

    def _retry_unavailable(self) -> None:
        """Apply the functors that yielded nothing again at the next re-plan (as the dry run of a design does);
        those that still yield nothing stay silent: they were reported before."""
        if self._unavailable:
            self._silent_missing = set(self._unavailable)
            self._unavailable.clear()

    def tunables(self) -> dict[str, Tunable]:
        return {t.key: t for m in self.composition.modules for t in m.tunables()}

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
            module = self.composition.get(t.env)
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

    def dry_run(self, genome: Genome, organizer: str | None = None) -> DryRun:
        """Check a design and compose it without starting anything: the genome against the kernel's bounds and,
        statically, against the catalog; the organizer policy; then the instances (structural checks) and one
        rendering of the context. Raises GenomeError, PolicyError, CompositionError, or ValueError / OSError
        when a member cannot be built."""
        enabled, available = self.config.envs, list(self.config.get("envs.available", []))
        table = self._plan(genome)
        genome = genome.checked(enabled, available, self.tunables(), binds=self.binds, plan=self._static_plan(table))
        policy = parse_policy(organizer) if organizer is not None else None
        current = {m.name: m for m in self.composition.modules}
        members: list[Module] = []
        unavailable: list[str] = []
        for name, a in table.items():
            if name in current and self._applied.get(name) == _key(a):
                members.append(current[name])
                continue
            built = self.catalog.apply(a.functor, a)
            if built is None:
                unavailable.append(name)
            else:
                members.append(built)
        candidate = Composite([self.kernel, *self._extra, *members], bind=False, binds=self.binds)
        probe = WakeInput("dry-run", [])
        then = Organizer(self.home.ontology, Composite.view(candidate.envs()), self.history, self.clock)
        now = Organizer(self.home.ontology, self.env, self.history, self.clock)
        segs_then, segs_now = then.organize(probe, policy), now.organize(probe)

        def size(segs: list[Any]) -> tuple[int, int]:
            stable = sum(len(s.content) for s in segs if s.tier == Tier.STABLE)
            return stable, sum(len(s.content) for s in segs)

        (s0, t0), (s1, t1) = size(segs_now), size(segs_then)
        envs = self.planned_envs(genome)
        fixed = {self.kernel.name, *(m.name for m in self._extra)}
        return DryRun(
            genome=genome,
            policy=policy,
            envs=tuple(envs),
            added=tuple(n for n in envs if n not in current),
            removed=tuple(n for n, m in current.items() if isinstance(m, Env) and n not in envs and n not in fixed),
            unavailable=tuple(unavailable),
            actions=(len(self.env.actions()), len(candidate.actions())),
            chars=(t0, t1),
            stable_chars=(s0, s1),
        )

    def _revert_genome(self, why: str) -> str | None:
        """A genome that could not be applied falls back to the last one that was (as a new version). A stored
        organizer policy that cannot be read is reported, not raised: the current policy is kept."""
        if self.genome.version == self._applied_genome.version:
            return None
        failed = self.genome.version
        back = replace(self._applied_genome, reason=f"automatic rollback: v{failed} could not be applied")
        trouble = ""
        try:
            if self._applied_genome.version:
                _, organizer = self.genomes.load(self._applied_genome.version)
            else:
                organizer = self.genomes.baseline()
        except (GenomeError, OSError) as exc:
            log.error("%s: the organizer policy of v%d could not be read: %s", self.name, back.version, exc)
            organizer = None
            trouble = f"; its organizer policy could not be read ({exc}), so the current one is kept"
        saved = self.adopt_genome(back, organizer)
        self._applied_genome = saved
        return (
            f"your design v{failed} could not be applied ({why}); you are back on the previous design "
            f"(v{saved.version}){trouble}"
        )

    def _tell_self(self, text: str) -> None:
        me = self.env.get("self")
        if me is not None and me.ctx is not None and "self.changed" in self.streams:
            me.emit("changed", "event", {"text": text})  # type: ignore[attr-defined]

    async def replan(self) -> list[str]:
        """Bring the composition in line with the operator's config and the genome. Runs between wakes only, so
        one wake always sees one fixed set of tools and streams. Returns notes (also told to the mind)."""
        notes = list(self._pending_notes)
        self._pending_notes.clear()
        if refused := self._reload_config():
            notes.append(refused)
        if self.genome.version != self._applied_genome.version:
            self._retry_unavailable()  # a new design may bring a member's partner (xirang its identity)
        more, ok = await self._replug()
        notes += more
        if not ok and (back := self._revert_genome(more[-1] if more else "refused")):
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
        return notes

    async def _replug(self) -> tuple[list[str], bool]:
        """Diff the whole composition (the kernel and pre-built members excepted) against the plan; a member
        whose functor or arguments changed (the codec, a model, a route table) is replaced. (notes, ok): ok is
        False when a wanted change was refused or failed — and then nothing of the mind has changed: the applied
        table, the members and their bindings are as they were."""
        try:
            table = {n: a for n, a in self._plan().items() if n not in self._unavailable}
            binds = self.binds
        except ValueError as exc:  # a malformed instance or bind table (of the config or a genome's instance)
            return [f"the composition could not be planned: {exc}"], False
        current = {m.name: m for m in self.composition.modules}
        fixed = {self.kernel.name, *(m.name for m in self._extra)}
        add = [n for n in table if n not in current or self._applied.get(n) != _key(table[n])]
        remove = [n for n in current if n not in fixed and (n not in table or n in add)]
        if not add and not remove:
            return [], True
        plan = (tuple((n, _key(a)) for n, a in table.items()), self._config_mtime, self.genome.version)
        if plan == self._failed_plan:
            return [], True  # already tried and refused; wait for the next change
        notes: list[str] = []
        added: list[Module] = []
        try:
            Composite.check(self._static_plan(table), binds)  # from the functors' types, before building
            added, missing, applied = self._instantiate({n: table[n] for n in add})
            for name in missing:
                self._unavailable.add(name)
                if name not in self._silent_missing:
                    kind = self.catalog.get(table[name].functor).kind
                    notes.append(f"{self._what(name, kind)} is not available in this run")
            keep = [m for m in self.composition.modules if m.name not in remove]
            new = Composite([*keep, *added], binds=binds)
        except (CompositionError, ValueError, KeyError) as exc:
            self._failed_plan = plan
            self._restore_bindings()
            log.error("%s: composition change refused: %s", self.name, exc)
            self.journal.event("replan_failed", add=add, remove=remove, error=str(exc))
            change = f"add {add or '-'}, remove {remove or '-'}"
            return [*notes, f"the environment change ({change}) was refused: {exc}"], False
        started: list[Module] = []  # every module whose start was attempted (a failing start may have half-started)
        try:
            for m in new.modules:  # dependency order
                if any(m is a for a in added):
                    started.append(m)
                    await m.start(self._make_ctx(m))
        except BaseException as exc:
            for m in reversed(started):
                with contextlib.suppress(Exception):
                    await m.stop()
            self._restore_bindings()
            if not isinstance(exc, Exception):
                raise  # cancelled (the mind is stopping): cleaned up, now let it through
            self._failed_plan = plan
            log.exception("%s: an added member failed to start", self.name)
            self.journal.event("replan_failed", add=add, remove=remove, error=str(exc))
            return [*notes, f"attaching {', '.join(m.name for m in added)} failed: {exc}"], False
        for m in reversed(self.composition.modules):
            if m.name in remove:
                with contextlib.suppress(Exception):
                    await m.stop()
        self.composition = new
        merged = {**self._applied, **applied}
        self._applied = {m.name: k for m in new.modules if (k := merged.get(m.name))}
        self.streams = self.env.streams()
        self.gate.streams = self.streams
        lost = self.inbox.set_streams(self.streams)
        self.journal.event("replan", added=[m.name for m in started], removed=remove, lost=lost)
        for m in started:
            if isinstance(m, Env):
                notes.append(f"environment {m.name} attached" + (f": {m.instructions()}" if m.instructions() else ""))
            else:
                notes.append(f"the {m.kind} is now {table[m.name].functor}")
        replaced = {m.name for m in started}
        for name in remove:
            if name in replaced:
                continue
            what = self._what(name, current[name].kind)
            notes.append(f"{what} detached" + (f" ({lost} buffered perceptions dropped)" if lost else ""))
        return notes, True

    async def stop(self) -> None:
        self._stopping = True
        for t in (self._task, self._deferred):
            if t:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
        await self.composition.stop()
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
                await self.replan()  # a wake boundary: environment and genome changes apply here
            except Exception:  # noqa: BLE001
                log.exception("%s: replan failed", self.name)
            batch = self.inbox.drain(new_id("w"))
            if not batch.perceptions:
                continue
            try:
                await self.wake(batch)
            except Exception:  # noqa: BLE001 - the loop must survive anything a wake does
                log.exception("%s: wake %s failed", self.name, batch.wake_id)

    def _is_owner_conversation(self, p: Perception) -> bool:
        spec = self.streams.get(f"{p.source}.{p.stream}")
        return spec is not None and spec.interactive and p.trust == Trust.OWNER

    def _owner_waiting(self) -> bool:
        """The owner said something on a conversation stream that has not reached an activation yet."""
        return self.inbox.has_trigger(self._is_owner_conversation)

    @property
    def session(self) -> Session | None:
        """The conversation session (kept by the organizer; None when there is none)."""
        return self.organizer.session

    def _interrupter(
        self, batch: WakeInput, outcome: WakeOutcome, delivered: list[tuple[int, WakeInput]]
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
            return UserTurn([self.organizer.interruption(more)])

        return interrupt

    async def wake(self, batch: WakeInput) -> Episode:
        """One activation for a drained batch; when it left the conversation too long, a flush activation follows
        on the same session (its own episode) before the context is reorganized."""
        ep, flush = await self._activate(batch)
        if flush:
            note = Perception(
                "context", "reorganize", "reorganize", {"text": FLUSH_TEXT}, trust=Trust.SYSTEM, ts=self.clock.now()
            )
            await self._activate(WakeInput(new_id("w"), [note]), flush=True)
        return ep

    async def _activate(self, batch: WakeInput, *, flush: bool = False) -> tuple[Episode, bool]:
        """One activation: the gate's accounting, the harness over the composition, what goes back to the inbox,
        the episode, the listeners. Returns the episode and whether a flush activation should follow."""
        self.busy = True
        self.current_batch = batch
        self._set_status("thinking")
        started = self.clock.now()
        if not flush:  # (a flush is the mind's own housekeeping: no rate limit applies)
            if any(p.trust == Trust.OWNER for p in batch.perceptions):
                self.gate.owner_limiter.consume({"owner"})  # owner conversations don't use up the shared bounds
            else:
                self.gate.limiter.consume({rate_key(p) for p in batch.perceptions})
        outcome = WakeOutcome()
        error: str | None = None
        failed_before_acting = False
        interruptions: list[tuple[int, WakeInput]] = []
        housekeeping = {id(p) for p in batch.perceptions} if flush else set()  # a flush's note is never requeued
        try:
            route = "interactive" if flush else self.harness.route(batch)
            outcome = await self.harness.wake(
                batch,
                out=outcome,
                route=route,
                interrupt=self._interrupter(batch, outcome, interruptions),
                should_yield=self._owner_waiting,
                flush=flush,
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
            ep = Episode(
                wake_id=batch.wake_id,
                started=started,
                ended=self.clock.now(),
                route=outcome.route,
                model=outcome.model,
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
                session=outcome.session,
                reorganized=outcome.reorganized,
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
        flush_next = outcome.flush_next and error is None and not self._stopping and not self.paused_reason
        return ep, flush_next
