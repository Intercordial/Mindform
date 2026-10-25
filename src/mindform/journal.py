"""Append-only JSONL logs of every LLM call, with secret redaction.

Each call becomes one line in `<runs>/<mind>/llm.jsonl` containing the exact
wire request, the raw response, usage, cost and latency. Before anything is
written, every registered secret value is replaced by "[REDACTED]".
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from mindform.paths import runs_dir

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


def dumps(obj: Any) -> str:
    return redact(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str))


class Journal:
    def __init__(self, mind: str, root: Path | None = None) -> None:
        self.mind = mind
        self.dir = (root or runs_dir()) / mind
        self.dir.mkdir(parents=True, exist_ok=True)
        self.llm_path = self.dir / "llm.jsonl"
        self.events_path = self.dir / "events.jsonl"

    def llm_call(self, entry: dict[str, Any]) -> None:
        entry = {"ts": time.time(), "mind": self.mind, **entry}
        with self.llm_path.open("a", encoding="utf-8") as f:
            f.write(dumps(entry) + "\n")

    def event(self, kind: str, **data: Any) -> None:
        entry = {"ts": time.time(), "mind": self.mind, "kind": kind, **data}
        with self.events_path.open("a", encoding="utf-8") as f:
            f.write(dumps(entry) + "\n")

    def last_calls(self, n: int = 1) -> list[dict[str, Any]]:
        if not self.llm_path.exists():
            return []
        lines = self.llm_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines[-n:] if line.strip()]
