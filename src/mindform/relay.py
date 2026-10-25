"""A minimal message relay between minds (local WebSocket server + client).

The relay only routes opaque envelopes by recipient name and queues them for
offline recipients. It never interprets envelope contents: confidentiality and
authenticity of messages are end-to-end concerns of the communication
environment's codec. The relay does authenticate *names*: a client that has an
identity key proves it on connect, and the relay binds the name to that key on
first use, so nobody else can register under that name afterwards.

Protocol (JSON text frames on /relay):
    relay  -> client {"type": "challenge", "nonce": "<b64, 32 bytes>"}         (on connect)
    client -> relay  {"type": "hello", "name": "<name>"}                       (unauthenticated)
    client -> relay  {"type": "hello", "name": "<name>", "key": "<b64>", "sig": "<b64>"}
                     sig = Ed25519(hello_message(nonce, name)) with the identity key
    relay  -> client {"type": "welcome"}                                       (registered)
    client -> relay  {"type": "send", "to": "<name>", "envelope": {...}}
    relay  -> client {"type": "deliver", "envelope": {...}}
    relay  -> client {"type": "presence", "online": [...]}
    relay  -> client {"type": "error", "error": "..."}
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import aiohttp
from aiohttp import web

from mindform.identity import b64, fingerprint, unb64, verify

log = logging.getLogger("mindform.relay")

NAME_RE = re.compile(r"^[a-z][a-z0-9_\-]{0,31}$")
MAX_FRAME = 64 * 1024
NONCE_BYTES = 32
HELLO_DOMAIN = b"mindform-relay-hello\n"
SEND_TIMEOUT_S = 10.0
HELLO_TIMEOUT_S = 15.0
OUTBOX_LIMIT = 200

Authenticator = Callable[[bytes], Awaitable[tuple[str, str]]]  # nonce -> (public key b64, signature b64)


def hello_message(nonce: bytes, name: str) -> bytes:
    """What a client signs to log in: domain-separated, so it can never pass as any other signed data."""
    return HELLO_DOMAIN + nonce + b"\n" + name.encode()


class RelayRefused(Exception):
    """The relay answered the hello with an error."""


class RelayServer:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8771,
        queue_limit: int = 200,
        *,
        names: Iterable[str] = (),
        max_queued: int = 2000,
        max_queued_bytes: int = 32 * 1024 * 1024,
        max_names: int = 1000,
    ) -> None:
        self.host = host
        self.port = port
        self.queue_limit = queue_limit  # per recipient (the oldest is dropped beyond it)
        self.max_queued = max_queued  # all recipients together (new envelopes are refused beyond it)
        self.max_queued_bytes = max_queued_bytes
        self.max_names = max_names
        self.clients: dict[str, web.WebSocketResponse] = {}
        self.queues: dict[str, deque[tuple[dict[str, Any], int]]] = {}
        self.registered: set[str] = set(names)  # names we queue for: registered once, or announced by the host
        self.bindings: dict[str, str] = {}  # name -> public key, bound on the first authenticated hello
        self.queued = 0
        self.queued_bytes = 0
        self.delivered = 0
        self.dropped = 0  # oldest envelopes dropped from a full per-recipient queue
        self.refused = 0  # envelopes refused (unknown recipient, relay queue full)
        self.on_route: Callable[[str, dict[str, Any]], None] | None = None  # observer of every routed envelope
        self._runner: web.AppRunner | None = None
        self._register_lock = asyncio.Lock()
        self._closing: set[asyncio.Task] = set()

    @property
    def url(self) -> str:
        return f"ws://{self.host}:{self.port}/relay"

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/relay", self._handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:  # pick up the ephemeral port
            sock = site._server.sockets[0]  # type: ignore[union-attr]
            self.port = sock.getsockname()[1]
        log.info("relay listening on %s", self.url)

    async def stop(self) -> None:
        for ws in list(self.clients.values()):
            with contextlib.suppress(Exception):
                await ws.close()
        if self._runner:
            await self._runner.cleanup()

    # ---- connections -------------------------------------------------------------------
    async def _handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_FRAME)
        await ws.prepare(request)
        nonce = os.urandom(NONCE_BYTES)
        name: str | None = None
        try:
            await ws.send_json({"type": "challenge", "nonce": b64(nonce)})
            async for raw in ws:
                if raw.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    msg = json.loads(raw.data)
                except json.JSONDecodeError:
                    msg = None
                if not isinstance(msg, dict):
                    await ws.send_json({"type": "error", "error": "invalid json"})
                    continue
                kind = msg.get("type")
                if kind == "hello":
                    if name is not None:
                        await ws.send_json({"type": "error", "error": f"this connection is already {name!r}"})
                        continue
                    error = await self._register(ws, msg, nonce)
                    if error:
                        await ws.send_json({"type": "error", "error": error})
                    else:
                        name = msg["name"]
                elif kind == "send":
                    if name is None:
                        await ws.send_json({"type": "error", "error": "say hello first"})
                        continue
                    to = msg.get("to")
                    env = msg.get("envelope")
                    if not isinstance(to, str) or not NAME_RE.match(to) or not isinstance(env, dict):
                        await ws.send_json({"type": "error", "error": "bad send"})
                        continue
                    error = await self._route(to, env, len(raw.data.encode()))
                    if error:
                        await ws.send_json({"type": "error", "error": error})
        finally:
            if name is not None and self.clients.get(name) is ws:
                del self.clients[name]
                await self._broadcast_presence()
        return ws

    async def _register(self, ws: web.WebSocketResponse, msg: dict[str, Any], nonce: bytes) -> str | None:
        """Authenticate a hello, take over an older connection of the same name, deliver its queue."""
        name, key, sig = msg.get("name"), msg.get("key"), msg.get("sig")
        if not isinstance(name, str) or not NAME_RE.match(name):
            return "invalid name"
        if key is not None or sig is not None:
            try:
                ok = (
                    isinstance(key, str)
                    and isinstance(sig, str)
                    and verify(key, hello_message(nonce, name), unb64(sig))
                )
            except ValueError:
                ok = False
            if not ok:
                return "authentication failed"
        async with self._register_lock:
            bound = self.bindings.get(name)
            if bound is not None and key != bound:
                return f"name {name!r} is bound to another key" if key else f"name {name!r} requires authentication"
            if name not in self.registered and len(self.registered) >= self.max_names:
                return "relay is full"
            if key is not None and bound is None:
                self.bindings[name] = key
                log.info("relay: %s is now bound to key %s", name, fingerprint(key))
            self.registered.add(name)
            old = self.clients.pop(name, None)
            if old is not None and old is not ws:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(old.close(), SEND_TIMEOUT_S)
            if not await self._write(ws, {"type": "welcome"}) or not await self._drain(name, ws):
                self._close_later(ws)
                return None
            self.clients[name] = ws  # only now: envelopes that arrived meanwhile were queued behind the old ones
        await self._broadcast_presence()
        return None

    # ---- routing -----------------------------------------------------------------------
    async def _route(self, to: str, env: dict[str, Any], size: int) -> str | None:
        if self.on_route:
            self.on_route(to, env)
        target = self.clients.get(to)
        if target is not None:
            if await self._write(target, {"type": "deliver", "envelope": env}):
                self.delivered += 1
                return None
            if self.clients.get(to) is target:  # broken connection: later envelopes must queue behind this one
                del self.clients[to]
                self._close_later(target)
                await self._broadcast_presence()
        if to not in self.registered:
            self.refused += 1
            return f"unknown recipient {to!r}"
        return self._enqueue(to, env, size)

    def _enqueue(self, to: str, env: dict[str, Any], size: int) -> str | None:
        if self.queued >= self.max_queued or self.queued_bytes + size > self.max_queued_bytes:
            self.refused += 1
            log.warning(
                "relay queue full (%d envelopes, %d bytes): refused an envelope for %s",
                self.queued,
                self.queued_bytes,
                to,
            )
            return "relay queue is full"
        q = self.queues.setdefault(to, deque())
        if len(q) >= self.queue_limit:
            _, old_size = q.popleft()
            self.queued -= 1
            self.queued_bytes -= old_size
            self.dropped += 1
        q.append((env, size))
        self.queued += 1
        self.queued_bytes += size
        return None

    async def _drain(self, name: str, ws: web.WebSocketResponse) -> bool:
        """Deliver the queue of `name` in order; an envelope leaves the queue only once it was written."""
        q = self.queues.get(name)
        while q:
            item = q[0]
            if not await self._write(ws, {"type": "deliver", "envelope": item[0]}):
                return False
            if q and q[0] is item:  # (it may have been dropped meanwhile by an overflowing queue)
                q.popleft()
                self.queued -= 1
                self.queued_bytes -= item[1]
            self.delivered += 1
        if q is not None and not q and self.queues.get(name) is q:
            del self.queues[name]
        return True

    async def _write(self, ws: web.WebSocketResponse, frame: dict[str, Any]) -> bool:
        if ws.closed:
            return False
        try:
            await asyncio.wait_for(ws.send_json(frame), SEND_TIMEOUT_S)
            return True
        except Exception as exc:  # noqa: BLE001 - any transport failure means "not delivered"
            log.info("relay write failed: %s", exc)
            return False

    def _close_later(self, ws: web.WebSocketResponse) -> None:
        async def close() -> None:
            with contextlib.suppress(Exception):
                await ws.close()

        task = asyncio.get_running_loop().create_task(close())
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def _broadcast_presence(self) -> None:
        msg = {"type": "presence", "online": sorted(self.clients)}
        for ws in list(self.clients.values()):
            await self._write(ws, msg)


class RelayClient:
    """Keeps a connection to a relay, reconnecting with backoff; sends are buffered while not connected.

    `connected` is set only after the relay welcomed this client and the buffered
    sends were flushed (in order, under the same lock `send` uses), so it is true
    exactly when a new `send` goes straight to the relay behind everything sent before.
    """

    def __init__(
        self,
        url: str,
        name: str,
        on_envelope: Callable[[dict[str, Any]], None],
        on_presence: Callable[[list[str]], None] | None = None,
        authenticate: Authenticator | None = None,
    ) -> None:
        self.url = url
        self.name = name
        self.on_envelope = on_envelope
        self.on_presence = on_presence
        self.authenticate = authenticate
        self.online: list[str] = []
        self.connected = asyncio.Event()
        self.last_error: str | None = None  # the relay's answer to the last refused hello
        self.outbox_dropped = 0
        self._outbox: deque[dict[str, Any]] = deque()
        self._lock = asyncio.Lock()
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._task: asyncio.Task | None = None
        self._session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        self._session = aiohttp.ClientSession()
        self._task = asyncio.create_task(self._run(), name=f"relay-client:{self.name}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        self.connected.clear()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._session:
            await self._session.close()

    async def send(self, to: str, envelope: dict[str, Any]) -> bool:
        """Send now if connected (True), else buffer for the next connection (False)."""
        frame = {"type": "send", "to": to, "envelope": envelope}
        async with self._lock:
            ws = self._ws
            if ws is not None and not ws.closed and self.connected.is_set():
                try:
                    await ws.send_json(frame)
                    return True
                except Exception as exc:  # noqa: BLE001 - the connection broke: buffer and reconnect
                    log.info("relay send for %s failed: %s", self.name, exc)
                    self.connected.clear()
            self._buffer(frame)
            return False

    def _buffer(self, frame: dict[str, Any]) -> None:
        if len(self._outbox) >= OUTBOX_LIMIT:
            self._outbox.popleft()
            self.outbox_dropped += 1
            log.warning(
                "relay outbox of %s is full: dropped the oldest message (%d so far)", self.name, self.outbox_dropped
            )
        self._outbox.append(frame)

    async def _flush(self, ws: Any) -> None:
        """Send buffered frames in order; each leaves the outbox only after it was sent."""
        while self._outbox:
            await ws.send_json(self._outbox[0])
            self._outbox.popleft()

    async def _receive_json(self, ws: aiohttp.ClientWebSocketResponse) -> dict[str, Any]:
        while True:
            raw = await ws.receive()
            if raw.type in (
                aiohttp.WSMsgType.CLOSE,
                aiohttp.WSMsgType.CLOSING,
                aiohttp.WSMsgType.CLOSED,
                aiohttp.WSMsgType.ERROR,
            ):
                raise ConnectionError("relay closed the connection")
            if raw.type == aiohttp.WSMsgType.TEXT:
                msg = json.loads(raw.data)
                if isinstance(msg, dict):
                    return msg

    async def _hello(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        challenge = await asyncio.wait_for(self._receive_json(ws), HELLO_TIMEOUT_S)
        if challenge.get("type") != "challenge":
            raise RelayRefused(f"expected a challenge, got {challenge.get('type')!r}")
        hello: dict[str, Any] = {"type": "hello", "name": self.name}
        if self.authenticate is not None:
            nonce = unb64(str(challenge.get("nonce", "")))
            if len(nonce) != NONCE_BYTES:
                raise RelayRefused("malformed challenge")
            try:
                key, sig = await self.authenticate(nonce)
            except Exception as exc:  # noqa: BLE001 - e.g. the identity policy denies the relay login
                raise RelayRefused(f"cannot authenticate: {exc}") from exc
            hello.update(key=key, sig=sig)
        await ws.send_json(hello)
        while True:
            reply = await asyncio.wait_for(self._receive_json(ws), HELLO_TIMEOUT_S)
            if reply.get("type") == "error":
                raise RelayRefused(str(reply.get("error")))
            if reply.get("type") == "welcome":
                break
        async with self._lock:
            await self._flush(ws)
            self.last_error = None
            self.connected.set()

    async def _run(self) -> None:
        assert self._session is not None
        delay = 0.5
        while True:
            try:
                async with self._session.ws_connect(self.url, heartbeat=30, max_msg_size=MAX_FRAME) as ws:
                    self._ws = ws
                    await self._hello(ws)
                    delay = 0.5
                    async for raw in ws:
                        if raw.type != aiohttp.WSMsgType.TEXT:
                            continue
                        msg = json.loads(raw.data)
                        if not isinstance(msg, dict):
                            continue
                        if msg.get("type") == "deliver" and isinstance(msg.get("envelope"), dict):
                            try:
                                self.on_envelope(msg["envelope"])
                            except Exception:  # noqa: BLE001 - a bad envelope must not kill the connection
                                log.exception("envelope handler failed")
                        elif msg.get("type") == "presence":
                            self.online = [n for n in msg.get("online", []) if isinstance(n, str)]
                            if self.on_presence:
                                self.on_presence(self.online)
                        elif msg.get("type") == "error":
                            log.warning("relay error for %s: %s", self.name, msg.get("error"))
            except asyncio.CancelledError:
                raise
            except RelayRefused as exc:
                self.last_error = str(exc)
                log.warning("relay refused %s: %s", self.name, exc)
            except Exception as exc:  # noqa: BLE001 - reconnect on any transport failure
                log.info("relay connection for %s failed: %s", self.name, exc)
            self.connected.clear()
            self._ws = None
            self.online = []
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15.0)
