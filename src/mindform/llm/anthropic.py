"""Anthropic Messages API backend (official `anthropic` SDK, 2.x).

Request mapping (see docs/design/M0.md section 5):

- Stable and semi segments become `system` text blocks, one block per segment.
  A segment with `cache_ttl` gets `cache_control` on its last block. Dynamic
  segments become the content of the first user message (images before their
  text). Tools are sent in the given order with `strict: true`.
- Turns: an AssistantTurn produced by this backend is replayed from `raw`
  verbatim (thinking blocks included: Opus 5.5 / Haiku 5.5 tie thinking blocks
  to an unchanged, append-only prefix). Turns from another provider are
  reconstructed from text + tool_use blocks. A ToolResultsTurn is one user
  message holding every tool_result block.
- A UserTurn (a later activation's context in a session, or perceptions that
  arrived mid-activation) renders as text/image blocks; right after a user
  message (tool results) it joins that message after the tool_result blocks,
  never inside them. An EffortTurn renders as an effort-only system message
  (beta header `mid-conversation-output-config-2026-07-01`), which changes
  effort from the next user turn on without invalidating the cached prefix;
  for models without it, it is dropped (logged). The top-level effort is the
  caller's (pinned for a whole session).
- With turns present, a moving breakpoint (`moving_ttl`, 5m by default) goes on
  the last cacheable block of the last message. In session mode (`anchor` set)
  a 1h anchor breakpoint goes on the last cacheable block before the current
  activation. At most 4 breakpoints are sent (the anchor and the moving one are
  kept), and a 5-minute breakpoint never precedes a 1-hour one (the API
  requires longer TTLs first).
- Thinking is `{"type": "adaptive"}` (Opus 5.5 cannot disable it; Haiku 5.5 is
  adaptive by default). Effort goes in `output_config.effort`. No
  temperature/top_p/top_k: SDK 2.x sends anthropic-version 2026-10-21, where
  any sampling parameter is a 400. No tool_choice: forced tool choice is a 400
  on Opus 5.5.
- Refusal fallback: on claude-opus-5-5, claude-opus-5 and claude-sonnet-5-5 the request goes
  through `client.beta.messages` with `fallbacks="default"` and the beta header
  `server-side-fallback-2026-07-01`, so a classifier decline is re-run
  server-side on Anthropic's recommended fallback model. Not on Haiku 5.5,
  which has no server-side fallback.

Sources: the claude-api skill bundled with Claude Code 2.1.310 (python
README, tool-use, prompt-caching, model-migration "Migrating to Claude Opus
5.5" / "Migrating to Claude Haiku 5.5", api-version-migration "2026-10-21"),
and the installed anthropic==2.3.0 package; checked 2026-10-25.

The API key is read from ANTHROPIC_API_KEY_MAIN (configurable) and passed as
`api_key=`; with an explicit key the SDK does not consult ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import copy
import logging
import os
from datetime import UTC, datetime
from typing import Any

import anthropic as sdk

from mindform.env.base import Tier
from mindform.llm import pricing
from mindform.llm.base import (
    LLM,
    AssistantTurn,
    EffortTurn,
    LLMError,
    LLMRequest,
    LLMResponse,
    Segment,
    ToolCall,
    ToolResult,
    ToolResultsTurn,
    Usage,
    UserTurn,
    ordered,
)
from mindform.llm.pricing import price_for
from mindform.module import Module
from mindform.redact import register_secret

log = logging.getLogger("mindform.llm.anthropic")

MAX_BREAKPOINTS = 4
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FAST_BETA = "fast-mode-2026-02-01"
FAST_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-opus-4-8"}
FAST_PRICE_MULTIPLIER = 2.0  # fast mode on Opus 5.5 is $8 / $40 per MTok, twice the standard rates
DISPLAY_UPDATES_BETA = "thinking-display-updates-2026-08-18"
EFFORT_BETA = "mid-conversation-output-config-2026-07-01"
# Models that accept an effort-only system message mid-conversation (with adaptive thinking, which we always send).
EFFORT_TURN_MODELS = frozenset(
    {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1"}
)
# Models that get the server-side refusal fallback by default.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"})
# Block types that may carry cache_control (thinking blocks may not).
CACHEABLE_TYPES = frozenset({"text", "image", "tool_use", "tool_result", "document"})
EMPTY_USER_TEXT = "(no new context)"
EMPTY_ASSISTANT_TEXT = "(no output)"
# Above this, the SDK refuses non-streaming calls (expected > 10 min), so stream.
STREAM_ABOVE_MAX_TOKENS = 21_000


# ---------------------------------------------------------------------------
# request building (pure)


def _cache_control(ttl: str) -> dict[str, str]:
    if ttl == "1h":
        return {"type": "ephemeral", "ttl": "1h"}
    if ttl == "5m":
        return {"type": "ephemeral"}
    raise ValueError(f"unsupported cache_ttl {ttl!r} (expected '5m' or '1h')")


def _ttl_of(block: dict[str, Any]) -> str:
    return block["cache_control"].get("ttl", "5m")


def _set_breakpoint(block: dict[str, Any], ttl: str) -> None:
    if "cache_control" in block and _ttl_of(block) == "1h":
        return  # never shorten an existing 1h breakpoint
    block["cache_control"] = _cache_control(ttl)


def _segment_blocks(seg: Segment, *, allow_images: bool) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    if seg.images:
        if allow_images:
            for img in seg.images:
                blocks.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": img["media_type"], "data": img["data"]},
                    }
                )
        else:
            log.warning(
                "segment %r (tier %s): images are only supported in dynamic segments; dropped", seg.key, seg.tier
            )
    if seg.content:
        blocks.append({"type": "text", "text": seg.content})
    return blocks


def _add_segment(target: list[dict[str, Any]], seg: Segment, *, allow_images: bool) -> None:
    blocks = _segment_blocks(seg, allow_images=allow_images)
    target.extend(blocks)
    if seg.cache_ttl and target:
        # An empty segment with a TTL moves its breakpoint onto the preceding block.
        _set_breakpoint(target[-1], seg.cache_ttl)


def _assistant_content(turn: AssistantTurn, backend_name: str) -> list[dict[str, Any]]:
    if turn.provider == backend_name and isinstance(turn.raw, list) and turn.raw:
        # Verbatim replay; copy so the moving breakpoint never mutates the stored turn.
        return copy.deepcopy(turn.raw)
    blocks: list[dict[str, Any]] = []
    if turn.text:
        blocks.append({"type": "text", "text": turn.text})
    for call in turn.tool_calls:
        blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.args})
    return blocks or [{"type": "text", "text": EMPTY_ASSISTANT_TEXT}]


def _tool_result(r: ToolResult) -> dict[str, Any]:
    return {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error}


def _last_cacheable(content: list[dict[str, Any]]) -> dict[str, Any] | None:
    for block in reversed(content):
        if block.get("type") in CACHEABLE_TYPES:
            return block
    return None


def _cacheable_before(messages: list[dict[str, Any]], at: tuple[int, int]) -> dict[str, Any] | None:
    """The last cacheable block before position `at` = (message index, block count in that message)."""
    mi, count = at
    for i in range(mi, -1, -1):
        block = _last_cacheable(messages[i]["content"][:count] if i == mi else messages[i]["content"])
        if block is not None:
            return block
    return None


def _enforce_breakpoint_rules(
    system: list[dict[str, Any]], messages: list[dict[str, Any]], keep: list[dict[str, Any]]
) -> None:
    """At most 4 breakpoints; no 5m breakpoint before a 1h one (render order: system, then messages)."""
    sys_bps = [b for b in system if "cache_control" in b]
    msg_bps = [b for m in messages for b in m["content"] if "cache_control" in b]
    while len(sys_bps) + len(msg_bps) > MAX_BREAKPOINTS:
        # Drop a message breakpoint other than the moving one and the session anchor first (5m ones before 1h
        # ones, earliest first); only then the earliest system breakpoint.
        candidates = [b for b in msg_bps if not any(b is k for k in keep)]
        if candidates:
            victim = next((b for b in candidates if _ttl_of(b) == "5m"), candidates[0])
            msg_bps.remove(victim)
        else:
            victim = sys_bps.pop(0)
        del victim["cache_control"]
        log.debug("dropped a cache breakpoint to stay within %d", MAX_BREAKPOINTS)
    later_1h = False
    for block in reversed(sys_bps + msg_bps):
        if _ttl_of(block) == "1h":
            later_1h = True
        elif later_1h:
            block["cache_control"] = _cache_control("1h")  # a 5m entry may not precede a 1h one
            log.debug("upgraded a 5m breakpoint to 1h to keep TTLs ordered")


# The API accepts at most this many strict tools per request; beyond it every tool is sent non-strict and the
# module handlers' own argument checks (error results) take over.
MAX_STRICT_TOOLS = 20


def build_request(
    model: str,
    req: LLMRequest,
    *,
    fallback: bool | None = None,
    strict_tools: bool = True,
) -> dict[str, Any]:
    """Keyword arguments for `messages.create` (or `beta.messages.create` when `betas` is present)."""
    name = f"anthropic:{model}"
    system: list[dict[str, Any]] = []
    first_user: list[dict[str, Any]] = []
    for seg in ordered(req.segments):
        # Only stable segments (framework- and mind-authored, no outside text) form the system prompt; semi and
        # dynamic segments open the first user message, semi first, so their breakpoints still cache a prefix.
        if seg.tier == Tier.STABLE:
            _add_segment(system, seg, allow_images=False)
        else:
            _add_segment(first_user, seg, allow_images=seg.tier == Tier.DYNAMIC)

    messages: list[dict[str, Any]] = [
        {"role": "user", "content": first_user or [{"type": "text", "text": EMPTY_USER_TEXT}]}
    ]
    effort_turns = False
    anchor_at: tuple[int, int] | None = None
    for i, turn in enumerate(req.turns):
        if i == req.anchor:
            anchor_at = (len(messages) - 1, len(messages[-1]["content"]))
        if isinstance(turn, AssistantTurn):
            messages.append({"role": "assistant", "content": _assistant_content(turn, name)})
        elif isinstance(turn, ToolResultsTurn):
            messages.append({"role": "user", "content": [_tool_result(r) for r in turn.results]})
        elif isinstance(turn, UserTurn):
            blocks = [b for seg in turn.segments for b in _segment_blocks(seg, allow_images=True)]
            blocks = blocks or [{"type": "text", "text": EMPTY_USER_TEXT}]
            if messages[-1]["role"] == "user":
                messages[-1]["content"].extend(blocks)  # after the tool_result blocks, never inside them
            else:
                messages.append({"role": "user", "content": blocks})
        elif isinstance(turn, EffortTurn):
            if model in EFFORT_TURN_MODELS:
                messages.append({"role": "system", "content": [], "output_config": {"effort": turn.effort}})
                effort_turns = True
            else:
                log.info("%s cannot change effort mid-conversation; effort %r dropped", model, turn.effort)
        else:  # pragma: no cover - defensive
            raise TypeError(f"unknown turn type {type(turn).__name__}")
    if req.anchor is not None and anchor_at is None:  # the activation has no turns yet
        anchor_at = (len(messages) - 1, len(messages[-1]["content"]))

    keep: list[dict[str, Any]] = []
    if req.turns:
        last_message = next(m for m in reversed(messages) if m["role"] != "system")
        moving = _last_cacheable(last_message["content"])
        if moving is not None:
            _set_breakpoint(moving, req.moving_ttl)
            keep.append(moving)
    if anchor_at is not None and (anchor := _cacheable_before(messages, anchor_at)) is not None:
        anchor["cache_control"] = _cache_control("1h")
        keep.append(anchor)
    _enforce_breakpoint_rules(system, messages, keep)

    p = req.params
    thinking: dict[str, Any] = {"type": "adaptive"}
    if p.thinking_display:
        thinking["display"] = p.thinking_display

    kwargs: dict[str, Any] = {"model": model, "max_tokens": p.max_tokens, "thinking": thinking}
    if p.effort:
        kwargs["output_config"] = {"effort": p.effort}
    if system:
        kwargs["system"] = system
    if req.tools:
        kwargs["tools"] = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
                **({"strict": True} if strict_tools and len(req.tools) <= MAX_STRICT_TOOLS else {}),
            }
            for t in req.tools
        ]
    kwargs["messages"] = messages

    betas: list[str] = []
    if fallback if fallback is not None else model in FALLBACK_MODELS:
        betas.append(FALLBACK_BETA)
        kwargs["fallbacks"] = "default"
    if p.thinking_display == "updates":
        betas.append(DISPLAY_UPDATES_BETA)
    if effort_turns:
        betas.append(EFFORT_BETA)
    if p.speed == "fast" and model in FAST_MODELS:
        kwargs["speed"] = "fast"
        betas.append(FAST_BETA)
    if betas:
        kwargs["betas"] = betas
    return kwargs


# ---------------------------------------------------------------------------
# response parsing (pure)


def _replay_blocks(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The content blocks to replay next step.

    Normally all blocks, unchanged. After a server-side fallback, blocks before
    the last `fallback` boundary other than text (thinking, redacted_thinking,
    tool_use, ...) must be omitted, and the `fallback` marker itself is an
    ignored audit block, so it is dropped too.
    """
    blocks = copy.deepcopy(content)
    boundary = max((i for i, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    if boundary < 0:
        return blocks
    return [
        b for i, b in enumerate(blocks) if b.get("type") != "fallback" and (i > boundary or b.get("type") == "text")
    ]


def _usage(u: dict[str, Any]) -> Usage:
    cc = u.get("cache_creation") or {}
    return Usage(
        input_tokens=u.get("input_tokens") or 0,
        output_tokens=u.get("output_tokens") or 0,
        cache_read_tokens=u.get("cache_read_input_tokens") or 0,
        cache_write_tokens=u.get("cache_creation_input_tokens") or 0,
        cache_write_1h_tokens=cc.get("ephemeral_1h_input_tokens") or 0,
    )


def _cost(model: str, u: dict[str, Any], usage: Usage, at: datetime | None) -> float:
    iterations = u.get("iterations") or []
    if any(it.get("type") == "fallback_message" for it in iterations):
        # Top-level usage covers only the serving attempt; iterations hold every attempt,
        # each billed at its own model's rates (declined attempts counted: safe side).
        return sum(
            pricing.cost_usd(it.get("model") or model, _usage(it), at=at)
            for it in iterations
            if it.get("type") in ("message", "fallback_message")
        )
    multiplier = FAST_PRICE_MULTIPLIER if u.get("speed") == "fast" else 1.0
    return pricing.cost_usd(model, usage, at=at) * multiplier


def parse_response(model: str, raw: dict[str, Any], *, at: datetime | None = None) -> LLMResponse:
    """Map a Messages API response (as a JSON dict) to an LLMResponse."""
    content: list[dict[str, Any]] = raw.get("content") or []
    stop_reason = raw.get("stop_reason") or ""
    blocks = _replay_blocks(content)

    texts = [b["text"] for b in blocks if b.get("type") == "text" and b.get("text")]
    thinking = [b["thinking"] for b in blocks if b.get("type") == "thinking" and b.get("thinking")]
    calls = [
        ToolCall(id=b["id"], name=b["name"], args=dict(b.get("input") or {}))
        for b in blocks
        if b.get("type") == "tool_use"
    ]
    if stop_reason == "refusal":
        # A refusal can cut a tool_use off mid-input: never run that turn's tools.
        log.warning("anthropic refusal (model=%s): stop_details=%s", raw.get("model"), raw.get("stop_details"))
        texts, calls = [], []
        blocks = [b for b in blocks if b.get("type") != "tool_use"]

    u = raw.get("usage") or {}
    usage = _usage(u)
    return LLMResponse(
        text="\n\n".join(texts),
        tool_calls=calls,
        stop_reason=stop_reason,
        usage=usage,
        cost_usd=_cost(model, u, usage, at),
        model=raw.get("model") or model,
        raw_assistant=blocks,
        thinking="\n\n".join(thinking),
    )


# ---------------------------------------------------------------------------
# backend


class AnthropicBackend(Module):
    kind = "llm"
    name = "anthropic"
    provides = (LLM,)
    is_real = True

    def __init__(self, model: str, api_key_env: str = "ANTHROPIC_API_KEY_MAIN", **opts: Any) -> None:
        """Options: max_retries (3), timeout (SDK default), fallback (None = per model),
        strict_tools (True), http_client (an anthropic.DefaultAsyncHttpxClient, for tests)."""
        super().__init__()
        self.model = model
        self.label = f"anthropic:{model}"
        self.api_key_env = api_key_env
        self.max_retries: int = opts.pop("max_retries", 3)
        self.timeout: float | None = opts.pop("timeout", None)
        self.fallback: bool | None = opts.pop("fallback", None)
        self.strict_tools: bool = opts.pop("strict_tools", True)
        self._http_client = opts.pop("http_client", None)
        if opts:
            raise TypeError(f"unknown AnthropicBackend options: {sorted(opts)}")
        price_for(model)  # fail fast: never send a paid request we cannot account for
        self._client: sdk.AsyncAnthropic | None = None

    def _get_client(self) -> sdk.AsyncAnthropic:
        if self._client is None:
            key = os.environ.get(self.api_key_env, "")
            if not key:
                raise LLMError(f"{self.api_key_env} is not set; cannot call {self.label}")
            register_secret(key)
            kw: dict[str, Any] = {"api_key": key, "max_retries": self.max_retries}
            if self.timeout is not None:
                kw["timeout"] = self.timeout
            if self._http_client is not None:
                kw["http_client"] = self._http_client
            self._client = sdk.AsyncAnthropic(**kw)
        return self._client

    async def _send(self, kwargs: dict[str, Any]) -> Any:
        client = self._get_client()
        api = client.beta.messages if "betas" in kwargs else client.messages
        if kwargs["max_tokens"] > STREAM_ABOVE_MAX_TOKENS:
            async with api.stream(**kwargs) as stream:
                return await stream.get_final_message()
        return await api.create(**kwargs)

    async def complete(self, req: LLMRequest) -> LLMResponse:
        kwargs = build_request(self.model, req, fallback=self.fallback, strict_tools=self.strict_tools)
        at = datetime.now(UTC)
        try:
            try:
                resp = await self._send(kwargs)
            except sdk.RateLimitError:
                if kwargs.get("speed") != "fast":
                    raise
                # fast mode has its own rate limit: fall back to standard speed for this request
                kwargs = {k: v for k, v in kwargs.items() if k != "speed"}
                betas = [b for b in kwargs.get("betas", []) if b != FAST_BETA]
                kwargs = {k: v for k, v in kwargs.items() if k != "betas"} | ({"betas": betas} if betas else {})
                resp = await self._send(kwargs)
        except sdk.APIStatusError as e:
            raise LLMError(f"{self.label}: HTTP {e.status_code}: {e.message}") from e
        except sdk.APITimeoutError as e:
            raise LLMError(f"{self.label}: request timed out after retries") from e
        except sdk.APIConnectionError as e:
            raise LLMError(f"{self.label}: connection error after retries: {e}") from e
        raw = resp.to_dict(mode="json")
        out = parse_response(self.model, raw, at=at)
        out.wire_request = kwargs
        out.wire_response = raw
        return out

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
