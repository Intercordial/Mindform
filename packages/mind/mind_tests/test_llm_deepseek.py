import json
from datetime import UTC, datetime

import httpx
import pytest

from mindform.env.base import Tier
from mindform.llm.base import (
    AssistantTurn,
    EffortTurn,
    LLMError,
    LLMParams,
    LLMRequest,
    Segment,
    ToolCall,
    ToolResult,
    ToolResultsTurn,
    ToolSpec,
    UserTurn,
)
from mindform.llm.deepseek import EMPTY_USER_TEXT, TOOL_ERROR_PREFIX, DeepSeekBackend, build_request, parse_response

MODEL = "deepseek-flash"
NAME = f"deepseek:{MODEL}"
MON_PEAK = datetime(2026, 10, 26, 2, 30, tzinfo=UTC)
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}


def seg(tier, key, content, ttl=None, images=()):
    return Segment(tier=Tier(tier), key=key, content=content, cache_ttl=ttl, images=images)


SEGMENTS = [
    seg("stable", "constitution", "CONSTITUTION", ttl="1h"),
    seg("semi", "memory", "MEMORY", ttl="1h"),
    seg("dynamic", "mood", "MOOD"),
    seg("dynamic", "wake", "PERCEPTIONS"),
]

RAW = {
    "role": "assistant",
    "content": "",
    "reasoning_content": "I should say hi.",
    "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "user__say", "arguments": '{"text": "hi"}'}}
    ],
}


def loop_turns(provider=NAME):
    return [
        AssistantTurn("", [ToolCall("call_1", "user__say", {"text": "hi"})], dict(RAW), provider),
        ToolResultsTurn([ToolResult("call_1", "user__say", "ok"), ToolResult("call_2", "x__y", "nope", is_error=True)]),
    ]


# --------------------------------------------------------------------------- request building


def test_system_and_user_mapping_and_params():
    tools = [ToolSpec("user__say", "Say something", SCHEMA)]
    body = build_request(MODEL, LLMRequest(SEGMENTS, [], tools, LLMParams(max_tokens=4000, effort="medium")))
    assert body["messages"] == [
        {"role": "system", "content": "CONSTITUTION"},
        {"role": "user", "content": "MEMORY\n\nMOOD\n\nPERCEPTIONS"},
    ]
    assert body["tools"] == [
        {"type": "function", "function": {"name": "user__say", "description": "Say something", "parameters": SCHEMA}}
    ]
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"  # medium maps to high
    assert body["max_tokens"] == 4000 and body["stream"] is False
    assert "tool_choice" not in body


def test_effort_mapping_and_disable():
    def eff(e):
        return build_request(MODEL, LLMRequest(SEGMENTS, [], [], LLMParams(effort=e)))

    assert eff("low")["reasoning_effort"] == "low"
    assert eff("max")["reasoning_effort"] == "max"
    assert eff("none")["thinking"] == {"type": "disabled"} and "reasoning_effort" not in eff("none")
    assert "reasoning_effort" not in eff(None)
    with pytest.raises(ValueError):
        eff("ludicrous")


def test_turns_replay_raw_with_reasoning_and_tool_messages():
    body = build_request(MODEL, LLMRequest(SEGMENTS, loop_turns(), []))
    msgs = body["messages"]
    assert msgs[2] == RAW
    assert msgs[3] == {"role": "tool", "tool_call_id": "call_1", "content": "ok"}
    assert msgs[4] == {"role": "tool", "tool_call_id": "call_2", "content": TOOL_ERROR_PREFIX + "nope"}


def test_foreign_turn_is_reconstructed():
    body = build_request(MODEL, LLMRequest(SEGMENTS, loop_turns(provider="anthropic:claude-opus-5-5"), []))
    assert body["messages"][2] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "user__say", "arguments": '{"text": "hi"}'}}
        ],
        "reasoning_content": "",
    }


def test_images_make_user_content_parts():
    img = {"media_type": "image/jpeg", "data": "QUJD"}
    body = build_request(MODEL, LLMRequest([seg("dynamic", "look", "what?", images=(img,))], [], []))
    assert body["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}},
                {"type": "text", "text": "what?"},
            ],
        }
    ]


@pytest.mark.spec("H-9")
def test_a_user_turn_is_a_user_message_after_the_tool_messages():
    turns = [*loop_turns(), UserTurn([seg("dynamic", "perceptions", "the owner: wait!")])]
    body = build_request(MODEL, LLMRequest(SEGMENTS, turns, []))
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "tool", "user"]
    assert body["messages"][-1] == {"role": "user", "content": "the owner: wait!"}
    assert all("wait" not in m["content"] for m in body["messages"] if m["role"] == "tool")
    img = {"media_type": "image/png", "data": "AAAA"}
    body = build_request(MODEL, LLMRequest(SEGMENTS, [UserTurn([seg("dynamic", "p", "look", images=(img,))])], []))
    assert [p["type"] for p in body["messages"][-1]["content"]] == ["image_url", "text"]


def test_an_effort_turn_sets_this_requests_reasoning_effort():
    final = AssistantTurn("done", [], {"role": "assistant", "content": "done", "reasoning_content": ""}, NAME)
    turns = [final, EffortTurn("low"), UserTurn([seg("dynamic", "perceptions", "typed now")])]
    body = build_request(MODEL, LLMRequest(SEGMENTS, turns, [], LLMParams(effort="medium")))
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]  # no message for it
    assert body["reasoning_effort"] == "low"
    assert (
        build_request(MODEL, LLMRequest(SEGMENTS, turns[:1], [], LLMParams(effort="medium")))["reasoning_effort"]
        == "high"
    )


def test_no_dynamic_segments_still_sends_user_message():
    body = build_request(MODEL, LLMRequest([seg("stable", "c", "C")], [], []))
    assert body["messages"][-1] == {"role": "user", "content": EMPTY_USER_TEXT}


def test_system_prompt_is_byte_stable_across_dynamic_changes():
    a = build_request(MODEL, LLMRequest(SEGMENTS[:2] + [seg("dynamic", "w", "one")], [], []))
    b = build_request(MODEL, LLMRequest(SEGMENTS[:2] + [seg("dynamic", "w", "two")], [], []))
    assert a["messages"][0] == b["messages"][0]


# --------------------------------------------------------------------------- response parsing


def completion(message, finish="tool_calls", usage=None):
    return {
        "id": "abc",
        "object": "chat.completion",
        "created": 0,
        "model": MODEL,
        "choices": [{"index": 0, "finish_reason": finish, "message": message, "logprobs": None}],
        "usage": usage
        or {
            "prompt_tokens": 2000,
            "completion_tokens": 300,
            "total_tokens": 2300,
            "prompt_tokens_details": {"cached_tokens": 1800},
            "prompt_cache_hit_tokens": 1800,
            "prompt_cache_miss_tokens": 200,
            "completion_tokens_details": {"reasoning_tokens": 250},
        },
    }


def test_parse_tool_calls_reasoning_usage_and_cost():
    r = parse_response(MODEL, completion(RAW), at=MON_PEAK)
    assert r.text == ""
    assert r.thinking == "I should say hi."
    assert r.tool_calls == [ToolCall("call_1", "user__say", {"text": "hi"})]
    assert r.stop_reason == "tool_use"
    assert r.raw_assistant == RAW
    assert (r.usage.input_tokens, r.usage.cache_read_tokens, r.usage.output_tokens, r.usage.cache_write_tokens) == (
        200,
        1800,
        300,
        0,
    )
    assert r.usage.cache_hit_rate == pytest.approx(0.9)
    assert r.cost_usd == pytest.approx((200 * 0.30 + 1800 * 0.006 + 300 * 1.20) / 1e6)


def test_parse_finish_reasons_and_fallback_usage_fields():
    msg = {"role": "assistant", "content": "All done.", "reasoning_content": "ok"}
    r = parse_response(
        MODEL,
        completion(
            msg,
            finish="stop",
            usage={"prompt_tokens": 100, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 60}},
        ),
        at=MON_PEAK,
    )
    assert r.text == "All done." and r.tool_calls == [] and r.stop_reason == "end_turn"
    assert (r.usage.input_tokens, r.usage.cache_read_tokens) == (40, 60)
    assert parse_response(MODEL, completion(msg, finish="length"), at=MON_PEAK).stop_reason == "max_tokens"
    assert (
        parse_response(MODEL, completion(msg, finish="insufficient_system_resource"), at=MON_PEAK).stop_reason
        == "insufficient_system_resource"
    )


def test_invalid_tool_arguments_are_flagged_not_dropped():
    msg = {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": "c", "type": "function", "function": {"name": "a__b", "arguments": "{oops"}}],
    }
    r = parse_response(MODEL, completion(msg), at=MON_PEAK)
    assert r.tool_calls[0].args == {"__invalid_json__": "{oops"}


# --------------------------------------------------------------------------- end to end over httpx.MockTransport


@pytest.mark.asyncio
async def test_complete_end_to_end_with_retry(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test-123")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(503, json={"error": {"message": "busy"}})
        return httpx.Response(200, json=completion(RAW))

    backend = DeepSeekBackend(transport=httpx.MockTransport(handler), backoff_s=0)
    tools = [ToolSpec("user__say", "Say something", SCHEMA)]
    r = await backend.complete(LLMRequest(SEGMENTS, loop_turns(), tools, LLMParams(effort="low")))
    await backend.aclose()

    assert len(seen) == 2
    req = seen[-1]
    assert str(req.url) == "https://api.deepseek.com/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-deepseek-test-123"
    body = json.loads(req.content)
    assert body["model"] == MODEL and body["reasoning_effort"] == "low"
    assert body["messages"][2]["reasoning_content"] == "I should say hi."
    assert r.tool_calls == [ToolCall("call_1", "user__say", {"text": "hi"})]
    assert r.wire_request == body and r.wire_response["id"] == "abc"
    assert r.cost_usd > 0
    assert backend.label == NAME and backend.name == "deepseek" and backend.is_real


@pytest.mark.asyncio
async def test_retries_exhausted_then_llm_error(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test-123")
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 2:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    backend = DeepSeekBackend(transport=httpx.MockTransport(handler), backoff_s=0)
    with pytest.raises(LLMError) as ei:
        await backend.complete(LLMRequest(SEGMENTS, [], []))
    assert len(calls) == 3
    assert "429" in str(ei.value) and "sk-deepseek" not in str(ei.value)


@pytest.mark.asyncio
async def test_client_errors_are_not_retried(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test-123")
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": "reasoning_content missing"}})

    backend = DeepSeekBackend(transport=httpx.MockTransport(handler), backoff_s=0)
    with pytest.raises(LLMError, match="400.*reasoning_content missing"):
        await backend.complete(LLMRequest(SEGMENTS, [], []))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_missing_key_is_llm_error(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(LLMError, match="DEEPSEEK_API_KEY"):
        await DeepSeekBackend().complete(LLMRequest(SEGMENTS, [], []))
