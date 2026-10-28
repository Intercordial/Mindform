"""The tool-calling loop of one activation (a wake).

Each step sends the organizer's segments plus the append-only transcript to the
backend, executes requested module actions, and feeds results back, until the
model stops calling tools or a guard stops the activation (its own cost cap,
repetition, consecutive failures, the global budget, yielding to a more urgent
activation, or an operator's step limit). Every call is journaled; real calls
are checked against and recorded in the budget ledger.

In a session (the interactive route), the transcript continues across
activations: `prefix` holds the session's earlier turns, `first` this
activation's opening turns ([EffortTurn,] UserTurn), and `anchor` asks for
session caching (a 1h anchor before this activation and a 1h moving breakpoint).
Between steps, `interrupt` may deliver new perceptions as a UserTurn that
follows the step's tool results.

The model's thinking (a provider summary where the raw chain of thought is not
available) is its inner monologue; plain text without a tool call is only
logged.

A codec (see codec.py) decodes each provider tool call into one or more action
calls. All calls of a tool use are type-checked against their action schemas
before any of them runs; they then run in order, and the first failure stops
the rest. Each provider tool use gets exactly one tool result.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mindform.budget import BudgetExceeded, Ledger
from mindform.codec import Call, Codec, CodecError, MetaCodec, Outcome, apply_codec
from mindform.env.base import WIRE_SEP, ActionResult, from_wire
from mindform.env.compose import EMPTY, Composite
from mindform.history import ActionRecord
from mindform.journal import Journal
from mindform.llm.base import (
    AssistantTurn,
    LLMBackend,
    LLMError,
    LLMParams,
    LLMRequest,
    Segment,
    ToolCall,
    ToolResult,
    ToolResultsTurn,
    ToolSpec,
    Turn,
    Usage,
    UserTurn,
)
from mindform.llm.router import Router
from mindform.module import Interface, Module, Requirement
from mindform.organizer import Organizer, Policy, WakeInput
from mindform.perception import Modality, Trust
from mindform.schema_check import validate
from mindform.session import Session

if TYPE_CHECKING:
    from mindform.kernel import KernelEvents, KernelServices

log = logging.getLogger("mindform.harness")

Act = Callable[[str, dict[str, Any]], Awaitable[ActionResult]]
Interrupt = Callable[[], Awaitable[UserTurn | None]]
MAX_RESULT_CHARS = 8000
HARNESS = Interface("harness", 1)
# cost cap of one activation per (parameter) route, unless llm.activation_budget_usd.<route> says otherwise
ACTIVATION_BUDGET_USD = {"interactive": 1.0, "voice": 0.5, "background": 0.5}
REPEAT_STEPS = 3  # the same calls with the same results this many steps in a row end the activation
FAILED_STEPS = 6  # this many steps in a row in which every tool result is an error end it too


def tool_specs(env: Composite) -> list[ToolSpec]:
    """The tool array of a mind: the meta codec's one constant tool."""
    return MetaCodec().tools(env)


@dataclass
class WakeOutcome:
    turns: list[Turn] = field(default_factory=list)  # this activation's turns (`first` included)
    actions: list[ActionRecord] = field(default_factory=list)
    thoughts: list[str] = field(default_factory=list)  # the model's thinking, one entry per step that had any
    texts: list[str] = field(default_factory=list)  # plain text (logged only; delivered to no one)
    usage: Usage = field(default_factory=Usage)
    first_usage: Usage | None = None
    last_usage: Usage | None = None
    cost_usd: float = 0.0
    steps: int = 0
    model: str = ""  # the backend's label
    route: str = ""
    error: str | None = None
    budget_exceeded: bool = False
    yielded: bool = False  # stopped after a step to let a more urgent activation run
    interrupts: int = 0  # how many times new perceptions were delivered between steps
    session: str | None = None  # the conversation session this activation ran in
    reorganized: str | None = None  # why this activation started a new session (None: continued, or no session)
    flush_next: bool = False  # the session grew too long: a flush activation should follow


async def run_wake(
    *,
    backend: LLMBackend,
    segments: list[Segment],
    tools: list[ToolSpec] | None = None,
    act: Act | None = None,
    params: LLMParams,
    journal: Journal,
    ledger: Ledger | None,
    wake_id: str,
    mind: str,
    max_steps: int | None = None,
    budget_usd: float | None = None,
    interrupt: Interrupt | None = None,
    should_yield: Callable[[], bool] | None = None,
    prefix: list[Turn] | None = None,
    first: list[Turn] | None = None,
    anchor: bool = False,
    session: str | None = None,
    on_step: Callable[[str, Any], None] | None = None,
    out: WakeOutcome | None = None,
    codec: Codec | None = None,
    env: Composite | None = None,
) -> WakeOutcome:
    """Run one activation. Pass `out` to keep partial progress if this coroutine is cancelled or raises.

    With `env`, `tools` default to `codec.tools(env)`, `act` to `env.act`, and calls are type-checked against the
    env's action schemas. Without it, `tools` and `act` must be given and calls are not type-checked here.
    `codec` defaults to meta.

    Ends when the model stops calling tools, or (checked in this order) on the global budget, this activation's
    `budget_usd` (before every call after the first), the repetition and consecutive-failure guards, when
    `should_yield()` is true after a step, or after `max_steps` steps (no limit when None). `interrupt` is awaited
    after each step's tools, before the next call; a UserTurn it returns follows the step's tool results.
    `prefix`, `first` and `anchor` continue a session (`session` is its id, for the journal)."""
    out = out if out is not None else WakeOutcome()
    out.model = backend.label
    prefix = list(prefix or [])
    out.turns.extend(first or [])
    codec = codec if codec is not None else MetaCodec()
    if env is not None:
        tools = tools if tools is not None else codec.tools(env)
        act = act if act is not None else env.act
        schemas = {q: spec.params for q, (_, spec) in env.actions().items()}
    else:  # no environment (a backend-level run): calls are not type-checked here, `act` reports unknown ones
        schemas = {}
    if tools is None:
        raise ValueError("run_wake needs `tools` or `env`")

    def over_budget(step: int) -> bool:
        """The global budget, then this activation's cap (before every call after the first)."""
        if backend.is_real and ledger is not None:
            try:
                ledger.check()
            except BudgetExceeded as exc:
                out.error, out.budget_exceeded = f"budget: {exc}", True
                return True
        if step > 0 and budget_usd is not None and out.cost_usd >= budget_usd:
            out.error = f"activation budget (${budget_usd:g}) reached"
            return True
        return False

    def over_steps(step: int) -> bool:
        if max_steps is not None and step >= max_steps:
            out.error = f"step limit ({max_steps}) reached"
            return True
        return False

    signatures: list[tuple[Any, ...]] = []
    failed_steps = 0
    step = 0
    if over_budget(step) or over_steps(step):
        return out
    while True:
        req = LLMRequest(
            segments=segments,
            turns=prefix + out.turns,
            tools=tools,
            params=params,
            anchor=len(prefix) if anchor else None,
            moving_ttl="1h" if anchor else "5m",
        )
        t0 = time.monotonic()
        try:
            resp = await backend.complete(req)
        except Exception as exc:  # noqa: BLE001 - provider failures end the wake, never the mind
            kind = "LLM error" if isinstance(exc, LLMError) else f"backend failure ({type(exc).__name__})"
            out.error = f"{kind}: {exc}"
            journal.llm_call(
                {"wake_id": wake_id, "step": step, "backend": backend.label, "session": session, "error": out.error}
            )
            break
        latency = time.monotonic() - t0
        out.steps = step + 1
        out.usage = out.usage + resp.usage
        out.first_usage = out.first_usage or resp.usage
        out.last_usage = resp.usage
        out.cost_usd += resp.cost_usd
        if backend.is_real and ledger is not None:
            ledger.record(mind=mind, backend=backend.label, model=resp.model, cost_usd=resp.cost_usd, tag=wake_id)
        journal.llm_call(
            {
                "wake_id": wake_id,
                "step": step,
                "backend": backend.label,
                "session": session,
                "anchor": req.anchor,
                "model": resp.model,
                "segments": [
                    {"tier": str(s.tier), "key": s.key, "cache_ttl": s.cache_ttl, "content": s.content}
                    for s in segments
                ],
                "tools": [t.name for t in tools],
                "request": resp.wire_request,
                "response": resp.wire_response,
                "stop_reason": resp.stop_reason,
                "usage": resp.usage.to_json(),
                "cache_hit_rate": round(resp.usage.cache_hit_rate, 4),
                "cost_usd": resp.cost_usd,
                "latency_s": round(latency, 3),
            }
        )
        if thought := resp.thinking.strip():
            out.thoughts.append(thought)
            if on_step:
                on_step("thought", thought)
        if text := resp.text.strip():
            out.texts.append(text)
            if on_step:
                on_step("text", text)
        out.turns.append(AssistantTurn(resp.text, resp.tool_calls, resp.raw_assistant, backend.label))
        if not resp.tool_calls:
            break
        results: list[ToolResult] = []
        truncated = resp.stop_reason in ("max_tokens", "refusal")
        for call in resp.tool_calls:
            if truncated or "__invalid_json__" in call.args:
                why = (
                    "your output was cut off before this call was complete; nothing was executed — retry, shorter"
                    if truncated
                    else "the arguments were not valid JSON; nothing was executed — retry with valid arguments"
                )
                results.append(ToolResult(call.id, call.name, why, True))
                out.actions.append(ActionRecord(_label(call), {}, why, True))
                continue
            decoded = codec.decode(call, env)
            if isinstance(decoded, CodecError):
                results.append(ToolResult(call.id, call.name, decoded.message, True))
                out.actions.append(ActionRecord(_label(call), dict(call.args), decoded.message, True))
                continue
            content, is_error = await _run_calls(decoded, codec, schemas, act, on_step, out)
            results.append(ToolResult(call.id, call.name, content, is_error))
        out.turns.append(ToolResultsTurn(results))
        step += 1

        # the guards, in the order of [H-5]; each one ends the activation before the next model call
        if over_budget(step):
            break
        signatures.append(_signature(resp.tool_calls, results))
        if len(signatures) >= REPEAT_STEPS and len(set(signatures[-REPEAT_STEPS:])) == 1:
            out.error = "stopped: the same actions with the same results three times in a row"
            break
        failed_steps = failed_steps + 1 if all(r.is_error for r in results) else 0
        if failed_steps >= FAILED_STEPS:
            out.error = "stopped: six steps in a row failed"
            break
        if should_yield is not None and should_yield():
            out.yielded = True
            break
        if over_steps(step):
            break
        # the model will be called again: new perceptions join now (never taken from the inbox for nothing)
        if interrupt is not None and (turn := await interrupt()) is not None:
            out.turns.append(turn)
            out.interrupts += 1
    return out


def _signature(calls: list[ToolCall], results: list[ToolResult]) -> tuple[Any, ...]:
    """What a step did: its calls (name, canonical arguments) with their results, in a stable order."""
    by_id = {r.call_id: (r.content, r.is_error) for r in results}
    return tuple(
        sorted(
            (c.name, json.dumps(c.args, sort_keys=True, ensure_ascii=False), *by_id.get(c.id, ("", False)))
            for c in calls
        )
    )


def _label(call: ToolCall) -> str:
    """The record name of a provider tool call that could not be decoded ("module.action" for native tools)."""
    return from_wire(call.name) if WIRE_SEP in call.name else call.name


async def _run_calls(
    calls: list[Call],
    codec: Codec,
    schemas: dict[str, dict[str, Any]],
    act: Act | None,
    on_step: Callable[[str, Any], None] | None,
    out: WakeOutcome,
) -> tuple[str, bool]:
    """Type-check every call, then run them in order until the first failure. Returns (tool result, is_error)."""
    problems: list[tuple[int, str]] = []
    for i, c in enumerate(calls, 1):
        schema = schemas.get(c.name)  # unknown actions are reported by `act`
        errors = validate(schema, c.args) if schema is not None else []
        if errors:
            msg = f"invalid arguments for {c.name}: " + "; ".join(errors)
            problems.append((i, msg))
            out.actions.append(ActionRecord(c.name, c.args, msg, True))
    if problems:
        return codec.render_rejected(calls, problems), True
    if act is None:
        raise ValueError("run_wake needs `act` or `env` to execute actions")
    outcomes: list[Outcome] = []
    failed = False
    for c in calls:
        if failed:
            outcomes.append(Outcome(c, None))
            continue
        if on_step:
            on_step("action", {"name": c.name, "args": c.args})
        try:
            res = await act(c.name, c.args)
        except Exception as exc:
            log.exception("action %s crashed", c.name)
            res = ActionResult(f"internal error in {c.name}: {exc}", is_error=True)
        content = res.content
        if len(content) > MAX_RESULT_CHARS:
            content = content[:MAX_RESULT_CHARS] + f"\n…(truncated, {len(res.content)} chars total)"
        outcomes.append(Outcome(c, content, res.is_error))
        out.actions.append(ActionRecord(c.name, c.args, content, res.is_error))
        failed = res.is_error
    return codec.render_results(outcomes), failed


# ---- the harness as a member of the mind -------------------------------------------------------------


class Harness(Module):
    """One wake over the mind's members: picks the route and backend, organizes the context, applies the codec and
    runs the tool loop. A module of kind "harness" over the kernel's services and events, the organizer, codec,
    router and all environments."""

    kind = "harness"
    name = "harness"
    provides = (HARNESS,)
    requires = (
        Requirement("kernel.services", 1),
        Requirement("kernel.events", 1),
        Requirement("organizer", 1),
        Requirement("codec", 1),
        Requirement("router", 1),
        Requirement("env", 1, many=True),
    )

    def __init__(
        self, name: str | None = None, *, budgets: dict[str, float] | None = None, max_steps: int | None = None
    ) -> None:
        """`budgets` (route -> cost cap of one activation) and `max_steps` are what a definition set (R2: only
        lower than the operator's, within its bounds); unset, the operator's settings apply."""
        super().__init__(name)
        self.budgets = dict(budgets or {})
        self.max_steps = max_steps
        self.kernel: KernelServices = None  # type: ignore[assignment]  # bound when the composition is formed
        self.events: KernelEvents = None  # type: ignore[assignment]
        self.organizer: Organizer = None  # type: ignore[assignment]
        self.codec: Codec = None  # type: ignore[assignment]
        self.router: Router = None  # type: ignore[assignment]
        self.env: Composite = EMPTY

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        super().bind(name, provider)
        if name == "env":
            self.env = Composite.view(provider if isinstance(provider, list) else [])
        elif name == "kernel.services":
            self.kernel = provider  # type: ignore[assignment]
        elif name == "kernel.events":
            self.events = provider  # type: ignore[assignment]
        else:
            setattr(self, name, provider)

    def route(self, batch: WakeInput) -> str:
        streams = self.env.streams()
        for p in batch.perceptions:
            spec = streams.get(f"{p.source}.{p.stream}")
            if spec is not None and spec.interactive and p.trust == Trust.OWNER:
                return "interactive"
        return "background"

    def params_route(self, batch: WakeInput, route: str) -> str:
        """Spoken conversation may use its own parameters (e.g. lower effort for latency), same backend."""
        if route == "interactive" and self.kernel.setting("llm.params.voice"):
            if any(p.modality == Modality.AUDIO and p.trust == Trust.OWNER for p in batch.perceptions):
                return "voice"
        return route

    def activation_budget(self, route: str) -> float | None:
        """The cost cap of one activation on this (parameter) route."""
        if route in self.budgets:
            return float(self.budgets[route])  # the definition's (always > 0: its bounds)
        value = self.kernel.setting(f"llm.activation_budget_usd.{route}", ACTIVATION_BUDGET_USD.get(route))
        return float(value) if value else None  # 0 (like an absent llm.max_steps) means no cap

    async def wake(
        self,
        batch: WakeInput,
        out: WakeOutcome | None = None,
        *,
        route: str | None = None,
        interrupt: Interrupt | None = None,
        should_yield: Callable[[], bool] | None = None,
        flush: bool = False,
    ) -> WakeOutcome:
        """Run one activation over the composition as it is now. Pass `out` to keep partial progress if this
        coroutine is cancelled or raises; its route and model are set before anything can fail.

        On the interactive route the activation runs in the organizer's conversation session (when the policy
        has sessions on) and `interrupt` may deliver the owner's new words between steps; on the background
        route `should_yield` may end it after a step. A flush continues the current session regardless of its
        size, as the mind's housekeeping before a reorganization (docs/design/R1.md sections 3-5)."""
        out = out if out is not None else WakeOutcome()
        k = self.kernel
        out.route = route = route or self.route(batch)
        backend = self.router.pick(route)
        out.model = backend.label
        policy = self.organizer.policy()
        segments = apply_codec(self.organizer.organize(batch, policy, count=True), self.env, self.codec)
        tools = self.codec.tools(self.env)
        params_route = self.params_route(batch, route)
        run: dict[str, Any] = {"segments": segments, "params": k.params(params_route)}
        session: Session | None = None
        if route == "interactive":
            run["interrupt"] = interrupt
            if policy.session.enabled:
                session, out.reorganized, more = self.organizer.begin_activation(
                    segments,
                    policy,
                    backend=backend.label,
                    encoding=self.codec.encoding,
                    tools=tools,
                    params=run["params"],
                    now=k.clock.now(),
                    flush=flush,
                )
                run.update(more)
                out.session = session.id
            else:
                self.organizer.end_session()
        else:
            run["should_yield"] = should_yield
        k.journal.event(
            "wake_start",
            wake_id=batch.wake_id,
            route=route,
            backend=backend.label,
            perceptions=[p.id for p in batch.perceptions],
            session=out.session,
            reorganized=out.reorganized,
        )

        events = self.events

        def on_step(kind: str, data: Any) -> None:
            events.events.publish({"type": kind, "mind": k.mind, "data": data})

        # optional: by default activations end on their own or by guards; a definition may set a tighter limit
        max_steps = self.max_steps if self.max_steps is not None else k.setting("llm.max_steps")
        try:
            await run_wake(
                backend=backend,
                tools=tools,
                codec=self.codec,
                env=self.env,
                journal=k.journal,
                ledger=k.ledger,
                wake_id=batch.wake_id,
                mind=k.mind,
                max_steps=int(max_steps) if max_steps else None,
                budget_usd=self.activation_budget(params_route),
                session=out.session,
                on_step=on_step,
                out=out,
                **run,
            )
        except BaseException as exc:
            if session is not None:  # the next conversation starts a new session
                session.ended_early = f"{type(exc).__name__}: {exc}" if isinstance(exc, Exception) else "stopped"
            raise
        if session is not None:
            self._settle(session, out, policy, k.clock.now(), flush)
        return out

    @staticmethod
    def _settle(session: Session, out: WakeOutcome, policy: Policy, now: float, flush: bool) -> None:
        """After an activation: append its turns to the session (or mark it for reorganization when the activation
        ended early) and say whether a flush should follow (the session grew past its size)."""
        if out.error:
            session.ended_early = out.error
            return
        session.turns.extend(out.turns)
        if session.activations == 0 and out.first_usage is not None:
            session.base_tokens = out.first_usage.total_input
        session.activations += 1
        session.last_active = now
        if out.last_usage is not None:
            session.last_input_tokens = out.last_usage.total_input
        out.flush_next = not flush and policy.session.flush and session.oversized(policy.session)
