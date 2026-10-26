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
import os
import random
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import aiohttp
from aiohttp import web

from mindform import music
from mindform.attention import ENGAGEMENT_WINDOW_S, Attention, called
from mindform.clock import Clock
from mindform.paths import REPO_ROOT
from mindform.rx import Coalescer
from mindform.speech import TONES, AzureSpeech, mp3_duration_ms, voice_params

if TYPE_CHECKING:
    from mindform.env.vision import GlanceEnv, WatchEnv
    from mindform.env.voice import VoiceEnv
    from mindform.env.world import WorldEnv

log = logging.getLogger("mindform.world")

EXPRESSIONS = ("neutral", "happy", "sad", "angry", "surprised", "relaxed")
GESTURES = ("none", "wave", "nod", "shake_head", "think", "bow", "cheer", "clap", "stretch", "dance", "shy", "laugh")
INSTRUMENTS = ("piano", "koto")
AMBIENT_EFFECTS = ("petal_gust", "koi_splash", "bird", "wind_chime", "lantern_flicker", "none")
STATUSES = ("idle", "thinking", "speaking", "sleeping", "working")
MAX_VIEWER_TEXT = 2000
FLOOR_GAP_S = 0.4  # pause between two speakers
MAX_FLOOR_WAIT_S = 45.0
MIND_TALK_WAKES = 4
MIND_TALK_WINDOW_S = 180.0
SEND_TIMEOUT_S = 5.0
MAX_AUDIO_FILES = 60
MIN_GLANCE_INTERVAL_S = 3.0
MIN_WATCH_INTERVAL_S = 3.0  # the client also sends a fresh frame with each thing the owner says
ARRIVAL_ABSENCE_S = 1200.0  # the owner coming back after this long is greeted (at most this often)
AMBIENT_EVERY_S = (900.0, 2400.0)  # a small ambient event every 15-40 minutes
LOOPBACK = ("127.0.0.1", "::1", "localhost")
AUDIO_KEEP_S = 600
MAX_FRAME_BYTES = 2 * 1024 * 1024
INTERRUPTED_QUOTE_CHARS = 60
INTERRUPTED_NOTE = "I was interrupted while saying «{}»; they may not have heard the rest."
INTERRUPTED_NOTE_S = 120.0  # a cut line is mentioned with owner speech that follows within this time
# a viewer naming the character it plays may cut its line this long after the floor moved on (fetch + decode lag)
BARGE_IN_SLACK_S = 2.0
MAX_UTTERANCE_PARTS = 40  # recognized segments merged into one utterance; more pending ones are dropped


def daylight_at(hour: float) -> float:
    """0 at night, 1 at midday, smooth dawn (5-8 h) and dusk (16-19 h)."""
    if hour < 5 or hour >= 19:
        return 0.0
    if hour < 8:
        return 0.5 - 0.5 * math.cos(math.pi * (hour - 5) / 3)
    if hour < 16:
        return 1.0
    return 0.5 + 0.5 * math.cos(math.pi * (hour - 16) / 3)


class FloorBusy(ValueError):
    """The room's speaking queue is too long for another line or piece right now."""


class SpeechCut(FloorBusy):
    """A line that was waiting for its turn when the owner cut its speaker off (barge-in): it is not said."""


def _hostname(host: str) -> str:
    """'Example.org:8770' -> 'example.org', '[::1]:8770' -> '::1'."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _netloc(netloc: str, scheme: str) -> str:
    """Host and port with the scheme's default port left out, for comparing an Origin with a Host."""
    netloc = netloc.strip().lower()
    default = {"https": ":443", "wss": ":443", "http": ":80", "ws": ":80"}.get(scheme.lower(), "")
    return netloc[: -len(default)] if default and netloc.endswith(default) else netloc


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


class OnAir(NamedTuple):
    """The last line said in the room and its floor window (monotonic seconds)."""

    agent: str
    text: str
    start: float
    until: float  # the end of its floor reservation (the line plus the pause after it)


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
    # host names viewers may use besides localhost when a local proxy (e.g. `tailscale serve`) forwards to us;
    # requests under these names need the access token
    allowed_hosts: tuple[str, ...] = ()
    routes: list[web.RouteDef] = field(default_factory=list)  # extra routes of the house, behind the same guard
    _tasks: set[asyncio.Task] = field(default_factory=set)
    transcript: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=40))  # recent talk, for snapshots
    _last_frame: dict[str, float] = field(default_factory=dict)
    _watch_owner: web.WebSocketResponse | None = None
    _floor_free_at: float = 0.0
    _mind_talk: dict[str, list[float]] = field(default_factory=dict)
    ambient: list[dict[str, Any]] = field(default_factory=list)  # world/ambient.json
    rng: random.Random = field(default_factory=random.Random)
    _next_ambient: float = 0.0
    _viewers_left_at: float | None = None  # monotonic time the last viewer left (None: never connected yet)
    _last_arrival: float | None = None
    # seconds for the talk mechanics (floor, cool-down, attention, barge-in); tests may inject a fake
    monotonic: Callable[[], float] = field(default_factory=lambda: time.monotonic)
    attention_window_s: float = ENGAGEMENT_WINDOW_S  # an owner-mind conversation stays engaged this long [V-5]
    attention: Attention = field(init=False)
    _on_air: OnAir | None = None  # the last line said
    _lines: dict[str, OnAir] = field(default_factory=dict)  # agent -> its last line (until cut)
    _interrupted: dict[str, tuple[str, float]] = field(default_factory=dict)  # agent -> (line talked over, when)
    _cut_at: dict[str, float] = field(default_factory=dict)  # agent -> when the owner last cut it off

    def __post_init__(self) -> None:
        self.attention = Attention(self.monotonic, self.attention_window_s)

    def spawn(self, coro) -> asyncio.Task:
        """Run a coroutine in the background, keeping a reference until it is done (cancelled on stop)."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    _runner: web.AppRunner | None = None
    _ticker: asyncio.Task | None = None

    @classmethod
    def load(cls, path: Path | None = None, ambient: Path | None = None, **kw: Any) -> World:
        path = path or Path(os.environ.get("MINDFORM_WORLD") or REPO_ROOT / "world" / "studio.json")
        layout = json.loads(path.read_text(encoding="utf-8"))
        w = cls(layout=layout, **kw)
        for obj in layout.get("objects", []):
            w.objects[obj["id"]] = dict(obj.get("state") or {})
        ambient = ambient or path.parent / "ambient.json"
        if ambient.exists():
            events = json.loads(ambient.read_text(encoding="utf-8"))
            areas = {a["id"] for a in w.areas}
            w.ambient = [e for e in events if e.get("area") in areas and e.get("text")]
        return w

    # ---- model ---------------------------------------------------------------
    @property
    def zones(self) -> dict[str, dict[str, Any]]:
        return {z["id"]: z for z in self.layout.get("zones", [])}

    @property
    def areas(self) -> list[dict[str, Any]]:
        """Areas of the world (a layout without `areas` is one area named after the layout)."""
        return self.layout.get("areas") or [
            {"id": self.layout.get("id", "studio"), "label": self.layout.get("title", "Studio")}
        ]

    def area_of(self, zone_or_object: str) -> str:
        """The area of a zone or object id (default: the first area)."""
        item = self.zones.get(zone_or_object) or next(
            (o for o in self.layout.get("objects", []) if o["id"] == zone_or_object), {}
        )
        return item.get("area") or self.areas[0]["id"]

    def area_label(self, area: str) -> str:
        return next((a.get("label", a["id"]) for a in self.areas if a["id"] == area), area)

    def agent_area(self, agent_id: str) -> str:
        a = self.agents.get(agent_id)
        return self.area_of(a.zone) if a else self.areas[0]["id"]

    def layout_object(self, obj_id: str) -> dict[str, Any] | None:
        return next((o for o in self.layout.get("objects", []) if o["id"] == obj_id), None)

    def instrument_zone(self, instrument: str) -> str | None:
        return next((z["id"] for z in self.layout.get("zones", []) if z.get("instrument") == instrument), None)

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
        """The mind that answers when nobody is named: the first one with a body here now (e.g. Sora)."""
        return next((a for a in self.agents if a in self.envs), None) or next(iter(self.agents), None)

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

    def addressed(self, text: str, exclude: str | None = None, strict: bool = False) -> list[str]:
        """The minds called by name in `text` (attention.called; `strict` for hands-free speech)."""
        return [a.id for a in self.agents.values()
                if a.id != exclude and called(text, a.name, (a.id, *a.aliases), strict=strict)]  # fmt: skip

    # ---- changes (from minds) ------------------------------------------------
    async def move(self, agent_id: str, zone: str) -> None:
        a = self.agents[agent_id]
        old, a.zone = a.zone, zone
        await self.broadcast({"type": "move", "agent": agent_id, "to": zone})
        if old != zone:
            where = self.zones[zone]["label"].lower()
            if self.area_of(old) != self.area_of(zone):
                where = f"{where} ({self.area_label(self.area_of(zone)).lower()})"
            self._notify("presence", agent_id, f"{a.name} went to the {where}")

    async def look(self, agent_id: str, target: str | None) -> None:
        self.agents[agent_id].look = target
        await self.broadcast({"type": "look", "agent": agent_id, "target": target})

    async def _take_floor(self, length_ms: int) -> tuple[float, float]:
        """One performer at a time: wait until the floor is free, reserving it for `length_ms`. A queue longer
        than MAX_FLOOR_WAIT_S is refused instead of overlapping. Returns the reservation (start, end)."""
        now = self.monotonic()
        start = max(now, self._floor_free_at)
        if start - now > MAX_FLOOR_WAIT_S:
            raise FloorBusy(f"others are still talking or playing for {start - now:.0f} s; try again a bit later")
        end = start + length_ms / 1000 + FLOOR_GAP_S
        self._floor_free_at = end
        if start > now:
            try:
                await asyncio.sleep(start - now)
            except asyncio.CancelledError:
                if self._floor_free_at == end:  # still the last reservation: give the time back
                    self._floor_free_at = start
                raise
        return start, end

    def listeners(self, agent_id: str) -> list[WorldEnv]:
        """The other minds in the same area as `agent_id` (who hear what it says or plays)."""
        area = self.agent_area(agent_id)
        return [e for e in self.envs.values() if e.agent_id != agent_id and self.agent_area(e.agent_id) == area]

    async def say(self, agent_id: str, text: str, duration_ms: int | None = None, tone: str | None = None) -> list[str]:
        """Speak in the room. One speaker at a time: the line waits for the floor, so every viewer plays the
        speech in order and the others hear it when it is actually said. Only minds in the same area hear it."""
        a = self.agents[agent_id]
        asked = self.monotonic()
        msg: dict[str, Any] = {"type": "say", "agent": agent_id, "text": text, "id": f"{agent_id}-{time.time_ns()}"}
        if tone in TONES and tone != "neutral":
            msg["tone"] = tone
        if duration_ms:
            msg["duration_ms"] = duration_ms
        audio = await self._tts(a, text, tone)
        if audio:
            msg["audio"], msg["duration_ms"] = audio
        length = int(msg.get("duration_ms") or 0) or duration_ms or 0
        start, until = await self._take_floor(length)
        if self._cut_at.get(agent_id, asked) > asked:  # the owner cut this mind off while the line waited [V-6]
            if self._floor_free_at == until:
                self._floor_free_at = start
            raise SpeechCut("not said: your owner started talking while you were speaking, so you stopped")
        self.attention.spoke(agent_id)
        self.transcript.append({"type": "say", "agent": agent_id, "text": text, "ts": time.time()})
        self.last_duration[agent_id] = length
        await self.broadcast(msg)
        # only a line that went out can be cut: a speech_cut never reaches a viewer before its say
        self._on_air = self._lines[agent_id] = OnAir(agent_id, text, start, until)
        await self.set_status(agent_id, "speaking")  # sets the status before yielding: a cut that follows wins
        near = self.listeners(agent_id)
        to = [x for x in self.addressed(text, exclude=agent_id) if any(e.agent_id == x for e in near)]
        for env in near:
            addressed = env.agent_id in to and self._may_wake(env.agent_id)
            env.hear(speaker_id=agent_id, speaker_name=a.name, text=text, owner=False, addressed=addressed)
        return to

    async def use(self, agent_id: str, obj_id: str, use_id: str) -> str:
        """Use an object (layout `uses`): walk to it, apply its state change and/or one-off event."""
        obj = self.layout_object(obj_id)
        uses = {u["id"]: u for u in (obj or {}).get("uses", [])}
        if obj is None or not uses:
            usable = ", ".join(o["id"] for o in self.layout.get("objects", []) if o.get("uses"))
            raise ValueError(f"{obj_id!r} cannot be used; usable things: {usable or 'none'}")
        if use_id not in uses:
            raise ValueError(f"{obj_id} can be used to: {', '.join(uses)}")
        use = uses[use_id]
        a = self.agents[agent_id]
        if obj.get("zone") and a.zone != obj["zone"]:
            await self.move(agent_id, obj["zone"])
        if use.get("set"):
            self.objects.setdefault(obj_id, {}).update(use["set"])
        msg: dict[str, Any] = {"type": "object", "id": obj_id, "state": self.objects.get(obj_id, {}), "agent": agent_id}
        if use.get("event"):
            msg["event"] = use["event"]
        await self.broadcast(msg)
        did = use.get("label", f"{use_id} the {obj['label']}")
        for env in self.listeners(agent_id):
            env.notice("presence", f"{a.name}: {did[0].lower() + did[1:]}")
        return did

    async def play(
        self, agent_id: str, instrument: str, notes: str, bpm: int = music.DEFAULT_BPM, title: str = ""
    ) -> tuple[str, int]:
        """Play a short piece on an instrument of the world (notation: mindform.music). Returns (zone, length ms)."""
        zone = self.instrument_zone(instrument)
        if zone is None:
            have = sorted({z["instrument"] for z in self.layout.get("zones", []) if z.get("instrument")})
            raise ValueError(f"there is no {instrument} here; instruments: {', '.join(have) or 'none'}")
        parsed, length = music.parse(notes, bpm)
        a = self.agents[agent_id]
        if a.zone != zone:
            await self.move(agent_id, zone)
        await self._take_floor(length)
        msg = {"type": "play", "agent": agent_id, "instrument": instrument, "bpm": bpm, "title": title[:80],
               "notes": [n.to_json() for n in parsed], "duration_ms": length,
               "id": f"{agent_id}-{time.time_ns()}"}  # fmt: skip
        self.transcript.append({"type": "play", "agent": agent_id, "title": title[:80], "ts": time.time()})
        await self.broadcast(msg)
        named = f" «{title[:80]}»" if title else ""
        for env in self.listeners(agent_id):
            env.notice("overheard", f"{a.name} played{named} on the {instrument} (about {length / 1000:.0f} s)")
        return zone, length

    def _may_wake(self, listener: str) -> bool:
        """Minds addressing each other in the room cool down: at most MIND_TALK_WAKES wakes of one listener per
        MIND_TALK_WINDOW_S; beyond that the line is overheard until the window frees or the owner speaks."""
        now = self.monotonic()
        recent = [t for t in self._mind_talk.get(listener, []) if now - t < MIND_TALK_WINDOW_S]
        if len(recent) >= MIND_TALK_WAKES:
            self._mind_talk[listener] = recent
            return False
        self._mind_talk[listener] = [*recent, now]
        return True

    async def _tts(self, agent: Agent, text: str, tone: str | None = None) -> tuple[str, int] | None:
        """Speech audio for a bubble, only when someone listens and the agent has a voice."""
        voice = agent.voice.get("azure")
        if not (voice and self.audio_on() and self.speech.available):
            return None
        style, degree, prosody = voice_params(agent.voice, tone)
        try:
            data = await self.speech.synthesize(text, voice, style, degree=degree, prosody=prosody)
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

    def _notify(self, stream: str, actor: str, text: str) -> None:
        for env in self.envs.values():
            if env.agent_id != actor:
                env.notice(stream, text)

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

    async def user_say(self, text: str, source: str = "web", to: list[str] | None = None) -> None:
        """The owner speaks into the room. Typed speech is for the minds named in it, else the host, and engages
        them [V-5]; `to` is given when the recipients were already decided (an utterance, see _dispatch_utterance)."""
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        if to is None:
            host = self.host_agent()
            to = self.addressed(text) or ([host] if host else [])
            self.attention.addressed(to)
        if to:
            self._mind_talk.clear()  # the owner joined the conversation: the minds may answer each other again
        await self.broadcast({"type": "user_said", "text": text, "from": self.owner})
        self.transcript.append({"type": "user_said", "text": text, "from": self.owner, "ts": time.time()})
        for fn in self.on_user_say:
            fn(text)
        for env in self.envs.values():
            env.hear(speaker_id="owner", speaker_name=self.owner, text=text, owner=True,
                     addressed=env.agent_id in to, note=self._note_for(env.agent_id))  # fmt: skip

    async def voice(self, text: str, mode: str = "ptt") -> None:
        """A recognized speech segment from the owner's microphone; merged into utterances by pauses. `mode` is
        how the microphone was used: "ptt" (push-to-talk, the default) or "handsfree" (always on) [V-5]."""
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        if self._ear is None:
            # browser recognition already ends a segment at a pause; this only joins segments said in one go
            self._ear = Coalescer(self._utterance, quiet_s=0.7, max_wait_s=8.0)
        if len(self._ear) < MAX_UTTERANCE_PARTS:  # a flood of segments cannot grow it without limit
            self._ear.push((text, mode == "handsfree"))

    def _utterance(self, parts: list[tuple[str, bool]]) -> None:
        texts = [t for t, _ in parts[:MAX_UTTERANCE_PARTS]]
        text = "".join(p if p[-1:] in "，。！？,.!?；;…" else p + "，" for p in texts).rstrip("，,")
        # hands-free only if every segment was: a push-to-talk segment makes the whole utterance deliberate
        hands_free = all(h for _, h in parts)
        self.spawn(self._dispatch_utterance(text[:MAX_VIEWER_TEXT], hands_free))

    async def _dispatch_utterance(self, text: str, hands_free: bool = False) -> None:
        named = self.addressed(text, strict=hands_free)
        to = self.attention.route(addressed=named, host=self.host_agent(), hands_free=hands_free)
        if to:
            self._mind_talk.clear()
        await self.broadcast({"type": "heard", "text": text, "from": self.owner})
        self.transcript.append({"type": "heard", "text": text, "from": self.owner, "ts": time.time()})
        if not self.voices:  # no voice module: still let the owner be heard, as speech in the room
            await self.user_say(text, to=to)
            return
        for env in self.envs.values():
            addressed = env.agent_id in to
            voice = self.voices.get(env.agent_id)
            note = self._note_for(env.agent_id)
            if addressed and voice is not None:
                voice.utterance(text, addressed=True, note=note)
            else:  # addressed minds without a voice module hear it as speech; the others overhear it
                env.hear(speaker_id="owner", speaker_name=self.owner, text=text, owner=True, addressed=addressed,
                         note=note)  # fmt: skip

    async def barge_in(self, agent: str | None = None) -> str | None:
        """The owner started talking over the line being played (hands-free, wearing headphones) [V-6]: every
        viewer stops it, the rest of its floor is given back, and the mind is told with the next owner speech it
        receives. `agent` is the character the viewer was playing: its last line is cut up to BARGE_IN_SLACK_S
        after its floor window (the viewer plays behind the server); without it, the line whose floor window
        contains now. Returns the mind that was cut off, if any."""
        now = self.monotonic()
        if agent is not None:
            line = self._lines.get(agent)
            if line is None or not line.start <= now < line.until + BARGE_IN_SLACK_S:
                return None
        else:
            line = self._on_air
            if line is None or not line.start <= now < line.until:
                return None
        if self._lines.get(line.agent) is line:
            del self._lines[line.agent]
        if self._on_air is line:
            self._on_air = None
        if self._floor_free_at == line.until:  # nobody queued behind it (a queued line keeps its turn)
            self._floor_free_at = min(now, line.until)
        self._interrupted[line.agent] = (line.text, now)
        self._cut_at[line.agent] = now
        await self.broadcast({"type": "speech_cut", "agent": line.agent})
        env = self.envs.get(line.agent)
        if env is not None:
            await self.set_status(line.agent, env.mind_status)  # no longer speaking
        return line.agent

    def _note_for(self, agent_id: str) -> str | None:
        """A one-shot note for a mind whose line was cut off, carried by the next owner speech it receives."""
        said, at = self._interrupted.pop(agent_id, ("", 0.0))
        if not said or self.monotonic() - at > INTERRUPTED_NOTE_S:
            return None
        said = " ".join(said.split())
        if len(said) > INTERRUPTED_QUOTE_CHARS:
            said = said[: INTERRUPTED_QUOTE_CHARS - 1] + "…"
        return INTERRUPTED_NOTE.format(said)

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
            away = None if self._viewers_left_at is None else time.monotonic() - self._viewers_left_at
            greet = self._arrival()
            host = self.host_agent()
            for env in self.envs.values():
                if greet and env.agent_id == host:
                    env.arrival(self.owner, away)
                else:
                    env.notice("presence", f"{self.owner} opened the window into the studio (is watching now)")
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
                        await self.voice(msg["text"], mode=str(msg.get("mode") or "ptt"))
                    elif kind == "barge_in":
                        agent = msg.get("agent")
                        await self.barge_in(agent if isinstance(agent, str) and agent in self.agents else None)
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
            if not self.viewers:
                self._viewers_left_at = time.monotonic()
                for env in self.envs.values():
                    env.notice("presence", f"{self.owner} closed the window into the studio")
        return ws

    def _arrival(self) -> bool:
        """Is the owner opening the world an arrival worth a greeting? Not at night, not after a short absence,
        at most once per ARRIVAL_ABSENCE_S."""
        now = time.monotonic()
        recent = [t for t in (self._viewers_left_at, self._last_arrival) if t is not None]
        if self.is_night() or any(now - t < ARRIVAL_ABSENCE_S for t in recent):
            return False
        self._last_arrival = now
        return True

    # ---- server --------------------------------------------------------------
    def _viewer_host(self, request: web.Request) -> tuple[str, str]:
        """(host as the viewer's browser sees it, scheme). Behind a local reverse proxy (`tailscale serve`) the
        forwarded headers say so; they are only believed from a loopback peer."""
        local_peer = (request.remote or "") in ("127.0.0.1", "::1")
        host = (request.headers.get("X-Forwarded-Host") if local_peer else None) or request.host
        scheme = (request.headers.get("X-Forwarded-Proto") if local_peer else None) or request.scheme
        return host.split(",")[0].strip(), scheme.split(",")[0].strip()

    @web.middleware
    async def _guard(self, request: web.Request, handler):
        """Viewers are untrusted: same-origin only (no cross-site WebSocket hijacking); on loopback only localhost
        or an allowed proxy name (no DNS rebinding); a token for anything that is not plain localhost."""
        from urllib.parse import urlsplit

        host, scheme = self._viewer_host(request)
        hostname = _hostname(host)
        on_loopback = self.host in LOOPBACK
        if on_loopback and hostname not in LOOPBACK and hostname not in self.allowed_hosts:
            raise web.HTTPForbidden(text="open the studio via localhost (or a host name allowed with --allow-host)")
        origin = request.headers.get("Origin")
        if origin:
            o = urlsplit(origin)
            if _netloc(o.netloc, o.scheme) != _netloc(host, scheme):
                raise web.HTTPForbidden(text="cross-origin requests are not allowed")
        needs_token = not on_loopback or hostname not in LOOPBACK
        if needs_token:
            given = request.query.get("token") or request.cookies.get("mindform_token")
            if not self.access_token or not given or not hmac.compare_digest(given, self.access_token):
                raise web.HTTPForbidden(text="open the URL with ?token=… printed by `mindform up`")
            response = await handler(request)
            if request.query.get("token") and isinstance(response, web.StreamResponse) and not response.prepared:
                response.set_cookie("mindform_token", self.access_token, httponly=True, samesite="Strict",
                                    secure=scheme == "https", max_age=180 * 86400)  # fmt: skip
            return response
        return await handler(request)

    async def start(self) -> None:
        if (self.host not in LOOPBACK or self.allowed_hosts) and not self.access_token:
            self.access_token = secrets.token_urlsafe(18)
        app = web.Application(middlewares=[self._guard], client_max_size=4 * 1024 * 1024)
        app.router.add_get("/ws", self._handle_ws)
        app.router.add_get("/models/index.json", self._model_index)
        app.router.add_get("/voice/config", self._voice_config)
        app.router.add_get("/audio/{name}", self._audio_file)
        app.router.add_get("/models/{name}", self._model)
        app.router.add_get("/world/studio.json", self._layout)
        app.router.add_get("/", self._index)
        app.add_routes(self.routes)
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
        self._next_ambient = time.monotonic() + self.rng.uniform(*AMBIENT_EVERY_S)
        while True:
            await asyncio.sleep(60)
            info = self.time_info()
            await self.broadcast({"type": "time", **info})
            if self.ambient and time.monotonic() >= self._next_ambient:
                self._next_ambient = time.monotonic() + self.rng.uniform(*AMBIENT_EVERY_S)
                await self.ambient_event()

    def _ambient_applies(self, ev: dict[str, Any], bucket: str) -> bool:
        if bucket not in ev.get("times", [bucket]):
            return False
        # optional conditions on object state, e.g. {"lanterns.lit": false}
        for key, want in (ev.get("requires") or {}).items():
            obj, _, prop = key.partition(".")
            if self.objects.get(obj, {}).get(prop) != want:
                return False
        return True

    async def ambient_event(self, event: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """A small event in one area (world/ambient.json): viewers render its effect, minds there notice it."""
        if event is None:
            now = self.clock.local()
            bucket = time_bucket(now.hour + now.minute / 60)
            pool = [e for e in self.ambient if self._ambient_applies(e, bucket)]
            if not pool:
                return None
            event = self.rng.choices(pool, weights=[max(0.01, float(e.get("weight", 1))) for e in pool])[0]
        effect = event.get("effect") if event.get("effect") in AMBIENT_EFFECTS else "none"
        await self.broadcast({"type": "ambient", "area": event["area"], "effect": effect, "text": event["text"]})
        for env in self.envs.values():
            if self.agent_area(env.agent_id) == event["area"]:
                env.notice("ambient", event["text"])
        return event
