"""Azure Speech helpers: short-lived recognition tokens for browsers, and speech synthesis.

The subscription key is read from AZURE_SPEECH_KEY / AZURE_SPEECH_REGION and never leaves the server:
browsers recognize speech with a ~10 minute token, and synthesis happens here.
"""

from __future__ import annotations

import logging
import os
import time
from xml.sax.saxutils import escape

import httpx

log = logging.getLogger("mindform.speech")

TOKEN_TTL_S = 540  # Azure tokens live 10 minutes; hand out ones with time to spare
MAX_TTS_CHARS = 600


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

    async def synthesize(self, text: str, voice: str, style: str | None = None, lang: str = "zh-CN") -> bytes:
        """MP3 (24 kHz, 48 kbit/s mono) of `text` spoken by an Azure neural voice."""
        text = text.strip()[:MAX_TTS_CHARS]
        body = escape(text)
        if style:
            body = f'<mstts:express-as style="{escape(style)}">{body}</mstts:express-as>'
        ssml = (
            f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="{escape(lang)}">'
            f'<voice name="{escape(voice)}">{body}</voice></speak>'
        )
        url = f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1"
        headers = {
            "Ocp-Apim-Subscription-Key": self._key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
            "User-Agent": "mindform",
        }
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(url, headers=headers, content=ssml.encode("utf-8"))
            r.raise_for_status()
        self.chars_synthesized += len(text)
        return r.content


def mp3_duration_ms(data: bytes, kbps: int = 48) -> int:
    return int(len(data) * 8 / (kbps * 1000) * 1000)
