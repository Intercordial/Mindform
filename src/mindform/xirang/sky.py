"""Time of day in a plot: daylight, time buckets and sky words (from the plot's UTC offset)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta


def daylight_at(hour: float) -> float:
    """0 at night, 1 at midday, smooth dawn (5-8 h) and dusk (16-19 h)."""
    if hour < 5 or hour >= 19:
        return 0.0
    if hour < 8:
        return 0.5 - 0.5 * math.cos(math.pi * (hour - 5) / 3)
    if hour < 16:
        return 1.0
    return 0.5 + 0.5 * math.cos(math.pi * (hour - 16) / 3)


def time_bucket(hour: float) -> str:
    """dawn / day / dusk / night, for ambient events."""
    if 5 <= hour < 8:
        return "dawn"
    if 8 <= hour < 17:
        return "day"
    if 17 <= hour < 19.5:
        return "dusk"
    return "night"


def sky_word(daylight: float, hour: float) -> str:
    if daylight <= 0.02:
        return "night"
    if daylight >= 0.98:
        return "daylight"
    return "dawn" if hour < 12 else "dusk"


def plot_time(ts: float, utc_offset_min: int) -> datetime:
    """Local time in a plot with the given UTC offset (minutes)."""
    return datetime.fromtimestamp(ts, UTC) + timedelta(minutes=utc_offset_min)


def local_hour(ts: float, utc_offset_min: int) -> float:
    t = plot_time(ts, utc_offset_min)
    return t.hour + t.minute / 60 + t.second / 3600
