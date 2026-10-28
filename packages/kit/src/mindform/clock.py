"""Clocks. Environments and the mind never call time.time()/asyncio.sleep directly."""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def local_timezone_name() -> str | None:
    """The host's IANA zone name (from TZ, /etc/timezone or the /etc/localtime link), if it can be found."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz and "/" in tz:
        return tz
    try:
        name = Path("/etc/timezone").read_text().strip()
        if name:
            return name
    except OSError:
        pass
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return None


def resolve_zone(name: str | None) -> tzinfo:
    """A zone with daylight-saving rules; a fixed offset only as the last resort."""
    for cand in (name, local_timezone_name()):
        if cand:
            try:
                return ZoneInfo(cand)
            except (ZoneInfoNotFoundError, ValueError):
                continue
    return datetime.now().astimezone().tzinfo or UTC


class Clock:
    def __init__(self, tz: str | None = None) -> None:
        self.tz = resolve_zone(tz)

    def now(self) -> float:
        return time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    def local(self, ts: float | None = None) -> datetime:
        return datetime.fromtimestamp(self.now() if ts is None else ts, self.tz)


class ScaledClock(Clock):
    """A clock that runs `factor` times faster than real time (for tests).

    Virtual time starts at the real current time; sleeping N virtual seconds
    takes N / factor real seconds.
    """

    def __init__(self, factor: float, tz: str | None = None, start: float | None = None) -> None:
        super().__init__(tz)
        self.factor = factor
        self._real0 = time.monotonic()
        self._virt0 = time.time() if start is None else start

    def now(self) -> float:
        return self._virt0 + (time.monotonic() - self._real0) * self.factor

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds) / self.factor)


class ManualClock(Clock):
    """A clock that only moves when told to (for tests of days-long rules: offers, lapses, grace periods).

    `sleep` returns once `advance` has moved the time past the sleeper's deadline.
    """

    def __init__(self, start: float = 1_800_000_000.0, tz: str | None = "UTC") -> None:
        super().__init__(tz)
        self.t = float(start)
        self._moved = asyncio.Event()

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        deadline = self.t + max(0.0, seconds)
        while self.t < deadline:
            await self._moved.wait()

    async def advance(self, seconds: float) -> None:
        """Move the time forward and let every sleeper whose deadline passed run."""
        self.t += max(0.0, seconds)
        moved, self._moved = self._moved, asyncio.Event()  # sleepers wake on the old event, then wait on the new
        moved.set()
        for _ in range(5):
            await asyncio.sleep(0)
