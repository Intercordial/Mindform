import copy
import json

import anthropic
import httpx2
import pytest

from mindform.env.base import Tier
from mindform.llm.anthropic import (
    DISPLAY_UPDATES_BETA,
    EFFORT_BETA,
    EMPTY_USER_TEXT,
    FALLBACK_BETA,
    AnthropicBackend,
    build_request,
    parse_response,
)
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
from mindform.llm.pricing import cost_usd

OPUS = "claude-opus-5-5"
HAIKU = "claude-haiku-5-5"
NAME = f"anthropic:{OPUS}"

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


def seg(tier, key, content, ttl=None, images=()):
    return Segment(tier=Tier(tier), key=key, content=content, cache_ttl=ttl, images=images)


def default_segments():
    return [
        seg("stable", "constitution", "CONSTITUTION"),
        seg("stable", "env", "ENV DOCS", ttl="1h"),
        seg("semi", "memory", "MEMORY INDEX", ttl="1h"),
        seg("dynamic", "mood", "MOOD"),
        seg("dynamic", "wake", "PERCEPTIONS"),
    ]


def breakpoints(kwargs):
    """All cache_control markers in render order: (location, ttl)."""
    out = []
    for i, b in enumerate(kwargs.get("system", [])):
        if "cache_control" in b:
            out.append((f"system[{i}]", b["cache_control"].get("ttl", "5m")))
    for mi, m in enumerate(kwargs["messages"]):
        for bi, b in enumerate(m["content"]):
            if "cache_control" in b:
                out.append((f"messages[{mi}][{bi}]", b["cache_control"].get("ttl", "5m")))
    return out


RAW_ASSISTANT = [
    {"type": "thinking", "thinking": "", "signature": "sig-abc"},
    {"type": "text", "text": "Let me echo."},
    {"type": "tool_use", "id": "toolu_1", "name": "user__say", "input": {"text": "hi"}, "caller": {"type": "direct"}},
]


def loop_turns(provider=NAME):
    return [
        AssistantTurn(
            "Let me echo.", [ToolCall("toolu_1", "user__say", {"text": "hi"})], copy.deepcopy(RAW_ASSISTANT), provider
        ),
        ToolResultsTurn([ToolResult("toolu_1", "user__say", "ok")]),
    ]


# --------------------------------------------------------------------------- request building


def test_segments_map_to_system_blocks_and_first_user_message():
    kw = build_request(OPUS, LLMRequest(default_segments(), [], []))
    # only stable segments form the system prompt; semi opens the first user message
    assert kw["system"] == [
        {"type": "text", "text": "CONSTITUTION"},
        {"type": "text", "text": "ENV DOCS", "cache_control": {"type": "ephemeral", "ttl": "1h"}},
    ]
    assert kw["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "MEMORY INDEX", "cache_control": {"type": "ephemeral", "ttl": "1h"}},
                {"type": "text", "text": "MOOD"},
                {"type": "text", "text": "PERCEPTIONS"},
            ],
        }
    ]
    # no turns -> no moving breakpoint
    assert breakpoints(kw) == [("system[1]", "1h"), ("messages[0][0]", "1h")]


def test_segments_are_tier_ordered_defensively():
    segs = [seg("dynamic", "wake", "W"), seg("semi", "m", "M"), seg("stable", "c", "C")]
    kw = build_request(OPUS, LLMRequest(segs, [], []))
    assert [b["text"] for b in kw["system"]] == ["C"]
    assert [b["text"] for b in kw["messages"][0]["content"]] == ["M", "W"]


def test_5m_ttl_has_no_ttl_field():
    kw = build_request(OPUS, LLMRequest([seg("stable", "c", "C", ttl="5m"), seg("dynamic", "w", "W")], [], []))
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_images_precede_their_text_in_the_user_message():
    img = {"media_type": "image/png", "data": "AAAA"}
    kw = build_request(OPUS, LLMRequest([seg("dynamic", "look", "what is this?", images=(img,))], [], []))
    assert kw["messages"][0]["content"] == [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
        {"type": "text", "text": "what is this?"},
    ]


def test_no_dynamic_segments_still_sends_a_user_message():
    kw = build_request(OPUS, LLMRequest([seg("stable", "c", "C", ttl="1h")], [], []))
    assert kw["messages"] == [{"role": "user", "content": [{"type": "text", "text": EMPTY_USER_TEXT}]}]


def test_moving_breakpoint_on_last_block_of_last_message_without_mutating_turns():
    turns = loop_turns()
    kw = build_request(OPUS, LLMRequest(default_segments(), turns, []))
    assert breakpoints(kw) == [("system[1]", "1h"), ("messages[0][0]", "1h"), ("messages[2][0]", "5m")]
    assert kw["messages"][2]["content"][0]["cache_control"] == {"type": "ephemeral"}
    # the stored raw turn is untouched
    assert turns[0].raw == RAW_ASSISTANT


def test_moving_breakpoint_skips_uncacheable_blocks():
    raw = [{"type": "text", "text": "x"}, {"type": "thinking", "thinking": "", "signature": "s"}]
    turns = [AssistantTurn("x", [], raw, NAME)]
    kw = build_request(OPUS, LLMRequest(default_segments(), turns, []))
    last = kw["messages"][-1]["content"]
    assert "cache_control" in last[0] and "cache_control" not in last[1]


def test_at_most_four_breakpoints_drops_earliest_message_breakpoint_first():
    segs = [
        seg("stable", "a", "A", ttl="1h"),
        seg("semi", "b", "B", ttl="1h"),
        seg("dynamic", "c", "C", ttl="5m"),
        seg("dynamic", "d", "D", ttl="5m"),
    ]
    kw = build_request(OPUS, LLMRequest(segs, loop_turns(), []))
    bps = breakpoints(kw)
    assert len(bps) == 4
    # the 5m message breakpoint goes first; the semi tier's 1h breakpoint and the moving one stay
    assert bps == [("system[0]", "1h"), ("messages[0][0]", "1h"), ("messages[0][2]", "5m"), ("messages[2][0]", "5m")]


def test_at_most_four_breakpoints_then_drops_earliest_system_breakpoint():
    segs = [seg("stable", k, k.upper(), ttl="1h") for k in "abcd"] + [seg("dynamic", "w", "W")]
    kw = build_request(OPUS, LLMRequest(segs, loop_turns(), []))
    bps = breakpoints(kw)
    assert len(bps) == 4
    assert bps[0] == ("system[1]", "1h") and bps[-1] == ("messages[2][0]", "5m")


def test_5m_breakpoint_never_precedes_a_1h_one():
    segs = [seg("stable", "a", "A", ttl="5m"), seg("semi", "b", "B", ttl="1h"), seg("dynamic", "w", "W")]
    kw = build_request(OPUS, LLMRequest(segs, loop_turns(), []))
    assert breakpoints(kw) == [("system[0]", "1h"), ("messages[0][0]", "1h"), ("messages[2][0]", "5m")]


def test_tools_are_strict_in_given_order_and_no_tool_choice():
    tools = [ToolSpec("b__second", "second", SCHEMA), ToolSpec("a__first", "first", SCHEMA)]
    kw = build_request(OPUS, LLMRequest(default_segments(), [], tools))
    assert kw["tools"] == [
        {"name": "b__second", "description": "second", "input_schema": SCHEMA, "strict": True},
        {"name": "a__first", "description": "first", "input_schema": SCHEMA, "strict": True},
    ]
    assert "tool_choice" not in kw


def test_raw_replay_for_same_provider():
    kw = build_request(OPUS, LLMRequest(default_segments(), loop_turns(), []))
    assert kw["messages"][1] == {"role": "assistant", "content": RAW_ASSISTANT}


def test_reconstruction_for_other_provider_or_missing_raw():
    no_raw = [AssistantTurn("Let me echo.", [ToolCall("toolu_1", "user__say", {"text": "hi"})]), loop_turns()[1]]
    for turns in (loop_turns(provider="deepseek:deepseek-flash"), no_raw):
        kw = build_request(OPUS, LLMRequest(default_segments(), turns, []))
        assert kw["messages"][1] == {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Let me echo."},
                {"type": "tool_use", "id": "toolu_1", "name": "user__say", "input": {"text": "hi"}},
            ],
        }


def test_tool_results_grouped_in_one_user_message():
    turns = [
        AssistantTurn("", [ToolCall("t1", "a__x", {}), ToolCall("t2", "a__y", {})]),
        ToolResultsTurn([ToolResult("t1", "a__x", "fine"), ToolResult("t2", "a__y", "boom", is_error=True)]),
    ]
    kw = build_request(OPUS, LLMRequest(default_segments(), turns, []))
    assert len(kw["messages"]) == 3
    user = kw["messages"][2]
    assert user["role"] == "user"
    assert [(b["type"], b["tool_use_id"], b["content"], b["is_error"]) for b in user["content"]] == [
        ("tool_result", "t1", "fine", False),
        ("tool_result", "t2", "boom", True),
    ]


def test_thinking_effort_and_no_sampling_params():
    params = LLMParams(max_tokens=8000, effort="low", thinking_display="summarized")
    kw = build_request(OPUS, LLMRequest(default_segments(), [], [], params))
    assert kw["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert kw["output_config"] == {"effort": "low"}
    assert kw["max_tokens"] == 8000
    assert not {"temperature", "top_p", "top_k"} & kw.keys()
    kw2 = build_request(OPUS, LLMRequest(default_segments(), [], []))
    assert kw2["thinking"] == {"type": "adaptive"} and "output_config" not in kw2


def test_server_side_fallback_on_opus_not_on_haiku():
    req = LLMRequest(default_segments(), [], [])
    opus = build_request(OPUS, req)
    assert opus["betas"] == [FALLBACK_BETA] and opus["fallbacks"] == "default"
    haiku = build_request(HAIKU, req)
    assert "betas" not in haiku and "fallbacks" not in haiku
    assert "fallbacks" not in build_request(OPUS, req, fallback=False)


def test_display_updates_adds_its_beta():
    req = LLMRequest(default_segments(), [], [], LLMParams(thinking_display="updates"))
    assert build_request(HAIKU, req)["betas"] == [DISPLAY_UPDATES_BETA]


def test_request_is_byte_stable():
    a = build_request(OPUS, LLMRequest(default_segments(), loop_turns(), []))
    b = build_request(OPUS, LLMRequest(default_segments(), loop_turns(), []))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


# --------------------------------------------------------------------------- sessions and interruptions

FINAL = [{"type": "thinking", "thinking": "", "signature": "sig-2"}, {"type": "text", "text": "Done."}]


def final_turn():
    return AssistantTurn("Done.", [], copy.deepcopy(FINAL), NAME)


def news(text="NEW", key="perceptions", images=()):
    return UserTurn([seg("dynamic", key, text, images=images)])


def blocks(kwargs):
    """Every message block in send order, without cache markers (what the prefix cache compares)."""
    out = []
    for m in kwargs["messages"]:
        out.append(("message", m["role"], json.dumps(m.get("output_config"), sort_keys=True)))
        out += [json.dumps({k: v for k, v in b.items() if k != "cache_control"}, sort_keys=True) for b in m["content"]]
    return out


@pytest.mark.spec("H-9")
def test_a_user_turn_after_tool_results_joins_that_message_after_the_results():
    kw = build_request(OPUS, LLMRequest(default_segments(), [*loop_turns(), news("the owner: wait!")], []))
    assert len(kw["messages"]) == 3
    user = kw["messages"][2]
    assert user["role"] == "user"
    assert [b["type"] for b in user["content"]] == ["tool_result", "text"]
    assert user["content"][0] == {"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok", "is_error": False}
    assert user["content"][1]["text"] == "the owner: wait!"  # a text block of its own, never inside a tool_result


def test_a_user_turn_after_an_assistant_turn_opens_a_user_message_images_first():
    img = {"media_type": "image/png", "data": "AAAA"}
    kw = build_request(OPUS, LLMRequest(default_segments(), [*loop_turns(), final_turn(), news(images=(img,))], []))
    assert kw["messages"][-1]["role"] == "user"
    assert [b["type"] for b in kw["messages"][-1]["content"]] == ["image", "text"]
    empty = build_request(OPUS, LLMRequest(default_segments(), [final_turn(), UserTurn([])], []))
    assert empty["messages"][-1]["content"][0]["text"] == EMPTY_USER_TEXT


def test_an_effort_turn_is_an_effort_only_system_message_with_its_beta():
    params = LLMParams(effort="low", thinking_display="summarized")
    turns = [*loop_turns(), final_turn(), EffortTurn("medium"), news()]
    kw = build_request(OPUS, LLMRequest(default_segments(), turns, [], params, anchor=3, moving_ttl="1h"))
    assert kw["messages"][4] == {"role": "system", "content": [], "output_config": {"effort": "medium"}}
    assert kw["messages"][5]["role"] == "user"
    assert kw["output_config"] == {"effort": "low"}  # the top-level effort stays what the session pinned
    assert kw["betas"] == [FALLBACK_BETA, EFFORT_BETA]
    sonnet = build_request("claude-sonnet-5-5", LLMRequest(default_segments(), turns, [], params, anchor=3))
    assert sonnet["messages"][4]["role"] == "system" and EFFORT_BETA in sonnet["betas"]
    assert "betas" not in build_request(HAIKU, LLMRequest(default_segments(), turns[:3], [], params))  # no change


def test_an_effort_turn_is_dropped_for_models_without_it(caplog):
    turns = [final_turn(), EffortTurn("medium"), news()]
    with caplog.at_level("INFO", logger="mindform.llm.anthropic"):
        kw = build_request("claude-sonnet-5", LLMRequest(default_segments(), turns, [], anchor=1))
    assert [m["role"] for m in kw["messages"]] == ["user", "assistant", "user"]
    assert "betas" not in kw and "cannot change effort" in caplog.text


@pytest.mark.spec("O-10")
def test_session_mode_puts_a_1h_anchor_before_the_activation_and_a_1h_moving_breakpoint():
    prefix = [*loop_turns(), final_turn()]
    req = LLMRequest(default_segments(), [*prefix, news()], [], anchor=len(prefix), moving_ttl="1h")
    kw = build_request(OPUS, req)
    # the anchor goes on the last cacheable block before the activation (the final text, not the thinking block)
    assert kw["messages"][3]["content"][1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert "cache_control" not in kw["messages"][3]["content"][0]
    assert breakpoints(kw) == [
        ("system[1]", "1h"),
        ("messages[0][0]", "1h"),
        ("messages[3][1]", "1h"),
        ("messages[4][0]", "1h"),
    ]
    # the stored turns are untouched
    assert prefix[2].raw == FINAL


def test_session_anchor_of_a_new_session_is_the_first_message():
    kw = build_request(OPUS, LLMRequest(default_segments(), [], [], anchor=0, moving_ttl="1h"))
    assert breakpoints(kw) == [("system[1]", "1h"), ("messages[0][0]", "1h"), ("messages[0][2]", "1h")]
    later = build_request(OPUS, LLMRequest(default_segments(), loop_turns(), [], anchor=0, moving_ttl="1h"))
    assert breakpoints(later) == [
        ("system[1]", "1h"),
        ("messages[0][0]", "1h"),
        ("messages[0][2]", "1h"),
        ("messages[2][0]", "1h"),
    ]


def test_session_anchor_looks_further_back_when_the_message_has_no_cacheable_block():
    only_thinking = AssistantTurn("", [], [{"type": "thinking", "thinking": "", "signature": "s"}], NAME)
    turns = [*loop_turns(), only_thinking, news()]
    kw = build_request(OPUS, LLMRequest(default_segments(), turns, [], anchor=3, moving_ttl="1h"))
    assert ("messages[2][0]", "1h") in breakpoints(kw)  # the tool results before the thinking-only message


def test_session_keeps_the_anchor_and_the_moving_breakpoint_within_four():
    segs = [
        seg("stable", "c", "C", ttl="1h"),
        seg("semi", "d", "DIARY", ttl="1h"),
        seg("semi", "h", "HISTORY", ttl="1h"),
        seg("dynamic", "p", "P"),
    ]
    prefix = [*loop_turns(), final_turn()]
    turns = [*prefix, news(), *loop_turns()]
    kw = build_request(OPUS, LLMRequest(segs, turns, [], anchor=len(prefix), moving_ttl="1h"))
    # the earliest breakpoint of the first user message goes; what the anchor covers is cached by the anchor
    assert breakpoints(kw) == [
        ("system[0]", "1h"),
        ("messages[0][1]", "1h"),
        ("messages[3][1]", "1h"),
        ("messages[6][0]", "1h"),
    ]


def test_session_5m_breakpoints_before_the_1h_anchor_are_upgraded():
    segs = [seg("stable", "c", "C", ttl="5m"), seg("dynamic", "p", "P")]
    kw = build_request(OPUS, LLMRequest(segs, [final_turn(), news()], [], anchor=1, moving_ttl="1h"))
    assert breakpoints(kw) == [("system[0]", "1h"), ("messages[1][1]", "1h"), ("messages[2][0]", "1h")]


@pytest.mark.spec("O-10")
def test_a_continued_session_is_append_only_on_the_wire():
    """Each request's blocks are a prefix of the next one's: activation 1, its tool loop, activation 2 with an effort
    change, and an interruption that joins a tool-results message."""
    params = LLMParams(effort="low")
    act1 = [*loop_turns(), final_turn()]
    reqs = [
        LLMRequest(default_segments(), [], [], params, anchor=0, moving_ttl="1h"),
        LLMRequest(default_segments(), loop_turns(), [], params, anchor=0, moving_ttl="1h"),
        LLMRequest(default_segments(), [*act1, EffortTurn("medium"), news("2")], [], params, 3, "1h"),
        LLMRequest(default_segments(), [*act1, EffortTurn("medium"), news("2"), *loop_turns()], [], params, 3, "1h"),
        LLMRequest(
            default_segments(),
            [*act1, EffortTurn("medium"), news("2"), *loop_turns(), news("wait")],
            [],
            params,
            3,
            "1h",
        ),
    ]
    sent = [build_request(OPUS, r) for r in reqs]
    for a, b in zip(sent, sent[1:], strict=False):
        assert a["system"] == b["system"] and a["output_config"] == b["output_config"]
        assert blocks(b)[: len(blocks(a))] == blocks(a)
        assert len([1 for _ in breakpoints(b)]) <= 4


# --------------------------------------------------------------------------- response parsing


def response(content, stop_reason="tool_use", usage=None, model=OPUS, **extra):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage
        or {
            "input_tokens": 50,
            "output_tokens": 120,
            "cache_read_input_tokens": 1500,
            "cache_creation_input_tokens": 300,
            "cache_creation": {"ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 200},
        },
        **extra,
    }


def test_parse_text_tool_calls_thinking_usage_and_cost():
    content = [
        {"type": "thinking", "thinking": "I should echo.", "signature": "sig"},
        {"type": "text", "text": "Echoing now."},
        {"type": "tool_use", "id": "toolu_9", "name": "user__say", "input": {"text": "hi"}},
    ]
    r = parse_response(OPUS, response(content))
    assert r.text == "Echoing now."
    assert r.thinking == "I should echo."
    assert r.tool_calls == [ToolCall("toolu_9", "user__say", {"text": "hi"})]
    assert r.stop_reason == "tool_use"
    assert r.raw_assistant == content
    assert r.model == OPUS
    u = r.usage
    assert (u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens, u.cache_write_1h_tokens) == (
        50,
        120,
        1500,
        300,
        200,
    )
    assert r.cost_usd == pytest.approx((50 * 4 + 120 * 20 + 1500 * 0.2 + 100 * 5 + 200 * 8) / 1e6)
    assert r.cost_usd == pytest.approx(cost_usd(OPUS, u))


def test_parse_refusal_returns_empty_text_and_no_tools():
    content = [{"type": "text", "text": "partial"}, {"type": "tool_use", "id": "t", "name": "x__y", "input": {}}]
    r = parse_response(
        OPUS, response(content, stop_reason="refusal", stop_details={"type": "refusal", "category": "cyber"})
    )
    assert r.stop_reason == "refusal"
    assert r.text == "" and r.tool_calls == []
    assert all(b["type"] != "tool_use" for b in r.raw_assistant)


def test_parse_after_server_side_fallback():
    content = [
        {"type": "text", "text": "partial "},
        {"type": "thinking", "thinking": "", "signature": "opus55"},
        {"type": "tool_use", "id": "t_old", "name": "x__y", "input": {}},
        {"type": "fallback", "from": {"model": OPUS}, "to": {"model": "claude-opus-5"}, "trigger": {"type": "refusal"}},
        {"type": "thinking", "thinking": "", "signature": "opus5"},
        {"type": "tool_use", "id": "t_new", "name": "x__y", "input": {"a": 1}},
    ]
    usage = {
        "input_tokens": 100,
        "output_tokens": 10,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "iterations": [
            {
                "type": "message",
                "input_tokens": 100,
                "output_tokens": 5,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
            {
                "type": "fallback_message",
                "model": "claude-opus-5",
                "input_tokens": 100,
                "output_tokens": 10,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
        ],
    }
    r = parse_response(OPUS, response(content, usage=usage, model="claude-opus-5"))
    assert [b.get("signature") or b.get("id") or b.get("text") for b in r.raw_assistant] == [
        "partial ",
        "opus5",
        "t_new",
    ]
    assert [c.id for c in r.tool_calls] == ["t_new"]
    assert r.model == "claude-opus-5"
    assert r.cost_usd == pytest.approx((100 * 4 + 5 * 20 + 100 * 5 + 10 * 25) / 1e6)


# --------------------------------------------------------------------------- end to end through the SDK


def mock_backend(model, handler, **opts):
    http = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
    return AnthropicBackend(model, http_client=http, **opts)


@pytest.mark.asyncio
async def test_complete_through_sdk_uses_main_key_beta_path_and_parses(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY_MAIN", "sk-main-test-key-123")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-wrong-key-should-not-be-used")
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        content = [{"type": "text", "text": "done"}]
        return httpx2.Response(200, json=response(content, stop_reason="end_turn"))

    backend = mock_backend(OPUS, handler)
    tools = [ToolSpec("user__say", "say", SCHEMA)]
    r = await backend.complete(LLMRequest(default_segments(), loop_turns(), tools, LLMParams(effort="low")))
    await backend.aclose()

    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["authorization"] == "Bearer sk-main-test-key-123"
    assert FALLBACK_BETA in seen["headers"]["anthropic-beta"]
    body = seen["body"]
    assert body["fallbacks"] == "default" and "betas" not in body
    assert body["output_config"] == {"effort": "low"}
    assert body["tools"][0]["strict"] is True
    assert body["messages"][1]["content"] == RAW_ASSISTANT
    assert r.text == "done" and r.stop_reason == "end_turn" and r.tool_calls == []
    assert r.wire_request["model"] == OPUS and r.wire_response["id"] == "msg_1"
    assert r.cost_usd > 0
    assert backend.label == "anthropic:claude-opus-5-5" and backend.name == "anthropic" and backend.is_real


@pytest.mark.asyncio
async def test_complete_haiku_uses_plain_messages_path(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY_MAIN", "sk-main-test-key-123")
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        return httpx2.Response(
            200, json=response([{"type": "text", "text": "ok"}], stop_reason="end_turn", model=HAIKU)
        )

    backend = mock_backend(HAIKU, handler)
    await backend.complete(LLMRequest(default_segments(), [], []))
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert "anthropic-beta" not in seen["headers"]


@pytest.mark.asyncio
async def test_http_errors_become_llm_error(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY_MAIN", "sk-main-test-key-123")
    calls = []

    def handler(request):
        calls.append(1)
        return httpx2.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "boom"}})

    backend = mock_backend(HAIKU, handler, max_retries=1)
    with pytest.raises(LLMError) as ei:
        await backend.complete(LLMRequest(default_segments(), [], []))
    assert "500" in str(ei.value) and "sk-main" not in str(ei.value)
    assert len(calls) == 2  # SDK retried once

    backend400 = mock_backend(
        HAIKU,
        lambda r: httpx2.Response(
            400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}
        ),
    )
    with pytest.raises(LLMError, match="400"):
        await backend400.complete(LLMRequest(default_segments(), [], []))


@pytest.mark.asyncio
async def test_missing_key_is_llm_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY_MAIN", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY_MAIN"):
        await AnthropicBackend(HAIKU).complete(LLMRequest(default_segments(), [], []))


def test_more_than_twenty_tools_are_sent_non_strict():
    from mindform.llm.anthropic import MAX_STRICT_TOOLS

    few = [ToolSpec(f"t__a{i}", "x", SCHEMA) for i in range(MAX_STRICT_TOOLS)]
    many = few + [ToolSpec("t__extra", "x", SCHEMA)]
    assert all(t.get("strict") for t in build_request(OPUS, LLMRequest(default_segments(), [], few))["tools"])
    assert not any(t.get("strict") for t in build_request(OPUS, LLMRequest(default_segments(), [], many))["tools"])


def test_fast_mode_request_and_price():
    from mindform.llm.anthropic import FAST_BETA, parse_response

    kw = build_request(OPUS, LLMRequest(default_segments(), [], [], LLMParams(speed="fast")))
    assert kw["speed"] == "fast" and FAST_BETA in kw["betas"]
    haiku = build_request("claude-haiku-5-5", LLMRequest(default_segments(), [], [], LLMParams(speed="fast")))
    assert "speed" not in haiku
    raw = {
        "model": OPUS,
        "content": [{"type": "text", "text": "hi"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1_000_000, "output_tokens": 0},
    }
    std = parse_response(OPUS, raw).cost_usd
    fast = parse_response(OPUS, {**raw, "usage": {**raw["usage"], "speed": "fast"}}).cost_usd
    assert abs(fast - 2 * std) < 1e-9
