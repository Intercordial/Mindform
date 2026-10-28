"""Scripted LLM backend for deterministic, free tests.

A policy function receives the full LLMRequest (so tests can assert on the
context the organizer produced) and returns a FakeReply. Usage numbers are
approximate (4 chars per token) and simulate prefix caching against the
previous request: whatever the request shares with the previous one from the
start (system, first user message, turns) counts as read from the cache, the
rest as uncached input. So cache-related plumbing, including sessions, can be
exercised offline.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mindform.env.base import Tier
from mindform.llm.base import (
    LLM,
    AssistantTurn,
    EffortTurn,
    LLMRequest,
    LLMResponse,
    ToolCall,
    ToolResultsTurn,
    Usage,
    UserTurn,
    ordered,
)
from mindform.module import Module


@dataclass
class FakeReply:
    text: str = ""
    # (action, args): "env.action" or "env__action", each sent as one `call(code)` tool use of the meta codec;
    # with `wire=True` the names are sent as given (to script a model that calls a tool that does not exist)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    wire: bool = False
    thinking: str = ""  # the (summarized) thinking of this reply
    cost_usd: float = 0.0  # reported cost (never recorded in the ledger: the fake is not a real backend)
    delay_s: float = 0.0  # asyncio.sleep before replying (lets tests act while the "model" thinks)


Policy = Callable[[LLMRequest], FakeReply]
_STUB = re.compile(r"^([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)\(", re.M)


def _segment(s: Any) -> dict[str, Any]:
    return {"key": s.key, "tier": str(s.tier), "cache_ttl": s.cache_ttl, "text": s.content}


def render_neutral(req: LLMRequest) -> dict[str, Any]:
    """A provider-neutral rendering of the request (what the fake 'sends')."""
    segs = ordered(req.segments)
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
        elif isinstance(t, UserTurn):
            turns.append({"role": "user", "segments": [_segment(s) for s in t.segments]})
        elif isinstance(t, EffortTurn):
            turns.append({"role": "system", "effort": t.effort})
    return {
        "system": [_segment(s) for s in segs if s.tier == Tier.STABLE],
        "user": [_segment(s) for s in segs if s.tier != Tier.STABLE],
        "turns": turns,
        "anchor": req.anchor,
        "tools": [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in req.tools],
    }


def _flat(wire: dict[str, Any]) -> str:
    """The request as one string in send order, for the prefix-cache simulation."""
    return (
        "".join(s["text"] for s in wire["system"])
        + "".join(u["text"] for u in wire["user"])
        + "".join(json.dumps(t, ensure_ascii=False, sort_keys=True) for t in wire["turns"])
    )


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
        self._prev = ""

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        reply = self.policy(req)
        if reply.delay_s:
            await asyncio.sleep(reply.delay_s)
        calls = [ToolCall(id=f"call_{next(self._ids)}", name=n, args=a) for n, a in _encode(reply)]
        wire = render_neutral(req)
        flat = _flat(wire)
        common = 0
        for a, b in zip(flat, self._prev, strict=False):
            if a != b:
                break
            common += 1
        self._prev = flat
        usage = Usage(
            input_tokens=(len(flat) - common) // 4,
            output_tokens=(len(reply.text) + len(reply.thinking) + 40 * len(calls)) // 4,
            cache_read_tokens=common // 4,
        )
        return LLMResponse(
            text=reply.text,
            tool_calls=calls,
            stop_reason="tool_use" if calls else "end_turn",
            usage=usage,
            cost_usd=reply.cost_usd,
            model=self.model,
            raw_assistant=None,
            thinking=reply.thinking,
            wire_request=wire,
            wire_response={
                "text": reply.text,
                "thinking": reply.thinking,
                "calls": [{"id": c.id, "name": c.name, "args": c.args} for c in calls],
            },
        )


class ScriptedBackend(FakeBackend):
    """Replies from a fixed list, then ends turns with no tool calls."""

    def __init__(self, replies: list[FakeReply], name: str = "fake") -> None:
        it = iter(replies)
        super().__init__(lambda req: next(it, FakeReply()), name=name)


def offered(req: LLMRequest) -> set[str]:
    """The actions a request offers, as `env__action` names: read from the meta codec's stubs segment (the tool
    array itself is only `call`). For scripted policies that act only when an action is there."""
    seg = next((s for s in req.segments if s.key == "actions"), None)
    return set() if seg is None else {f"{e}__{a}" for e, a in _STUB.findall(seg.content)}


def _encode(reply: FakeReply) -> list[tuple[str, dict[str, Any]]]:
    """The scripted calls as the meta codec's tool uses: one `call(code)` per scripted call (so each is checked and
    run on its own, as separate tool uses of a real model would be)."""
    if reply.wire:
        return list(reply.calls)
    from mindform.codec import META_TOOL, Call, MetaCodec  # here: the codec imports the module system

    out = []
    for name, args in reply.calls:
        if name == META_TOOL:
            out.append((name, args))
            continue
        qualified = name.replace("__", ".", 1) if "." not in name else name
        out.append((META_TOOL, {"code": MetaCodec().encode([Call(qualified, dict(args))])}))
    return out
