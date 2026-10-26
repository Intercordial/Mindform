"""Dev mock of the Mindform world server (docs/design/world-protocol.md).

Serves the built viewer (web/dist) and the character models (assets/models),
accepts viewers on /ws, sends a snapshot, then loops a scripted scene in the
house (M6: the studio and the spring garden behind it): the three minds walk
between the areas, talk with tones, gesture, play the keyboard and the koto
(`play`), feed the koi and light the stone lanterns (`object` uses with
`event`/`agent`), and the garden has small ambient events (`ambient`). A
viewer's `user_say` is echoed back as `user_said` and Sora answers with a
canned line.

M5 (voice, vision): `GET /voice/config` issues a real Azure Speech token when
AZURE_SPEECH_KEY / AZURE_SPEECH_REGION are set (run via `bash -ic` so ~/.bashrc
provides them), else answers enabled=false. `voice` finals are coalesced (1.2 s
quiet / 8 s max) and echoed as `heard`, then Sora answers. While a viewer has
`audio_on`, every `say` carries an `audio` URL: a synthetic "babble" WAV by
default (free, offline; good enough for lip sync), or real Azure TTS with
`--tts azure`. `glance` / `watch_frame` images are validated (JPEG, size) and
logged (optionally saved with `--save-frames DIR`); `watch` is broadcast as
`watching` to every viewer.

XR (docs/design/XR.md): `presence`, `point` and `gesture` are logged; a `voice`
segment's `to` hint (pinch over facing) picks who answers and is echoed in
`heard.to`; a wave makes its target wave back (at most every 20 s). `xr_debug`
events are logged, and pages that sent `hello` get `reload` when
web/dist/index.html changes.

    cd web && npm run build && cd ..
    uv run python scripts/world_mock.py            # http://127.0.0.1:8770
    uv run python scripts/world_mock.py --port 9000 --daylight 0.3 --speed 2
    bash -ic 'uv run python scripts/world_mock.py --tts azure'   # real voice token + TTS

This is a stand-in for the real world environment (M4/M5); nothing here is used
by the minds themselves.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import base64
import binascii
import contextlib
import contextvars
import datetime as dt
import io
import itertools
import json
import logging
import math
import os
import random
import re
import time
import wave
from collections import deque
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import aiohttp
from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
MODELS = ROOT / "assets" / "models"
LAYOUT = ROOT / "world" / "studio.json"

log = logging.getLogger("world_mock")

# set inside a viewer conversation so its own messages bypass the scene pause
IN_CONVERSATION: contextvars.ContextVar[bool] = contextvars.ContextVar("in_conversation", default=False)

NAMES = {"sora": "天野空", "yui": "白石结衣", "nana": "水濑奈奈"}

REPLIES = [
    "你好呀！欢迎来到我们的工作室～",
    "收到！我记下来了。",
    "嗯嗯，我在听哦。",
    "这个问题好有意思，让我想一想……",
    "要不要一起听听我们刚写的旋律？",
]

# D7: one Azure neural voice per character (never a clone of the original voice actress)
VOICES = {"sora": "zh-CN-XiaoyiNeural", "yui": "zh-CN-XiaomengNeural", "nana": "zh-CN-XiaohanNeural"}

MAX_IMAGE_CHARS = 1_500_000  # protocol limit for one data URL
WS_MAX_MSG = 2 * 1024 * 1024  # room for one image message
AUDIO_TTL_S = 600
TOKEN_REUSE_S = 480  # Azure tokens live 10 minutes; hand out a fresh one well before that
MIN_GLANCE_INTERVAL_S = 3.0  # same limits as the real world server
MIN_WATCH_INTERVAL_S = 3.0  # M6: a fresh frame may come with each thing the owner says
COALESCE_QUIET_S = 1.2
COALESCE_MAX_S = 8.0
PAUSES = set("，。！？、；：…,.!?;:~～")

NOTE_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def parse_notes(text: str) -> tuple[list[dict[str, Any]], float]:
    """`C4 E4+G4:2 R | ...` (the world.play notation) -> protocol notes and total beats."""
    notes: list[dict[str, Any]] = []
    t = 0.0
    for tok in text.replace("|", " ").split():
        pitch, _, beats = tok.partition(":")
        d = float(beats) if beats else 1.0
        if pitch.upper() != "R":
            midi = []
            for p in pitch.split("+"):
                m = re.fullmatch(r"([A-Ga-g])([#b]?)(-?\d)", p)
                if not m:
                    raise ValueError(f"bad pitch {p!r}")
                n = NOTE_NAMES[m.group(1).upper()] + (1 if m.group(2) == "#" else -1 if m.group(2) == "b" else 0)
                midi.append(12 * (int(m.group(3)) + 1) + n)
            notes.append({"t": round(t, 4), "d": d, "midi": midi})
        t += d
    return notes, t


SAKURA = (
    "A4 A4 B4:2 | A4 A4 B4:2 | A4 B4 C5 B4 | A4 B4:0.5 A4:0.5 F4:2 | E4 C4 E4 F4 | E4 E4:0.5 C4:0.5 B3:2 | "
    "A4 B4 C5 B4 | A4 B4:0.5 A4:0.5 F4:2 | E4 C4 E4 F4 | E4 E4:0.5 C4:0.5 B3:2 | A4 A4 B4:2 | A4 A4 B4:2 | "
    "E4 F4 B4:0.5 A4:0.5 F4 | E4:3"
)
TWINKLE = (
    "C4+C5 C5 G4+G5 G5 | A4+A5 A5 E4+G5:2 | F4+F5 F5 C4+E5 E5 | G3+D5 D5 C4+E4+C5:2 | "
    "G4+G5 G5 F4+F5 F5 | C4+E5 E5 G3+D5:2 | G4+G5 G5 F4+F5 F5 | C4+E5 E5 G3+B3+D5:2 | C4+E4+G4+C5:3"
)


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from the first SOF marker of a JPEG, or None."""
    if data[:3] != b"\xff\xd8\xff":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(data[i + 2 : i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h = int.from_bytes(data[i + 5 : i + 7], "big")
            w = int.from_bytes(data[i + 7 : i + 9], "big")
            return w, h
        i += 2 + length
    return None


def decode_image(value: Any) -> tuple[bytes, int, int]:
    """Validate a `data:image/jpeg;base64,...` frame; returns (jpeg, width, height)."""
    prefix = "data:image/jpeg;base64,"
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ValueError("not a data:image/jpeg;base64 URL")
    if len(value) > MAX_IMAGE_CHARS:
        raise ValueError(f"too large ({len(value)} chars > {MAX_IMAGE_CHARS})")
    try:
        data = base64.b64decode(value[len(prefix) :], validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError(f"bad base64: {e}") from None
    size = jpeg_size(data)
    if not size:
        raise ValueError("not a JPEG")
    return data, size[0], size[1]


# harmonic weights roughly shaped like the formants of a / i / u at a ~230 Hz voice
VOWEL_PROFILES = [
    [(1, 0.45), (2, 0.6), (3, 0.9), (4, 1.0), (5, 0.75), (6, 0.35), (8, 0.15)],
    [(1, 1.0), (2, 0.3), (9, 0.45), (10, 0.55), (11, 0.4), (13, 0.15)],
    [(1, 1.0), (2, 0.75), (3, 0.5), (4, 0.2)],
]


def babble_wav(text: str, seed: str, rate: int = 16000) -> tuple[bytes, int]:
    """A speech-like WAV (one voiced syllable per character, pauses at punctuation).

    Not words: just something with a syllable rhythm and changing vowels, so the
    client's playback and lip sync can be tested without a TTS service.
    """
    rng = random.Random(seed)
    base = 225 + (sum(map(ord, seed)) % 40)
    out = array.array("h")
    two_pi = 2 * math.pi
    for ch in text:
        if ch in PAUSES:
            out.extend([0] * int(0.2 * rate))
            continue
        if ch.isspace():
            out.extend([0] * int(0.06 * rate))
            continue
        n = int((0.16 + rng.uniform(-0.025, 0.04)) * rate)
        profile = VOWEL_PROFILES[rng.randrange(len(VOWEL_PROFILES))]
        norm = sum(a for _, a in profile)
        f0 = base * (1 + rng.uniform(-0.06, 0.09))
        glide = rng.uniform(-0.08, 0.05)
        loud = rng.uniform(0.55, 0.85)
        phase = 0.0
        for k in range(n):
            x = k / n
            phase += two_pi * f0 * (1 + glide * x) / rate
            env = math.sin(math.pi * x) ** 0.7
            v = sum(a * math.sin(h * phase) for h, a in profile) / norm
            out.append(int(max(-1.0, min(1.0, v * env * loud)) * 26000))
        out.extend([0] * int(0.035 * rate))
    out.extend([0] * int(0.15 * rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(out.tobytes())
    return buf.getvalue(), round(len(out) * 1000 / rate)


class Azure:
    """Azure Speech via REST with the subscription key from the environment (never logged)."""

    def __init__(self, key: str | None, region: str | None) -> None:
        self.key = key
        self.region = region
        self.session: aiohttp.ClientSession | None = None
        self._token: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.key and self.region)

    async def token(self) -> tuple[str, int]:
        """A cached STS token and its remaining lifetime in seconds."""
        async with self._lock:
            now = time.monotonic()
            if self._token is None or now - self._token[1] > TOKEN_REUSE_S:
                url = f"https://{self.region}.api.cognitive.microsoft.com/sts/v1.0/issueToken"
                assert self.session and self.key
                async with self.session.post(
                    url, headers={"Ocp-Apim-Subscription-Key": self.key, "Content-Length": "0"}
                ) as r:
                    if r.status != 200:
                        raise RuntimeError(f"issueToken failed: HTTP {r.status}")
                    self._token = (await r.text(), now)
                log.info("voice: issued an Azure Speech token (region %s)", self.region)
            return self._token[0], int(600 - (now - self._token[1]))

    async def tts(self, voice: str, text: str) -> bytes:
        url = f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1"
        ssml = f"<speak version='1.0' xml:lang='zh-CN'><voice name='{voice}'>{xml_escape(text)}</voice></speak>"
        assert self.session and self.key
        headers = {
            "Ocp-Apim-Subscription-Key": self.key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
            "User-Agent": "mindform-world-mock",
        }
        async with self.session.post(url, data=ssml.encode("utf-8"), headers=headers) as r:
            if r.status != 200:
                raise RuntimeError(f"TTS failed: HTTP {r.status}")
            return await r.read()


def daylight_at(t: dt.datetime) -> float:
    """Same curve as src/mindform/world.py: cosine dawn 5-8 h, dusk 16-19 h."""
    h = t.hour + t.minute / 60
    if h < 5 or h >= 19:
        return 0.0
    if h < 8:
        return round(0.5 - 0.5 * math.cos(math.pi * (h - 5) / 3), 3)
    if h < 16:
        return 1.0
    return round(0.5 + 0.5 * math.cos(math.pi * (h - 16) / 3), 3)


class World:
    def __init__(
        self,
        layout: dict[str, Any],
        daylight: float | None,
        speed: float,
        *,
        azure: Azure | None = None,
        voice: bool = True,
        tts: str = "babble",
        save_frames: Path | None = None,
    ) -> None:
        self.layout = layout
        self.daylight_override = daylight
        self.speed = speed
        self.agents: dict[str, dict[str, Any]] = {
            aid: {
                "id": aid,
                "name": NAMES.get(aid, aid),
                "model": aid,
                "zone": zone,
                "expression": "neutral",
                "status": "idle",
            }
            for aid, zone in layout["spawn"].items()
        }
        self.objects: dict[str, dict[str, Any]] = {o["id"]: dict(o.get("state") or {}) for o in layout["objects"]}
        self.viewers: dict[web.WebSocketResponse, str] = {}
        self.debug_viewers: set[web.WebSocketResponse] = set()  # sent xr_debug hello: told about new builds
        self.reload_task: asyncio.Task | None = None
        self.last_wave: dict[str, float] = {}
        self.ids = itertools.count(1)
        # held while Sora answers a viewer; the scripted scene waits for it
        self.conversation = asyncio.Lock()
        # M5
        self.azure = azure or Azure(None, None)
        self.voice_enabled = voice
        self.tts_mode = tts
        self.save_frames = save_frames
        self.audio_viewers: set[web.WebSocketResponse] = set()
        self.audio: dict[str, tuple[bytes, str, float]] = {}  # id -> (data, content type, created)
        self.audio_cache: dict[tuple[str, str], tuple[str, str, int]] = {}  # (agent, text) -> (id, url, ms)
        self.watching = False
        self.watch_owner: web.WebSocketResponse | None = None
        self.frames = itertools.count(1)
        self.last_frame: dict[str, float] = {}
        self.transcript: deque[dict[str, Any]] = deque(maxlen=40)  # recent talk, for snapshots

    # ---- state -------------------------------------------------------------

    def time_msg(self) -> dict[str, Any]:
        now = dt.datetime.now().astimezone()
        d = self.daylight_override if self.daylight_override is not None else daylight_at(now)
        return {"iso": now.isoformat(timespec="seconds"), "daylight": d}

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "layout": self.layout,
            "agents": list(self.agents.values()),
            "objects": [{"id": k, "state": v} for k, v in self.objects.items()],
            "time": self.time_msg(),
            "transcript": list(self.transcript),
        }

    def apply(self, msg: dict[str, Any]) -> None:
        t = msg["type"]
        a = self.agents.get(msg.get("agent", ""))
        if t == "move" and a:
            a["zone"] = msg["to"]
        elif t == "emote" and a and msg.get("expression"):
            a["expression"] = msg["expression"]
        elif t == "status" and a:
            a["status"] = msg["status"]
        elif t == "object":
            self.objects.setdefault(msg["id"], {}).update(msg["state"])
        elif t == "say":
            self.transcript.append({"type": "say", "agent": msg["agent"], "text": msg["text"], "ts": time.time()})
        elif t in ("user_said", "heard"):
            self.transcript.append({"type": t, "text": msg["text"], "from": msg.get("from"), "ts": time.time()})

    async def send(self, msg: dict[str, Any]) -> None:
        # the scripted scene holds still while Sora answers a viewer
        if not IN_CONVERSATION.get() and msg["type"] != "time":
            while self.conversation.locked():
                await asyncio.sleep(0.2)
        self.apply(msg)
        data = json.dumps(msg, ensure_ascii=False)
        for ws in list(self.viewers):
            try:
                await ws.send_str(data)
            except (ConnectionError, RuntimeError):
                self.viewers.pop(ws, None)

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds / self.speed)

    # ---- helpers for the script ------------------------------------------------

    async def say(
        self, agent: str, text: str, expression: str | None = None, gesture: str = "none", tone: str | None = None
    ) -> None:
        prev = self.agents[agent]["status"]
        if expression or gesture != "none":
            await self.send(
                {
                    "type": "emote",
                    "agent": agent,
                    "expression": expression or self.agents[agent]["expression"],
                    "gesture": gesture,
                }
            )
        msg: dict[str, Any] = {"type": "say", "agent": agent, "text": text, "id": f"s{next(self.ids)}"}
        if tone:
            msg["tone"] = tone
        seconds = 1.2 + 0.15 * len(text)
        if self.audio_viewers:
            speech = await self.speech(agent, text)
            if speech:
                msg["audio"], msg["duration_ms"] = speech
                seconds = max(seconds, speech[1] / 1000 + 0.8)
        await self.send({"type": "status", "agent": agent, "status": "speaking"})
        await self.send(msg)
        await self.wait(seconds)
        await self.send({"type": "status", "agent": agent, "status": "idle" if prev == "speaking" else prev})

    # ---- M5: speech audio ------------------------------------------------------------

    async def speech(self, agent: str, text: str) -> tuple[str, int] | None:
        """URL and duration of `text` spoken by `agent` (synthesized once, then cached)."""
        now = time.monotonic()
        for k, (_, _, created) in list(self.audio.items()):
            if now - created > AUDIO_TTL_S:
                del self.audio[k]
        self.audio_cache = {k: v for k, v in self.audio_cache.items() if v[0] in self.audio}
        cached = self.audio_cache.get((agent, text))
        if cached:
            return cached[1], cached[2]
        try:
            if self.tts_mode == "azure" and self.azure.configured:
                data = await self.azure.tts(VOICES.get(agent, VOICES["sora"]), text)
                ext, ctype = "mp3", "audio/mpeg"
                ms = round(len(data) * 8 / 48_000 * 1000)  # 48 kbit/s CBR
            else:
                data, ms = await asyncio.to_thread(babble_wav, text, agent)
                ext, ctype = "wav", "audio/wav"
        except Exception as e:  # the bubble still works without audio
            log.warning("speech synthesis failed: %s", e)
            return None
        aid = f"{agent}-{next(self.ids)}"
        self.audio[aid] = (data, ctype, now)
        url = f"/audio/{aid}.{ext}"
        self.audio_cache[(agent, text)] = (aid, url, ms)
        return url, ms

    async def emote(self, agent: str, expression: str | None = None, gesture: str = "none") -> None:
        msg: dict[str, Any] = {"type": "emote", "agent": agent, "gesture": gesture}
        if expression:
            msg["expression"] = expression
        await self.send(msg)

    async def move(self, agent: str, zone: str, settle: float = 4.0) -> None:
        await self.send({"type": "move", "agent": agent, "to": zone})
        await self.wait(settle)

    async def status(self, agent: str, status: str) -> None:
        await self.send({"type": "status", "agent": agent, "status": status})

    async def look(self, agent: str, target: str | None) -> None:
        await self.send({"type": "look", "agent": agent, "target": target})

    async def screen(self, text: str, title: str = "lyrics.txt") -> None:
        await self.send({"type": "object", "id": "computer", "state": {"on": True, "title": title, "text": text}})

    # ---- M6: instruments, object uses, ambient events ---------------------------------

    def zone_of(self, kind: str, value: str) -> str | None:
        for z in self.layout["zones"]:
            if z.get(kind) == value:
                return z["id"]
        return None

    async def play(self, agent: str, instrument: str, notation: str, bpm: int = 96, title: str | None = None) -> None:
        """Walk to the instrument, then play (holds the floor for the length of the piece)."""
        zone = self.zone_of("instrument", instrument)
        if zone and self.agents[agent]["zone"] != zone:
            await self.move(agent, zone, 7)
        notes, beats = parse_notes(notation)
        ms = round(beats * 60000 / bpm)
        msg: dict[str, Any] = {
            "type": "play",
            "agent": agent,
            "instrument": instrument,
            "bpm": bpm,
            "notes": notes,
            "duration_ms": ms,
            "id": f"p{next(self.ids)}",
        }
        if title:
            msg["title"] = title
        await self.send(msg)
        # the floor is held for the real length of the piece (viewers play all of it)
        await asyncio.sleep(ms / 1000 + 1.0)

    async def use(self, agent: str, obj: str, use: str) -> None:
        """`world.use`: walk to the object's zone, apply `set`, broadcast `object` (with `event`, `agent`)."""
        o = next(o for o in self.layout["objects"] if o["id"] == obj)
        u = next(u for u in o.get("uses", []) if u["id"] == use)
        zone = o.get("zone")
        if zone and self.agents[agent]["zone"] != zone:
            await self.move(agent, zone, 7)
        msg: dict[str, Any] = {"type": "object", "id": obj, "state": dict(u.get("set") or {}), "agent": agent}
        if u.get("event"):
            msg["event"] = u["event"]
        await self.send(msg)
        await self.wait(2.5)

    async def ambient(self, effect: str, text: str, area: str = "garden") -> None:
        await self.send({"type": "ambient", "area": area, "effect": effect, "text": text})

    # ---- scripted scene -----------------------------------------------------------

    async def scene(self) -> None:
        """One pass of the demo loop (~4 minutes at speed 1): the studio, then the garden, then home."""
        # -- in the studio
        await self.status("sora", "working")
        await self.screen("今天的歌词草稿\n窗外的樱花一点点变暖")
        await self.wait(2)
        await self.say("yui", "今天外面的天好好啊，樱花全开了！", "happy", "wave", tone="excited")
        await self.look("nana", "yui")
        await self.say("nana", "等我把这一章乐理看完。", "relaxed", "nod", tone="gentle")
        await self.status("sora", "idle")
        await self.look("sora", "yui")
        await self.say("sora", "铃，先帮我听听这段旋律吧！", "happy", tone="cheerful")
        await self.move("yui", "center", 4)
        await self.play("sora", "piano", TWINKLE, bpm=104, title="小星星")
        await self.emote("yui", "happy", "clap")
        await self.say("yui", "好耶！我来当第一个听众～", "happy", "cheer", tone="excited")
        await self.look("nana", "sora")
        await self.say("nana", "副歌那里可以再降半个音试试。", "neutral", "think", tone="serious")
        await self.say("sora", "啊，真的！谢谢奈奈～", "happy", "bow", tone="cheerful")
        await self.look("sora", None)
        # -- out into the garden
        await self.use("yui", "window", "open")
        await self.say("yui", "走吧，去庭院看枝垂樱！", "happy", "wave", tone="cheerful")
        await self.move("yui", "cherry", 9)
        await self.ambient("petal_gust", "一阵风吹过，枝垂樱的花瓣纷纷落在池面上。")
        await self.emote("yui", "happy", "laugh")
        await self.say("yui", "哇——花瓣像雪一样！", "happy", "stretch", tone="excited")
        await self.move("nana", "pond", 10)
        await self.use("nana", "pond", "feed")
        await self.ambient("koi_splash", "一尾锦鲤跃出水面，又扑通一声落回池里。")
        await self.say("nana", "锦鲤们都游过来了呢。", "relaxed", "nod", tone="gentle")
        await self.move("sora", "engawa", 9)
        await self.say("sora", "我也来坐坐～", "relaxed", tone="gentle")
        await self.ambient("bird", "一只绣眼鸟停在樱花枝上，啾啾叫了两声。")
        await self.wait(3)
        await self.play("sora", "koto", SAKURA, bpm=76, title="さくら さくら")
        await self.emote("nana", "happy", "clap")
        await self.say("nana", "是《さくら さくら》呀，真应景。", "happy", "nod", tone="gentle")
        await self.say("sora", "嘿嘿，被夸了……", "happy", "shy", tone="shy")
        await self.ambient("wind_chime", "檐下的风铃叮铃作响。")
        await self.use("yui", "lanterns", "light")
        await self.say("yui", "天快黑了，点上石灯笼吧。", "happy", "dance", tone="cheerful")
        await self.ambient("lantern_flicker", "石灯笼里的火光轻轻摇曳。")
        await self.move("yui", "bridge", 8)
        await self.say("yui", "从桥上看，倒影好漂亮！", "surprised", tone="excited")
        await self.move("nana", "corridor", 9)
        await self.say("nana", "回廊里很安静，适合读书。", "relaxed", tone="gentle")
        await self.wait(20)
        # -- home again
        await self.use("yui", "lanterns", "douse")
        await self.move("sora", "desk", 12)
        await self.status("sora", "working")
        await self.screen("第二段\n枝垂樱的影子落在水面\n像在等谁回家", "lyrics.txt")
        await self.move("yui", "sofa", 12)
        await self.use("yui", "window", "close")
        await self.status("yui", "sleeping")
        await self.move("nana", "bookshelf", 12)
        await self.look("nana", None)
        await self.wait(5)
        await self.status("yui", "idle")
        await self.say("yui", "诶？我刚才睡着了吗……", "surprised", tone="shy")
        await self.say("nana", "才睡了一小会儿。", "relaxed", "shake_head", tone="gentle")
        await self.emote("yui", "neutral")
        await self.emote("nana", "neutral")
        await self.status("sora", "idle")
        await self.wait(6)

    async def run_scene_forever(self) -> None:
        await self.wait(2.5)
        while True:
            try:
                await self.scene()
            except Exception:  # keep the demo alive whatever happens
                log.exception("scene failed")
                await asyncio.sleep(2)

    async def tick_time(self) -> None:
        while True:
            await asyncio.sleep(30)
            await self.send({"type": "time", **self.time_msg()})

    async def answer(self, text: str, name: str, echo: str = "user_said", who: str = "sora") -> None:
        IN_CONVERSATION.set(True)
        await self.send({"type": echo, "text": text, "from": name, **({"to": [who]} if echo == "heard" else {})})
        async with self.conversation:
            await self.wait(0.6)
            await self.look(who, "viewer")
            prev = self.agents[who]["status"]
            await self.status(who, "thinking")
            await self.wait(1.8)
            reply = REPLIES[0] if re.search(r"你好|hello|hi|嗨", text, re.I) else random.choice(REPLIES[1:])
            await self.say(who, reply, "happy", "wave" if reply == REPLIES[0] else "nod")
            await self.status(who, prev if prev != "thinking" else "idle")
            await self.wait(1.5)
            await self.look(who, None)

    async def react(self, line: str, expression: str = "happy", gesture: str = "nod", who: str = "sora") -> None:
        """A character (Sora by default) acknowledges something the owner showed, switched on or did."""
        IN_CONVERSATION.set(True)
        async with self.conversation:
            await self.look(who, "viewer")
            prev = self.agents[who]["status"]
            await self.status(who, "thinking")
            await self.wait(1.2)
            await self.say(who, line, expression, gesture)
            await self.status(who, prev if prev != "thinking" else "idle")
            await self.wait(1.0)
            await self.look(who, None)

    # ---- XR -------------------------------------------------------------------------------

    def wave_back(self, to: Any) -> None:
        who = to if isinstance(to, str) and to in self.agents else "sora"
        now = time.monotonic()
        if now - self.last_wave.get(who, -1e9) < 20:
            return
        self.last_wave[who] = now
        asyncio.create_task(self.react("嗨～看到你啦！", "happy", "wave", who))

    async def watch_build(self) -> None:
        """While a debug page is connected, send it `reload` when a new build of the viewer is on disk."""
        index = DIST / "index.html"

        def mtime() -> float | None:
            return index.stat().st_mtime if index.exists() else None

        seen = mtime()
        while self.debug_viewers:
            await asyncio.sleep(2.0)
            now = mtime()
            if now is not None and now != seen:
                seen = now
                await asyncio.sleep(1.0)  # let the build finish writing
                log.info("new build: reload sent to %d debug page(s)", len(self.debug_viewers))
                for ws in list(self.debug_viewers):
                    with contextlib.suppress(ConnectionError, RuntimeError):
                        await ws.send_str(json.dumps({"type": "reload"}))

    # ---- M5: vision ---------------------------------------------------------------------

    def rate_ok(self, kind: str) -> bool:
        """Frames faster than the server limits are dropped (counted for delivered frames only)."""
        now = time.monotonic()
        limit = MIN_GLANCE_INTERVAL_S if kind == "glance" else MIN_WATCH_INTERVAL_S
        if now - self.last_frame.get(kind, -1e9) < limit:
            return False
        self.last_frame[kind] = now
        return True

    def keep_frame(self, kind: str, data: bytes) -> None:
        if not self.save_frames:
            return
        self.save_frames.mkdir(parents=True, exist_ok=True)
        (self.save_frames / f"{kind}-{next(self.frames):04d}.jpg").write_bytes(data)
        (self.save_frames / f"{kind}-latest.jpg").write_bytes(data)

    async def set_watching(self, enabled: bool, owner: web.WebSocketResponse | None) -> None:
        changed = enabled != self.watching
        self.watching = enabled
        self.watch_owner = owner if enabled else None
        await self.send({"type": "watching", "enabled": enabled})
        if changed:
            log.info("watching: %s", "on" if enabled else "off")


class Coalescer:
    """Joins one viewer's final voice segments into an utterance (quiet window + max wait)."""

    def __init__(self, flush) -> None:
        self.flush = flush
        self.parts: list[str] = []
        self.first = 0.0
        self.task: asyncio.Task | None = None

    def add(self, text: str) -> None:
        if not self.parts:
            self.first = time.monotonic()
        self.parts.append(text)
        if self.task:
            self.task.cancel()
        wait = 0.0 if time.monotonic() - self.first >= COALESCE_MAX_S else COALESCE_QUIET_S
        self.task = asyncio.create_task(self._later(wait))

    async def _later(self, wait: float) -> None:
        await asyncio.sleep(wait)
        text, self.parts = "".join(self.parts).strip(), []
        self.task = None
        if text:
            await self.flush(text)


# ---- HTTP ------------------------------------------------------------------------------


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    world: World = request.app["world"]
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=WS_MAX_MSG)
    await ws.prepare(request)
    name = "访客"
    world.viewers[ws] = name
    log.info("viewer connected (%d)", len(world.viewers))
    await ws.send_str(json.dumps(world.snapshot(), ensure_ascii=False))
    if world.watching:
        await ws.send_str(json.dumps({"type": "watching", "enabled": True}))

    hints: dict[str, str] = {}  # by -> to, for the utterance being coalesced

    async def heard(text: str) -> None:
        who = hints.get("pinch") or hints.get("facing") or "sora"
        hints.clear()
        log.info("heard (voice) from %s for %s: %s", name, who, text)
        await world.answer(text, name, echo="heard", who=who)

    voice = Coalescer(heard)
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            kind = data.get("type")
            if kind == "hello":
                name = str(data.get("name") or name)[:40]
                world.viewers[ws] = name
            elif kind == "user_say":
                text = str(data.get("text") or "").strip()[:500]
                if text:
                    asyncio.create_task(world.answer(text, name))
            elif kind == "voice":
                text = str(data.get("text") or "").strip()[:500]
                if text and data.get("final") is True:
                    log.info("voice segment from %s (%s): %s", name, data.get("lang", "?"), text)
                    if (
                        data.get("by") in ("pinch", "facing")
                        and isinstance(data.get("to"), str)
                        and data["to"] in world.agents
                    ):
                        hints[data["by"]] = data["to"]
                    voice.add(text)
            elif kind == "presence":
                log.debug("presence from %s: %s", name, data)
                if data.get("xr") is False:
                    log.info("%s left immersive mode", name)
            elif kind == "point":
                log.info("%s pointed at %s", name, str(data.get("target"))[:64])
            elif kind == "gesture":
                log.info("%s: gesture %s to %s", name, str(data.get("kind"))[:16], str(data.get("to"))[:64])
                if data.get("kind") == "wave":
                    world.wave_back(data.get("to"))
            elif kind == "xr_debug":
                event = str(data.get("event"))[:64]
                log.info("xr_debug %s from %s: %s", event, name, json.dumps(data.get("data"), ensure_ascii=False)[:300])
                if event == "hello":
                    world.debug_viewers.add(ws)
                    if world.reload_task is None or world.reload_task.done():
                        world.reload_task = asyncio.create_task(world.watch_build())
            elif kind == "audio_on":
                if data.get("enabled") is True:
                    world.audio_viewers.add(ws)
                else:
                    world.audio_viewers.discard(ws)
                log.info("audio %s for %s (%d listening)", "on" if ws in world.audio_viewers else "off", name,
                         len(world.audio_viewers))  # fmt: skip
            elif kind in ("glance", "watch_frame"):
                try:
                    jpeg, w, h = decode_image(data.get("image"))
                    if not world.rate_ok(kind):
                        raise ValueError("too soon after the previous frame")
                except ValueError as e:
                    log.warning("%s from %s rejected: %s", kind, name, e)
                    if kind == "glance":
                        await ws.send_str(json.dumps({"type": "error", "error": "the picture could not be delivered"}))
                    continue
                source = data.get("source") if kind == "glance" else (world.watch_owner and "watch")
                log.info("%s from %s: %s JPEG %dx%d, %.0f KB", kind, name, source, w, h, len(jpeg) / 1024)
                world.keep_frame(kind, jpeg)
                if kind == "glance":
                    what = "屏幕" if data.get("source") == "screen" else "摄像头"
                    asyncio.create_task(world.react(f"我看到了！是你{what}的画面，{w}×{h}，很清楚哦。", "surprised"))
                elif not world.watching:
                    log.warning("watch_frame while observation is off")
            elif kind == "watch":
                on = data.get("enabled") is True
                was = world.watching
                await world.set_watching(on, ws)
                if on != was:
                    line = "好，我会时不时看一眼～" if on else "嗯，不看啦。"
                    asyncio.create_task(world.react(line, "happy" if on else "relaxed", "nod"))
    finally:
        world.viewers.pop(ws, None)
        world.audio_viewers.discard(ws)
        world.debug_viewers.discard(ws)
        if world.watch_owner is ws:
            # observation stops when the page that sent the frames goes away
            await world.set_watching(False, None)
        log.info("viewer left (%d)", len(world.viewers))
    return ws


async def voice_config(request: web.Request) -> web.Response:
    """`GET /voice/config`: a short-lived Azure token (the key never leaves the server)."""
    world: World = request.app["world"]
    headers = {"Cache-Control": "no-store"}
    off = {"enabled": False, "lang": "zh-CN"}
    if not world.voice_enabled or not world.azure.configured:
        return web.json_response(off, headers=headers)
    try:
        token, expires_in = await world.azure.token()
    except Exception as e:
        log.warning("voice: %s", e)
        return web.json_response(off, headers=headers)
    phrases = sorted({*NAMES.values(), *NAMES})  # recognition hints, like the real server
    body = {
        "enabled": True,
        "region": world.azure.region,
        "token": token,
        "expires_in": expires_in,
        "lang": "zh-CN",
        "phrases": phrases,
    }
    return web.json_response(body, headers=headers)


async def audio_file(request: web.Request) -> web.Response:
    world: World = request.app["world"]
    m = re.fullmatch(r"([\w-]+)\.(mp3|wav)", request.match_info["name"])
    item = world.audio.get(m.group(1)) if m else None
    if not item:
        raise web.HTTPNotFound()
    data, ctype, _ = item
    return web.Response(body=data, content_type=ctype, headers={"Cache-Control": "max-age=600"})


async def index(_: web.Request) -> web.StreamResponse:
    page = DIST / "index.html"
    if not page.exists():
        return web.Response(text="web/dist not found: run `npm run build` in web/ first.\n", status=503)
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


async def pet_page(_: web.Request) -> web.StreamResponse:
    page = DIST / "pet.html"
    if not page.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


async def model_index(_: web.Request) -> web.Response:
    """Which model files exist, so the viewer can fall back to the placeholder quietly."""
    models = sorted(p.name for p in MODELS.glob("*.vrm")) if MODELS.is_dir() else []
    return web.json_response({"models": models}, headers={"Cache-Control": "no-cache"})


async def model(request: web.Request) -> web.StreamResponse:
    name = request.match_info["name"]
    path = MODELS / name
    if not re.fullmatch(r"[\w.-]+\.vrm", name) or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Type": "model/gltf-binary", "Cache-Control": "no-cache"})


def make_app(world: World) -> web.Application:
    app = web.Application()
    app["world"] = world
    app.router.add_get("/", index)
    app.router.add_get("/index.html", index)
    app.router.add_get("/pet.html", pet_page)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/voice/config", voice_config)
    app.router.add_get("/audio/{name}", audio_file)
    app.router.add_get("/models/index.json", model_index)
    app.router.add_get("/models/{name}", model)
    if (DIST / "assets").is_dir():
        app.router.add_static("/assets", DIST / "assets")

    async def background(app: web.Application):
        world.azure.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        tasks = [asyncio.create_task(world.run_scene_forever()), asyncio.create_task(world.tick_time())]
        yield
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        await world.azure.session.close()

    app.cleanup_ctx.append(background)
    return app


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8770, help="port (default 8770)")
    ap.add_argument("--daylight", type=float, default=None, help="fix daylight 0..1 instead of using the local clock")
    ap.add_argument("--speed", type=float, default=1.0, help="scene speed multiplier (2 = twice as fast)")
    ap.add_argument("--no-voice", action="store_true", help="answer /voice/config with enabled=false")
    ap.add_argument(
        "--tts",
        choices=["babble", "azure"],
        default="babble",
        help="speech audio for `say` while a viewer has audio on: synthetic babble (default) or Azure TTS",
    )
    ap.add_argument("--save-frames", type=Path, default=None, help="save received glance/watch JPEGs here")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    layout = json.loads(LAYOUT.read_text(encoding="utf-8"))
    azure = Azure(os.environ.get("AZURE_SPEECH_KEY"), os.environ.get("AZURE_SPEECH_REGION"))
    world = World(
        layout,
        args.daylight,
        max(0.1, args.speed),
        azure=azure,
        voice=not args.no_voice,
        tts=args.tts,
        save_frames=args.save_frames,
    )
    log.info("serving %s on http://%s:%d (models from %s)", DIST, args.host, args.port, MODELS)
    log.info(
        "voice input: %s; speech audio: %s",
        "Azure token" if azure.configured and not args.no_voice else "disabled",
        "Azure TTS" if args.tts == "azure" and azure.configured else "babble",
    )
    web.run_app(make_app(world), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
