"""The tool-calling loop of one wake.

Each step sends the organizer's segments plus the append-only transcript of this
wake to the backend, executes requested environment actions, and feeds results
back, until the model stops calling tools or the step limit is hit. Every call
is journaled; real calls are checked against and recorded in the budget ledger.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from mindform.budget import BudgetExceeded, Ledger
from mindform.env.base import ActionResult, from_wire, to_wire
from mindform.env.compose import Composite
from mindform.history import ActionRecord
from mindform.journal import Journal
from mindform.llm.base import (
    AssistantTurn,
    LLMBackend,
    LLMError,
    LLMParams,
    LLMRequest,
    Segment,
    ToolResult,
    ToolResultsTurn,
    ToolSpec,
    Turn,
    Usage,
)

log = logging.getLogger("mindform.harness")

Act = Callable[[str, dict[str, Any]], Awaitable[ActionResult]]
MAX_RESULT_CHARS = 8000


def tool_specs(env: Composite) -> list[ToolSpec]:
    """Tools in deterministic (sorted) order, so the cached prefix stays stable."""
    return [
        ToolSpec(name=to_wire(q), description=spec.description, input_schema=spec.params)
        for q, (_, spec) in env.actions().items()
    ]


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
    model: str = ""
    error: str | None = None
    budget_exceeded: bool = False


async def run_wake(
    *,
    backend: LLMBackend,
    segments: list[Segment],
    tools: list[ToolSpec],
    act: Act,
    params: LLMParams,
    journal: Journal,
    ledger: Ledger | None,
    wake_id: str,
    mind: str,
    max_steps: int = 12,
    on_step: Callable[[str, Any], None] | None = None,
    out: WakeOutcome | None = None,
) -> WakeOutcome:
    """Run one wake. Pass `out` to keep partial progress if this coroutine is cancelled or raises."""
    out = out if out is not None else WakeOutcome()
    out.model = backend.name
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
            journal.llm_call({"wake_id": wake_id, "step": step, "backend": backend.name, "error": out.error})
            break
        latency = time.monotonic() - t0
        out.steps = step + 1
        out.usage = out.usage + resp.usage
        out.first_usage = out.first_usage or resp.usage
        out.cost_usd += resp.cost_usd
        if backend.is_real and ledger is not None:
            ledger.record(mind=mind, backend=backend.name, model=resp.model, cost_usd=resp.cost_usd, tag=wake_id)
        journal.llm_call(
            {
                "wake_id": wake_id,
                "step": step,
                "backend": backend.name,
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
        out.turns.append(AssistantTurn(resp.text, resp.tool_calls, resp.raw_assistant, backend.name))
        if not resp.tool_calls:
            break
        results: list[ToolResult] = []
        truncated = resp.stop_reason in ("max_tokens", "refusal")
        for call in resp.tool_calls:
            qualified = from_wire(call.name)
            if truncated or "__invalid_json__" in call.args:
                why = (
                    "your output was cut off before this call was complete; nothing was executed — retry, shorter"
                    if truncated
                    else "the arguments were not valid JSON; nothing was executed — retry with valid arguments"
                )
                results.append(ToolResult(call.id, call.name, why, True))
                out.actions.append(ActionRecord(qualified, {}, why, True))
                continue
            if on_step:
                on_step("action", {"name": qualified, "args": call.args})
            try:
                res = await act(qualified, call.args)
            except Exception as exc:
                log.exception("action %s crashed", qualified)
                res = ActionResult(f"internal error in {qualified}: {exc}", is_error=True)
            content = res.content
            if len(content) > MAX_RESULT_CHARS:
                content = content[:MAX_RESULT_CHARS] + f"\n…(truncated, {len(res.content)} chars total)"
            results.append(ToolResult(call.id, call.name, content, res.is_error))
            out.actions.append(ActionRecord(qualified, call.args, content, res.is_error))
        out.turns.append(ToolResultsTurn(results))
    else:
        out.error = f"step limit ({max_steps}) reached"
    return out
