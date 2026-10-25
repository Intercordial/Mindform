"""Azure Speech helpers: short-lived recognition tokens for browsers, and speech synthesis.

The subscription key is read from AZURE_SPEECH_KEY / AZURE_SPEECH_REGION and never leaves the server:
browsers recognize speech with a ~10 minute token, and synthesis happens here.
"""

from __future__ import annotations

import logging
import os
import time
from xml.sax.saxutils import escape, quoteattr

import httpx

log = logging.getLogger("mindform.speech")

TOKEN_TTL_S = 540  # Azure tokens live 10 minutes; hand out ones with time to spare
MAX_TTS_CHARS = 600

TONES = ("neutral", "cheerful", "excited", "gentle", "sad", "serious", "shy", "angry", "fearful")
# Speaking styles of the voices we use (probed against the service; HD voices are not offered in every region).
VOICE_STYLES: dict[str, frozenset[str]] = {
    "zh-CN-XiaoyiNeural": frozenset(
        {"affectionate", "angry", "cheerful", "disgruntled", "embarrassed", "fearful", "gentle", "sad", "serious"}
    ),
    "zh-CN-XiaohanNeural": frozenset(
        {
            "affectionate",
            "angry",
            "calm",
            "cheerful",
            "disgruntled",
            "embarrassed",
            "fearful",
            "gentle",
            "sad",
            "serious",
        }
    ),  # fmt: skip
    "zh-CN-XiaozhenNeural": frozenset({"angry", "cheerful", "disgruntled", "fearful", "sad", "serious"}),
    "zh-CN-XiaomengNeural": frozenset({"chat"}),
    "zh-CN-XiaoxiaoMultilingualNeural": frozenset(
        {"affectionate", "cheerful", "empathetic", "excited", "poetry-reading", "sorry", "story"}
    ),
}
# tone -> Azure styles to try, in order
TONE_STYLES: dict[str, tuple[str, ...]] = {
    "cheerful": ("cheerful",),
    "excited": ("excited", "cheerful"),
    "gentle": ("gentle", "affectionate", "calm"),
    "sad": ("sad", "sorry"),
    "serious": ("serious", "calm"),
    "shy": ("shy", "embarrassed"),
    "angry": ("angry", "disgruntled"),
    "fearful": ("fearful",),
}
# tone -> (rate %, pitch %) used when the voice has no matching style
TONE_PROSODY: dict[str, tuple[int, int]] = {
    "neutral": (0, 0), "cheerful": (6, 4), "excited": (12, 8), "gentle": (-6, -2), "sad": (-12, -6),
    "serious": (-4, -3), "shy": (-6, 2), "angry": (6, -2), "fearful": (8, 4),
}  # fmt: skip


def _percent(value: object) -> int:
    try:
        return int(str(value).strip().rstrip("%") or 0)
    except ValueError:
        return 0


def voice_params(voice: dict, tone: str | None) -> tuple[str | None, float | None, dict[str, str]]:
    """(style, style degree, prosody) for speaking in `tone` with a mind's [voice] config.

    A tone the voice has a style for uses that style; otherwise the configured base style is kept and the
    tone is suggested with speaking rate and pitch. `rate` / `pitch` in the config shift every line.
    """
    name = str(voice.get("azure") or "")
    base_style = voice.get("style") or None
    rate, pitch = _percent(voice.get("rate", 0)), _percent(voice.get("pitch", 0))
    style, degree = base_style, None
    tone = tone if tone in TONES else "neutral"
    if tone != "neutral":
        supported = VOICE_STYLES.get(name, frozenset())
        match = next((s for s in TONE_STYLES[tone] if s in supported), None)
        if match:
            style = match
            if tone == "excited" and match != "excited":
                degree = 1.5
        else:
            dr, dp = TONE_PROSODY[tone]
            rate, pitch = rate + dr, pitch + dp
    prosody = {k: f"{v:+d}%" for k, v in (("rate", rate), ("pitch", pitch)) if v}
    return style, degree, prosody


class AzureSpeech:
    def __init__(self, key_env: str = "AZURE_SPEECH_KEY", region_env: str = "AZURE_SPEECH_REGION") -> None:
        self._key = os.environ.get(key_env, "")
        self.region = os.environ.get(region_env, "")
        self._token: tuple[str, float] | None = None
        self.chars_synthesized = 0

    @property
    def available(self) -> bool:
        return bool(self._key and self.region)

    async def token(self) -> tuple[str, int]:
        """A recognition token and its remaining validity in seconds."""
        now = time.time()
        if self._token and self._token[1] - now > 120:
            return self._token[0], int(self._token[1] - now)
        url = f"https://{self.region}.api.cognitive.microsoft.com/sts/v1.0/issueToken"
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(url, headers={"Ocp-Apim-Subscription-Key": self._key, "Content-Length": "0"})
            r.raise_for_status()
        self._token = (r.text, now + TOKEN_TTL_S)
        return r.text, TOKEN_TTL_S

    async def synthesize(
        self,
        text: str,
        voice: str,
        style: str | None = None,
        lang: str = "zh-CN",
        *,
        degree: float | None = None,
        prosody: dict[str, str] | None = None,
    ) -> bytes:
        """MP3 (24 kHz, 48 kbit/s mono) of `text` spoken by an Azure neural voice."""
        text = text.strip()[:MAX_TTS_CHARS]
        return await self._post(ssml(text, voice, style, lang, degree=degree, prosody=prosody), len(text))

    async def _post(self, body_ssml: str, chars: int) -> bytes:
        url = f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1"
        headers = {
            "Ocp-Apim-Subscription-Key": self._key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
            "User-Agent": "mindform",
        }
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(url, headers=headers, content=body_ssml.encode("utf-8"))
            r.raise_for_status()
        self.chars_synthesized += chars
        return r.content


def ssml(
    text: str,
    voice: str,
    style: str | None = None,
    lang: str = "zh-CN",
    *,
    degree: float | None = None,
    prosody: dict[str, str] | None = None,
) -> str:
    """SSML for one line; every value is escaped (text comes from the mind)."""
    body = escape(text)
    if prosody:
        attrs = " ".join(f"{k}={quoteattr(v)}" for k, v in sorted(prosody.items()) if k in ("rate", "pitch", "volume"))
        body = f"<prosody {attrs}>{body}</prosody>" if attrs else body
    if style:
        deg = f' styledegree="{float(degree):.2f}"' if degree else ""
        body = f"<mstts:express-as style={quoteattr(style)}{deg}>{body}</mstts:express-as>"
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        f'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang={quoteattr(lang)}>'
        f"<voice name={quoteattr(voice)}>{body}</voice></speak>"
    )


def mp3_duration_ms(data: bytes, kbps: int = 48) -> int:
    return int(len(data) * 8 / (kbps * 1000) * 1000)
