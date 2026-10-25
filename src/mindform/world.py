"""The shared virtual world: one studio, several minds, and web viewers.

`World` owns the world model (zones, objects, agents), serves the three.js
viewer (web/dist), character models and a WebSocket at /ws (protocol:
docs/design/world-protocol.md). Each mind sees the world through its own
`WorldEnv` (env/world.py); the world tells those modules what happens so they
can push perceptions, and their actions change the world here.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
from aiohttp import web

from mindform.clock import Clock
from mindform.paths import REPO_ROOT

if TYPE_CHECKING:
    from mindform.env.world import WorldEnv

log = logging.getLogger("mindform.world")

EXPRESSIONS = ("neutral", "happy", "sad", "angry", "surprised", "relaxed")
GESTURES = ("none", "wave", "nod", "shake_head", "think", "bow", "cheer")
STATUSES = ("idle", "thinking", "speaking", "sleeping", "working")
MAX_VIEWER_TEXT = 2000


def daylight_at(hour: float) -> float:
    """0 at night, 1 at midday, smooth dawn (5-8 h) and dusk (16-19 h)."""
    if hour < 5 or hour >= 19:
        return 0.0
    if hour < 8:
        return 0.5 - 0.5 * math.cos(math.pi * (hour - 5) / 3)
    if hour < 16:
        return 1.0
    return 0.5 + 0.5 * math.cos(math.pi * (hour - 16) / 3)


def sky_word(daylight: float, hour: float) -> str:
    if daylight <= 0.02:
        return "night"
    if daylight >= 0.98:
        return "daylight"
    return "dawn" if hour < 12 else "dusk"


@dataclass
class Agent:
    id: str
    name: str
    model: str
    zone: str
    expression: str = "neutral"
    status: str = "idle"
    look: str | None = None
    aliases: tuple[str, ...] = ()

    def info(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "model": self.model, "zone": self.zone,
                "expression": self.expression, "status": self.status}  # fmt: skip


@dataclass
class World:
    layout: dict[str, Any]
    clock: Clock = field(default_factory=Clock)
    host: str = "127.0.0.1"
    port: int = 8770
    owner: str = "owner"
    static_dir: Path = REPO_ROOT / "web" / "dist"
    models_dir: Path = REPO_ROOT / "assets" / "models"
    agents: dict[str, Agent] = field(default_factory=dict)
    objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    envs: dict[str, WorldEnv] = field(default_factory=dict)
    viewers: set[web.WebSocketResponse] = field(default_factory=set)
    on_user_say: list[Callable[[str], None]] = field(default_factory=list)  # e.g. echo to a CLI log
    _runner: web.AppRunner | None = None
    _ticker: asyncio.Task | None = None

    @classmethod
    def load(cls, path: Path | None = None, **kw: Any) -> World:
        layout = json.loads((path or REPO_ROOT / "world" / "studio.json").read_text(encoding="utf-8"))
        w = cls(layout=layout, **kw)
        for obj in layout.get("objects", []):
            w.objects[obj["id"]] = dict(obj.get("state") or {})
        return w

    # ---- model ---------------------------------------------------------------
    @property
    def zones(self) -> dict[str, dict[str, Any]]:
        return {z["id"]: z for z in self.layout.get("zones", [])}

    def add_agent(self, agent_id: str, name: str, aliases: tuple[str, ...] = ()) -> Agent:
        zone = self.layout.get("spawn", {}).get(agent_id) or next(iter(self.zones), "center")
        a = Agent(agent_id, name, agent_id, zone, aliases=aliases)
        self.agents[agent_id] = a
        return a

    def register(self, env: WorldEnv) -> None:
        self.envs[env.agent_id] = env
        if env.agent_id not in self.agents:
            self.add_agent(env.agent_id, env.display, env.aliases)

    def unregister(self, env: WorldEnv) -> None:
        self.envs.pop(env.agent_id, None)

    def owner_present(self) -> bool:
        return bool(self.viewers)

    def time_info(self) -> dict[str, Any]:
        now = self.clock.local()
        hour = now.hour + now.minute / 60
        return {"iso": now.isoformat(timespec="seconds"), "daylight": round(daylight_at(hour), 3)}

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "layout": self.layout,
            "agents": [a.info() for a in self.agents.values()],
            "objects": [{"id": k, "state": v} for k, v in self.objects.items()],
            "time": self.time_info(),
        }

    def addressed(self, text: str, exclude: str | None = None) -> list[str]:
        low = text.lower()
        out = []
        for a in self.agents.values():
            if a.id == exclude:
                continue
            if any(alias and alias.lower() in low for alias in (a.name, a.id, *a.aliases)):
                out.append(a.id)
        return out

    # ---- changes (from minds) ------------------------------------------------
    async def move(self, agent_id: str, zone: str) -> None:
        a = self.agents[agent_id]
        old, a.zone = a.zone, zone
        await self.broadcast({"type": "move", "agent": agent_id, "to": zone})
        if old != zone:
            self._notify("presence", agent_id, f"{a.name} went to the {self.zones[zone]['label'].lower()}", wake=False)

    async def look(self, agent_id: str, target: str | None) -> None:
        self.agents[agent_id].look = target
        await self.broadcast({"type": "look", "agent": agent_id, "target": target})

    async def say(self, agent_id: str, text: str, duration_ms: int | None = None) -> list[str]:
        a = self.agents[agent_id]
        msg = {"type": "say", "agent": agent_id, "text": text, "id": f"{agent_id}-{time.time_ns()}"}
        if duration_ms:
            msg["duration_ms"] = duration_ms
        await self.broadcast(msg)
        to = self.addressed(text, exclude=agent_id)
        for env in self.envs.values():
            if env.agent_id != agent_id:
                env.hear(speaker_id=agent_id, speaker_name=a.name, text=text, owner=False,
                         addressed=env.agent_id in to)  # fmt: skip
        return to

    async def emote(self, agent_id: str, expression: str | None, gesture: str | None) -> None:
        a = self.agents[agent_id]
        msg: dict[str, Any] = {"type": "emote", "agent": agent_id}
        if expression:
            a.expression = expression
            msg["expression"] = expression
        if gesture and gesture != "none":
            msg["gesture"] = gesture
        await self.broadcast(msg)

    async def set_status(self, agent_id: str, status: str) -> None:
        a = self.agents.get(agent_id)
        if a is None or a.status == status:
            return
        a.status = status
        await self.broadcast({"type": "status", "agent": agent_id, "status": status})

    async def set_object(self, obj_id: str, **state: Any) -> None:
        self.objects.setdefault(obj_id, {}).update(state)
        await self.broadcast({"type": "object", "id": obj_id, "state": self.objects[obj_id]})

    def _notify(self, stream: str, actor: str, text: str, wake: bool) -> None:
        for env in self.envs.values():
            if env.agent_id != actor:
                env.notice(stream, text, wake=wake)

    # ---- viewers ---------------------------------------------------------------
    async def broadcast(self, msg: dict[str, Any]) -> None:
        dead = []
        for ws in list(self.viewers):
            try:
                await ws.send_json(msg)
            except (ConnectionError, RuntimeError):
                dead.append(ws)
        for ws in dead:
            self.viewers.discard(ws)

    async def user_say(self, text: str, source: str = "web") -> None:
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        await self.broadcast({"type": "user_said", "text": text, "from": self.owner})
        for fn in self.on_user_say:
            fn(text)
        to = self.addressed(text)
        host = next(iter(self.agents), None)
        for env in self.envs.values():
            addressed = env.agent_id in to if to else env.agent_id == host
            env.hear(speaker_id="owner", speaker_name=self.owner, text=text, owner=True, addressed=addressed)

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=64 * 1024)
        await ws.prepare(request)
        first = not self.viewers
        self.viewers.add(ws)
        await ws.send_json(self.snapshot())
        if first:
            for env in self.envs.values():
                env.notice("presence", f"{self.owner} opened the window into the studio (is watching now)",
                           wake=False, owner=True)  # fmt: skip
        try:
            async for raw in ws:
                if raw.type != aiohttp.WSMsgType.TEXT:
                    continue
                with contextlib.suppress(json.JSONDecodeError, AttributeError):
                    msg = json.loads(raw.data)
                    if msg.get("type") == "user_say" and isinstance(msg.get("text"), str):
                        await self.user_say(msg["text"])
        finally:
            self.viewers.discard(ws)
            if not self.viewers:
                for env in self.envs.values():
                    env.notice("presence", f"{self.owner} closed the window into the studio", wake=False,
                               owner=True)  # fmt: skip
        return ws

    # ---- server --------------------------------------------------------------
    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/ws", self._handle_ws)
        app.router.add_get("/models/index.json", self._model_index)
        app.router.add_get("/models/{name}", self._model)
        app.router.add_get("/world/studio.json", self._layout)
        app.router.add_get("/", self._index)
        if (self.static_dir / "index.html").exists():
            app.router.add_static("/", self.static_dir, show_index=False)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:
            self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self._ticker = asyncio.create_task(self._tick(), name="world:tick")
        log.info("world at http://%s:%d/", self.host, self.port)

    async def stop(self) -> None:
        if self._ticker:
            self._ticker.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._ticker
        for ws in list(self.viewers):
            await ws.close()
        if self._runner:
            await self._runner.cleanup()

    async def _layout(self, request: web.Request) -> web.Response:
        return web.json_response(self.layout)

    async def _index(self, request: web.Request) -> web.StreamResponse:
        index = self.static_dir / "index.html"
        if index.exists():
            return web.FileResponse(index, headers={"Cache-Control": "no-store"})
        return web.Response(text="web/dist is not built: cd web && npm install && npm run build")

    async def _model_index(self, request: web.Request) -> web.Response:
        names = sorted(p.name for p in self.models_dir.glob("*.vrm")) if self.models_dir.is_dir() else []
        return web.json_response({"models": names}, headers={"Cache-Control": "no-store"})

    async def _model(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if "/" in name or ".." in name or not name.endswith(".vrm"):
            raise web.HTTPNotFound()
        path = self.models_dir / name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-store"})

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(60)
            info = self.time_info()
            await self.broadcast({"type": "time", **info})
