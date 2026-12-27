"""What the kernel keeps on disk under `.mindform/`: the settings, the state and the inbox of pending signals."""

from __future__ import annotations

import json
import logging
import time
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import durable

log = logging.getLogger("kernel")

COMMANDS = {"claude-code": "claude", "codex": "codex"}  # the command of each agent substrate
AUTHS = {"claude-code": ("oauth", "api_key"), "codex": ("chatgpt", "openai_api_key")}  # and its ways of logging in

DEFAULTS = {
    "mind": {"name": "mind", "npub": ""},
    "owner": {"name": "", "timezone": "UTC", "addresses": [], "npub": ""},
    "agent": {
        "substrate": "claude-code",  # "claude-code" | "codex"
        "command": "claude",  # of a substrate whose command is not set, its own (COMMANDS)
        "model": "",
        "effort": "",
        # how the agent logs in. Claude Code: "oauth" | "api_key"; empty: the OAuth token if set, else the API key.
        # Codex: "chatgpt" | "openai_api_key"; empty: the subscription's login if it is there, else the API key
        "auth": "",
        "disallowed_tools": [],
        "turn_timeout_minutes": 30,
        "retry_seconds": 30,
    },
    "patchbay": {"listen": "127.0.0.1:8700", "peers": []},
    "dream": {"window": "02:00-07:00", "min_awake_hours": 8, "max_awake_hours": 36, "context_tokens": 0},
    "modules": {},
    # the bodies: a module with `embodiment = true` is one; only the one the mind is in runs, and those with
    # `standby = true`, which show that the mind is elsewhere. `start` is the body it is in when nothing is recorded
    # (else the first body by name)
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
        if not isinstance(module.get("standby", False), bool):
            raise ValueError(f"modules.{name}.standby must be true or false")
    if not isinstance(config["embodiment"]["start"], str):
        raise ValueError("embodiment.start must be the name of a module")
    agent = config["agent"]
    if "command" not in given.get("agent", {}):
        agent["command"] = COMMANDS.get(agent["substrate"], agent["command"])
    ways = AUTHS.get(agent["substrate"], AUTHS["claude-code"])
    if agent["auth"] not in ("", *ways):
        raise ValueError(f"agent.auth must be {' or '.join(json.dumps(way) for way in ways)}, or empty" + (f" (the substrate is {agent['substrate']})" if agent["substrate"] in AUTHS else ""))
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


def standing_by(config):
    """The bodies that run on while the mind is in another one (`standby = true`), by name."""
    return [name for name in bodies(config) if config["modules"][name].get("standby") is True]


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


class StateBroken(Exception):
    """`state.json` exists and cannot be read, and there is no backup that can: the kernel does not start, rather
    than take the defaults (which would begin a birth over a life)."""


class State:
    """`.mindform/state.json`. Every change is written at once, durably, and the version it replaces is kept as
    `state.json.bak`. A file that cannot be read is set aside and the backup is read; when neither can be read, and
    there was a file, `StateBroken` is raised."""

    DEFAULTS = {"born": False, "session": None, "last_dream": None, "dreams": 0, "last_turn": None, "status": "idle", "where": None}

    def __init__(self, runtime):
        self.path = Path(runtime) / "state.json"
        self.data = dict(self.DEFAULTS)
        self.restored = None  # why the backup was read, when it was
        # a state that was set aside before counts as one that existed: the kernel goes on refusing
        existed = self.path.exists() or durable.backup_of(self.path).exists() or any(self.path.parent.glob("state.json*.broken-*"))
        loaded, source = durable.load_json(self.path, None, dict, log)
        if loaded is None and existed:
            raise StateBroken(
                f"{self.path} cannot be read and there is no backup that can (the unreadable files are kept beside it as "
                f"state.json*.broken-*). Starting would begin a new life over this one, so the kernel does not start. "
                f"Put back a state.json that is whole, or one with at least {{\"born\": true}}, and start again "
                f"(or, to begin a new life on purpose, remove the files state.json*)."
            )
        if source == "backup":
            self.restored = f"{self.path.name} could not be read; the kernel took its backup, {durable.backup_of(self.path).name}"
        self.data.update(loaded or {})

    def __getitem__(self, key):
        return self.data[key]

    def update(self, **changes):
        self.data.update(changes)
        durable.write_json(self.path, self.data, backup=True, indent=2)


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
        durable.write_json(path, item)
        return path

    def pending(self):
        items = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                items.append((path, durable.read_json(path)))
            except FileNotFoundError:
                continue  # acknowledged meanwhile
            except (OSError, ValueError) as exc:
                broken = durable.set_aside(path)  # out of the glob: `*.json.broken-*`
                log.error("a pending signal cannot be read (%s); it is kept as %s", exc, broken)
        return items

    def mark_shown(self, path):
        """The agent read a signal in a turn that failed: it is written again, marked (`shown`: how often before)."""
        try:
            item = durable.read_json(path)
            item["shown"] = item.get("shown", 0) + 1
            durable.write_json(path, item)
        except (OSError, ValueError) as exc:
            log.warning("a pending signal cannot be marked as shown: %s", exc)

    def ack(self, batch):
        for path, _ in batch:
            path.unlink(missing_ok=True)


def now_in(zone):
    return datetime.now(ZoneInfo(zone))
