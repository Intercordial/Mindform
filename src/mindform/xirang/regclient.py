"""RegistryClient: a connection to a registry node and a local replica of its state (design M7 3.6).

The client fetches the genesis, subscribes to the log from the replica's next height and applies every entry the
node pushes with `RegistryState.apply`, so the replica verifies each record (signatures included, lapses too)
exactly as the node did ([X-9]). It reconnects with backoff and resubscribes from where the replica stopped.

Usage convention: whoever signs records submits one, then waits with `until_height(entry["height"])` before the
next, so that `next_seq` and the replica's state build on the applied entry.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

import aiohttp

from mindform.clock import Clock
from mindform.xirang.geometry import Plot
from mindform.xirang.records import DOCS, Rejected
from mindform.xirang.registry import Genesis, GenesisError, RegistryState

log = logging.getLogger("mindform.xirang.regclient")

MAX_FRAME = 8 * 1024 * 1024
REQUEST_TIMEOUT_S = 30.0
HELLO_TIMEOUT_S = 10.0
BACKOFF_S = (1.0, 30.0)
REQUESTS_PER_S = 19  # stay under the node's 20 per second and connection


class RegistryError(Exception):
    """A request the node did not answer with ok (`code`: bad_request, rate_limited, unavailable, timeout, ...)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


class _Fatal(Exception):
    """The node cannot be followed (another world, or an entry the replica refuses)."""


class RegistryClient:
    def __init__(self, url: str, clock: Clock, *, request_timeout: float = REQUEST_TIMEOUT_S) -> None:
        self.url = url
        self.clock = clock
        self.request_timeout = request_timeout
        self.genesis: Genesis | None = None
        self.state: RegistryState | None = None  # the local replica
        self.on_entry: list[Callable[[dict[str, Any]], None]] = []
        self.connected = False
        self.error: str | None = None  # why the client stopped following, if it did
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._session: aiohttp.ClientSession | None = None
        self._task: asyncio.Task | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._rid = 0
        self._target = 0  # the node's height when the current connection opened
        self._advanced = asyncio.Event()
        self._submitted: dict[str, int] = {}
        self._sent: list[float] = []  # send times (monotonic) within the last second
        self._stopping = False

    @property
    def world(self) -> str | None:
        return self.genesis.world if self.genesis else None

    # ---- lifecycle --------------------------------------------------------------------------------
    async def start(self) -> None:
        """Start following the node in the background (connect, genesis, subscribe; reconnect with backoff)."""
        if self._task is None:
            self._stopping = False
            self._session = aiohttp.ClientSession()
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._session is not None:
            await self._session.close()
            self._session = None
        self.connected = False

    async def ready(self, timeout: float = 10.0) -> None:
        """Wait until the replica has caught up with the node's height at connect time (TimeoutError)."""
        await self._wait(
            lambda: self.connected and self.state is not None and self.state.height >= self._target, timeout
        )

    async def until_height(self, height: int, timeout: float = 10.0) -> None:
        """Wait until the replica has applied the entry at `height` (TimeoutError)."""
        await self._wait(lambda: self.state is not None and self.state.height >= height, timeout)

    async def _wait(self, done: Callable[[], bool], timeout: float) -> None:
        async with asyncio.timeout(timeout):
            while not done():
                if self.error:
                    raise RegistryError("unavailable", self.error)
                await self._advanced.wait()

    def _notify(self) -> None:
        moved, self._advanced = self._advanced, asyncio.Event()
        moved.set()

    async def _run(self) -> None:
        delay = BACKOFF_S[0]
        while not self._stopping:
            try:
                await self._follow()
                delay = BACKOFF_S[0]
            except asyncio.CancelledError:
                raise
            except _Fatal as e:
                self.error = str(e)
                log.error("registry %s: %s; no longer following", self.url, e)
                self._notify()
                return
            except Exception as e:
                log.info("registry %s: %r", self.url, e)
            if self._stopping:
                return
            await self.clock.sleep(delay)
            delay = min(delay * 2, BACKOFF_S[1])

    async def _follow(self) -> None:
        """One connection: hello, genesis, subscribe from the replica's next height, then entries until it ends."""
        assert self._session is not None
        ws = await self._session.ws_connect(self.url, max_msg_size=MAX_FRAME, heartbeat=30)
        reader: asyncio.Task | None = None
        try:
            msg = await ws.receive(timeout=HELLO_TIMEOUT_S)
            hello = json.loads(msg.data) if msg.type == aiohttp.WSMsgType.TEXT else None
            if not isinstance(hello, dict) or hello.get("t") != "hello" or not isinstance(hello.get("height"), int):
                raise ConnectionError("the node did not say hello")
            self._ws = ws
            reader = asyncio.create_task(self._read(ws))
            try:
                genesis = Genesis.parse((await self.request("genesis"))["genesis"])
            except GenesisError as e:
                raise _Fatal(f"the node's genesis is invalid: {e}") from e
            if genesis.world != hello.get("world") or (self.genesis and genesis.world != self.genesis.world):
                raise _Fatal("the node serves another world")
            if self.genesis is None:
                self.genesis, self.state = genesis, RegistryState.initial(genesis)
            assert self.state is not None
            if hello["height"] < self.state.height:  # an acknowledged entry is never lost: this is another log
                raise _Fatal(f"the node's log ({hello['height']}) is behind the replica ({self.state.height})")
            self._target = hello["height"]
            await self.request("subscribe", **{"from": self.state.height + 1})
            self.connected = True
            self._notify()
            await reader  # until the connection closes (or the replica refuses an entry)
        finally:
            self.connected = False
            self._ws = None
            if reader is not None and not reader.done():
                reader.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reader
            with contextlib.suppress(Exception):
                await ws.close()
            self._notify()

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                kind = data.get("t")
                if kind in ("ok", "err"):
                    fut = self._pending.pop(data.get("rid"), None) if isinstance(data.get("rid"), str) else None
                    if fut is not None and not fut.done():
                        fut.set_result(data)
                elif kind == "entry":
                    self._apply(data.get("entry"))
        finally:
            self._ws = None  # no new requests on this connection
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RegistryError("unavailable", "the connection to the registry closed"))
            self._pending.clear()

    def _apply(self, entry: Any) -> None:
        state = self.state
        if state is None or not isinstance(entry, dict) or not isinstance(entry.get("height"), int):
            return
        if entry["height"] <= state.height:
            return  # already applied (a resubscription overlaps)
        try:
            state.apply(entry["record"], entry["height"], entry["time"])
        except (Rejected, ValueError, KeyError, TypeError) as e:
            raise _Fatal(f"the replica refuses entry {entry.get('height')}: {e}") from e
        self._notify()
        for callback in list(self.on_entry):
            try:
                callback(entry)
            except Exception:
                log.exception("on_entry callback failed")

    # ---- requests ---------------------------------------------------------------------------------
    async def _pace(self) -> None:
        """Keep under the node's per-connection request rate (a real-time limit, so real time here too)."""
        while True:
            now = time.monotonic()
            self._sent = [t for t in self._sent if t > now - 1.0]
            if len(self._sent) < REQUESTS_PER_S:
                self._sent.append(now)
                return
            await asyncio.sleep(self._sent[0] + 1.0 - now)

    async def _exchange(self, t: str, fields: dict[str, Any]) -> dict[str, Any]:
        if self._ws is None or self._ws.closed:
            raise RegistryError("unavailable", "not connected to the registry")
        await self._pace()
        ws = self._ws  # again: the connection may have closed while pacing (no reply would ever come)
        if ws is None or ws.closed:
            raise RegistryError("unavailable", "not connected to the registry")
        self._rid += 1
        rid = str(self._rid)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await ws.send_str(json.dumps({"t": t, "rid": rid, **fields}, ensure_ascii=False))
            async with asyncio.timeout(self.request_timeout):
                return await fut
        except TimeoutError as e:
            raise RegistryError("timeout", f"no answer to {t}") from e
        except (ConnectionError, aiohttp.ClientError) as e:
            raise RegistryError("unavailable", str(e)) from e
        finally:
            self._pending.pop(rid, None)

    async def request(self, t: str, **fields: Any) -> dict[str, Any]:
        """Send a request; the reply's fields (RegistryError if the node answers with an error)."""
        reply = await self._exchange(t, fields)
        if reply.get("t") != "ok":
            raise RegistryError(str(reply.get("code")), str(reply.get("error", "")))
        return {k: v for k, v in reply.items() if k not in ("t", "rid")}

    async def submit(self, record: dict[str, Any]) -> dict[str, Any]:
        """Submit a signed record; returns its log entry. Raises Rejected(code, message) if the node refuses it, and
        RegistryError("unavailable" | "timeout") if no answer came (the record may then still be in the log: wait for
        the replica before signing the next one with `next_seq`)."""
        reply = await self._exchange("submit", {"record": record})
        if reply.get("t") != "ok":
            raise Rejected(str(reply.get("code")), str(reply.get("error", "")))
        signer, seq = record.get("signer"), record.get("seq")
        if isinstance(signer, str) and isinstance(seq, int):
            self._submitted[signer] = max(self._submitted.get(signer, 0), seq)
        return reply["entry"]

    def next_seq(self, key: str) -> int:
        """The seq for the next record by `key`: past both the replica and what this client submitted."""
        known = self.state.seq.get(key, 0) if self.state else 0
        return max(known, self._submitted.get(key, 0)) + 1

    async def plots(self, lo: Sequence[int], hi: Sequence[int]) -> list[dict[str, Any]]:
        """Views of the plots in the rectangle lo..hi (at most 33x33; free and suspended plots left out)."""
        return (await self.request("plots", **{"from": list(lo), "to": list(hi)}))["plots"]

    async def plot(self, plot: Sequence[int]) -> dict[str, Any] | None:
        return (await self.request("plot", plot=list(plot)))["plot"]

    async def log(self, start: int = 1, limit: int = 1000) -> list[dict[str, Any]]:
        return (await self.request("log", **{"from": start, "limit": limit}))["entries"]

    async def doc(self, name_or_hash: str) -> dict[str, Any] | None:
        field = "name" if name_or_hash in DOCS else "hash"
        return (await self.request("doc", **{field: name_or_hash}))["doc"]

    async def put_doc(self, doc: dict[str, Any]) -> str:
        return (await self.request("put_doc", doc=doc))["hash"]

    async def snapshot(self, plot: Plot | Sequence[int] | None = None, hash: str | None = None) -> dict | None:
        """A plot's latest snapshot (a ruin's kept one), or a snapshot by hash; None for suspended plots."""
        fields = {"plot": list(plot)} if plot is not None else {"hash": hash}
        return (await self.request("snapshot", **fields))["snapshot"]

    async def put_snapshot(self, snapshot: dict[str, Any]) -> str:
        return (await self.request("put_snapshot", snapshot=snapshot))["hash"]

    async def probes(self, plot: Sequence[int] | None = None, hash: str | None = None) -> list[list[Any]] | None:
        """A plot's probes in its current window, or the full list behind a lapse's evidence (by hash)."""
        fields = {"plot": list(plot)} if plot is not None else {"hash": hash}
        return (await self.request("probes", **fields))["probes"]
