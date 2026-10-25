"""Per-wake episode records (`<home>/history/episodes.jsonl`)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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
    def __init__(self, dir: Path) -> None:
        self.dir = dir
        self.path = dir / "episodes.jsonl"

    def append(self, ep: Episode) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ep.to_json(), ensure_ascii=False, sort_keys=True) + "\n")

    def recent(self, n: int) -> list[dict[str, Any]]:
        if n <= 0 or not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines[-n:] if line.strip()]

    def all(self) -> list[dict[str, Any]]:
        return self.recent(10**9)

    def last_wake_ts(self) -> float | None:
        last = self.recent(1)
        return last[0]["started"] if last else None
