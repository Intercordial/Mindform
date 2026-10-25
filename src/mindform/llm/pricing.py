"""Per-model prices (USD per million tokens) and cost calculation.

Sources (checked 2026-10-25):

- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
  "Model pricing" table and footnotes: cache hits are 0.05x base input on
  Claude Opus 5.5 and Claude Sonnet 5.5 (so Sonnet 5.5 reads are $0.10, not
  $0.20), 0.1x on other models; 5-minute cache writes are 1.25x input and
  1-hour writes 2x. Claude Haiku 5.5 has two rate cards: prompts up to 100,000
  tokens and prompts over 100,000 tokens, where "a request's prompt length
  counts all of its input tokens, including cache reads and cache writes".
  Its cache-read price is documented ($0.01, i.e. 0.1x), not assumed.
- DeepSeek: https://api-docs.deepseek.com/quick_start/pricing
  deepseek-flash (DeepSeek-V4.1-Flash-1017) and deepseek-v4-pro. Prices have a
  peak and an off-peak rate ("Off-peak rates are half of the peak rates. Peak
  hours are 01:00 - 04:00 and 06:00 - 10:00 UTC, Monday through Friday,
  excluding Chinese public holidays"). DeepSeek has no cache-write charge:
  cache misses bill at the input price. We cannot know Chinese public
  holidays offline, so weekday peak windows always bill at peak (a slight
  overestimate on holidays, which is the safe side for the budget ledger).
  The legacy names deepseek-v4-flash / deepseek-v4-flash-vision-exp are
  "billed at the Flash price".

Prices exclude data-residency multipliers (inference_geo), fast mode, batch
and search/fetch charges, none of which Mindform uses.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from mindform.llm.base import Usage


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write_5m: float
    cache_write_1h: float


def _anthropic(inp: float, out: float, read: float) -> Price:
    return Price(input=inp, output=out, cache_read=read, cache_write_5m=inp * 1.25, cache_write_1h=inp * 2.0)


def _deepseek(miss: float, hit: float, out: float) -> Price:
    # No cache writes on DeepSeek: a miss is billed as plain input.
    return Price(input=miss, output=out, cache_read=hit, cache_write_5m=miss, cache_write_1h=miss)


# Base (or, for DeepSeek, peak) rates.
PRICES: dict[str, Price] = {
    # Anthropic
    "claude-opus-5-5": _anthropic(4.00, 20.00, 0.20),
    "claude-sonnet-5-5": _anthropic(2.00, 10.00, 0.20),
    "claude-haiku-5-5": _anthropic(0.10, 0.50, 0.01),  # prompts <= 100K tokens
    # Possible server-side refusal-fallback targets for Opus 5.5 / Sonnet 5.5 (billed at their own rates).
    "claude-opus-5": _anthropic(5.00, 25.00, 0.50),
    "claude-opus-4-8": _anthropic(5.00, 25.00, 0.50),
    "claude-sonnet-5": _anthropic(2.00, 10.00, 0.20),
    "claude-haiku-4-5": _anthropic(1.00, 5.00, 0.10),
    # DeepSeek, peak rates
    "deepseek-flash": _deepseek(miss=0.30, hit=0.006, out=1.20),
    "deepseek-v4-pro": _deepseek(miss=1.32, hit=0.044, out=3.96),
}

# Long-context rate cards: (threshold on total prompt tokens, price above it).
LONG_CONTEXT: dict[str, tuple[int, Price]] = {
    "claude-haiku-5-5": (100_000, _anthropic(0.50, 2.50, 0.05)),
}

# DeepSeek off-peak rates (half of peak).
OFF_PEAK: dict[str, Price] = {
    "deepseek-flash": _deepseek(miss=0.15, hit=0.003, out=0.60),
    "deepseek-v4-pro": _deepseek(miss=0.66, hit=0.022, out=1.98),
}

ALIASES: dict[str, str] = {
    "deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-flash-vision-exp": "deepseek-flash",
}

# Peak windows in UTC hours [start, end), Monday-Friday.
DEEPSEEK_PEAK_HOURS_UTC: tuple[tuple[int, int], ...] = ((1, 4), (6, 10))


class UnknownModel(KeyError):
    """No price is known for this model; refuse rather than record $0."""


def canonical(model: str) -> str:
    """'anthropic:claude-opus-5-5' -> 'claude-opus-5-5'; resolves legacy aliases."""
    bare = model.split(":", 1)[1] if ":" in model else model
    return ALIASES.get(bare, bare)


def deepseek_is_peak(at: datetime) -> bool:
    at = at.astimezone(UTC) if at.tzinfo else at.replace(tzinfo=UTC)
    if at.weekday() >= 5:  # Saturday, Sunday
        return False
    return any(start <= at.hour < end for start, end in DEEPSEEK_PEAK_HOURS_UTC)


def price_for(model: str, usage: Usage | None = None, *, at: datetime | None = None) -> Price:
    m = canonical(model)
    if m not in PRICES:
        raise UnknownModel(f"no price for model {model!r}; add it to mindform.llm.pricing")
    price = PRICES[m]
    if usage is not None and m in LONG_CONTEXT:
        threshold, long_price = LONG_CONTEXT[m]
        if usage.total_input > threshold:
            price = long_price
    if m in OFF_PEAK and not deepseek_is_peak(at or datetime.now(UTC)):
        price = OFF_PEAK[m]
    return price


def cost_usd(model: str, usage: Usage, *, at: datetime | None = None, strict: bool = False) -> float:
    """Cost of one request. `at` (default: now) only matters for time-of-day pricing.

    For a model without a price (e.g. a server-side fallback target) the most expensive known rates are used
    and a warning is logged, so a response that was already billed is never left out of the ledger.
    """
    try:
        p = price_for(model, usage, at=at)
    except UnknownModel:
        if strict:
            raise
        logging.getLogger("mindform.llm.pricing").warning("no price for %r; charging the dearest known rates", model)
        p = max((price_for(m, usage, at=at) for m in PRICES), key=lambda x: x.output)
    write_1h = min(usage.cache_write_1h_tokens, usage.cache_write_tokens)
    write_5m = usage.cache_write_tokens - write_1h
    total = (
        usage.input_tokens * p.input
        + usage.output_tokens * p.output
        + usage.cache_read_tokens * p.cache_read
        + write_5m * p.cache_write_5m
        + write_1h * p.cache_write_1h
    )
    return total / 1_000_000
