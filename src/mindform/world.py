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
import hmac
import json
import logging
import math
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
from aiohttp import web

from mindform.clock import Clock
from mindform.paths import REPO_ROOT
from mindform.rx import Coalescer
from mindform.speech import AzureSpeech, mp3_duration_ms

if TYPE_CHECKING:
    from mindform.env.vision import GlanceEnv, WatchEnv
    from mindform.env.voice import VoiceEnv
    from mindform.env.world import WorldEnv

log = logging.getLogger("mindform.world")

EXPRESSIONS = ("neutral", "happy", "sad", "angry", "surprised", "relaxed")
GESTURES = ("none", "wave", "nod", "shake_head", "think", "bow", "cheer")
STATUSES = ("idle", "thinking", "speaking", "sleeping", "working")
MAX_VIEWER_TEXT = 2000
FLOOR_GAP_S = 0.4  # pause between two speakers
MAX_FLOOR_WAIT_S = 45.0
MIND_TALK_WAKES = 4
MIND_TALK_WINDOW_S = 180.0
SEND_TIMEOUT_S = 5.0
MAX_AUDIO_FILES = 60
MIN_GLANCE_INTERVAL_S = 3.0
MIN_WATCH_INTERVAL_S = 10.0
LOOPBACK = ("127.0.0.1", "::1", "localhost")
AUDIO_KEEP_S = 600
MAX_FRAME_BYTES = 2 * 1024 * 1024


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
    voice: dict[str, Any] = field(default_factory=dict)  # {"azure": voice name, "style": ...}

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
    voices: dict[str, VoiceEnv] = field(default_factory=dict)  # agent -> voice module (hears the microphone)
    eyes: dict[str, GlanceEnv] = field(default_factory=dict)  # agent -> glance module
    watchers: dict[str, WatchEnv] = field(default_factory=dict)  # agent -> watch module
    speech: AzureSpeech = field(default_factory=AzureSpeech)
    watching: bool = False
    _audio_viewers: set[web.WebSocketResponse] = field(default_factory=set)
    _audio: dict[str, tuple[bytes, float]] = field(default_factory=dict)
    _ear: Coalescer | None = None
    last_duration: dict[str, int] = field(default_factory=dict)  # agent -> duration of its last speech (ms)
    access_token: str | None = None  # required (?token= or cookie) when serving beyond localhost
    _tasks: set[asyncio.Task] = field(default_factory=set)
    transcript: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=40))  # recent talk, for snapshots
    _last_frame: dict[str, float] = field(default_factory=dict)
    _watch_owner: web.WebSocketResponse | None = None
    _floor_free_at: float = 0.0
    _mind_talk: dict[str, list[float]] = field(default_factory=dict)

    def spawn(self, coro) -> asyncio.Task:
        """Run a coroutine in the background, keeping a reference until it is done (cancelled on stop)."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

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

    def add_agent(
        self, agent_id: str, name: str, aliases: tuple[str, ...] = (), voice: dict[str, Any] | None = None
    ) -> Agent:
        zone = self.layout.get("spawn", {}).get(agent_id) or next(iter(self.zones), "center")
        a = Agent(agent_id, name, agent_id, zone, aliases=aliases, voice=dict(voice or {}))
        self.agents[agent_id] = a
        return a

    def register(self, env: WorldEnv) -> None:
        self.envs[env.agent_id] = env
        if env.agent_id not in self.agents:
            self.add_agent(env.agent_id, env.display, env.aliases, env.voice)

    def unregister(self, env: WorldEnv) -> None:
        self.envs.pop(env.agent_id, None)

    def is_night(self) -> bool:
        return not 7 <= self.clock.local().hour < 23

    def owner_present(self) -> bool:
        return bool(self.viewers)

    def audio_on(self) -> bool:
        return bool(self._audio_viewers & self.viewers)

    def host_agent(self) -> str | None:
        """The mind that answers when nobody is named (the first one registered, e.g. Sora)."""
        return next(iter(self.agents), None)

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
            "transcript": list(self.transcript),
            "watching": self.watching,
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
        """Speak in the room. One speaker at a time: the line waits for the floor, so every viewer plays the
        speech in order and the others hear it when it is actually said."""
        a = self.agents[agent_id]
        msg: dict[str, Any] = {"type": "say", "agent": agent_id, "text": text, "id": f"{agent_id}-{time.time_ns()}"}
        if duration_ms:
            msg["duration_ms"] = duration_ms
        audio = await self._tts(a, text)
        if audio:
            msg["audio"], msg["duration_ms"] = audio
        length = int(msg.get("duration_ms") or 0) or duration_ms or 0
        now = time.monotonic()
        start = max(now, self._floor_free_at)
        self._floor_free_at = start + length / 1000 + FLOOR_GAP_S
        if start > now:
            await asyncio.sleep(min(start - now, MAX_FLOOR_WAIT_S))
        await self.set_status(agent_id, "speaking")
        self.transcript.append({"type": "say", "agent": agent_id, "text": text, "ts": time.time()})
        self.last_duration[agent_id] = length
        await self.broadcast(msg)
        to = self.addressed(text, exclude=agent_id)
        for env in self.envs.values():
            if env.agent_id != agent_id:
                addressed = env.agent_id in to and self._may_wake(env.agent_id)
                env.hear(speaker_id=agent_id, speaker_name=a.name, text=text, owner=False, addressed=addressed)
        return to

    def _may_wake(self, listener: str) -> bool:
        """Minds addressing each other in the room cool down: at most MIND_TALK_WAKES wakes of one listener per
        MIND_TALK_WINDOW_S; beyond that the line is overheard until the window frees or the owner speaks."""
        now = time.monotonic()
        recent = [t for t in self._mind_talk.get(listener, []) if now - t < MIND_TALK_WINDOW_S]
        if len(recent) >= MIND_TALK_WAKES:
            self._mind_talk[listener] = recent
            return False
        self._mind_talk[listener] = [*recent, now]
        return True

    async def _tts(self, agent: Agent, text: str) -> tuple[str, int] | None:
        """Speech audio for a bubble, only when someone listens and the agent has a voice."""
        voice = agent.voice.get("azure")
        if not (voice and self.audio_on() and self.speech.available):
            return None
        try:
            data = await self.speech.synthesize(text, voice, agent.voice.get("style"))
        except Exception as exc:  # noqa: BLE001 - no audio is better than no bubble
            log.warning("speech synthesis failed for %s: %s", agent.id, exc)
            return None
        self._prune_audio()
        while len(self._audio) >= MAX_AUDIO_FILES:
            self._audio.pop(next(iter(self._audio)))
        now = time.time()
        aid = f"{agent.id}-{time.time_ns():x}"
        self._audio[aid] = (data, now)
        return f"/audio/{aid}.mp3", mp3_duration_ms(data)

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
        """Send to every viewer concurrently; a viewer that cannot keep up within a few seconds is dropped."""
        data = json.dumps(msg, ensure_ascii=False)

        async def send(ws: web.WebSocketResponse) -> web.WebSocketResponse | None:
            try:
                await asyncio.wait_for(ws.send_str(data), SEND_TIMEOUT_S)
                return None
            except (ConnectionError, RuntimeError, TimeoutError):
                return ws

        viewers = list(self.viewers)
        for ws in await asyncio.gather(*(send(v) for v in viewers)):
            if ws is not None:
                self.viewers.discard(ws)
                self._audio_viewers.discard(ws)
                self.spawn(ws.close())

    async def user_say(self, text: str, source: str = "web") -> None:
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        self._mind_talk.clear()  # the owner joined the conversation: the minds may answer each other again
        await self.broadcast({"type": "user_said", "text": text, "from": self.owner})
        self.transcript.append({"type": "user_said", "text": text, "from": self.owner, "ts": time.time()})
        for fn in self.on_user_say:
            fn(text)
        to = self.addressed(text)
        host = self.host_agent()
        for env in self.envs.values():
            addressed = env.agent_id in to if to else env.agent_id == host
            env.hear(speaker_id="owner", speaker_name=self.owner, text=text, owner=True, addressed=addressed)

    async def voice(self, text: str) -> None:
        """A recognized speech segment from the owner's microphone; merged into utterances by pauses."""
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        if self._ear is None:
            # browser recognition already ends a segment at a pause; this only joins segments said in one go
            self._ear = Coalescer(self._utterance, quiet_s=0.7, max_wait_s=8.0)
        self._ear.push(text)

    def _utterance(self, parts: list[str]) -> None:
        text = "".join(p if p[-1:] in "，。！？,.!?；;…" else p + "，" for p in parts[:40]).rstrip("，,")
        self.spawn(self._dispatch_utterance(text[:MAX_VIEWER_TEXT]))

    async def _dispatch_utterance(self, text: str) -> None:
        self._mind_talk.clear()
        await self.broadcast({"type": "heard", "text": text, "from": self.owner})
        self.transcript.append({"type": "heard", "text": text, "from": self.owner, "ts": time.time()})
        if not self.voices:  # no voice module: still let the owner be heard, as speech in the room
            await self.user_say(text)
            return
        to = self.addressed(text)
        host = self.host_agent()
        for env in self.envs.values():
            addressed = env.agent_id in to if to else env.agent_id == host
            voice = self.voices.get(env.agent_id)
            if addressed and voice is not None:
                voice.utterance(text, addressed=True)
            else:  # addressed minds without a voice module hear it as speech; the others overhear it
                env.hear(speaker_id="owner", speaker_name=self.owner, text=text, owner=True, addressed=addressed)

    def frame(self, kind: str, source: str, image: str) -> bool:
        from mindform.env.vision import decode_data_url

        now = time.monotonic()
        interval = MIN_GLANCE_INTERVAL_S if kind == "glance" else MIN_WATCH_INTERVAL_S
        if now - self._last_frame.get(kind, 0.0) < interval:
            return False
        decoded = decode_data_url(image)
        if decoded is None:
            return False
        media_type, raw = decoded
        source = source if source in ("camera", "screen") else "camera"
        if kind == "glance":
            target = self.eyes.get(self.host_agent() or "") or next(iter(self.eyes.values()), None)
            if target is None:
                return False
            target.frame(source, media_type, raw)
        else:
            if not self.watching:
                return False
            for w in self.watchers.values():
                w.frame(source, media_type, raw)
        self._last_frame[kind] = now  # rate limit counts delivered frames only
        return True

    async def set_watching(self, enabled: bool, by: web.WebSocketResponse | None = None) -> None:
        """Continuous observation belongs to the viewer that turned it on and ends when that viewer leaves."""
        enabled = bool(enabled) and bool(self.watchers)
        self._watch_owner = by if enabled else None
        if enabled != self.watching:
            self.watching = enabled
            await self.broadcast({"type": "watching", "enabled": enabled})
        elif by is not None:  # unchanged (already on after a reconnect, or no watch module): confirm to the asker
            with contextlib.suppress(ConnectionError, RuntimeError):
                await by.send_json({"type": "watching", "enabled": enabled})

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_FRAME_BYTES)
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
                with contextlib.suppress(json.JSONDecodeError, AttributeError, TypeError):
                    msg = json.loads(raw.data)
                    kind = msg.get("type")
                    if kind == "user_say" and isinstance(msg.get("text"), str):
                        await self.user_say(msg["text"])
                    elif kind == "voice" and isinstance(msg.get("text"), str):
                        await self.voice(msg["text"])
                    elif kind == "audio_on":
                        (self._audio_viewers.add if msg.get("enabled") else self._audio_viewers.discard)(ws)
                    elif kind in ("glance", "watch_frame") and isinstance(msg.get("image"), str):
                        ok = self.frame("glance" if kind == "glance" else "watch", str(msg.get("source")), msg["image"])
                        if not ok and kind == "glance":
                            await ws.send_json({"type": "error", "error": "the picture could not be delivered"})
                    elif kind == "watch":
                        await self.set_watching(bool(msg.get("enabled")), by=ws)
        finally:
            self.viewers.discard(ws)
            self._audio_viewers.discard(ws)
            if self.watching and (ws is self._watch_owner or not self.viewers):
                await self.set_watching(False)  # observation never outlives the page that started it
                for env in self.envs.values():
                    env.notice("presence", f"{self.owner} closed the window into the studio", wake=False,
                               owner=True)  # fmt: skip
        return ws

    # ---- server --------------------------------------------------------------
    @web.middleware
    async def _guard(self, request: web.Request, handler):
        """Viewers are untrusted: same-origin only (no cross-site WebSocket hijacking), and a token beyond localhost."""
        origin = request.headers.get("Origin")
        if origin:
            from urllib.parse import urlsplit

            if urlsplit(origin).netloc != request.host:
                raise web.HTTPForbidden(text="cross-origin requests are not allowed")
        if self.access_token:
            given = request.query.get("token") or request.cookies.get("mindform_token")
            if not given or not hmac.compare_digest(given, self.access_token):
                raise web.HTTPForbidden(text="open the URL with ?token=… printed by `mindform up`")
            response = await handler(request)
            if request.query.get("token") and isinstance(response, web.StreamResponse) and not response.prepared:
                response.set_cookie("mindform_token", self.access_token, httponly=True, samesite="Strict")
            return response
        return await handler(request)

    async def start(self) -> None:
        if self.host not in LOOPBACK and not self.access_token:
            self.access_token = secrets.token_urlsafe(18)
        app = web.Application(middlewares=[self._guard], client_max_size=4 * 1024 * 1024)
        app.router.add_get("/ws", self._handle_ws)
        app.router.add_get("/models/index.json", self._model_index)
        app.router.add_get("/voice/config", self._voice_config)
        app.router.add_get("/audio/{name}", self._audio_file)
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
        if self._ear is not None and self._ear._timer:
            self._ear._timer.cancel()  # a half-heard utterance is dropped, not delivered after shutdown
        for t in [self._ticker, *self._tasks]:
            if t:
                t.cancel()
        for t in [self._ticker, *list(self._tasks)]:
            if t:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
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

    async def _voice_config(self, request: web.Request) -> web.Response:
        if not self.speech.available:
            return web.json_response({"enabled": False})
        try:
            token, ttl = await self.speech.token()
        except Exception as exc:  # noqa: BLE001
            log.warning("could not get a speech token: %s", exc)
            return web.json_response({"enabled": False})
        phrases = sorted({x for a in self.agents.values() for x in (a.name, *a.aliases) if x} | {self.owner})
        return web.json_response(
            {
                "enabled": True,
                "region": self.speech.region,
                "token": token,
                "expires_in": ttl,
                "lang": "zh-CN",
                "phrases": phrases,
            },  # recognition hints, so names are not heard as homophones
            headers={"Cache-Control": "no-store"},
        )

    def _prune_audio(self) -> None:
        now = time.time()
        self._audio = {k: v for k, v in self._audio.items() if now - v[1] < AUDIO_KEEP_S}

    async def _audio_file(self, request: web.Request) -> web.Response:
        self._prune_audio()
        name = request.match_info["name"]
        entry = self._audio.get(name.removesuffix(".mp3"))
        if entry is None or not name.endswith(".mp3"):
            raise web.HTTPNotFound()
        return web.Response(body=entry[0], content_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    async def _model_index(self, request: web.Request) -> web.Response:
        names = sorted(p.name for p in self.models_dir.glob("*.vrm")) if self.models_dir.is_dir() else []
        return web.json_response({"models": names}, headers={"Cache-Control": "no-store"})

    async def _model(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if "/" in name or ".." in name or not name.endswith(".vrm"):
            raise web.HTTPNotFound()
        path = (self.models_dir / name).resolve()
        if not path.is_file() or self.models_dir.resolve() not in path.parents:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-store"})

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(60)
            info = self.time_info()
            await self.broadcast({"type": "time", **info})
