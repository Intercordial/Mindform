"""Scripted LLM backend for deterministic, free tests.

A policy function receives the full LLMRequest (so tests can assert on the
context the organizer produced) and returns a FakeReply. Usage numbers are
approximate (4 chars per token) and simulate prefix caching against the
previous request, so cache-related plumbing can be exercised offline.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mindform.llm.base import (
    LLM,
    AssistantTurn,
    LLMRequest,
    LLMResponse,
    Tier,
    ToolCall,
    ToolResultsTurn,
    Usage,
    ordered,
)
from mindform.module import Module


@dataclass
class FakeReply:
    text: str = ""
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)  # (wire name, args)


Policy = Callable[[LLMRequest], FakeReply]


def render_neutral(req: LLMRequest) -> dict[str, Any]:
    """A provider-neutral rendering of the request (what the fake 'sends')."""
    segs = ordered(req.segments)
    system = [
        {"key": s.key, "tier": str(s.tier), "cache_ttl": s.cache_ttl, "text": s.content}
        for s in segs
        if s.tier == Tier.STABLE
    ]
    user = [
        {"key": s.key, "tier": str(s.tier), "cache_ttl": s.cache_ttl, "text": s.content}
        for s in segs
        if s.tier != Tier.STABLE
    ]
    turns: list[dict[str, Any]] = []
    for t in req.turns:
        if isinstance(t, AssistantTurn):
            turns.append(
                {
                    "role": "assistant",
                    "text": t.text,
                    "tool_calls": [{"id": c.id, "name": c.name, "args": c.args} for c in t.tool_calls],
                }
            )
        elif isinstance(t, ToolResultsTurn):
            turns.append(
                {
                    "role": "tool",
                    "results": [{"id": r.call_id, "content": r.content, "is_error": r.is_error} for r in t.results],
                }
            )
    return {
        "system": system,
        "user": user,
        "turns": turns,
        "tools": [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in req.tools],
    }


class FakeBackend(Module):
    kind = "llm"
    name = "fake"
    provides = (LLM,)
    is_real = False

    def __init__(self, policy: Policy | None = None, name: str = "fake") -> None:
        super().__init__(name)
        self.policy = policy or (lambda req: FakeReply())
        self.label = name
        self.model = name
        self.requests: list[LLMRequest] = []
        self._ids = itertools.count(1)
        self._prev_prefix = ""

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        reply = self.policy(req)
        calls = [ToolCall(id=f"call_{next(self._ids)}", name=n, args=a) for n, a in reply.calls]
        wire = render_neutral(req)
        prefix = "".join(s["text"] for s in wire["system"]) + "".join(
            u["text"] for u in wire["user"] if u["tier"] == "semi"
        )
        common = 0
        for a, b in zip(prefix, self._prev_prefix, strict=False):
            if a != b:
                break
            common += 1
        self._prev_prefix = prefix
        total_chars = len(prefix) + sum(len(u["text"]) for u in wire["user"] if u["tier"] != "semi")
        usage = Usage(
            input_tokens=max(0, total_chars - common) // 4,
            output_tokens=(len(reply.text) + 40 * len(calls)) // 4,
            cache_read_tokens=common // 4,
        )
        return LLMResponse(
            text=reply.text,
            tool_calls=calls,
            stop_reason="tool_use" if calls else "end_turn",
            usage=usage,
            cost_usd=0.0,
            model=self.model,
            raw_assistant=None,
            wire_request=wire,
            wire_response={"text": reply.text, "calls": [{"id": c.id, "name": c.name, "args": c.args} for c in calls]},
        )


class ScriptedBackend(FakeBackend):
    """Replies from a fixed list, then ends turns with no tool calls."""

    def __init__(self, replies: list[FakeReply], name: str = "fake") -> None:
        it = iter(replies)
        super().__init__(lambda req: next(it, FakeReply()), name=name)
