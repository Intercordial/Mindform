"""A small asyncio-native reactive core.

Ported in spirit from rxplus/dhproto ("lecture mode"): publishers never block,
each subscriber owns a bounded buffer with an explicit overflow policy and
absorbs its own losses. Everything runs on one event loop, so there are no
locks and no threads.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Dropped[T]:
    """Marker returned by `Buffer.push` when an item was lost to overflow."""

    item: T


class Buffer[T]:
    """A bounded FIFO buffer with an overflow policy.

    `push` never blocks and never raises: it returns `Dropped(item)` for the
    item that was lost (the oldest for DropOld, the incoming one for DropNew),
    or None if nothing was lost.
    """

    policy: str = "abstract"

    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self._items: deque[T] = deque()
        self._capacity = capacity
        self.dropped = 0  # total items lost since creation

    @property
    def capacity(self) -> int:
        return self._capacity

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[T]:
        return iter(self._items)

    def push(self, item: T) -> Dropped[T] | None:
        raise NotImplementedError

    def drain(self) -> list[T]:
        items = list(self._items)
        self._items.clear()
        return items

    def _record_drop(self, item: T) -> Dropped[T]:
        self.dropped += 1
        return Dropped(item)


class DropOld(Buffer[T]):
    """Keep the newest `capacity` items; evict the oldest on overflow."""

    policy = "drop_old"

    def push(self, item: T) -> Dropped[T] | None:
        lost = None
        if len(self._items) >= self._capacity:
            lost = self._record_drop(self._items.popleft())
        self._items.append(item)
        return lost


class DropNew(Buffer[T]):
    """Keep the oldest `capacity` items; reject incoming items on overflow."""

    policy = "drop_new"

    def push(self, item: T) -> Dropped[T] | None:
        if len(self._items) >= self._capacity:
            return self._record_drop(item)
        self._items.append(item)
        return None


class Latest(DropOld[T]):
    """Conflate to the single newest item (DropOld with capacity 1)."""

    policy = "latest"

    def __init__(self, capacity: int = 1) -> None:
        super().__init__(1)


class KeepAll(DropOld[T]):
    """Keep everything up to a large safety cap; beyond it, evict the oldest.

    Used for streams where nothing should be lost in normal operation (chat
    messages, alarms). The cap only exists so a runaway producer cannot grow
    memory without bound; drops are counted and reported.
    """

    policy = "keep_all"

    def __init__(self, capacity: int = 200) -> None:
        super().__init__(capacity)


def make_buffer(spec: str) -> Buffer:
    """Build a buffer from a policy spec: "latest", "keep_all[:N]", "drop_old:N", "drop_new:N"."""
    name, _, arg = spec.partition(":")
    n = int(arg) if arg else None
    if name == "latest":
        return Latest()
    if name == "keep_all":
        return KeepAll(n or 200)
    if name == "drop_old":
        return DropOld(n or 1)
    if name == "drop_new":
        return DropNew(n or 1)
    raise ValueError(f"unknown overflow policy: {spec!r}")


class Channel[T]:
    """A buffer plus an awaitable "not empty" signal, for a single consumer."""

    def __init__(self, buffer: Buffer[T]) -> None:
        self.buffer = buffer
        self._event = asyncio.Event()
        self._closed = False

    def send_nowait(self, item: T) -> Dropped[T] | None:
        if self._closed:
            return Dropped(item)
        lost = self.buffer.push(item)
        self._event.set()
        return lost

    async def recv_all(self) -> list[T]:
        """Wait until at least one item is buffered, then drain everything."""
        while not len(self.buffer):
            if self._closed:
                return []
            self._event.clear()
            await self._event.wait()
        return self.buffer.drain()

    def close(self) -> None:
        self._closed = True
        self._event.set()


class Stream[T]:
    """A hot multicast stream. `publish` fans out to every subscriber callback.

    Subscribers are plain callables; a subscriber that wants buffering wraps a
    Channel's `send_nowait`. Exceptions in one subscriber do not affect others.
    """

    def __init__(self) -> None:
        self._subs: list[Callable[[T], object]] = []
        self.on_error: Callable[[BaseException], None] | None = None

    def subscribe(self, fn: Callable[[T], object]) -> Callable[[], None]:
        self._subs.append(fn)

        def dispose() -> None:
            if fn in self._subs:
                self._subs.remove(fn)

        return dispose

    def publish(self, item: T) -> None:
        for fn in list(self._subs):
            try:
                fn(item)
            except Exception as exc:  # noqa: BLE001 - isolate subscribers
                if self.on_error:
                    self.on_error(exc)


class Coalescer[T]:
    """Merge items that arrive close together into one batch.

    A batch is emitted `quiet_s` after the last item, or `max_wait_s` after the first one, whichever comes first.
    Used to turn a stream of speech-recognition segments into one utterance per pause, so an expensive call (a
    wake of the mind) is triggered once per thing said rather than once per recognized fragment.
    """

    def __init__(self, emit: Callable[[list[T]], object], quiet_s: float = 1.2, max_wait_s: float = 8.0) -> None:
        self.emit = emit
        self.quiet_s = quiet_s
        self.max_wait_s = max_wait_s
        self._items: list[T] = []
        self._first = 0.0
        self._timer: asyncio.TimerHandle | None = None

    def push(self, item: T) -> None:
        loop = asyncio.get_running_loop()
        now = loop.time()
        if not self._items:
            self._first = now
        self._items.append(item)
        if self._timer:
            self._timer.cancel()
        delay = min(self.quiet_s, max(0.0, self._first + self.max_wait_s - now))
        self._timer = loop.call_later(delay, self.flush)

    def flush(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        items, self._items = self._items, []
        if items:
            self.emit(items)

    def __len__(self) -> int:
        return len(self._items)
