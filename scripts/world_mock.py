"""Dev mock of the house's owner window (Gateway) speaking the viewer protocol v2 (docs/design/M7.md §8.1).

Serves the built viewer (web/dist), the character models (assets/models), `/voice/config`, `/audio/*`, a demo
asset package (`/assets/<i,j>/<package>/<path>`) and `/world/plot/<i,j>.json`, and speaks protocol v2 on `/ws`:
a `world` message, then one `plot` message per plot of the 3x3 window around the focus. Sora's house
(world/plots/house.json) is plot (0, 0) and the meadow (world/plots/meadow.json) is (1, 0); (-1, 0) is unreachable
(shown from an old snapshot), (0, -1) a ruin, the rest free land. The meadow also has two kinds this viewer does
not know (`plot/totem` with a generated glb in an asset package, `plot/kiosk` without one, whose signature "did not
verify": it is shown unattributed, [X-27]).

A scripted scene then loops through every message type: the minds (and a stranger) walk between zones (`move`),
talk with tones (`say`), emote, look, change status, use elements (the window opens and closes, the lanterns are
lit and doused, the koi are fed, the computer shows text, the well's water is drawn: `element` with state and
events), play the keyboard and the koto (`play`), the garden has small ambient events (`element` events without
an actor), Yui builds and removes a box in the meadow (a new `plot` version), and Sora walks out of the east gate
into the meadow and back (`joined` in the new plot, then `left` from the old one, [X-19]). The owner's window is
a presence (`window: true`) that is never drawn. A viewer's `user_say` is echoed as `user_said` and Sora answers;
`focus {plot}` moves the window (refused, with an `error`, beyond 4 plots from home), re-sending `world`, the new
plots and `unplot` for those that left.

M5 (voice, vision) as before: `GET /voice/config` issues a real Azure Speech token when AZURE_SPEECH_KEY /
AZURE_SPEECH_REGION are set (run via `bash -ic` so ~/.bashrc provides them), else answers enabled=false. `voice`
finals are coalesced (1.2 s quiet / 8 s max) and echoed as `heard`. While a viewer has `audio_on`, every `say`
carries an `audio` URL: a synthetic "babble" WAV by default, or real Azure TTS with `--tts azure`. `glance` /
`watch_frame` images are validated (JPEG, size) and logged (optionally saved with `--save-frames DIR`).

XR (docs/design/world-protocol.md, "XR additions"): `xr_pose`, `point` and `gesture` are logged; a `voice` segment's
`to` / `by` hint (a pinch over facing; `to` is a character's id) picks who answers and is echoed in `heard.to` (the
mock does not model names or the conversation: no hint means Sora); a wave makes its target (or Sora) wave back, at
most every 20 s. `xr_debug` events are logged, and connections that sent `xr_debug hello` get `reload` when
web/dist/index.html changes.

    cd web && npm run build && cd ..
    uv run python scripts/world_mock.py            # http://127.0.0.1:8770
    uv run python scripts/world_mock.py --port 9000 --daylight 0.3 --speed 2

This is a stand-in for the real Gateway; it uses only the standard library and aiohttp (no mindform modules), and
nothing here is used by the minds themselves.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import base64
import binascii
import contextlib
import contextvars
import copy
import datetime as dt
import hashlib
import io
import itertools
import json
import logging
import math
import os
import random
import re
import struct
import time
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import aiohttp
from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
MODELS = ROOT / "assets" / "models"
PLOTS = ROOT / "world" / "plots"

log = logging.getLogger("world_mock")

# set inside a viewer conversation so its own messages bypass the scene pause
IN_CONVERSATION: contextvars.ContextVar[bool] = contextvars.ContextVar("in_conversation", default=False)

Plot = tuple[int, int]
HOME: Plot = (0, 0)
MAX_FOCUS = 4  # focus requests farther from home are refused (exercises `error`)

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
MIN_GLANCE_INTERVAL_S = 3.0  # same limits as the real Gateway
MIN_WATCH_INTERVAL_S = 3.0
COALESCE_QUIET_S = 1.2
COALESCE_MAX_S = 8.0
PAUSES = set("，。！？、；：…,.!?;:~～")

NOTE_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

# initial states of the standard kinds the scene changes (xirang's std vocabulary, kept here so the mock stands alone)
INITIAL = {
    "std/computer@1": {"on": True, "title": "terminal", "text": ""},
    "std/window@1": {"open": False},
    "std/keyboard_instrument@1": {"playing": False},
    "std/stone_lantern@1": {"lit": False},
    "std/ambient@1": {"flags": {}},
}

FED = "锦鲤们一下子涌到水面，张着嘴把饵抢光了。"
DRAWN = "吊桶哗啦啦落进井里，又提上来满满一桶清凉的井水。"


def fake_key(seed: str) -> str:
    """A well-formed (fake) Ed25519 public key: canonical base64 of 32 bytes."""
    return base64.b64encode(hashlib.sha256(seed.encode()).digest()).decode()


def fingerprint16(key: str) -> str:
    return hashlib.sha256(base64.b64decode(key)).hexdigest()[:16]


OWNER_KEY = fake_key("owner")
STRANGER_KEY = fake_key("a traveller")


def parse_notes(text: str) -> tuple[list[dict[str, Any]], float]:
    """`C4 E4+G4:2 R | ...` (the play notation) -> protocol notes and total beats."""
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


def box_mesh(
    size: tuple[float, float, float], centre: tuple[float, float, float]
) -> tuple[list[float], list[float], list[int]]:
    """Positions, normals and indices of a box (4 vertices per face, flat normals)."""
    sx, sy, sz = (s / 2 for s in size)
    cx, cy, cz = centre
    faces = [
        ((1, 0, 0), [(1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)]),
        ((-1, 0, 0), [(-1, -1, 1), (-1, 1, 1), (-1, 1, -1), (-1, -1, -1)]),
        ((0, 1, 0), [(-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)]),
        ((0, -1, 0), [(-1, -1, 1), (-1, -1, -1), (1, -1, -1), (1, -1, 1)]),
        ((0, 0, 1), [(1, -1, 1), (1, 1, 1), (-1, 1, 1), (-1, -1, 1)]),
        ((0, 0, -1), [(-1, -1, -1), (-1, 1, -1), (1, 1, -1), (1, -1, -1)]),
    ]
    pos: list[float] = []
    nor: list[float] = []
    idx: list[int] = []
    for n, quad in faces:
        base = len(pos) // 3
        for x, y, z in quad:
            pos += [cx + x * sx, cy + y * sy, cz + z * sz]
            nor += list(n)
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]
    return pos, nor, idx


def demo_glb() -> bytes:
    """A small glTF binary (a painted totem of three blocks), with all data embedded (no `uri`, [X-30])."""
    parts = [
        ((1.0, 0.3, 1.0), (0, 0.15, 0), (0.62, 0.6, 0.57, 1)),
        ((0.5, 1.4, 0.5), (0, 1.0, 0), (0.22, 0.77, 0.73, 1)),
        ((0.8, 0.5, 0.8), (0, 1.95, 0), (0.94, 0.6, 0.71, 1)),
    ]
    blob = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    primitives: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []

    def add_view(data: bytes, target: int) -> int:
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    for size, centre, colour in parts:
        pos, nor, idx = box_mesh(size, centre)
        pv = add_view(struct.pack(f"<{len(pos)}f", *pos), 34962)
        nv = add_view(struct.pack(f"<{len(nor)}f", *nor), 34962)
        iv = add_view(struct.pack(f"<{len(idx)}H", *idx), 34963)
        xs, ys, zs = pos[0::3], pos[1::3], pos[2::3]
        accessors.append({"bufferView": pv, "componentType": 5126, "count": len(pos) // 3, "type": "VEC3",
                          "min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]})  # fmt: skip
        accessors.append({"bufferView": nv, "componentType": 5126, "count": len(nor) // 3, "type": "VEC3"})
        accessors.append({"bufferView": iv, "componentType": 5123, "count": len(idx), "type": "SCALAR"})
        materials.append(
            {"pbrMetallicRoughness": {"baseColorFactor": list(colour), "metallicFactor": 0, "roughnessFactor": 0.8}}
        )
        a = len(accessors)
        primitives.append(
            {"attributes": {"POSITION": a - 3, "NORMAL": a - 2}, "indices": a - 1, "material": len(materials) - 1}
        )
    while len(blob) % 4:
        blob.append(0)
    gltf = {
        "asset": {"version": "2.0", "generator": "mindform world_mock"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": primitives}],
        "materials": materials,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    out = struct.pack("<4sII", b"glTF", 2, total)
    out += struct.pack("<I4s", len(js), b"JSON") + js
    out += struct.pack("<I4s", len(blob), b"BIN\x00") + bytes(blob)
    return out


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
    """Same curve as the house: cosine dawn 5-8 h, dusk 16-19 h."""
    h = t.hour + t.minute / 60
    if h < 5 or h >= 19:
        return 0.0
    if h < 8:
        return round(0.5 - 0.5 * math.cos(math.pi * (h - 5) / 3), 3)
    if h < 16:
        return 1.0
    return round(0.5 + 0.5 * math.cos(math.pi * (h - 16) / 3), 3)


# ---- plots -------------------------------------------------------------------------------------


def load_template(name: str) -> dict[str, Any]:
    return json.loads((PLOTS / name).read_text(encoding="utf-8"))


def small_plot(area: str, label: str, elements: list[dict[str, Any]], title: str) -> dict[str, Any]:
    """A plot template with one open area over the whole plot and a centre zone."""
    return {
        "title": title,
        "utc_offset": 480,
        "spawn": "center",
        "areas": [{"id": area, "label": label, "kind": "outdoor"}],
        "floors": [{"area": area, "polygon": [[0, 0], [128, 0], [128, 128], [0, 128]], "y": 0}],
        "zones": [{"id": "center", "area": area, "label": "In the middle", "pos": [64, 0, 64], "links": []}],
        "elements": elements,
        "kinds": [],
        "assets": [],
        "grants": [],
    }


@dataclass
class PlotState:
    status: str  # live | ruin | free | unreachable
    readonly: bool
    holder: str | None = None
    holder_name: str | None = None
    info: dict[str, Any] | None = None
    states: dict[str, dict[str, Any]] | None = None
    version: int = 1


class Plots:
    """The mock's plots: templates turned into the PlotInfo a Gateway would send (signatures checked, `sig` dropped)."""

    def __init__(self) -> None:
        self.glb = demo_glb()
        manifest = {
            "files": [{"path": "totem.glb", "type": "model/gltf-binary", "size": len(self.glb), "sha256": hashlib.sha256(self.glb).hexdigest()}],
            "author": STRANGER_KEY,
            "licence": "CC0-1.0",
        }  # fmt: skip
        self.package = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        manifest["package"] = self.package  # the Gateway adds the package id for the browser
        house = load_template("house.json")
        meadow = load_template("meadow.json")
        meadow["kinds"] = [
            {"id": "plot/totem", "label": "Totem", "bbox": [1.0, 2.2, 1.0], "uses": []},
            {
                "id": "plot/kiosk",
                "label": "Kiosk",
                "bbox": [2.2, 2.6, 1.6],
                "uses": [{"id": "buy", "label": "Buy tea"}],
            },
        ]
        meadow["assets"] = [manifest]
        meadow["elements"] += [
            {"id": "totem", "kind": "plot/totem", "pos": [14.0, 0, 63.5], "yaw": 20, "area": "meadow",
             "params": {"label": "Painted totem"}, "asset": {"package": self.package, "path": "totem.glb"},
             "author": STRANGER_KEY, "author_name": "旅人"},
            {"id": "kiosk", "kind": "plot/kiosk", "pos": [17.0, 0, 53.5], "yaw": -10, "area": "meadow",
             "params": {"label": "Tea kiosk"}, "author": STRANGER_KEY, "forged": True},
        ]  # fmt: skip
        ruin = small_plot(
            "ruin",
            "Old ruin",
            [
                {"id": "wall", "kind": "std/box@1", "pos": [60, 0, 60], "yaw": 10, "area": "ruin", "params": {"size": [6, 1.4, 0.6], "color": "stone"}},
                {"id": "pillar", "kind": "std/box@1", "pos": [66, 0, 66], "yaw": 0, "area": "ruin", "params": {"size": [0.8, 3, 0.8], "color": "stone"}},
                {"id": "old_tree", "kind": "std/tree@1", "pos": [70, 0, 58], "yaw": 0, "area": "ruin", "params": {"height": 7, "seed": 5}},
            ],
            "Old ruin",
        )  # fmt: skip
        snapshot = small_plot(
            "yard",
            "Yard",
            [
                {"id": "well", "kind": "std/well@1", "pos": [62, 0, 64], "yaw": 0, "area": "yard", "params": {}},
                {"id": "bench", "kind": "std/bench@1", "pos": [66, 0, 61], "yaw": 180, "area": "yard", "params": {}},
            ],
            "Someone's yard",
        )  # fmt: skip
        self.plots: dict[Plot, PlotState] = {
            (0, 0): self.live(house, (0, 0), OWNER_KEY, "主人"),
            (1, 0): self.live(meadow, (1, 0), OWNER_KEY, "主人"),
            (0, -1): self.live(ruin, (0, -1), STRANGER_KEY, "旅人", status="ruin"),
            (-1, 0): self.live(snapshot, (-1, 0), fake_key("a neighbour"), "邻居", status="unreachable"),
        }

    @staticmethod
    def live(template: dict[str, Any], plot: Plot, holder: str, holder_name: str, status: str = "live") -> PlotState:
        info = copy.deepcopy(template)
        info.update({"plot": list(plot), "holder": holder, "version": 1})
        info.pop("grants", None)
        for el in info["elements"]:
            el.setdefault("author", holder)
            el.setdefault("author_name", holder_name)
            # the Gateway verified each definition's signature ([X-27]); `forged` stands for one that did not
            el["attributed"] = not el.pop("forged", False)
        states = {el["id"]: copy.deepcopy(INITIAL[el["kind"]]) for el in info["elements"] if el["kind"] in INITIAL}
        return PlotState(
            status=status, readonly=status != "live", holder=holder, holder_name=holder_name, info=info, states=states
        )

    def get(self, plot: Plot) -> PlotState:
        return self.plots.get(plot) or PlotState(status="free", readonly=True)


@dataclass
class Presence:
    id: str
    key: str
    name: str
    avatar: str | None
    plot: Plot
    zone: str | None
    mine: bool = False
    operator: str | None = None
    operator_name: str | None = None
    window: bool = False
    expression: str = "neutral"
    status: str = "idle"


def zone_area(state: PlotState, zone: str | None) -> str | None:
    if not zone or not state.info:
        return None
    return next((z["area"] for z in state.info["zones"] if z["id"] == zone), None)


class World:
    def __init__(
        self,
        daylight: float | None,
        speed: float,
        *,
        azure: Azure | None = None,
        voice: bool = True,
        tts: str = "babble",
        save_frames: Path | None = None,
    ) -> None:
        self.daylight_override = daylight
        self.speed = speed
        self.plots = Plots()
        self.focus: Plot = HOME
        cast = [("sora", "天野空", "desk"), ("yui", "白石结衣", "sofa"), ("nana", "水濑奈奈", "bookshelf")]
        self.by_name: dict[str, Presence] = {}
        for name, display, zone in cast:
            key = fake_key(name)
            self.by_name[name] = Presence(fingerprint16(key), key, display, f"char/{name}", HOME, zone, mine=True,
                                          operator=OWNER_KEY, operator_name="主人")  # fmt: skip
        # a person passing through the meadow: no avatar (a generic figure), no certificate
        self.by_name["traveller"] = Presence(fingerprint16(STRANGER_KEY), STRANGER_KEY, "旅人", None, (1, 0), "bench")
        # the owner's window: present in the focus plot, never drawn
        self.window = Presence(fingerprint16(OWNER_KEY), OWNER_KEY, "主人", None, HOME, None, window=True)
        self.presences = {p.id: p for p in [*self.by_name.values(), self.window]}
        self.viewers: dict[web.WebSocketResponse, str] = {}
        self.ids = itertools.count(1)
        self.nonce = itertools.count(1)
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
        self.transcript: deque[dict[str, Any]] = deque(maxlen=40)  # recent talk, for the `world` message
        # XR
        self.debug_viewers: set[web.WebSocketResponse] = set()  # sent `xr_debug hello`: told about new builds
        self.reload_task: asyncio.Task | None = None
        self.last_wave: dict[str, float] = {}

    # ---- the window ------------------------------------------------------------------

    def window_plots(self) -> list[Plot]:
        fi, fj = self.focus
        return [(fi + di, fj + dj) for dj in (-1, 0, 1) for di in (-1, 0, 1)]

    def in_window(self, plot: Plot) -> bool:
        return abs(plot[0] - self.focus[0]) <= 1 and abs(plot[1] - self.focus[1]) <= 1

    def time_msg(self) -> dict[str, Any]:
        now = dt.datetime.now().astimezone()
        d = self.daylight_override if self.daylight_override is not None else daylight_at(now)
        return {"iso": now.isoformat(timespec="seconds"), "daylight": d}

    def agent(self, p: Presence) -> dict[str, Any]:
        st = self.plots.get(p.plot)
        out: dict[str, Any] = {
            "id": p.id, "key": p.key, "name": p.name, "avatar": p.avatar, "window": p.window, "mine": p.mine,
            "agent": {"operator": p.operator, "operator_name": p.operator_name} if p.operator else None,
            "zone": p.zone, "area": zone_area(st, p.zone), "expression": p.expression, "status": p.status,
        }  # fmt: skip
        return out

    def world_msg(self) -> dict[str, Any]:
        return {
            "type": "world",
            "you": {"key": OWNER_KEY, "name": "主人"},
            "home": list(HOME),
            "focus": list(self.focus),
            "time": self.time_msg(),
            "transcript": list(self.transcript),
            "watching": self.watching,
        }

    def plot_msg(self, plot: Plot) -> dict[str, Any]:
        st = self.plots.get(plot)
        msg: dict[str, Any] = {"type": "plot", "plot": list(plot), "status": st.status, "readonly": st.readonly}
        if st.holder:
            msg["holder"] = {"key": st.holder, "name": st.holder_name}
        if st.info:
            msg["info"] = st.info
            msg["states"] = st.states or {}
            msg["version"] = st.version
        if st.status == "live":
            msg["presences"] = [self.agent(p) for p in self.presences.values() if p.plot == plot]
        return msg

    def plot_info(self, plot: Plot) -> dict[str, Any] | None:
        return self.plots.get(plot).info if self.in_window(plot) else None

    # ---- sending ------------------------------------------------------------------------

    async def send(self, msg: dict[str, Any], *, pause: bool = True) -> None:
        # the scripted scene holds still while Sora answers a viewer
        if pause and not IN_CONVERSATION.get() and msg["type"] != "time":
            while self.conversation.locked():
                await asyncio.sleep(0.2)
        if "plot" in msg and not self.in_window(tuple(msg["plot"])):
            return  # the window does not see that plot
        if msg["type"] in ("say", "user_said", "heard"):
            item = {k: msg[k] for k in ("type", "text", "plot") if k in msg}
            if msg["type"] == "say":
                item.update(agent=msg["agent"], name=self.presences[msg["agent"]].name)
            else:
                item["from"] = msg.get("from")
                if "to" in msg:
                    item["to"] = msg["to"]
            item["ts"] = time.time()
            self.transcript.append(item)
        await self.broadcast(msg)

    async def broadcast(self, msg: dict[str, Any]) -> None:
        data = json.dumps(msg, ensure_ascii=False)
        for ws in list(self.viewers):
            try:
                await ws.send_str(data)
            except (ConnectionError, RuntimeError):
                self.viewers.pop(ws, None)

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds / self.speed)

    # ---- focus -------------------------------------------------------------------------------

    async def send_window(self, ws: web.WebSocketResponse) -> None:
        await ws.send_str(json.dumps(self.world_msg(), ensure_ascii=False))
        for plot in self.window_plots():
            await ws.send_str(json.dumps(self.plot_msg(plot), ensure_ascii=False))

    async def set_focus(self, plot: Plot, ws: web.WebSocketResponse) -> None:
        if max(abs(plot[0] - HOME[0]), abs(plot[1] - HOME[1])) > MAX_FOCUS:
            await ws.send_str(json.dumps({"type": "error", "error": "那块地太远了，窗口过不去"}, ensure_ascii=False))
            return
        if plot == self.focus:
            return
        before = set(self.window_plots())
        # the owner's window moves: it enters the new plot, then leaves the old one ([X-19])
        old = self.window.plot
        self.focus = plot
        self.window.plot = plot
        log.info("focus -> %s", plot)
        await self.broadcast(self.world_msg())
        after = set(self.window_plots())
        for p in before - after:
            await self.broadcast({"type": "unplot", "plot": list(p)})
        for p in self.window_plots():
            await self.broadcast(self.plot_msg(p))
        await self.send({"type": "left", "plot": list(old), "agent": self.window.id}, pause=False)

    # ---- helpers for the script ------------------------------------------------------------

    def info(self, plot: Plot) -> dict[str, Any]:
        info = self.plots.get(plot).info
        assert info is not None
        return info

    def element(self, plot: Plot, eid: str) -> dict[str, Any]:
        return next(e for e in self.info(plot)["elements"] if e["id"] == eid)

    async def emote(self, who: str, expression: str | None = None, gesture: str = "none") -> None:
        p = self.by_name[who]
        if expression:
            p.expression = expression
        msg: dict[str, Any] = {"type": "emote", "plot": list(p.plot), "agent": p.id, "gesture": gesture}
        if expression:
            msg["expression"] = expression
        await self.send(msg)

    async def status(self, who: str, status: str) -> None:
        p = self.by_name[who]
        p.status = status
        await self.send({"type": "status", "plot": list(p.plot), "agent": p.id, "status": status})

    async def look(self, who: str, target: str | None) -> None:
        p = self.by_name[who]
        if target in self.by_name:
            target = self.by_name[target].id
        await self.send({"type": "look", "plot": list(p.plot), "agent": p.id, "target": target})

    async def move(self, who: str, zone: str, settle: float = 4.0) -> None:
        p = self.by_name[who]
        p.zone = zone
        await self.send({"type": "move", "plot": list(p.plot), "agent": p.id, "to": zone})
        await self.wait(settle)

    async def say(
        self, who: str, text: str, expression: str | None = None, gesture: str = "none", tone: str | None = None
    ) -> None:
        p = self.by_name[who]
        prev = p.status
        if expression or gesture != "none":
            await self.emote(who, expression, gesture)
        msg: dict[str, Any] = {"type": "say", "plot": list(p.plot), "area": zone_area(self.plots.get(p.plot), p.zone),
                               "agent": p.id, "text": text, "id": f"s{next(self.ids)}"}  # fmt: skip
        if tone:
            msg["tone"] = tone
        seconds = 1.2 + 0.15 * len(text)
        if self.audio_viewers:
            speech = await self.speech(who, text)
            if speech:
                msg["audio"], msg["duration_ms"] = speech
                seconds = max(seconds, speech[1] / 1000 + 0.8)
        await self.status(who, "speaking")
        await self.send(msg)
        await self.wait(seconds)
        await self.status(who, "idle" if prev == "speaking" else prev)

    async def element_change(
        self, who: str | None, plot: Plot, eid: str, state: dict[str, Any], event: dict[str, Any] | None = None
    ) -> None:
        st = self.plots.get(plot)
        if st.states is not None and state:
            st.states.setdefault(eid, {}).update(state)
        msg: dict[str, Any] = {"type": "element", "plot": list(plot), "id": eid, "state": state}
        if who:
            msg["agent"] = self.by_name[who].id
        if event:
            msg["event"] = event
        await self.send(msg)

    async def use(self, who: str, eid: str, use: str, args: dict[str, Any] | None = None) -> None:
        """Walk to the element's zone, then apply what its kind's script would (std/*.js)."""
        p = self.by_name[who]
        el = self.element(p.plot, eid)
        if el.get("zone") and p.zone != el["zone"]:
            await self.move(who, el["zone"], 7)
        kind = el["kind"]
        state: dict[str, Any] = {}
        event: dict[str, Any] | None = None
        if kind == "std/stone_lantern@1":
            state = {"lit": use == "light"}
        elif kind == "std/window@1":
            state = {"open": use == "open"}
        elif kind == "std/koi_pond@1":
            event = {"text": FED, "effect": "feed"}
        elif kind == "std/well@1":
            event = {"text": DRAWN, "effect": "draw"}
        elif kind == "std/computer@1":
            args = args or {}
            state = {
                "on": True,
                "title": str(args.get("title", "terminal"))[:60],
                "text": str(args.get("text", ""))[:800],
            }
        await self.element_change(who, p.plot, eid, state, event)
        await self.wait(2.5)

    async def screen(self, text: str, title: str = "lyrics.txt") -> None:
        """Sora's computer use mirrored on the desk's screen ([W-3]: the `show` use)."""
        await self.element_change("sora", HOME, "computer", {"on": True, "title": title, "text": text})

    async def play(self, who: str, eid: str, notation: str, bpm: int = 96, title: str | None = None) -> None:
        """Walk to the instrument, then play (holds the area's floor for the length of the piece)."""
        p = self.by_name[who]
        el = self.element(p.plot, eid)
        if el.get("zone") and p.zone != el["zone"]:
            await self.move(who, el["zone"], 7)
        notes, beats = parse_notes(notation)
        ms = round(beats * 60000 / bpm)
        instrument = "koto" if el["kind"] == "std/koto@1" else "piano"
        msg: dict[str, Any] = {"type": "play", "plot": list(p.plot), "area": el["area"], "agent": p.id, "element": eid,
                               "instrument": instrument, "bpm": bpm, "notes": notes, "duration_ms": ms,
                               "id": f"p{next(self.ids)}"}  # fmt: skip
        if title:
            msg["title"] = title
        await self.send(msg)
        await asyncio.sleep(ms / 1000 + 1.0)

    async def ambient(self, eid: str = "ambient_garden", effect: str | None = None) -> None:
        """A small event of the garden (the std/ambient script's job on a real plot server): no actor."""
        events = self.element(HOME, eid)["params"]["events"]
        pool = [e for e in events if effect is None or e.get("effect") == effect] or events
        ev = random.choice(pool)
        await self.element_change(None, HOME, eid, {}, {"text": ev["text"], "effect": ev.get("effect", "none")})

    async def travel(self, who: str, plot: Plot, gate_out: str, gate_in: str) -> None:
        """Walk to this plot's gate, enter the next plot at its gate, then leave this one ([X-19])."""
        p = self.by_name[who]
        await self.move(who, gate_out, 50)
        old = p.plot
        p.plot, p.zone = plot, gate_in
        await self.send({"type": "joined", "plot": list(plot), "agent": self.agent(p)})
        await self.send({"type": "left", "plot": list(old), "agent": p.id})
        await self.wait(2)

    async def build(self, plot: Plot, place: dict[str, Any] | None = None, remove: str | None = None) -> None:
        """A build: the plot's information gets a new version, and the window a new `plot` message."""
        st = self.plots.get(plot)
        assert st.info is not None
        if place:
            st.info["elements"].append({**place, "author": self.by_name["yui"].key, "author_name": "白石结衣", "attributed": True,
                                        "by": self.by_name["yui"].key})  # fmt: skip
        if remove:
            st.info["elements"] = [e for e in st.info["elements"] if e["id"] != remove]
        st.version += 1
        st.info["version"] = st.version
        await self.send(self.plot_msg(plot))

    # ---- M5: speech audio ------------------------------------------------------------

    async def speech(self, who: str, text: str) -> tuple[str, int] | None:
        """URL and duration of `text` spoken by `who` (synthesized once, then cached)."""
        now = time.monotonic()
        for k, (_, _, created) in list(self.audio.items()):
            if now - created > AUDIO_TTL_S:
                del self.audio[k]
        self.audio_cache = {k: v for k, v in self.audio_cache.items() if v[0] in self.audio}
        cached = self.audio_cache.get((who, text))
        if cached:
            return cached[1], cached[2]
        try:
            if self.tts_mode == "azure" and self.azure.configured:
                data = await self.azure.tts(VOICES.get(who, VOICES["sora"]), text)
                ext, ctype = "mp3", "audio/mpeg"
                ms = round(len(data) * 8 / 48_000 * 1000)  # 48 kbit/s CBR
            else:
                data, ms = await asyncio.to_thread(babble_wav, text, who)
                ext, ctype = "wav", "audio/wav"
        except Exception as e:  # the bubble still works without audio
            log.warning("speech synthesis failed: %s", e)
            return None
        aid = f"{who}-{next(self.ids)}"
        self.audio[aid] = (data, ctype, now)
        url = f"/audio/{aid}.{ext}"
        self.audio_cache[(who, text)] = (aid, url, ms)
        return url, ms

    # ---- scripted scene -----------------------------------------------------------------

    async def scene(self) -> None:
        """One pass of the demo loop (a few minutes at speed 1): studio, garden, the meadow and back, home."""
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
        await self.play("sora", "keyboard_instrument", TWINKLE, bpm=104, title="小星星")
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
        await self.ambient(effect="petal_gust")
        await self.emote("yui", "happy", "laugh")
        await self.say("yui", "哇——花瓣像雪一样！", "happy", "stretch", tone="excited")
        await self.move("nana", "pond", 10)
        await self.use("nana", "pond", "feed")
        await self.ambient(effect="koi_splash")
        await self.say("nana", "锦鲤们都游过来了呢。", "relaxed", "nod", tone="gentle")
        await self.move("sora", "engawa", 9)
        await self.say("sora", "我也来坐坐～", "relaxed", tone="gentle")
        await self.ambient(effect="bird")
        await self.wait(3)
        await self.play("sora", "koto", SAKURA, bpm=76, title="さくら さくら")
        await self.emote("nana", "happy", "clap")
        await self.say("nana", "是《さくら さくら》呀，真应景。", "happy", "nod", tone="gentle")
        await self.say("sora", "嘿嘿，被夸了……", "happy", "shy", tone="shy")
        await self.ambient(effect="wind_chime")
        await self.use("yui", "lanterns", "light")
        await self.say("yui", "天快黑了，点上石灯笼吧。", "happy", "dance", tone="cheerful")
        await self.ambient(effect="lantern_flicker")
        # -- Sora walks out of the east gate into the meadow, and back ([X-19])
        await self.say("sora", "我去东边的草地看看～", "happy", "wave", tone="cheerful")
        await self.move("sora", "corridor", 9)
        await self.move("sora", "garden_path", 6)
        await self.travel("sora", (1, 0), "east_gate", "west_gate")
        await self.move("sora", "path", 8)
        await self.say("traveller", "你好呀，这里的草地很舒服。", "happy", "wave")
        await self.look("sora", "traveller")
        await self.say("sora", "你好！我是住在西边的未来～", "happy", "bow", tone="cheerful")
        await self.use("sora", "well", "draw")
        await self.move("yui", "bridge", 8)
        await self.say("yui", "从桥上看，倒影好漂亮！", "surprised", tone="excited")
        await self.build((1, 0), place={"id": "yui_box", "kind": "std/box@1", "pos": [38.0, 0, 70.0], "yaw": 15,
                                        "area": "meadow", "params": {"size": [1.2, 0.8, 1.2], "color": "teal"}})  # fmt: skip
        await self.move("sora", "west_gate", 30)
        await self.travel("sora", (0, 0), "west_gate", "east_gate")
        await self.move("sora", "garden_path", 50)
        await self.move("sora", "corridor", 6)
        await self.move("nana", "corridor", 9)
        await self.say("nana", "回廊里很安静，适合读书。", "relaxed", tone="gentle")
        await self.wait(10)
        # -- home again
        await self.build((1, 0), remove="yui_box")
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

    async def traveller_strolls(self) -> None:
        """The stranger wanders the meadow (presence moves in a neighbour plot)."""
        spots = ["bench", "tree", "center", "well", "path"]
        while True:
            for zone in spots:
                await self.wait(25)
                await self.move("traveller", zone, 0)

    async def tick_time(self) -> None:
        while True:
            await asyncio.sleep(30)
            await self.send({"type": "time", **self.time_msg()})

    async def answer(self, text: str, name: str, echo: str = "user_said", who: str = "sora") -> None:
        IN_CONVERSATION.set(True)
        msg: dict[str, Any] = {"type": echo, "text": text, "from": name, "plot": list(self.focus)}
        if echo == "heard":
            msg["to"] = [self.by_name[who].id]  # whom it was for (the Gateway decides this; here: the hint or Sora)
        await self.send(msg)
        async with self.conversation:
            await self.wait(0.6)
            await self.look(who, "viewer")
            prev = self.by_name[who].status
            await self.status(who, "thinking")
            await self.wait(1.8)
            reply = REPLIES[0] if re.search(r"你好|hello|hi|嗨", text, re.I) else random.choice(REPLIES[1:])
            await self.say(who, reply, "happy", "wave" if reply == REPLIES[0] else "nod")
            await self.status(who, prev if prev != "thinking" else "idle")
            await self.wait(1.5)
            await self.look(who, None)

    # ---- XR -------------------------------------------------------------------------------

    def cast_by_id(self, value: Any) -> str | None:
        """The house character a browser id names (fingerprint), if any."""
        if not isinstance(value, str):
            return None
        return next((n for n, p in self.by_name.items() if p.id == value and p.mine), None)

    def wave_back(self, to: Any) -> None:
        who = self.cast_by_id(to) or "sora"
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

    async def react(self, line: str, expression: str = "happy", gesture: str = "nod", who: str = "sora") -> None:
        """A character (Sora by default) acknowledges something the owner showed, switched on or did."""
        IN_CONVERSATION.set(True)
        async with self.conversation:
            await self.look(who, "viewer")
            prev = self.by_name[who].status
            await self.status(who, "thinking")
            await self.wait(1.2)
            await self.say(who, line, expression, gesture)
            await self.status(who, prev if prev != "thinking" else "idle")
            await self.wait(1.0)
            await self.look(who, None)

    # ---- M5: vision -----------------------------------------------------------------------

    def rate_ok(self, kind: str) -> bool:
        """Frames faster than the Gateway's limits are dropped (counted for delivered frames only)."""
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


def parse_plot(value: Any) -> Plot | None:
    if isinstance(value, list) and len(value) == 2 and all(type(v) is int and abs(v) < 2**31 for v in value):
        return (value[0], value[1])
    return None


# ---- HTTP ------------------------------------------------------------------------------


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    world: World = request.app["world"]
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=WS_MAX_MSG)
    await ws.prepare(request)
    name = "访客"
    world.viewers[ws] = name
    log.info("viewer connected (%d)", len(world.viewers))
    await world.send_window(ws)

    hints: dict[str, str] = {}  # by -> character, for the utterance being coalesced (XR)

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
            if not isinstance(data, dict):
                continue
            kind = data.get("type")
            if kind == "hello":
                pass  # v2: ignored (the viewer is the owner's window)
            elif kind == "focus":
                plot = parse_plot(data.get("plot"))
                if plot is None:
                    await ws.send_str(json.dumps({"type": "error", "error": "bad focus"}))
                else:
                    await world.set_focus(plot, ws)
            elif kind == "user_say":
                text = str(data.get("text") or "").strip()[:500]
                if text:
                    asyncio.create_task(world.answer(text, name))
            elif kind == "voice":
                text = str(data.get("text") or "").strip()[:500]
                if text and data.get("final") is True:
                    log.info("voice segment from %s (%s): %s", name, data.get("lang", "?"), text)
                    who = world.cast_by_id(data.get("to"))
                    if who is not None and data.get("by") in ("pinch", "facing"):
                        hints[data["by"]] = who
                    voice.add(text)
            elif kind == "xr_pose":
                if data.get("xr") is False:
                    log.info("%s left immersive mode", name)
                else:
                    log.debug("xr_pose from %s: %s", name, json.dumps(data)[:300])
            elif kind == "point":
                log.info("%s pointed at %s in %s", name, str(data.get("target"))[:64], str(data.get("plot"))[:32])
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
                source = data.get("source") if data.get("source") in ("camera", "screen") else None
                log.info("%s from %s: %s JPEG %dx%d, %.0f KB", kind, name, source, w, h, len(jpeg) / 1024)
                world.keep_frame(kind, jpeg)
                if kind == "glance":
                    what = "屏幕" if source == "screen" else "摄像头"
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
    phrases = sorted({p.name for p in world.by_name.values()} | {"sora", "yui", "nana"})  # recognition hints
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


async def asset_file(request: web.Request) -> web.Response:
    """`/assets/<i,j>/<package>/<path>`: the demo package (a Gateway proxies the plot server's, design §4.4)."""
    world: World = request.app["world"]
    m = re.fullmatch(r"(-?\d+),(-?\d+)", request.match_info["plot"])
    plot = (int(m.group(1)), int(m.group(2))) if m else None
    info = world.plot_info(plot) if plot else None
    if not info or request.match_info["package"] != world.plots.package or request.match_info["path"] != "totem.glb":
        raise web.HTTPNotFound()
    if not any(mf.get("package") == world.plots.package for mf in info.get("assets", [])):
        raise web.HTTPNotFound()
    return web.Response(
        body=world.plots.glb,
        content_type="model/gltf-binary",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


async def plot_json(request: web.Request) -> web.Response:
    """`/world/plot/<i,j>.json`: the current information of a plot in the window (offline mode, debugging)."""
    world: World = request.app["world"]
    m = re.fullmatch(r"(-?\d+),(-?\d+)\.json", request.match_info["name"])
    info = world.plot_info((int(m.group(1)), int(m.group(2)))) if m else None
    if info is None:
        raise web.HTTPNotFound()
    return web.json_response(
        info, headers={"Cache-Control": "no-cache"}, dumps=lambda v: json.dumps(v, ensure_ascii=False)
    )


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
    app.router.add_get("/world/plot/{name}", plot_json)
    # asset packages: /assets/<i,j>/... (a comma: never one of the bundle's files under /assets)
    app.router.add_get(
        r"/assets/{plot:-?\d+,-?\d+}/{package:[0-9a-f]{64}}/{path:[a-z0-9][a-z0-9_./-]{0,255}}", asset_file
    )
    if (DIST / "assets").is_dir():
        app.router.add_static("/assets", DIST / "assets")

    async def background(app: web.Application):
        world.azure.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        tasks = [
            asyncio.create_task(world.run_scene_forever()),
            asyncio.create_task(world.traveller_strolls()),
            asyncio.create_task(world.tick_time()),
        ]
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
    azure = Azure(os.environ.get("AZURE_SPEECH_KEY"), os.environ.get("AZURE_SPEECH_REGION"))
    world = World(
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
