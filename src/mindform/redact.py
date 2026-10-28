"""Secret redaction for everything that is logged.

Every registered secret value (and the values of the known secret environment
variables) is replaced by "[REDACTED]" in raw and JSON-escaped form. The
journal, the module host and the key holder (`keys.Signer`) all go through it.
"""

from __future__ import annotations

import json
import os

# Environment variables whose values must never appear in logs.
SECRET_ENV_VARS = (
    "ANTHROPIC_API_KEY_MAIN",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "AZURE_SPEECH_KEY",
    "MINIMAX_API_KEY",
    "ELEVENLABS_API_KEY",
    "GITHUB_PERSONAL_ACCESS_TOKEN",
    "HF_TOKEN",
)

_extra_secrets: set[str] = set()


def register_secret(value: str) -> None:
    """Register a runtime secret (e.g. a private key encoding) for redaction."""
    if value and len(value) >= 8:
        _extra_secrets.add(value)


def _secrets() -> list[str]:
    vals = [os.environ.get(k, "") for k in SECRET_ENV_VARS]
    vals = [v for v in vals if len(v) >= 8]
    return sorted(set(vals) | _extra_secrets, key=len, reverse=True)


def redact(text: str) -> str:
    """Replace every known secret, in raw and JSON-escaped form, by [REDACTED]."""
    for s in _secrets():
        for form in {s, json.dumps(s)[1:-1], json.dumps(s, ensure_ascii=False)[1:-1]}:
            if form in text:
                text = text.replace(form, "[REDACTED]")
    return text
