"""What the kernel keeps on disk under `.mindform/`: the settings, the state and the inbox of pending signals."""

from __future__ import annotations

import json
import os
import time
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULTS = {
    "mind": {"name": "mind", "npub": ""},
    "owner": {"name": "", "timezone": "UTC", "addresses": [], "npub": ""},
    "agent": {
        "substrate": "claude-code",
        "command": "claude",
        "model": "",
        "effort": "",
        "disallowed_tools": [],
        "turn_timeout_minutes": 30,
        "retry_seconds": 30,
    },
    "patchbay": {"listen": "127.0.0.1:8700", "peers": []},
    "dream": {"window": "02:00-07:00", "min_awake_hours": 8, "max_awake_hours": 36, "context_tokens": 0},
    "modules": {},
    # the bodies: a module with `embodiment = true` is one; only the one the mind is in runs. `start` is the body it is
    # in when nothing is recorded (else the first body by name)
    "embodiment": {"start": ""},
    # everything going in and out, sent to the owner's OpenTelemetry endpoint; the token is the secret `token_env`
    "telemetry": {"enabled": False, "endpoint": "", "token_env": "TELEMETRY_TOKEN", "claude_code": True},
}


def load_config(home):
    """`mindform.toml`, with the defaults filled in. Raises on a file that does not parse."""
    with open(Path(home) / "mindform.toml", "rb") as handle:
        given = tomllib.load(handle)
    config = {}
    for section, defaults in DEFAULTS.items():
        value = given.get(section, {})
        if not isinstance(value, dict):
            raise ValueError(f"[{section}] must be a table")
        config[section] = {**defaults, **value}
    for name, module in config["modules"].items():
        if not isinstance(module, dict):
            raise ValueError(f"[modules.{name}] must be a table")
        if not isinstance(module.get("embodiment", False), bool):
            raise ValueError(f"modules.{name}.embodiment must be true or false")
    if not isinstance(config["embodiment"]["start"], str):
        raise ValueError("embodiment.start must be the name of a module")
    parse_window(config["dream"]["window"])
    ZoneInfo(config["owner"]["timezone"])
    host, _, port = config["patchbay"]["listen"].rpartition(":")
    if not host or not port.isdigit():
        raise ValueError("patchbay.listen must be host:port")
    telemetry = config["telemetry"]
    if telemetry["enabled"]:
        scheme = telemetry["endpoint"].split("://")[0]
        if scheme not in ("http", "https") or "://" not in telemetry["endpoint"]:
            raise ValueError("telemetry.endpoint must be an http:// or https:// URL")
        if not str(telemetry["token_env"]).isidentifier():
            raise ValueError("telemetry.token_env must be the name of a secret")
    return config


def bodies(config):
    """The bodies: the enabled modules with `embodiment = true`, by name."""
    return sorted(name for name, cfg in config["modules"].items() if cfg.get("enabled") and cfg.get("embodiment") is True)


def load_secrets(home):
    """`.mindform/secrets.env`: one NAME=value per line."""
    secrets = {}
    path = Path(home) / ".mindform" / "secrets.env"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                name, value = line.split("=", 1)
                secrets[name.strip()] = value.strip()
    return secrets


def parse_window(text):
    """`HH:MM-HH:MM` -> (start, end) in minutes of the day."""
    start, end = text.split("-")
    return tuple(int(part[:2]) * 60 + int(part[3:5]) for part in (start.strip(), end.strip()))


def in_window(window, now):
    start, end = parse_window(window)
    minute = now.hour * 60 + now.minute
    return start <= minute < end if start <= end else minute >= start or minute < end


class State:
    """`.mindform/state.json`. Every change is written at once."""

    def __init__(self, runtime):
        self.path = Path(runtime) / "state.json"
        self.data = {"born": False, "session": None, "last_dream": None, "dreams": 0, "last_turn": None, "status": "idle", "where": None}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text()))
            except ValueError:
                pass

    def __getitem__(self, key):
        return self.data[key]

    def update(self, **changes):
        self.data.update(changes)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2))
        os.replace(tmp, self.path)


class Inbox:
    """Signals received and not yet shown to the agent, one file each, oldest first.

    A signal stays until the turn that showed it has succeeded, so nothing is lost when the kernel stops or a
    turn fails. A signal with `flush` discards the pending signals of the same node and output."""

    def __init__(self, runtime):
        self.dir = Path(runtime) / "inbox"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._seq = 0

    def put(self, node, output, wire):
        if wire.get("flush"):
            for path, item in self.pending():
                if item["node"] == node and item["output"] == output:
                    path.unlink(missing_ok=True)
        self._seq += 1
        item = {"node": node, "output": output, "received": time.time(), **wire}
        path = self.dir / f"{time.time_ns():020d}-{self._seq:04d}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(item, ensure_ascii=False))
        os.replace(tmp, path)

    def pending(self):
        items = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                items.append((path, json.loads(path.read_text())))
            except ValueError:
                path.unlink(missing_ok=True)
        return items

    def ack(self, batch):
        for path, _ in batch:
            path.unlink(missing_ok=True)


def now_in(zone):
    return datetime.now(ZoneInfo(zone))
