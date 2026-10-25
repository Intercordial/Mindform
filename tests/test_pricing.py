from datetime import UTC, datetime

import pytest

from mindform.llm.base import Usage
from mindform.llm.pricing import PRICES, UnknownModel, cost_usd, deepseek_is_peak, price_for

MON_PEAK = datetime(2026, 10, 26, 2, 30, tzinfo=UTC)  # Monday 02:30 UTC
MON_OFF = datetime(2026, 10, 26, 5, 0, tzinfo=UTC)  # Monday 05:00 UTC (between windows)
SAT = datetime(2026, 10, 31, 2, 30, tzinfo=UTC)  # Saturday


def test_opus_5_5_all_components():
    u = Usage(
        input_tokens=1000, output_tokens=500, cache_read_tokens=2000, cache_write_tokens=1000, cache_write_1h_tokens=400
    )
    # 1000*4 + 500*20 + 2000*0.20 + 600*5 (5m write) + 400*8 (1h write)
    assert cost_usd("claude-opus-5-5", u) == pytest.approx(20600 / 1e6)


def test_anthropic_write_multipliers_and_reads():
    p = PRICES["claude-opus-5-5"]
    assert (p.cache_write_5m, p.cache_write_1h, p.cache_read) == (5.0, 8.0, 0.20)
    assert PRICES["claude-sonnet-5-5"].cache_read == 0.20  # claude-api skill (models.md); the higher figure is the safe side
    h = PRICES["claude-haiku-5-5"]
    assert (h.input, h.output, h.cache_read, h.cache_write_5m, h.cache_write_1h) == pytest.approx(
        (0.10, 0.50, 0.01, 0.125, 0.20)
    )


def test_haiku_long_context_card_counts_cached_tokens():
    short = Usage(input_tokens=50_000, cache_read_tokens=50_000, output_tokens=1000)
    long = Usage(input_tokens=50_001, cache_read_tokens=50_000, output_tokens=1000)
    assert price_for("claude-haiku-5-5", short).input == 0.10
    assert price_for("claude-haiku-5-5", long).input == 0.50
    assert cost_usd("claude-haiku-5-5", long) == pytest.approx((50_001 * 0.50 + 50_000 * 0.05 + 1000 * 2.50) / 1e6)


def test_backend_prefix_is_accepted():
    u = Usage(input_tokens=1_000_000)
    assert cost_usd("anthropic:claude-opus-5-5", u) == pytest.approx(4.0)


def test_unknown_model_raises_when_strict_and_is_charged_dearly_otherwise():
    with pytest.raises(UnknownModel):
        cost_usd("gpt-9", Usage(input_tokens=1), strict=True)
    # a response that was already billed (e.g. by a fallback model) is still accounted, at the dearest rate
    u = Usage(input_tokens=1_000_000)
    assert cost_usd("gpt-9", u) >= max(cost_usd(m, u) for m in ("claude-opus-5-5", "claude-haiku-5-5"))


def test_deepseek_peak_and_off_peak():
    assert deepseek_is_peak(MON_PEAK)
    assert not deepseek_is_peak(MON_OFF)
    assert not deepseek_is_peak(SAT)
    u = Usage(input_tokens=1_000_000, cache_read_tokens=1_000_000, output_tokens=1_000_000)
    assert cost_usd("deepseek-flash", u, at=MON_PEAK) == pytest.approx(0.30 + 0.006 + 1.20)
    assert cost_usd("deepseek-flash", u, at=MON_OFF) == pytest.approx(0.15 + 0.003 + 0.60)
    assert cost_usd("deepseek-v4-pro", u, at=SAT) == pytest.approx(0.66 + 0.022 + 1.98)


def test_deepseek_legacy_name_billed_as_flash():
    u = Usage(input_tokens=1_000_000)
    assert cost_usd("deepseek-v4-flash", u, at=MON_PEAK) == cost_usd("deepseek:deepseek-flash", u, at=MON_PEAK)


def test_1h_part_is_clipped_to_total_writes():
    u = Usage(cache_write_tokens=100, cache_write_1h_tokens=500)
    assert cost_usd("claude-opus-5-5", u) == pytest.approx(100 * 8 / 1e6)
