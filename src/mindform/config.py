"""Operator configuration of a mind (`<home>/mind.toml`)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mindform.llm.base import LLMParams


@dataclass
class MindConfig:
    data: dict[str, Any]

    @classmethod
    def load(cls, path: Path) -> MindConfig:
        return cls(tomllib.loads(path.read_text(encoding="utf-8")))

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def display_name(self) -> str:
        return self.data.get("display_name") or self.name

    @property
    def owner(self) -> str:
        return self.data.get("owner", "owner")

    @property
    def timezone(self) -> str | None:
        return self.data.get("timezone")

    @property
    def envs(self) -> list[str]:
        return list(self.get("envs.enabled", ["time", "user", "self"]))

    @property
    def profile(self) -> str:
        return self.get("llm.profile", "dev")

    def route_backend(self, route: str, profile: str | None = None) -> str:
        prof = profile or self.profile
        spec = self.get(f"llm.profiles.{prof}.{route}")
        if not spec:
            raise KeyError(f"no backend for route {route!r} in profile {prof!r}")
        return spec

    def params(self, route: str) -> LLMParams:
        p = self.get(f"llm.params.{route}", {}) or {}
        return LLMParams(
            max_tokens=int(p.get("max_tokens", 16000)),
            effort=p.get("effort"),
            thinking_display=p.get("thinking_display"),
            speed=p.get("speed"),
        )
