"""Real-API smoke test for the LLM backends. Costs a few cents; run it rarely.

For each backend: two consecutive requests sharing an identical ~1500-token
stable segment (cache_ttl "5m") and a tiny dynamic segment, with one trivial
tool and effort "low". The second request continues the tool loop when the
model called the tool (so it also exercises raw replay of thinking blocks /
reasoning_content), otherwise it repeats the first request. Prints usage and
the cache hit rate of the second call.

Every call goes through Ledger().check() / Ledger().record() and is logged to
runs/smoke/llm.jsonl via Journal("smoke"). Keys come from the environment
(ANTHROPIC_API_KEY_MAIN, DEEPSEEK_API_KEY) and are never printed.

    bash -ic 'cd /data/Mindform && uv run python scripts/smoke_llm.py'
"""

from __future__ import annotations

import asyncio
import sys
import time

from mindform.budget import Ledger
from mindform.env.base import Tier
from mindform.journal import Journal
from mindform.llm.anthropic import AnthropicBackend
from mindform.llm.base import (
    AssistantTurn,
    LLMError,
    LLMParams,
    LLMRequest,
    LLMResponse,
    Segment,
    ToolResult,
    ToolResultsTurn,
    ToolSpec,
)
from mindform.llm.deepseek import DeepSeekBackend

SESSION_CAP_USD = 0.08  # stop making calls once this script has spent this much

TOOL = ToolSpec(
    name="echo__say",
    description="Echo a short text back to the caller. Call it when the user asks you to echo something.",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string", "description": "The text to echo."}},
        "required": ["text"],
        "additionalProperties": False,
    },
)


def stable_text() -> str:
    """Deterministic reference material, roughly 1500 tokens."""
    colors = ["red", "blue", "green", "amber", "violet", "white", "black", "silver"]
    lines = [
        "You are a terse assistant used for an automated smoke test of an LLM harness.",
        "Follow the user's instructions exactly. The reference notes below are background only.",
        "",
        "Reference notes (archipelago lighthouse registry):",
    ]
    for i in range(1, 41):
        lines.append(
            f"Lighthouse {i:02d} stands on islet {i * 7 % 41:02d}; its keeper logs the tide every {i % 9 + 3} hours, "
            f"the lamp is painted {colors[i % len(colors)]}, and the foghorn sounds {i % 4 + 1} times per minute."
        )
    return "\n".join(lines)


SEGMENTS = [
    Segment(Tier.STABLE, "reference", stable_text(), cache_ttl="5m"),
    Segment(
        Tier.DYNAMIC,
        "task",
        "Smoke test: call the echo__say tool once with text 'ping'. "
        "After you get its result, reply with one word: done.",
    ),
]
PARAMS = LLMParams(max_tokens=2000, effort="low")


def row(backend: str, call: int, r: LLMResponse) -> str:
    u = r.usage
    return (
        f"{backend:<28} {call:>4} {u.input_tokens:>7} {u.cache_read_tokens:>10} {u.cache_write_tokens:>11} "
        f"{u.output_tokens:>7} {u.cache_hit_rate:>8.1%} {r.cost_usd:>10.6f}  {r.stop_reason:<9} "
        f"{','.join(c.name for c in r.tool_calls) or '-'}"
    )


async def run_backend(backend, ledger: Ledger, journal: Journal, spent: list[float]) -> list[str]:
    out: list[str] = []
    turns: list = []
    for call in (1, 2):
        if spent[0] >= SESSION_CAP_USD:
            out.append(f"{backend.name:<28} {call:>4}  skipped: session cap ${SESSION_CAP_USD} reached")
            break
        req = LLMRequest(segments=SEGMENTS, turns=list(turns), tools=[TOOL], params=PARAMS)
        ledger.check()
        t0 = time.monotonic()
        try:
            r = await backend.complete(req)
        except LLMError as e:
            journal.llm_call({"backend": backend.name, "step": call, "error": str(e), "tag": "smoke"})
            out.append(f"{backend.name:<28} {call:>4}  ERROR: {e}")
            break
        latency = time.monotonic() - t0
        spent[0] += r.cost_usd
        ledger.record(mind="smoke", backend=backend.name, model=r.model, cost_usd=r.cost_usd, tag="smoke")
        journal.llm_call(
            {
                "backend": backend.name,
                "model": r.model,
                "step": call,
                "tag": "smoke",
                "request": r.wire_request,
                "response": r.wire_response,
                "stop_reason": r.stop_reason,
                "usage": r.usage.to_json(),
                "cache_hit_rate": round(r.usage.cache_hit_rate, 4),
                "cost_usd": r.cost_usd,
                "latency_s": round(latency, 3),
            }
        )
        out.append(row(backend.name, call, r) + f"  ({latency:.1f}s)")
        if r.stop_reason == "refusal":
            out.append(f"    refusal stop_details: {(r.wire_response or {}).get('stop_details')}")
            break
        if call == 1 and r.tool_calls:
            turns = [
                AssistantTurn(r.text, r.tool_calls, r.raw_assistant, backend.name),
                ToolResultsTurn([ToolResult(c.id, c.name, "pong") for c in r.tool_calls]),
            ]
        elif call == 1:
            out.append("    (no tool call on call 1; call 2 repeats the same request)")
        elif r.text:
            out.append(f"    final text: {r.text[:80]!r}")
    return out


async def main() -> int:
    ledger = Ledger()
    journal = Journal("smoke")
    print(f"ledger total before: ${ledger.total():.6f} (cap ${ledger.cap:.2f})")
    backends = [
        AnthropicBackend("claude-haiku-5-5"),
        AnthropicBackend("claude-sonnet-5-5"),
        DeepSeekBackend("deepseek-flash"),
    ]
    spent = [0.0]
    header = (
        f"{'backend':<28} {'call':>4} {'input':>7} {'cache_read':>10} {'cache_write':>11} "
        f"{'output':>7} {'hit':>8} {'cost_usd':>10}  {'stop':<9} tools"
    )
    lines = [header, "-" * len(header)]
    try:
        for b in backends:
            lines += await run_backend(b, ledger, journal, spent)
    finally:
        for b in backends:
            await b.aclose()
    print("\n".join(lines))
    print(f"\nsmoke spend: ${spent[0]:.6f}; ledger total after: ${ledger.total():.6f}")
    print(f"journal: {journal.llm_path}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
