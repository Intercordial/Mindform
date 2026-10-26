"""Provider-neutral LLM request/response types and the backend interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from mindform.module import Interface


class Tier(StrEnum):
    STABLE = "stable"
    SEMI = "semi"
    DYNAMIC = "dynamic"


TIER_ORDER = {Tier.STABLE: 0, Tier.SEMI: 1, Tier.DYNAMIC: 2}


@dataclass(frozen=True)
class Segment:
    """One piece of synthesized context.

    cache_ttl: if set ("5m" or "1h"), a cache breakpoint is placed right after
    this segment. Stable and semi segments render into the system prompt,
    dynamic ones into the first user message.
    images: optional list of {"media_type": ..., "data": <base64>} for vision.
    """

    tier: Tier
    key: str
    content: str
    cache_ttl: str | None = None
    images: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class ToolSpec:
    name: str  # wire name, e.g. "time__set_alarm"
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str  # wire name
    args: dict[str, Any]


@dataclass
class AssistantTurn:
    text: str
    tool_calls: list[ToolCall]
    raw: Any = None  # provider-specific content to replay verbatim (thinking blocks, etc.)
    provider: str = ""  # backend name that produced `raw`


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass
class ToolResultsTurn:
    results: list[ToolResult]


Turn = AssistantTurn | ToolResultsTurn


@dataclass
class LLMParams:
    max_tokens: int = 16000
    effort: str | None = None  # "low" | "medium" | "high" | ... (provider maps or ignores)
    thinking_display: str | None = None  # Anthropic: "summarized" | "omitted"
    speed: str | None = None  # Anthropic fast mode ("fast") where supported: faster output at a higher price


@dataclass
class LLMRequest:
    segments: list[Segment]
    turns: list[Turn]
    tools: list[ToolSpec]
    params: LLMParams = field(default_factory=LLMParams)


@dataclass
class Usage:
    input_tokens: int = 0  # uncached input tokens
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0  # all TTLs together
    cache_write_1h_tokens: int = 0  # the part of cache_write_tokens written with 1h TTL

    @property
    def total_input(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    @property
    def cache_hit_rate(self) -> float:
        t = self.total_input
        return self.cache_read_tokens / t if t else 0.0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.cache_write_1h_tokens + other.cache_write_1h_tokens,
        )

    def to_json(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_write_1h_tokens": self.cache_write_1h_tokens,
        }


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    usage: Usage
    cost_usd: float
    model: str
    raw_assistant: Any = None  # what to put in AssistantTurn.raw for replay
    thinking: str = ""  # summarized thinking if available (for logs/UI only)
    wire_request: dict[str, Any] | None = None  # exact payload sent (for the journal)
    wire_response: dict[str, Any] | None = None  # raw provider response (for the journal)


@runtime_checkable
class LLMBackend(Protocol):
    """A backend is a module of kind "llm" (the `llm v1` interface); the router picks one per wake."""

    name: str  # the instance name in a composition, e.g. "llm" or "llm_background"
    label: str  # provider and model, e.g. "anthropic:claude-opus-5-5" (journals, episodes, replay of raw turns)
    model: str
    is_real: bool  # real backends cost money and go through the budget ledger

    async def complete(self, req: LLMRequest) -> LLMResponse: ...


LLM = Interface("llm", 1, LLMBackend)


class LLMError(Exception):
    """A provider failure after retries; the wake is aborted and logged."""


def ordered(segments: list[Segment]) -> list[Segment]:
    """Stable sort by tier (stable < semi < dynamic), keeping order within a tier."""
    return sorted(segments, key=lambda s: TIER_ORDER[s.tier])
