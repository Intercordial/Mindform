"""DeepSeek backend: OpenAI-compatible chat completions over async httpx.

Docs read 2026-10-25 (api-docs.deepseek.com):
- https://api-docs.deepseek.com/api/create-chat-completion  request/response shape
- https://api-docs.deepseek.com/guides/thinking_mode  thinking toggle and effort
- https://api-docs.deepseek.com/guides/tool_calls  function tools (strict mode is a /beta feature, unused)
- https://api-docs.deepseek.com/guides/kv_cache  automatic prefix caching, usage fields
- https://api-docs.deepseek.com/quick_start/pricing  models and prices (see pricing.py)

Notes that shape this module:
- Thinking mode is on by default (`thinking: {"type": "enabled"}`); effort is
  `reasoning_effort` in {none, low, high, max} ("medium"/"xhigh" are accepted
  and mapped to "high", "minimal" to "low"). We send the mapped value
  explicitly so the journal shows the effort actually in effect.
- With `tools` in the request, the `reasoning_content` of every earlier
  assistant turn must be passed back, or the API returns 400. So
  `raw_assistant` is the assistant message exactly as returned (content,
  reasoning_content, tool_calls) and is replayed verbatim.
- Forced tool_choice ("required" / named) is a 400 in thinking mode; we send
  none (auto is the default when tools are present).
- Caching is automatic and prefix based, but only whole persisted "prefix
  units" hit: units end at the end of each request's input and output, plus
  detected common prefixes. Stable + semi segments therefore go into one
  byte-stable system message and the dynamic part into the first user message.
- Usage: prompt_cache_hit_tokens -> cache_read_tokens,
  prompt_cache_miss_tokens -> input_tokens; there are no cache writes.
- A UserTurn (session context or a mid-activation interruption) is one more
  user message after the tool messages. There is no mid-conversation effort
  message: the effort of the last EffortTurn becomes the request's
  `reasoning_effort` (it applies to this generation only and does not touch
  the prefix cache). Anchors and TTLs do not apply (caching is automatic).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
from datetime import UTC, datetime
from typing import Any

import httpx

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
    ToolResultsTurn,
    Usage,
    UserTurn,
    ordered,
)
from mindform.llm.pricing import price_for
from mindform.module import Module
from mindform.redact import register_secret

log = logging.getLogger("mindform.llm.deepseek")

EFFORT_MAP = {
    "none": "none",
    "minimal": "low",
    "low": "low",
    "medium": "high",
    "high": "high",
    "xhigh": "high",
    "max": "max",
}
FINISH_REASON_MAP = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "length": "max_tokens",
    "content_filter": "refusal",
}
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
EMPTY_USER_TEXT = "(no new context)"
TOOL_ERROR_PREFIX = "[tool error] "


# ---------------------------------------------------------------------------
# request building (pure)


def _assistant_message(turn: AssistantTurn, backend_name: str) -> dict[str, Any]:
    if turn.provider == backend_name and isinstance(turn.raw, dict) and turn.raw:
        return dict(turn.raw)
    msg: dict[str, Any] = {"role": "assistant", "content": turn.text or None}
    if turn.tool_calls:
        msg["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.args, ensure_ascii=False, sort_keys=True)},
            }
            for c in turn.tool_calls
        ]
    # Foreign turn: no DeepSeek chain of thought to replay. The field is present (empty)
    # because thinking-mode requests with tools reject assistant turns without it.
    msg["reasoning_content"] = ""
    return msg


def _user_message(segments: list[Segment]) -> dict[str, Any]:
    """Semi and dynamic segments as one user message (images only from dynamic segments)."""
    texts: list[str] = []
    parts: list[dict[str, Any]] = []
    has_images = False
    for seg in segments:
        for img in seg.images if seg.tier == Tier.DYNAMIC else ():
            has_images = True
            url = f"data:{img['media_type']};base64,{img['data']}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        if seg.content:
            texts.append(seg.content)
            parts.append({"type": "text", "text": seg.content})
    if has_images:
        return {"role": "user", "content": parts}
    return {"role": "user", "content": "\n\n".join(texts) or EMPTY_USER_TEXT}


def build_request(model: str, req: LLMRequest, *, thinking: bool = True) -> dict[str, Any]:
    """JSON body for POST /chat/completions."""
    name = f"deepseek:{model}"
    system_parts: list[str] = []
    user_segments: list[Segment] = []
    for seg in ordered(req.segments):
        if seg.tier != Tier.STABLE:  # semi + dynamic open the user message; only stable is system
            user_segments.append(seg)
        else:
            if seg.images:
                log.warning(
                    "segment %r (tier %s): images are only supported in dynamic segments; dropped", seg.key, seg.tier
                )
            if seg.content:
                system_parts.append(seg.content)

    messages: list[dict[str, Any]] = []
    if system_parts:
        messages.append({"role": "system", "content": "\n\n".join(system_parts)})
    messages.append(_user_message(user_segments))

    p = req.params
    effort_name = p.effort
    for turn in req.turns:
        if isinstance(turn, AssistantTurn):
            messages.append(_assistant_message(turn, name))
        elif isinstance(turn, ToolResultsTurn):
            for r in turn.results:
                content = TOOL_ERROR_PREFIX + r.content if r.is_error else r.content
                messages.append({"role": "tool", "tool_call_id": r.call_id, "content": content})
        elif isinstance(turn, UserTurn):
            messages.append(_user_message(turn.segments))
        elif isinstance(turn, EffortTurn):
            effort_name = turn.effort  # no mid-conversation effort message: it applies to this request
        else:  # pragma: no cover - defensive
            raise TypeError(f"unknown turn type {type(turn).__name__}")

    body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": p.max_tokens}
    effort = EFFORT_MAP.get(effort_name) if effort_name else None
    if effort_name and effort is None:
        raise ValueError(f"unsupported effort {effort_name!r} for DeepSeek")
    if not thinking or effort == "none":
        body["thinking"] = {"type": "disabled"}
    else:
        body["thinking"] = {"type": "enabled"}
        if effort:
            body["reasoning_effort"] = effort
    if req.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": t.input_schema},
            }
            for t in req.tools
        ]
    body["stream"] = False
    return body


# ---------------------------------------------------------------------------
# response parsing (pure)


def _parse_args(raw_args: str | None, name: str) -> dict[str, Any]:
    if not raw_args:
        return {}
    try:
        args = json.loads(raw_args)
    except json.JSONDecodeError:
        log.warning("tool call %s: arguments are not valid JSON: %.200s", name, raw_args)
        return {"__invalid_json__": raw_args}
    if not isinstance(args, dict):
        return {"__invalid_json__": raw_args}
    return args


def parse_response(model: str, raw: dict[str, Any], *, at: datetime | None = None) -> LLMResponse:
    choices = raw.get("choices") or []
    if not choices:
        raise LLMError(f"deepseek:{model}: response has no choices")
    choice = choices[0]
    msg = choice.get("message") or {}
    finish = choice.get("finish_reason") or ""

    tool_calls = [
        ToolCall(
            id=tc["id"],
            name=tc["function"]["name"],
            args=_parse_args(tc["function"].get("arguments"), tc["function"]["name"]),
        )
        for tc in msg.get("tool_calls") or []
    ]
    replay: dict[str, Any] = {"role": "assistant", "content": msg.get("content")}
    if "reasoning_content" in msg:
        replay["reasoning_content"] = msg.get("reasoning_content")
    if msg.get("tool_calls"):
        replay["tool_calls"] = msg["tool_calls"]

    u = raw.get("usage") or {}
    hit = u.get("prompt_cache_hit_tokens")
    if hit is None:
        hit = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    miss = u.get("prompt_cache_miss_tokens")
    if miss is None:
        miss = max(0, (u.get("prompt_tokens") or 0) - hit)
    usage = Usage(input_tokens=miss, output_tokens=u.get("completion_tokens") or 0, cache_read_tokens=hit)

    return LLMResponse(
        text=msg.get("content") or "",
        tool_calls=tool_calls,
        stop_reason=FINISH_REASON_MAP.get(finish, finish),
        usage=usage,
        cost_usd=pricing.cost_usd(model, usage, at=at),
        model=model,
        raw_assistant=replay,
        thinking=msg.get("reasoning_content") or "",
    )


# ---------------------------------------------------------------------------
# backend


def _error_detail(resp: httpx.Response) -> str:
    try:
        err = resp.json().get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)[:500]
        if err:
            return str(err)[:500]
    except (ValueError, AttributeError):
        pass
    return resp.text[:500]


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("retry-after")
    if not value:
        return None
    try:
        return min(float(value), 30.0)
    except ValueError:
        return None


class DeepSeekBackend(Module):
    kind = "llm"
    name = "deepseek"
    provides = (LLM,)
    is_real = True

    def __init__(
        self,
        model: str = "deepseek-flash",
        api_key_env: str = "DEEPSEEK_API_KEY",
        base_url: str = "https://api.deepseek.com",
        *,
        timeout: float = 600.0,
        max_tries: int = 3,
        backoff_s: float = 1.0,
        thinking: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__()
        self.model = model
        self.label = f"deepseek:{model}"
        self.api_key_env = api_key_env
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tries = max_tries
        self.backoff_s = backoff_s
        self.thinking = thinking
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        price_for(model)  # fail fast: never send a paid request we cannot account for

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            key = os.environ.get(self.api_key_env, "")
            if not key:
                raise LLMError(f"{self.api_key_env} is not set; cannot call {self.label}")
            register_secret(key)
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                timeout=httpx.Timeout(self.timeout, connect=10.0),
                transport=self._transport,
            )
        return self._client

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        client = self._get_client()
        last = "no attempt made"
        for attempt in range(1, self.max_tries + 1):
            wait: float | None = None
            try:
                resp = await client.post("/chat/completions", json=body)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = f"{type(e).__name__}"
            else:
                if resp.status_code == 200:
                    try:
                        return resp.json()
                    except ValueError:
                        last = "200 with a non-JSON body"
                elif resp.status_code in RETRY_STATUS:
                    last = f"HTTP {resp.status_code}: {_error_detail(resp)}"
                    wait = _retry_after(resp)
                else:
                    raise LLMError(f"{self.label}: HTTP {resp.status_code}: {_error_detail(resp)}")
            if attempt < self.max_tries:
                delay = wait if wait is not None else self.backoff_s * 2 ** (attempt - 1) * (1 + random.random() * 0.25)
                log.warning(
                    "%s: attempt %d/%d failed (%s); retrying in %.1fs", self.label, attempt, self.max_tries, last, delay
                )
                await asyncio.sleep(delay)
        raise LLMError(f"{self.label}: failed after {self.max_tries} attempts: {last}")

    async def complete(self, req: LLMRequest) -> LLMResponse:
        body = build_request(self.model, req, thinking=self.thinking)
        at = datetime.now(UTC)
        raw = await self._post(body)
        out = parse_response(self.model, raw, at=at)
        out.wire_request = body
        out.wire_response = raw
        return out

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
