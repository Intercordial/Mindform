"""Operator configuration of a mind (`<home>/mind.toml`).

Legacy names are migrated when a configuration is loaded, so an old mind.toml plans exactly as a new one: the
environment `world` (the M6 studio) is `xirang` since M7 (in `[envs] enabled / available`, `[envs.instances]`
and `[envs.bind]`), and its `[world]` section is the fallback for `[xirang]`.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mindform.genome import LEGACY_ENVS, env_name, env_names  # noqa: F401 - re-exported
from mindform.llm.base import LLMParams

__all__ = ["LEGACY_ENVS", "MindConfig", "env_name", "env_names", "migrate"]


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """A copy of the configuration with legacy environment names migrated (the input is never modified). An
    instance that merely bears a legacy name but applies another functor (`[envs.instances.world] functor =
    "social"`) keeps its name; malformed tables are left as they are for their readers to report."""
    out = dict(data)
    envs = out.get("envs")
    if isinstance(envs, dict):
        envs = out["envs"] = dict(envs)
        instances = envs.get("instances")
        table = instances if isinstance(instances, dict) else {}
        own = {
            n for n, spec in table.items() if isinstance(spec, dict) and env_name(spec.get("functor", n)) != env_name(n)
        }  # legacy-named instances of other functors

        def rename(name: Any) -> Any:  # (anything but a name is left for its reader to report)
            return name if not isinstance(name, str) or name in own else env_name(name)

        for key in ("enabled", "available"):
            if key in envs:
                envs[key] = _renamed(envs[key], rename)
        if isinstance(instances, dict):
            renamed: dict[str, Any] = {}
            for name, spec in instances.items():
                if isinstance(spec, dict) and "functor" in spec:
                    spec = {**spec, "functor": env_name(spec["functor"])}
                new = rename(name)
                if new != name and new in instances:
                    continue  # the new name is declared as well: it wins
                renamed[new] = spec
            envs["instances"] = renamed
        binds = envs.get("bind")
        if isinstance(binds, dict):
            moved: dict[str, Any] = {}
            for inst, ifaces in binds.items():
                new = rename(inst)
                if new != inst and new in binds:
                    continue
                moved[new] = {k: rename(v) for k, v in ifaces.items()} if isinstance(ifaces, dict) else ifaces
            envs["bind"] = moved
    for old, new in LEGACY_ENVS.items():  # the old section is the fallback for the new one
        current = out.get(new)
        if isinstance(out.get(old), dict) and (current is None or isinstance(current, dict)):
            out[new] = {**out[old], **(current or {})}
    return out


def _renamed(names: Any, rename: Any) -> Any:
    if not isinstance(names, list):
        return names
    out: list[Any] = []
    for n in map(rename, names):
        if n not in out:
            out.append(n)
    return out


@dataclass
class MindConfig:
    data: dict[str, Any]

    def __post_init__(self) -> None:
        self.data = migrate(self.data)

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
