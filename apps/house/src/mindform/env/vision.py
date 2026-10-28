"""Vision environments: what the owner shows the minds through the camera or the screen.

Two separate modules (D7):
- `GlanceEnv` ("glance"): the owner presses "让她看看" and one frame arrives as a waking perception.
- `WatchEnv` ("watch"): while the owner has continuous observation on, a frame arrives every ~30 s;
  only the latest is kept and it never wakes the mind by itself.
Images are stored in the module's state directory; perceptions carry a reference that the organizer turns
into an image block of the dynamic context.
"""

from __future__ import annotations

import base64
import binascii
import time
from pathlib import Path
from typing import TYPE_CHECKING

from mindform.env.base import Env, EnvContext
from mindform.perception import Modality, StreamSpec, Trust

if TYPE_CHECKING:
    from mindform.gateway import Gateway

MAX_IMAGE_BYTES = 1_500_000
MAX_SIDE_PX = 4096
KEEP_IMAGES = 20


def image_size(media_type: str, raw: bytes) -> tuple[int, int] | None:
    """(width, height) read from the image header, or None if the bytes are not a well-formed image of that type."""
    if media_type == "image/png":
        if raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
            return None
        return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
    if media_type == "image/jpeg":
        if raw[:2] != b"\xff\xd8":
            return None
        i = 2
        while i + 9 < len(raw):
            if raw[i] != 0xFF:
                return None
            marker = raw[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = int.from_bytes(raw[i + 2 : i + 4], "big")
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                return int.from_bytes(raw[i + 7 : i + 9], "big"), int.from_bytes(raw[i + 5 : i + 7], "big")
            if length < 2:
                return None
            i += 2 + length
        return None
    if media_type == "image/webp":
        if raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
            return None
        if raw[12:16] == b"VP8X" and len(raw) >= 30:
            return int.from_bytes(raw[24:27], "little") + 1, int.from_bytes(raw[27:30], "little") + 1
        if raw[12:16] == b"VP8 " and len(raw) >= 30:
            return int.from_bytes(raw[26:28], "little") & 0x3FFF, int.from_bytes(raw[28:30], "little") & 0x3FFF
        if raw[12:16] == b"VP8L" and len(raw) >= 25:
            b = int.from_bytes(raw[21:25], "little")
            return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
        return None
    return None


def decode_data_url(data_url: str) -> tuple[str, bytes] | None:
    """('image/jpeg', bytes) from a data URL, or None if it is not an acceptable image."""
    if not isinstance(data_url, str) or not data_url.startswith("data:image/") or "," not in data_url:
        return None
    head, b64 = data_url.split(",", 1)
    media_type = head[5:].split(";", 1)[0]
    if media_type not in ("image/jpeg", "image/png", "image/webp"):
        return None
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        return None
    size = image_size(media_type, raw)
    if size is None or not (0 < size[0] <= MAX_SIDE_PX and 0 < size[1] <= MAX_SIDE_PX):
        return None
    return media_type, raw


class _ImageEnv(Env):
    stream_name = "image"
    wake = True
    overflow = "keep_all:3"

    def __init__(self, gateway: Gateway, agent_id: str) -> None:
        super().__init__()
        self.gateway = gateway
        self.agent_id = agent_id
        self.received = 0

    def streams(self) -> list[StreamSpec]:
        return [StreamSpec(self.stream_name, Modality.IMAGE, overflow=self.overflow, wake=self.wake)]

    def _store(self, media_type: str, raw: bytes) -> Path:
        assert self.ctx is not None
        ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[media_type]
        path = self.ctx.state_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.received:04d}.{ext}"
        path.write_bytes(raw)
        files = sorted(self.ctx.state_dir.glob("*.*"))
        for old in files[:-KEEP_IMAGES]:
            old.unlink(missing_ok=True)
        return path

    def _push(self, kind: str, text: str, media_type: str, raw: bytes, source: str) -> None:
        if self.ctx is None:
            return
        self.received += 1
        path = self._store(media_type, raw)
        payload = {"text": text, "image_path": str(path), "media_type": media_type, "source": source,
                   "bytes": len(raw), "sender": "owner", "sender_name": self.gateway.owner_name}  # fmt: skip
        self.emit(self.stream_name, kind, payload, trust=Trust.OWNER, modality=Modality.IMAGE)


class GlanceEnv(_ImageEnv):
    name = "glance"
    stream_name = "image"
    wake = True

    def instructions(self) -> str:
        return (
            "Your owner can show you what their camera or screen sees by pressing a button; the frame arrives as "
            "a glance.image perception with the picture attached. Look at it and react naturally."
        )

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.gateway.eyes[self.agent_id] = self

    async def stop(self) -> None:
        if self.gateway.eyes.get(self.agent_id) is self:  # a successor started by hot-plug stays registered
            del self.gateway.eyes[self.agent_id]

    def frame(self, source: str, media_type: str, raw: bytes) -> None:
        what = "their screen" if source == "screen" else "their camera"
        self._push("glance", f"{self.gateway.owner_name} shows you what {what} sees right now", media_type, raw, source)


class WatchEnv(_ImageEnv):
    name = "watch"
    stream_name = "frame"
    wake = False
    overflow = "latest"

    def instructions(self) -> str:
        return (
            "When your owner turns on continuous observation, you see a fresh frame of their camera or screen "
            "about every 30 seconds (watch.frame, the latest one only, attached to your next wake). It never wakes "
            "you by itself; notice it when it matters, and don't comment on every frame."
        )

    def observe(self) -> str | None:
        return "Continuous observation is on." if self.gateway.watching else None

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.gateway.watchers[self.agent_id] = self

    async def stop(self) -> None:
        if self.gateway.watchers.get(self.agent_id) is self:  # a successor started by hot-plug stays registered
            del self.gateway.watchers[self.agent_id]

    def frame(self, source: str, media_type: str, raw: bytes) -> None:
        self._push("frame", f"a frame from {self.gateway.owner_name}'s {source} (continuous observation)", media_type,
                   raw, source)  # fmt: skip
