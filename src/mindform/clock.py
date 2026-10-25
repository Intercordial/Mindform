"""Clocks. Environments and the mind never call time.time()/asyncio.sleep directly."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo


class Clock:
    def __init__(self, tz: str | None = None) -> None:
        self.tz = ZoneInfo(tz) if tz else datetime.now().astimezone().tzinfo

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
