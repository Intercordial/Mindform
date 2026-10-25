"""A minimal message relay between minds (local WebSocket server + client).

The relay only routes opaque envelopes by recipient name and queues them for
offline recipients. It never interprets envelope contents: confidentiality and
authenticity are end-to-end concerns of the communication environment's codec.

Protocol (JSON text frames on /relay):
    client -> relay  {"type": "hello", "name": "<name>"}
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
import re
from collections import deque
from collections.abc import Callable
from typing import Any

import aiohttp
from aiohttp import web

log = logging.getLogger("mindform.relay")

NAME_RE = re.compile(r"^[a-z][a-z0-9_\-]{0,31}$")
MAX_FRAME = 256 * 1024


class RelayServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8771, queue_limit: int = 200) -> None:
        self.host = host
        self.port = port
        self.queue_limit = queue_limit
        self.clients: dict[str, web.WebSocketResponse] = {}
        self.queues: dict[str, deque[dict[str, Any]]] = {}
        self.delivered = 0
        self._runner: web.AppRunner | None = None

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
            await ws.close()
        if self._runner:
            await self._runner.cleanup()

    async def _broadcast_presence(self) -> None:
        msg = {"type": "presence", "online": sorted(self.clients)}
        for ws in list(self.clients.values()):
            with contextlib.suppress(Exception):
                await ws.send_json(msg)

    async def _handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_FRAME)
        await ws.prepare(request)
        name: str | None = None
        try:
            async for raw in ws:
                if raw.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    msg = json.loads(raw.data)
                except json.JSONDecodeError:
                    await ws.send_json({"type": "error", "error": "invalid json"})
                    continue
                kind = msg.get("type")
                if kind == "hello":
                    cand = str(msg.get("name", ""))
                    if not NAME_RE.match(cand):
                        await ws.send_json({"type": "error", "error": "invalid name"})
                        continue
                    old = self.clients.get(cand)
                    if old is not None and old is not ws:
                        await old.close()
                    name = cand
                    self.clients[name] = ws
                    q = self.queues.pop(name, deque())
                    while q:
                        await ws.send_json({"type": "deliver", "envelope": q.popleft()})
                        self.delivered += 1
                    await self._broadcast_presence()
                elif kind == "send":
                    if name is None:
                        await ws.send_json({"type": "error", "error": "say hello first"})
                        continue
                    to = str(msg.get("to", ""))
                    env = msg.get("envelope")
                    if not NAME_RE.match(to) or not isinstance(env, dict):
                        await ws.send_json({"type": "error", "error": "bad send"})
                        continue
                    target = self.clients.get(to)
                    if target is not None and not target.closed:
                        await target.send_json({"type": "deliver", "envelope": env})
                        self.delivered += 1
                    else:
                        q = self.queues.setdefault(to, deque(maxlen=self.queue_limit))
                        q.append(env)
        finally:
            if name is not None and self.clients.get(name) is ws:
                del self.clients[name]
                await self._broadcast_presence()
        return ws


class RelayClient:
    """Keeps a connection to a relay, reconnecting with backoff; sends are buffered while offline."""

    def __init__(
        self,
        url: str,
        name: str,
        on_envelope: Callable[[dict[str, Any]], None],
        on_presence: Callable[[list[str]], None] | None = None,
    ) -> None:
        self.url = url
        self.name = name
        self.on_envelope = on_envelope
        self.on_presence = on_presence
        self.online: list[str] = []
        self.connected = asyncio.Event()
        self._outbox: deque[dict[str, Any]] = deque(maxlen=200)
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
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._session:
            await self._session.close()

    async def send(self, to: str, envelope: dict[str, Any]) -> bool:
        """Send now if connected (True), else buffer for the next connection (False)."""
        frame = {"type": "send", "to": to, "envelope": envelope}
        if self._ws is not None and not self._ws.closed and self.connected.is_set():
            try:
                await self._ws.send_json(frame)
                return True
            except (ConnectionError, RuntimeError):
                pass
        self._outbox.append(frame)
        return False

    async def _run(self) -> None:
        assert self._session is not None
        delay = 0.5
        while True:
            try:
                async with self._session.ws_connect(self.url, heartbeat=30, max_msg_size=MAX_FRAME) as ws:
                    self._ws = ws
                    await ws.send_json({"type": "hello", "name": self.name})
                    self.connected.set()
                    delay = 0.5
                    while self._outbox:
                        await ws.send_json(self._outbox.popleft())
                    async for raw in ws:
                        if raw.type != aiohttp.WSMsgType.TEXT:
                            continue
                        msg = json.loads(raw.data)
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
            except Exception as exc:  # noqa: BLE001 - reconnect on any transport failure
                log.info("relay connection for %s failed: %s", self.name, exc)
            self.connected.clear()
            self._ws = None
            self.online = []
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15.0)
