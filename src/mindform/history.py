"""Per-wake episode records (`<home>/history/episodes.jsonl`)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mindform.journal import dumps


@dataclass
class ActionRecord:
    name: str  # qualified, e.g. "user.say"
    args: dict[str, Any]
    result: str
    is_error: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "args": self.args, "result": self.result, "is_error": self.is_error}


@dataclass
class Episode:
    wake_id: str
    started: float
    ended: float
    route: str
    model: str
    perceptions: list[dict[str, Any]]
    actions: list[ActionRecord] = field(default_factory=list)
    thoughts: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    steps: int = 0
    error: str | None = None
    coalesced: dict[str, int] = field(default_factory=dict)
    dropped: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "wake_id": self.wake_id,
            "started": self.started,
            "ended": self.ended,
            "route": self.route,
            "model": self.model,
            "perceptions": self.perceptions,
            "actions": [a.to_json() for a in self.actions],
            "thoughts": self.thoughts,
            "usage": self.usage,
            "cost_usd": self.cost_usd,
            "steps": self.steps,
            "error": self.error,
            "coalesced": self.coalesced,
            "dropped": self.dropped,
        }


class History:
    """Episode records, parsed once and then kept in memory (reloaded if the file changes behind our back)."""

    def __init__(self, dir: Path) -> None:
        self.dir = dir
        self.path = dir / "episodes.jsonl"
        self._cache: list[dict[str, Any]] = []
        self._size = -1

    def _load(self) -> list[dict[str, Any]]:
        size = self.path.stat().st_size if self.path.exists() else 0
        if size != self._size:
            self._cache = []
            if size:
                for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.strip():
                        try:
                            self._cache.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue  # a torn last line from a crash
            self._size = size
        return self._cache

    def append(self, ep: Episode) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._load()
        line = dumps(ep.to_json()) + "\n"
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line)
        self._cache.append(json.loads(line))
        self._size = self.path.stat().st_size

    def recent(self, n: int) -> list[dict[str, Any]]:
        if n <= 0:
            return []
        return list(self._load()[-n:])

    def all(self) -> list[dict[str, Any]]:
        return list(self._load())

    def last_wake_ts(self) -> float | None:
        last = self.recent(1)
        return last[0]["started"] if last else None
