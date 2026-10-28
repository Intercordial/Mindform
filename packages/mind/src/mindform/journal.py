"""Append-only JSONL logs of every LLM call, with secret redaction.

Each call becomes one line in `<runs>/<mind>/llm.jsonl` containing the exact
wire request, the raw response, usage, cost and latency. Before anything is
written, every registered secret value is replaced by "[REDACTED]".
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from mindform.paths import runs_dir
from mindform.redact import redact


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
