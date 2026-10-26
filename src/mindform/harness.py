"""The tool-calling loop of one wake.

Each step sends the organizer's segments plus the append-only transcript of this
wake to the backend, executes requested environment actions, and feeds results
back, until the model stops calling tools or the step limit is hit. Every call
is journaled; real calls are checked against and recorded in the budget ledger.

A codec (see codec.py) decodes each provider tool call into one or more action
calls. All calls of a tool use are type-checked against their action schemas
before any of them runs; they then run in order, and the first failure stops
the rest. Each provider tool use gets exactly one tool result.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mindform.budget import BudgetExceeded, Ledger
from mindform.codec import Call, Codec, CodecError, NativeCodec, Outcome, apply_codec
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
)
from mindform.llm.router import Router
from mindform.module import Interface, Module, Requirement
from mindform.organizer import Organizer, WakeInput
from mindform.perception import Modality, Trust
from mindform.schema_check import validate

if TYPE_CHECKING:
    from mindform.kernel import KernelEvents, KernelServices

log = logging.getLogger("mindform.harness")

Act = Callable[[str, dict[str, Any]], Awaitable[ActionResult]]
MAX_RESULT_CHARS = 8000
HARNESS = Interface("harness", 1)


def tool_specs(env: Composite) -> list[ToolSpec]:
    """Native tools in deterministic (sorted) order, so the cached prefix stays stable."""
    return NativeCodec().tools(env)


@dataclass
class WakeOutcome:
    turns: list[Turn] = field(default_factory=list)
    actions: list[ActionRecord] = field(default_factory=list)
    thoughts: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    first_usage: Usage | None = None
    cost_usd: float = 0.0
    steps: int = 0
    model: str = ""  # the backend's label
    route: str = ""
    error: str | None = None
    budget_exceeded: bool = False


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
    max_steps: int = 12,
    on_step: Callable[[str, Any], None] | None = None,
    out: WakeOutcome | None = None,
    codec: Codec | None = None,
    env: Composite | None = None,
) -> WakeOutcome:
    """Run one wake. Pass `out` to keep partial progress if this coroutine is cancelled or raises.

    With `env`, `tools` default to `codec.tools(env)`, `act` to `env.act`, and calls are type-checked against the
    env's action schemas. Without it (native only), the schemas come from `tools`. `codec` defaults to native."""
    out = out if out is not None else WakeOutcome()
    out.model = backend.label
    codec = codec if codec is not None else NativeCodec()
    if env is not None:
        tools = tools if tools is not None else codec.tools(env)
        act = act if act is not None else env.act
        schemas = {q: spec.params for q, (_, spec) in env.actions().items()}
    elif codec.encoding == "native":
        schemas = {from_wire(t.name): t.input_schema for t in tools or []}
    else:
        raise ValueError(f"the {codec.encoding} codec needs `env` (the action signatures)")
    if tools is None:
        raise ValueError("run_wake needs `tools` or `env`")
    for step in range(max_steps):
        req = LLMRequest(segments=segments, turns=list(out.turns), tools=tools, params=params)
        if backend.is_real and ledger is not None:
            try:
                ledger.check()
            except BudgetExceeded as exc:
                out.error = f"budget: {exc}"
                out.budget_exceeded = True
                break
        t0 = time.monotonic()
        try:
            resp = await backend.complete(req)
        except Exception as exc:  # noqa: BLE001 - provider failures end the wake, never the mind
            kind = "LLM error" if isinstance(exc, LLMError) else f"backend failure ({type(exc).__name__})"
            out.error = f"{kind}: {exc}"
            journal.llm_call({"wake_id": wake_id, "step": step, "backend": backend.label, "error": out.error})
            break
        latency = time.monotonic() - t0
        out.steps = step + 1
        out.usage = out.usage + resp.usage
        out.first_usage = out.first_usage or resp.usage
        out.cost_usd += resp.cost_usd
        if backend.is_real and ledger is not None:
            ledger.record(mind=mind, backend=backend.label, model=resp.model, cost_usd=resp.cost_usd, tag=wake_id)
        journal.llm_call(
            {
                "wake_id": wake_id,
                "step": step,
                "backend": backend.label,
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
        if resp.thinking:
            out.thinking.append(resp.thinking)
        if resp.text.strip():
            out.thoughts.append(resp.text.strip())
            if on_step:
                on_step("thought", resp.text.strip())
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
    else:
        out.error = f"step limit ({max_steps}) reached"
    return out


def _label(call: ToolCall) -> str:
    """The record name of a provider tool call that could not be decoded ("env.action" for native tools)."""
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

    def __init__(self, name: str | None = None) -> None:
        super().__init__(name)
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

    async def wake(self, batch: WakeInput, out: WakeOutcome | None = None) -> WakeOutcome:
        """Run one wake over the composition as it is now. Pass `out` to keep partial progress if this coroutine
        is cancelled or raises; its route and model are set before anything can fail."""
        out = out if out is not None else WakeOutcome()
        k = self.kernel
        out.route = route = self.route(batch)
        backend = self.router.pick(route)
        out.model = backend.label
        segments = apply_codec(self.organizer.organize(batch), self.env, self.codec)
        k.journal.event(
            "wake_start",
            wake_id=batch.wake_id,
            route=route,
            backend=backend.label,
            perceptions=[p.id for p in batch.perceptions],
        )

        events = self.events

        def on_step(kind: str, data: Any) -> None:
            events.events.publish({"type": kind, "mind": k.mind, "data": data})

        return await run_wake(
            backend=backend,
            segments=segments,
            codec=self.codec,
            env=self.env,
            params=k.params(self.params_route(batch, route)),
            journal=k.journal,
            ledger=k.ledger,
            wake_id=batch.wake_id,
            mind=k.mind,
            max_steps=int(k.setting("llm.max_steps", 12)),
            on_step=on_step,
            out=out,
        )
