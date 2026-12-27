#!/usr/bin/env python3
"""The kernel of a Mindform. The launcher starts it; it runs until it is told to stop.

It is a Patchbay node. It starts the modules, connects to them, and keeps what they send in the inbox. It writes
the pending signals to the agent of the one session as early as the agent can read them: at once when the agent is
idle, and otherwise after the tool call in progress or at the end of its answer. A signal with `flush` (a state,
of which only the latest counts) waits until the agent is idle. A signal with `quiet` (a body's `places` in which
`here` stayed the same) starts no turn by itself: it is written with the next turn. A dream ends the session: the
agent writes the session into its memory, the kernel commits, and the next signal starts a new session.

What a node sends on an output `badge` (`{"count", "text"?}`, how much it holds that the mind has not looked at: a
phone's red dot) is no signal: the kernel keeps the latest of each connected node, starts no turn for it, and shows
the badges that are not zero in the environment line of every message to the agent.

The kernel is part of the body, and the mind may read and change it, as it may change the modules, the settings
and the templates in `prompts/` (the template `system` tells it so in every session). `pb reload` applies a change
of the modules, of `[modules.*]`, `[dream]` and `[owner]` while the kernel runs; `pb restart` loads everything else.
The launcher, which the mind cannot change, rolls back a kernel that cannot start.

A mind is in one body at a time. A module with `embodiment = true` is a body; of the bodies only the one the mind is
in runs, the others are dormant; but one with `standby = true` runs on while the mind is elsewhere, to show that it is
(the pet: its empty chair) and to pass on a call: it learns from `embodied` where the mind is. `pb go` moves it to another body (the old module is stopped, the new one started;
one that does not come up is given up for the old) or to another place in its body (a signal on the body's `go`).
Where it is, body and place, is kept in the state, and the mind hears of every move (`kernel/embodied`), also when
the owner sends it away from a place of its body (the body's `sent_off`). The node
`body` stands for the body the mind is in. The letters are the kernel's (`letters.py`): it keeps them and hands them
to whichever body the mind is in.

With `[telemetry]` on, the kernel records every exchange with the world and sends it to the owner's OpenTelemetry
endpoint (`lib/otlp.py`): each signal it receives, each message it writes to the agent, what the agent says and every
tool it calls with what the tool returns, the words it says (`pb say`), each `pb emit` with its data and result, the turns,
dreams, commits, its status, failures and its own log. The modules send their logs the same way.

    main.py --check     verify that the kernel can start (settings, imports, modules), and exit
    exit status 0       stopped;  75  restart me (the launcher does);  78  the state cannot be read: not the code's
                        fault, so nothing is rolled back (the launcher says so and waits)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

KERNEL = Path(__file__).resolve().parent
sys.path[:0] = [str(KERNEL), str(KERNEL.parent / "lib")]

import agent as agents  # noqa: E402
import letters as lettering  # noqa: E402
import otlp  # noqa: E402
import patchbay  # noqa: E402
import prompt  # noqa: E402
import store  # noqa: E402
from patchbay import Node, Port, Signal  # noqa: E402

RESTART = 75
UNREADABLE = 78  # the state cannot be read: the owner has to look (EX_CONFIG)
EARLY = 60  # seconds: a module that dies sooner died early; one that stays up this long has recovered
FAILING = 3  # early deaths in a row after which the mind is told
ARRIVE = 10  # seconds a body has to report that it is at the place it was asked to go to
BODY = "body"  # the node that stands for the body the mind is in
BADGE_TEXT = 40  # characters of a badge's text that the environment line shows
TROUBLE = 3  # turns failed in a row after which the mind is unwell: it cannot think, and shows it
TROUBLES = (  # what a failed turn's error says of the cause, the first that matches
    ("auth", re.compile(r"\b401\b|\b403\b|oauth|invalid.{0,20}(api key|token)|/login|not logged in|authenticat|unauthori[sz]ed|token.{0,20}expired|revoked", re.I)),
    ("limit", re.compile(r"usage limit|rate.?limit|\b429\b|limit (reached|exceeded)|hit your .{0,30}limit|out of (extra )?usage|quota|credit balance", re.I)),
    ("network", re.compile(r"connect|ENOTFOUND|ETIMEDOUT|ECONNRESET|ECONNREFUSED|EAI_AGAIN|ENETUNREACH|network|timed? ?out|socket|fetch failed|silent for too long|dns", re.I)),
)
QUIET = 15 * 60  # seconds after a person last spoke to the mind before it may dream for the night
SETTLED = 20 * 60  # seconds after the host woke, and of rest, before a dream for a night the host slept through
REST_MARGIN = float(os.environ.get("MINDFORM_REST_MARGIN") or 60)  # seconds past a limit's reset before trying again
REST_MAX = 8 * 86400  # a reset further away than this is not believed
PULSE = 10  # seconds between the kernel's pulses
SLEPT = 120  # seconds a pulse may come late before the kernel takes the gap for a sleep of the host (or a stop)
log = logging.getLogger("kernel")


def module_code(home, name, cfg):
    """The script a module runs: the first `.py` file its command names, else `modules/<name>/node.py`."""
    home = Path(home)
    for arg in cfg.get("command") or []:
        if str(arg).endswith(".py"):
            return home / arg
    return None if cfg.get("command") else home / "modules" / name / "node.py"


def digest(paths):
    sha = hashlib.sha256()
    for path in sorted(paths):
        sha.update(str(path).encode() + b"\0")
        try:
            sha.update(path.read_bytes())
        except OSError:
            sha.update(b"\0missing")
        sha.update(b"\0")
    return sha.hexdigest()


def fingerprint(home, name, cfg, secrets, zone=""):
    """What a module is started with: its table of the settings, the secrets it lists, the `*.py` files beside
    its script, and the owner's time zone (its local time). A module whose fingerprint changes is restarted by a
    reload."""
    script = module_code(home, name, cfg)
    code = sorted(script.parent.glob("*.py")) if script is not None else []
    named = [f"{secret}={secrets.get(secret, '')}" for secret in cfg.get("secrets", [])]
    return {
        "config": json.dumps(cfg, sort_keys=True),
        "secrets": hashlib.sha256("\n".join(named).encode()).hexdigest(),
        "code": digest(code),
        "zone": zone,
    }


def use_zone(name):
    """Make the owner's time zone the local time of this process and of every process it starts: the modules, the
    agent and the commands it runs (`date`, git), whatever the zone of the host or the container. A laptop that
    travels, or a container in a VM that keeps UTC, shows the owner's time everywhere."""
    if os.environ.get("TZ") != name:
        os.environ["TZ"] = name
        time.tzset()


RESET_EPOCH = re.compile(r"\|\s*(\d{10}|\d{13})\b")  # "Claude AI usage limit reached|1767225600"
RESET_IN = re.compile(r"resets?\s+in\s+(?:(?P<h>\d+)\s*h(?:ours?|rs?)?\b)?\s*(?:(?P<m>\d+)\s*m(?:in(?:utes?)?)?\b)?", re.I)
RESET_AT = re.compile(
    r"resets?\s+(?:at\s+|on\s+)?(?:(?P<month>[A-Z][a-z]{2})[a-z]*\.?\s+(?P<day>\d{1,2}),?\s+(?:at\s+)?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>[ap]\.?m\.?)?(?:\s*\((?P<zone>[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+)*)\))?",
    re.I,
)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def reset_in_text(error, now, zone):
    """When a limit resets, as an error's text says it: `…|<epoch>`, `resets in 2h 30m`, or a time on the clock,
    `resets 3pm`, `resets 3:30pm (Asia/Tokyo)`, `resets Dec 5, 3pm` (in the zone it names, else `zone`: Claude Code
    tells the time in its local zone, which the kernel makes the owner's). Wall-clock seconds, or None."""
    error = error or ""
    if found := RESET_EPOCH.search(error):
        value = int(found.group(1))
        return value / 1000 if value > 10**12 else value
    if (found := RESET_IN.search(error)) and (found["h"] or found["m"]):
        return now + int(found["h"] or 0) * 3600 + int(found["m"] or 0) * 60
    for found in RESET_AT.finditer(error):
        hour, minute, ampm = int(found["hour"]), int(found["minute"] or 0), (found["ampm"] or "").replace(".", "").lower()
        if not ampm and found["minute"] is None:
            continue  # a bare number is no time of day
        if ampm:
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if ampm == "pm" else 0)
        if hour > 23 or minute > 59:
            continue
        try:
            where = ZoneInfo(found["zone"]) if found["zone"] else zone
        except (ValueError, KeyError, OSError):
            where = zone
        local = datetime.fromtimestamp(now, where)
        if found["month"]:
            if found["month"][:3].lower() not in MONTHS:
                continue
            month = MONTHS.index(found["month"][:3].lower()) + 1
            try:
                at = local.replace(month=month, day=int(found["day"]), hour=hour, minute=minute, second=0, microsecond=0)
                if at < local - timedelta(days=1):  # a day of the next year
                    at = at.replace(year=at.year + 1)
            except ValueError:
                continue
        else:
            at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if at <= local:
                at += timedelta(days=1)
        return at.timestamp()
    return None


def reset_in_limits(info):
    """When the limit that refused the agent resets, as the provider's report of the limits says (`rate_limit_info`
    of Claude Code: `status` and `resetsAt`, for the binding limit and for each of `unifiedWindows`): the latest
    reset of those that are `rejected`, wall-clock seconds, or None."""
    if not isinstance(info, dict):
        return None
    scopes = [info, *(w for w in (info.get("unifiedWindows") or {}).values() if isinstance(w, dict))]
    resets = [
        s["resetsAt"] / 1000 if s["resetsAt"] > 10**12 else s["resetsAt"]
        for s in scopes
        if s.get("status") == "rejected" and isinstance(s.get("resetsAt"), (int, float)) and not isinstance(s.get("resetsAt"), bool)
    ]
    return max(resets) if resets else None


def limit_reset(error, info, now, zone):
    """A turn failed. If it failed because the subscription's limit is reached, and when that limit resets can be
    known, then: from the error's text, else from the last report of the limits (the same the resource module keeps).
    Wall-clock seconds in the future (and not absurdly far), or None."""
    kind = Mind.trouble_kind(error)
    reported = reset_in_limits(info)
    if kind != "limit" and not (kind == "other" and reported is not None):
        return None
    told = reset_in_text(error, now, zone)
    for reset in (told, reported):
        if reset is not None and now < reset <= now + REST_MAX:
            return reset
    return None


def plan(running, wanted):
    """What a reload does to the modules, from the fingerprints of those running and of those the settings enable
    now: {"start", "stop", "restart", "unchanged"}, each a sorted list of names."""
    return {
        "start": sorted(set(wanted) - set(running)),
        "stop": sorted(set(running) - set(wanted)),
        "restart": sorted(name for name in set(running) & set(wanted) if running[name] != wanted[name]),
        "unchanged": sorted(name for name in set(running) & set(wanted) if running[name] == wanted[name]),
    }


class Module:
    """A module the kernel keeps running, with what it was started with."""

    def __init__(self, name, cfg, secrets, fingerprint, previous=None):
        self.name, self.cfg, self.fingerprint = name, cfg, fingerprint
        self.env = {secret: secrets.get(secret, "") for secret in cfg.get("secrets", [])}
        self.url = f"ws://127.0.0.1:{cfg['port']}"
        self.proc = self.task = self.dial = None
        self.started = None  # when the process in hand started
        self.halt = asyncio.Event()
        # carried over a restart, so that `restarts` counts on, and a module the mind was told is failing is not
        # told of twice, and is told of when it has recovered
        self.launches = previous.launches if previous else 0
        self.early = previous.early if previous else 0
        self.failing = previous.failing if previous else False

    @property
    def alive(self):
        return self.proc is not None and self.proc.returncode is None


async def end(proc):
    """SIGTERM, and SIGKILL after 5s; return when the process has exited."""
    for stop in (proc.terminate, proc.kill):
        if proc.returncode is not None:
            break
        try:
            stop()
            await asyncio.wait_for(proc.wait(), 5)
        except ProcessLookupError:
            break
        except asyncio.TimeoutError:
            continue
    await proc.wait()


class Mind:
    def __init__(self, home):
        self.home = Path(home)
        self.runtime = self.home / ".mindform"
        self.config = store.load_config(home)
        self.secrets = store.load_secrets(home)
        self.state = store.State(self.runtime)
        self.inbox = store.Inbox(self.runtime)
        self.zone = ZoneInfo(self.config["owner"]["timezone"])
        name, telemetry = self.config["mind"]["name"], self.config["telemetry"]
        self.telemetry = None
        if telemetry["enabled"]:
            self.telemetry = otlp.open_exporter(home, name, "kernel", telemetry["endpoint"], telemetry["token_env"])
        self.tools = {}  # the ID of a tool call -> the tool's name, for its result
        substrate = agents.SUBSTRATES[self.config["agent"]["substrate"]]
        self.agent = substrate(self.config["agent"], home, self.secrets, telemetry, name)
        self.node = Node(
            self.config["mind"]["name"],
            inputs=[Port("sense", ["*/*"], doc="everything the mind perceives")],
            outputs=[
                Port("say", ["text/plain"], doc="what the mind says (`pb say`); what the agent writes is its own thinking, not said"),
                Port("state", ["application/json"], retain=True, doc='{"status": idle|awake|dreaming|birth, "heard", "pending"}'),
                Port("embodied", ["application/json"], retain=True, doc='where the mind is: {"body", "place", "name"?}, the module it is in, the place there and what that place is called; for a body that stands by'),
                Port("agent", ["application/json"], doc='what the agent reports: {"event": "turn", ...} | {"event": "limits", ...}'),
            ],
        )
        self.node.on_hello, self.node.on_signal, self.node.on_close = self.on_hello, self.on_signal, self.on_close
        self.letters = lettering.Letters(self.runtime)
        self.node.retained["letters"] = self.letters_signal()  # for the body, when it subscribes
        self.places = {}  # body -> the last `places` it reported while it ran
        self.badges = {}  # node -> (the connection, {"count", "text"?}): the latest badge of a node, not zero
        self.seeking = None  # (place, until): the place the mind is to be at in its body, once the body offers it
        self.refused = {}  # place -> a future: the body's answer when it cannot go there, while `pb go` waits
        self.wake = asyncio.Event()
        self.exit_code = None
        self.sent = {}  # tag -> a message written to the agent and not settled: {"paths", "text", "read"}
        self.special = None  # "birth" or "dream" while that turn runs; nothing else is written then
        self.ended = []  # (kind, ok) of the turns that have ended and that `step` has not followed up
        self.turn = None  # what the turn in progress has read, written (its thinking) and said (`pb say`)
        self.failures, self.retry_at = 0, 0.0  # turns failed in a row; when (monotonic) to try again
        self.failed_at = 0.0  # when the last turn failed (wall clock, as `received` of a signal)
        self.nudged = set()  # the signals from a person that have cut a wait for a retry short, once each
        self.last_failure = ""  # the error of the last turn that failed
        self.failing_since = None  # when the first of the turns failed in a row failed (wall clock)
        self.trouble = self.state.data.get("trouble")  # {"kind", "since", "failures", "error", "resting_until"?} while the mind is unwell
        # the subscription's limit is reached: no turn until then (wall clock: a reset is a time of day, and the host
        # may sleep meanwhile). A restart tries at once: the way to try before the reset, and a refusal costs nothing
        self.resting_until = None
        if self.trouble and "resting_until" in self.trouble:
            self.trouble = {k: v for k, v in self.trouble.items() if k != "resting_until"}
        self.awake_unsaved = 0.0  # seconds lived in the session, not yet added to its `awake_seconds`
        self.person_at = None  # when (monotonic) a person last spoke to the mind directly (`from_a_person`)
        self.resumed_at = None  # when (monotonic) the host last woke from a sleep
        self.rested_at = time.monotonic()  # when (monotonic) the last turn ended
        self.night_missed = bool(self.state.data.get("night_missed"))  # the host slept through the owner's night
        self.heard = 0
        self.last_event = time.monotonic()  # the agent's last sign of life; monotonic, so that a sleep of the host is no silence
        self.restart_requested = False
        self.dream_request = None
        self.dream_retry_at = 0.0
        self.modules = {}  # name -> Module, for every module that is enabled
        self.closing = set()  # the URLs of the modules being stopped: nothing more is sent to them
        self.changing = asyncio.Lock()  # one reload or restart of a module at a time
        self.booted = {"code": self.code(), "secrets": dict(self.secrets)}
        self.down = None  # how long the kernel was down before it started: {"from", "to", "minutes"}
        self.tasks = []

    # ----------------------------------------------------------------------------------------- telemetry

    def record(self, event, body="", attrs=None, severity="INFO"):
        """Send one event to the owner's telemetry, with the session and the number of its turn in progress."""
        if self.telemetry is None:
            return
        session = self.state["session"] or {}
        context = {"session.id": session.get("id"), "turn.number": session["turns"] + 1 if session else None}
        self.telemetry.log(f"mindform.{event}", body, {**context, **(attrs or {})}, severity=severity)

    def record_block(self, data):
        """A piece of the agent's conversation: what it said, a tool it called, what the tool returned."""
        block, parent = data["block"], data.get("parent")
        kind = block.get("type")
        if kind == "text":
            self.record("text", block.get("text", ""), {"agent.role": data["role"], "agent.parent": parent})
        elif kind == "tool_use":
            if len(self.tools) > 1000:
                self.tools.pop(next(iter(self.tools)))
            self.tools[block.get("id")] = block.get("name")
            attrs = {"tool.name": block.get("name"), "tool.use_id": block.get("id"), "agent.parent": parent}
            self.record("tool_use", block.get("input"), attrs)
        elif kind == "tool_result":
            content = block.get("content")
            if isinstance(content, list):  # text, images and references, each as it is
                parts = [c.get("text", "") if c.get("type") == "text" else json.dumps(c, ensure_ascii=False) for c in content]
                content = "\n".join(parts)
            attrs = {"tool.name": self.tools.get(block.get("tool_use_id")), "tool.use_id": block.get("tool_use_id")}
            attrs.update({"tool.is_error": bool(block.get("is_error")), "agent.parent": parent})
            self.record("tool_result", self.agent.persisted(content or ""), attrs, "ERROR" if block.get("is_error") else "INFO")

    # ------------------------------------------------------------------------------------------ Patchbay

    def on_hello(self, conn):
        """Offer the peer an output for each of its inputs, and perceive each of its outputs. A body's `letters` is
        retained: the body receives the letters as soon as it subscribes."""
        body = self.body_of(conn)
        mirror = [
            Port(p.id, p.types, retain=body is not None and p.id == "letters", doc=p.doc)
            for p in conn.peer_inputs.values()
            if p.id not in self.node.outputs
        ]
        wanted = list(self.node.outputs.values()) + mirror
        if [(p.id, p.types, p.retain) for p in wanted] != [(p.id, p.types, p.retain) for p in conn.outputs.values()]:
            conn.describe(outputs=wanted)
        conn.patch_all("sense")

    def on_signal(self, conn, input_id, signal, meta):
        if meta["output"] == "badge":
            return self.took_badge(conn, signal)
        wire, output = signal.wire(), meta["output"]
        body = self.body_of(conn)
        if body is not None and output == "read" and self.took_read(conn.peer_id, signal):
            return
        quiet = False
        if body is not None and output == "places":
            before = (self.places.get(body) or {}).get("here")
            self.took_places(body, signal.data)
            wire["flush"] = True  # only the latest counts
            # where the mind is has not changed (places elsewhere opened or closed): it does not wake the mind, which
            # hears of it with its next turn
            quiet = isinstance(signal.data, dict) and (signal.data.get("here") == before or body != self.body)
            # it replaces (`flush`) the one before it: if that one, not yet written to the mind, would have woken it, so
            # does this (one written already, the mind reads in the turn it is in)
            written = self.written()
            if quiet and any(
                path not in written and (item["node"], item["output"]) == (conn.peer_id, output) and not item.get("quiet")
                for path, item in self.inbox.pending()
            ):
                quiet = False
            if quiet:
                wire["quiet"] = True
        if body is not None and output == "sent_off" and body == self.body:
            return self.took_sent_off(body, signal.data)
        if body is not None and output == "error" and self.took_refusal(signal.data):
            return
        self.inbox.put(conn.peer_id, output, wire)
        self.record_signal(conn.peer_id, output, wire)
        if self.from_a_person({"node": conn.peer_id, "output": output, **wire}):
            self.person_at = time.monotonic()
        self.heard += 1
        if not quiet:
            self.wake.set()

    def on_close(self, conn):
        body = self.body_of(conn)
        if body is not None:
            self.places.pop(body, None)
        if self.badges.get(conn.peer_id, (None,))[0] is conn:  # a node that goes takes its badge along
            del self.badges[conn.peer_id]

    def took_badge(self, conn, signal):
        """A node's `badge`: how much it holds that the mind has not looked at, `{"count", "text"?}`. Not a signal
        for the mind: the kernel keeps the latest, starts no turn for it, and shows it in the environment line while
        it is not zero and the node is connected."""
        data = signal.data
        count = data.get("count") if isinstance(data, dict) else None
        if isinstance(count, bool) or not isinstance(count, int) or count < 0 or not isinstance(data.get("text", ""), str):
            return log.warning("%s sent a badge that is not {count, text?}: %.200r", conn.peer_id, data)
        if count:
            self.badges[conn.peer_id] = (conn, {"count": count, **({"text": data["text"]} if data.get("text") else {})})
        else:
            self.badges.pop(conn.peer_id, None)
        self.record_signal(conn.peer_id, "badge", signal.wire())

    def badge_line(self):
        """The badges, as the environment line shows them: ` · 未读：zulip 8（lunch 5、plans 2），gate 1`, or nothing."""
        shown = []
        for node, (conn, badge) in sorted(self.badges.items()):
            if conn.closed:
                continue
            text = badge.get("text", "")
            text = text if len(text) <= BADGE_TEXT else text[: BADGE_TEXT - 1] + "…"
            shown.append(f"{node} {badge['count']}" + (f"（{text}）" if text else ""))
        return f" · 未读：{'，'.join(shown)}" if shown else ""

    def record_signal(self, node, output, wire):
        attrs = {"signal.node": node, "signal.output": output, "signal.type": wire.get("type"), "signal.time": wire.get("time")}
        self.record("signal", wire.get("data"), {**attrs, "signal.flush": bool(wire.get("flush"))})

    def set_status(self, status):
        """Publish what the mind is doing, with how many signals it has heard and how many still wait. While turns
        keep failing (`trouble`), a mind at rest is `unwell`, and the state says why."""
        if status == "idle" and self.trouble:
            status = "unwell"
        self.state.update(status=status, trouble=self.trouble)
        state = {"status": status, "since": time.time(), "heard": self.heard, "pending": len(self.inbox.pending())}
        if self.trouble:
            state["trouble"] = self.trouble
        self.node.send("state", patchbay.jsonsig(state))
        self.record("status", status, {"status": status, "status.heard": self.heard, "status.pending": state["pending"]})

    # -------------------------------------------------------------------------------------------- modules

    def start_module(self, name, cfg, secrets, previous=None):
        mod = Module(name, cfg, secrets, fingerprint(self.home, name, cfg, secrets, self.config["owner"]["timezone"]), previous)
        self.modules[name] = mod
        mod.task = asyncio.create_task(self.supervise(mod))
        mod.dial = self.node.dial(mod.url)
        return mod

    async def supervise(self, mod):
        """Keep one module running. A module is a Patchbay node of its own; the kernel only starts it. A module
        that keeps dying early is restarted ever more slowly, and the mind is told, once."""
        command = mod.cfg.get("command") or ["python3", str(self.home / "modules" / mod.name / "node.py")]
        data = self.runtime / "modules" / mod.name
        data.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, MINDFORM_HOME=str(self.home), PYTHONPATH=str(self.home / "lib"), **mod.env, MINDFORM_MODULE=mod.name)
        telemetry = self.config["telemetry"]
        if telemetry["enabled"]:  # the module reads the token from the secrets itself
            given = {"endpoint": telemetry["endpoint"], "token_env": telemetry["token_env"], "mind": self.node.id, "component": mod.name}
            env["MINDFORM_TELEMETRY"] = json.dumps(given)
        argv = [*command, "--port", str(mod.cfg["port"]), "--data", str(data), "--config", json.dumps(mod.cfg)]
        delay = 1
        while not mod.halt.is_set():
            mod.started, mod.launches = time.time(), mod.launches + 1
            env["MINDFORM_BODY"] = self.body or ""  # a body that stands by knows from the start that the mind is not there
            with open(self.runtime / "logs" / f"{mod.name}.log", "ab") as out:
                try:
                    mod.proc = await asyncio.create_subprocess_exec(
                        *argv, cwd=self.home, env=env, stdout=out, stderr=out
                    )
                except OSError as exc:
                    out.write(f"the kernel could not start the module: {exc}\n".encode())
                    mod.proc = None
            status = None
            if mod.proc is not None:
                halted, exited = asyncio.ensure_future(mod.halt.wait()), asyncio.ensure_future(mod.proc.wait())
                done, _ = await asyncio.wait({exited, halted}, timeout=EARLY, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    mod.early = 0
                    if mod.failing:
                        mod.failing = False
                        self.tell_module(mod, "recovered")
                    await asyncio.wait({exited, halted}, return_when=asyncio.FIRST_COMPLETED)
                halted.cancel()
                if mod.halt.is_set():
                    return await end(mod.proc)
                status = mod.proc.returncode
            log.warning("module %s exited with status %s", mod.name, status)
            self.record("module_exit", f"module {mod.name} exited with status {status}", {"module": mod.name, "module.status": status}, "WARN")
            if time.time() - mod.started < EARLY:
                mod.early += 1
                delay = min(delay * 2, 60)
            else:
                delay = 1
            if mod.early >= FAILING and not mod.failing:
                mod.failing = True
                self.tell_module(mod, "failing", status)
            try:
                await asyncio.wait_for(mod.halt.wait(), delay)
            except asyncio.TimeoutError:
                pass

    def tell_module(self, mod, event, status=None):
        data = {"module": mod.name, "event": event, "log": f".mindform/logs/{mod.name}.log"}
        if event == "failing":
            data["status"] = status
        log.warning("module %s: %s", mod.name, event)
        self.inbox.put("kernel", "module", {"type": "application/json", "data": data, "time": time.time()})
        self.wake.set()

    def conn_of(self, mod):
        return next((conn for conn in self.node.conns if conn.url == mod.url), None)

    async def stop_module(self, mod):
        """Stop a module: refuse what the mind would send it, let what is on its way drain, close the connection,
        end the process, and wait until it has exited, so that a new one can take its port."""
        self.closing.add(mod.url)
        try:
            conn, deadline = self.conn_of(mod), time.time() + 2
            queued = lambda: any(held.queue for held in conn.published.values())  # noqa: E731
            while conn and not conn.closed and queued() and time.time() < deadline:
                await asyncio.sleep(0.05)
            mod.dial.cancel()
            await asyncio.gather(mod.dial, return_exceptions=True)
            mod.halt.set()
            await asyncio.gather(mod.task, return_exceptions=True)
        finally:
            self.closing.discard(mod.url)

    async def restart_module(self, name):
        async with self.changing:
            mod = self.modules.get(name)
            if mod is None:
                return {"error": f"no module {name!r} is running"}
            await self.stop_module(self.modules.pop(name))
            await self.modules_ready([self.start_module(name, mod.cfg, mod.env, previous=mod)])
            return {"ok": True}

    async def modules_ready(self, mods=None, seconds=10):
        """Give the modules a moment to come up, so that the next turn already sees them."""
        mods = list(self.modules.values()) if mods is None else mods
        for _ in range(int(seconds / 0.1)):
            if all((conn := self.conn_of(mod)) and conn.peer_id and conn.subscribed for mod in mods):
                return
            await asyncio.sleep(0.1)
        log.warning("not every module came up within %ds", seconds)

    def module_states(self):
        """Every module of the settings and every module running: up, standby (a body that runs while the mind is in
        another), starting, failing, stopped, or dormant (a body the mind is not in)."""
        rows, bodies = [], store.bodies(self.config)
        for name in sorted(set(self.config["modules"]) | set(self.modules)):
            mod = self.modules.get(name)
            row = {"name": name, "state": "stopped", "pid": None, "uptime": None, "restarts": 0}
            if name in bodies:
                row.update(body=True, here=name == self.body, state="stopped" if name == self.body else "dormant")
            if mod is not None:
                row.update(state=self.running_state(mod), restarts=max(mod.launches - 1, 0), port=mod.cfg["port"])
                if mod.alive:
                    row.update(pid=mod.proc.pid, uptime=round(time.time() - mod.started))
            rows.append(row)
        return rows

    def running_state(self, mod):
        conn = self.conn_of(mod)
        if mod.failing or not (mod.alive and conn and conn.peer_id):
            return "failing" if mod.failing else "starting"
        return "standby" if mod.name != self.body and mod.name in store.bodies(self.config) else "up"

    def enabled(self, config, body):
        """The modules to run: the enabled ones, of the bodies only the one the mind is in and those standing by."""
        idle = set(store.bodies(config)) - set(store.standing_by(config)) - {body}
        return {name: cfg for name, cfg in config["modules"].items() if cfg.get("enabled") and name not in idle}

    # ---------------------------------------------------------------------------------------------- bodies

    @property
    def body(self):
        """The body the mind is in, or None."""
        return (self.state["where"] or {}).get("body")

    def choose_body(self, config):
        """The body to be in: the one recorded while it is a body, else `[embodiment] start`, else the first."""
        bodies = store.bodies(config)
        for name in (self.body, config["embodiment"]["start"]):
            if name in bodies:
                return name
        return bodies[0] if bodies else None

    def enter(self, body, place=None):
        """Record where the mind is. A place it is to be at is sought once the body offers it."""
        if body != self.body or (place and place != (self.state["where"] or {}).get("place")):
            self.state.update(where={"body": body, "place": place} if body else None)
        place = (self.state["where"] or {}).get("place")
        self.seeking = (place, time.time() + EARLY) if place else None
        self.tell_bodies()

    def tell_bodies(self):
        """Say on `embodied` where the mind is, when that has changed: a body that stands by shows it."""
        body = self.body
        reported = self.places.get(body) or {}
        place = reported.get("here") if body in self.places else (self.state["where"] or {}).get("place")
        data = {"body": body, "place": place}
        listed = reported.get("places") if isinstance(reported.get("places"), list) else []
        called = next((p.get("name") for p in listed if isinstance(p, dict) and p.get("place") == place), None)
        if isinstance(called, str) and called:
            data["name"] = called
        last = self.node.retained.get("embodied")
        if last is None or last.data != data:
            self.node.send("embodied", patchbay.jsonsig(data, time=time.time(), flush=True))

    def here(self):
        """Where the mind is: `pet@mac`, `pet` (a body without a place, or none reported), or None."""
        where = self.state["where"] or {}
        if not where.get("body"):
            return None
        reported = self.places.get(where["body"])
        place = reported.get("here") if reported is not None else where.get("place")
        return f"{where['body']}@{place}" if isinstance(place, str) and place else where["body"]

    def pocketed(self):
        """Is the place where the mind is in the owner's pocket (a phone that is not open)? As its body last reported."""
        where = self.state["where"] or {}
        reported = self.places.get(where.get("body")) if where.get("body") else None
        if not reported or not isinstance(reported.get("places"), list):
            return False
        here = reported.get("here")
        return any(isinstance(p, dict) and p.get("place") == here and p.get("pocket") for p in reported["places"])

    def body_of(self, conn):
        """The name of the body module at the other end of a connection, or None."""
        for name in store.bodies(self.config):
            if conn.url == f"ws://127.0.0.1:{self.config['modules'][name]['port']}":
                return name
        return None

    def body_conn(self):
        mod = self.modules.get(self.body) if self.body else None
        conn = self.conn_of(mod) if mod else None
        return conn if conn is not None and conn.peer_id and not conn.closed else None

    def took_places(self, body, data):
        """A body reports its places: {"here", "places": [{"place", "since", "last_contact"?, "pocket"?, "expires"?}]}."""
        if not isinstance(data, dict) or not isinstance(data.get("places"), list):
            return log.warning("the body %s reported places that are not {here, places}: %.200r", body, data)
        self.places[body] = data
        if body != self.body:
            return
        sought = self.seeking is not None  # while the mind is brought to a place, where it is meanwhile is not recorded
        self.seek()
        here = data.get("here")
        if isinstance(here, str) and here and not sought and here != self.state["where"].get("place"):
            self.state.update(where={"body": body, "place": here})
        self.tell_bodies()

    def took_sent_off(self, body, data):
        """The owner sent the mind away from the place where it was in its body ({"place", "by"}): it is at no place
        there now, and is not brought back to that place after a restart. The mind hears of it as of every move."""
        place = data.get("place") if isinstance(data, dict) else None
        if not isinstance(place, str) or not lettering.LETTER_ID.match(place):
            return log.warning("the body %s sent a send-off that is not {place}: %.200r", body, data)
        self.seeking = None
        self.state.update(where={"body": body, "place": None})
        self.tell_bodies()
        moved = {"from": f"{body}@{place}", "to": self.here(), "by": "owner", "sent_off": True}
        if moved["to"] == moved["from"]:  # the body's `places` has not come yet: it says the same
            moved["to"] = body
        self.tell_embodied(moved)

    def took_refusal(self, data):
        """The body's `error` for a `go` the kernel sent and still waits for: it answers `pb go`, and is not
        passed on as well."""
        request = data.get("request") if isinstance(data, dict) else None
        place = request.get("place") if isinstance(request, dict) else None
        waiting = self.refused.get(place) if isinstance(place, str) else None
        if waiting is None or waiting.done():
            return False
        waiting.set_result(data)
        return True

    def offered(self, body):
        """The places a body has reported, by name."""
        data = self.places.get(body) or {}
        return [p["place"] for p in data.get("places", []) if isinstance(p, dict) and isinstance(p.get("place"), str)]

    def seek(self):
        """Bring the mind to the place it is to be at in its body (the recorded one, after the body started, or the
        one `pb go` asked for), once: when the body offers it and the mind is elsewhere."""
        if self.seeking is None:
            return
        place, until = self.seeking
        data = self.places.get(self.body)
        if time.time() > until:
            self.seeking = None
        elif data is not None and data.get("here") == place:
            self.seeking = None
        elif place in self.offered(self.body):
            self.seeking = None
            conn = self.body_conn()
            if conn is not None and "go" in conn.peer_inputs:
                conn.send("go", patchbay.jsonsig({"place": place}, time=time.time()))

    def tell_embodied(self, data):
        log.info("embodied: %s", json.dumps(data, ensure_ascii=False))
        self.record("embodied", json.dumps(data, ensure_ascii=False), {f"embodied.{k}": v for k, v in data.items() if k in ("from", "to", "by")})
        self.inbox.put("kernel", "embodied", {"type": "application/json", "data": data, "time": time.time()})
        self.wake.set()

    async def came_up(self, mod, seconds=EARLY):
        """Wait until a module is up; False when it does not come up in time or keeps dying."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            conn = self.conn_of(mod)
            if conn is not None and conn.peer_id and conn.subscribed:
                return True
            if mod.early >= FAILING or mod.failing:
                return False
            await asyncio.sleep(0.1)
        return False

    async def arrived(self, body, place, seconds=ARRIVE):
        for _ in range(int(seconds / 0.1)):
            if (self.places.get(body) or {}).get("here") == place:
                return True
            await asyncio.sleep(0.1)
        return False

    async def go(self, to, by):
        """Move to a body, or to a place in the body the mind is in. `to` is `body`, `body@place` or `@place`; None
        asks where the mind is and where it can go."""
        if not to:
            return self.whereabouts()
        async with self.changing:  # a reload or another move may change where the mind is meanwhile
            bodies = store.bodies(self.config)
            name, _, place = str(to).partition("@")
            name = name or self.body
            if name not in bodies:
                known = ", ".join(bodies) or "none"
                return {"error": f"{name!r} is not a body (the bodies: {known})" if name else "you are in no body: say which one"}
            if place and not lettering.LETTER_ID.match(place):
                return {"error": f"{place!r} is not the name of a place"}
            if name == self.body:
                return await self.go_place(place, by)
            return await self.go_body(name, place, by)

    async def go_place(self, place, by):
        """Another place in the same body: the body is asked on its `go`; nothing is restarted."""
        body, before = self.body, self.here()
        if not place:
            return {"ok": True, "here": before, "moved": False}
        conn = self.body_conn()
        if conn is None:
            return {"error": f"the body {body} is not up"}
        if "go" not in conn.peer_inputs:
            return {"error": f"the body {body} has no input `go`: it has no places to go to"}
        if (self.places.get(body) or {}).get("here") == place:
            return {"ok": True, "here": before, "moved": False}
        # The body is asked even for a place it has not reported: its `places` waits until they have stayed the same
        # for a while, and a face that has just come (and called) can be gone to at once. The body says when not.
        self.seeking = None
        refused = self.refused[place] = asyncio.get_running_loop().create_future()
        try:
            if not conn.send("go", patchbay.jsonsig({"place": place}, time=time.time())):
                return {"error": f"the body {body} has not subscribed to `go` yet"}
            arrived = asyncio.ensure_future(self.arrived(body, place))
            await asyncio.wait([arrived, refused], return_when=asyncio.FIRST_COMPLETED)
            arrived.cancel()
        finally:
            self.refused.pop(place, None)
        if refused.done() and not (self.places.get(body) or {}).get("here") == place:
            answer = refused.result()
            known = answer.get("places") if isinstance(answer.get("places"), list) else self.offered(body)
            known = ", ".join(p for p in known if isinstance(p, str)) or "none"
            return {"error": f"{body} has no place {place!r} now (it has: {known})"}
        if not (self.places.get(body) or {}).get("here") == place:
            return {"error": f"{body} was asked to go to {place} and has not reported being there within {ARRIVE}s; {body}/places tells you when it is"}
        self.state.update(where={"body": body, "place": place})
        moved = {"from": before, "to": self.here(), "by": by}
        self.tell_embodied(moved)
        return {"ok": True, "here": self.here(), "moved": True}

    async def go_body(self, name, place, by):
        """Another body: hot-swap. The old body is stopped, the new one started; when the new one does not come up
        within a minute, or keeps dying, it is stopped and the old one started again. A body that stands by is not
        stopped when the mind leaves it, nor started when it comes: it hears on `embodied` where the mind is."""
        old, before, standing = self.body, self.here(), store.standing_by(self.config)
        was = (self.state["where"] or {}).get("place")
        leaving = self.modules.pop(old, None) if old and old not in standing else None
        if leaving is not None:
            await self.stop_module(leaving)
        if old in standing:  # it shows the mind gone at once, before it is anywhere else
            self.enter(name, place or None)
        mod = self.modules.get(name) or self.start_module(name, self.config["modules"][name], self.secrets)
        if not await self.came_up(mod):
            if name not in standing:
                await self.stop_module(self.modules.pop(name))
            failed = "kept dying" if mod.early >= FAILING or mod.failing else f"did not come up within {EARLY}s"
            if old in standing:
                self.enter(old, was)
                self.seek()
            if leaving is not None:
                back = self.start_module(old, leaving.cfg, self.secrets, previous=leaving)
                self.enter(old)
                await self.modules_ready([back])
            moved = {"from": f"{name}@{place}" if place else name, "to": self.here(), "by": "fallback",
                     "error": f"{name} {failed}", "log": f".mindform/logs/{name}.log"}  # fmt: skip
            self.tell_embodied(moved)
            return {"error": f"{name} {failed}; you are back in {self.here() or 'no body'} (see .mindform/logs/{name}.log)"}
        self.enter(name, place or None)
        if name in standing:
            self.hand_letters()  # what came while the mind was elsewhere
        self.seek()
        if place:
            await self.arrived(name, place, ARRIVE)
        moved = {"from": before, "to": self.here(), "by": by}
        self.tell_embodied(moved)
        return {"ok": True, "here": self.here(), "moved": True}

    # -- the letters

    def letters_signal(self):
        return patchbay.jsonsig({"letters": self.letters.shown()}, time=time.time(), flush=True)

    def hand_letters(self, letter=None):
        """Give the body the mind is in the letters, all of them, on its `letters` (retained, so that a body that
        subscribes later has them too). A body without `letters` but with the input `letter` of old (the pet module
        before the kernel kept the letters) is given the new letter alone, with its id."""
        signal = self.node.retained["letters"] = self.letters_signal()
        conn = self.body_conn()
        if conn is None or conn.url in self.closing:
            return False
        if "letters" in conn.peer_inputs:
            return bool(conn.send("letters", signal))
        if letter is not None and "letter" in conn.peer_inputs:
            data = {key: letter[key] for key in ("id", "title", "body")}
            return bool(conn.send("letter", patchbay.jsonsig(data, time=time.time())))
        return False

    def take_letter(self, raw):
        """`pb emit body letter`: the kernel keeps the letter, in a body or not, and hands it on."""
        try:
            letter = self.letters.add(json.loads(raw) if isinstance(raw, str) else raw)
        except ValueError as exc:
            return {"error": f"the letter is not kept: {exc}"}
        handed = self.hand_letters(letter)
        log.info("a letter: %s (%s); %d kept; %s", letter["title"], letter["id"], len(self.letters.items), f"given to {self.body}" if handed else "kept for later")
        return {"ok": True, "type": "application/json", "id": letter["id"], "body": self.body if handed else None}

    def took_read(self, node, signal):
        """A body says the owner opened a letter. The kernel notes it and tells the mind, the first time only.
        Returns False for a read of a letter the kernel does not know, which goes to the mind as it came."""
        data = signal.data
        letter_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(letter_id, str) or self.letters.find(letter_id) is None:
            return False
        letter = self.letters.opened(letter_id, data.get("time"))
        if letter is None:
            return True  # told before
        self.hand_letters()
        told = {"id": letter["id"], "title": letter["title"], "time": letter["read"]}
        self.tell_read(node, told)
        return True

    def tell_read(self, node, told):
        wire = {"type": "application/json", "data": told, "time": time.time()}
        self.inbox.put(node, "read", wire)
        self.record_signal(node, "read", wire)
        self.heard += 1
        self.wake.set()

    def whereabouts(self):
        """Where the mind is, and where it can go: the bodies, and the places of the body it is in."""
        rows = []
        for name in store.bodies(self.config):
            row = {"body": name, "here": name == self.body, "state": "dormant"}
            mod = self.modules.get(name)
            if mod is not None:
                row["state"] = self.running_state(mod)
            if name in self.places:
                row["places"] = self.places[name].get("places")
                row["at"] = self.places[name].get("here")
            rows.append(row)
        return {"here": self.here(), "bodies": rows}
    # ---------------------------------------------------------------------------------------------- reload

    async def reload(self, notice=None):
        """Apply what can be applied without a restart: start, stop and restart the modules whose settings,
        secrets or code have changed, and take the new `[dream]` and `[owner]`. Nothing is applied when the check
        of the launcher fails. The agent's process is not touched."""
        async with self.changing:
            ok, error = await self.run_check()
            if not ok:
                return {"error": f"the check failed, nothing was applied:\n{error}"}
            config, secrets = store.load_config(self.home), store.load_secrets(self.home)
            before, body = self.here(), self.choose_body(config)
            enabled = self.enabled(config, body)
            wanted = {name: fingerprint(self.home, name, cfg, secrets, config["owner"]["timezone"]) for name, cfg in enabled.items()}
            changes = plan({name: mod.fingerprint for name, mod in self.modules.items()}, wanted)
            leaving = [self.modules.pop(name) for name in changes["stop"] + changes["restart"]]
            await asyncio.gather(*(self.stop_module(mod) for mod in leaving))
            previous = {mod.name: mod for mod in leaving}
            applied = [section for section in ("dream", "owner", "embodiment") if config[section] != self.config[section]]
            self.config.update(dream=config["dream"], owner=config["owner"], modules=config["modules"], embodiment=config["embodiment"])
            self.zone = ZoneInfo(self.config["owner"]["timezone"])
            use_zone(self.config["owner"]["timezone"])  # before the modules start: theirs too
            self.enter(body)
            started = [
                self.start_module(name, enabled[name], secrets, previous.get(name))
                for name in changes["start"] + changes["restart"]
            ]
            await self.modules_ready(started)
            self.secrets = secrets
            result = {
                "started": changes["start"],
                "stopped": changes["stop"],
                "restarted": changes["restart"],
                "unchanged": changes["unchanged"],
                "applied": applied,
                "needs_restart": self.needs_restart(config, secrets),
            }
            if self.here() != before:
                result["embodied"] = {"from": before, "to": self.here()}
            log.info("reloaded: %s", json.dumps(result))
            if notice:
                data = {"notice": notice, **result}
                self.inbox.put("kernel", "reload", {"type": "application/json", "data": data, "time": time.time()})
                self.wake.set()
            return result

    async def run_check(self):
        """The check the launcher runs before it starts a kernel, on the code and settings as they are now."""
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(self.home / "kernel" / "main.py"), "--home", str(self.home), "--check",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )  # fmt: skip
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 60)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return False, "the check took longer than 60s"
        return proc.returncode == 0, out.decode(errors="replace").strip()[-1500:]

    def code(self):
        return {folder: digest((self.home / folder).glob("*.py")) for folder in ("kernel", "lib")}

    def needs_restart(self, config, secrets):
        """What has changed since the kernel started and only a restart loads. Secrets that no module lists may be
        the agent's."""
        listed = {secret for cfg in config["modules"].values() for secret in cfg.get("secrets", [])}
        hot = ("modules", "dream", "owner", "embodiment")
        return (
            [f"{folder}/" for folder, sha in self.code().items() if sha != self.booted["code"][folder]]
            + [f"[{section}]" for section in config if section not in hot and config[section] != self.config[section]]
            + [
                f"secret {name}"
                for name in sorted(set(secrets) | set(self.booted["secrets"]))
                if name not in listed and secrets.get(name) != self.booted["secrets"].get(name)
            ]
        )

    # --------------------------------------------------------------------------------------------- control

    async def control(self, reader, writer):
        """The control socket: one JSON request per connection, one JSON reply. `bin/pb` speaks it."""
        try:
            reply = await self.command(json.loads(await reader.readline()))
        except Exception as exc:
            reply = {"error": f"{type(exc).__name__}: {exc}"}
        writer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        try:
            await writer.drain()
        finally:
            writer.close()

    async def command(self, req):
        cmd = req.get("cmd")
        if cmd == "status":
            return {
                **self.state.data,
                "name": self.node.id,
                "busy": self.busy,
                "pending": len(self.inbox.pending()),
                "peers": sorted(conn.peer_id for conn in self.node.conns if conn.peer_id),
                "modules": {name: mod.alive for name, mod in self.modules.items()},
                "here": self.here(),
                "auth": getattr(self.agent, "auth", None),
                "badges": {node: badge for node, (conn, badge) in sorted(self.badges.items()) if not conn.closed},
            }
        if cmd == "modules":
            return {"modules": self.module_states()}
        if cmd == "go":
            by = req.get("by") if req.get("by") in ("mind", "owner") else "mind"
            reply = await self.go(req.get("to"), by)
            if req.get("to"):
                attrs = {"go.to": req.get("to"), "go.by": by, "go.ok": bool(reply.get("ok")), "go.error": reply.get("error")}
                self.record("command", req.get("to"), {"command": "go", **attrs}, "INFO" if reply.get("ok") else "WARN")
            return reply
        if cmd == "reload":
            return await self.reload(req.get("notice"))
        if cmd == "ports":
            return {
                "nodes": [
                    {
                        "node": conn.peer_id,
                        "outputs": [
                            {"id": p.id, "types": p.types, "doc": p.doc} for p in conn.peer_outputs.values()
                        ],
                        "inputs": [
                            {"id": p.id, "types": p.types, "doc": p.doc, "ready": conn.subscribers(p.id) > 0}
                            for p in conn.peer_inputs.values()
                        ],
                    }
                    for conn in self.node.conns
                    if conn.peer_id
                ]
            }
        if cmd == "emit":
            reply = self.emit(req)
            attrs = {"emit.node": req.get("node"), "emit.port": req.get("port"), "emit.type": reply.get("type") or req.get("type")}
            attrs.update({"emit.ok": bool(reply.get("ok")), "emit.error": reply.get("error")})
            self.record("emit", req.get("data", ""), attrs, "INFO" if reply.get("ok") else "WARN")
            return reply
        if cmd == "say":
            return self.say(req.get("text"))
        if cmd in ("dream", "restart"):
            self.record("command", req.get("reason") or "", {"command": cmd})
        if cmd == "dream":
            self.dream_request = req.get("reason") or "requested"
            self.wake.set()
            return {"ok": True}
        if cmd == "restart":
            if req.get("module"):
                return await self.restart_module(req["module"])
            if self.busy:
                self.restart_requested = True
            else:
                self.exit_code = RESTART
            self.wake.set()
            return {"ok": True}
        return {"error": f"unknown command {cmd!r}"}

    def say(self, words):
        """Say something (`pb say`): it goes out on `say`, to the console and the body the mind is in. What the agent
        writes is its own thinking, and nobody hears it; a turn may say nothing, or several things. Nothing is said
        in a dream. The reply names the nodes that heard it."""
        if not isinstance(words, str) or not words.strip():
            return {"error": "there is nothing to say"}
        if self.special == "dream":
            return {"error": "you are dreaming: nobody hears what is said in a dream; say it when you are awake"}
        words = words.strip()
        heard = sorted(conn.peer_id for conn in self.node.conns if conn.peer_id and conn.subscribers("say") and conn.url not in self.closing)
        self.node.send("say", patchbay.text(words))
        self.record("said", words, {"said.heard": heard})
        if self.turn is not None:
            self.turn["said"].append(words)
        return {"ok": True, "heard": heard}

    def emit(self, req):
        """Send a signal on the output that mirrors an input of a connected node. The node `body` is the body the
        mind is in. A letter to a body is the kernel's to keep, whether the mind is in a body or not; the letters
        a body is given are the kernel's to send."""
        name, bodies = req.get("node"), store.bodies(self.config)
        if name == BODY or name in bodies:
            if req.get("port") == "letter":
                return self.take_letter(req.get("data", ""))
            if req.get("port") == "letters":
                return {"error": "the kernel gives a body the letters; send one with `letter`"}
        if name == BODY:
            conn = self.body_conn()
            if self.body is None:
                return {"error": "you are in no body, so `body` stands for nothing (only a letter is kept, for the next body)"}
            if conn is None:
                return {"error": f"you are in {self.body}, which is not up"}
            req = {**req, "node": conn.peer_id}
        elif name in bodies and name != self.body:
            return {"error": f"{name} is a body you are not in (you are in {self.here() or 'no body'}); `pb go {name}` to go there"}
        conn = self.node.peer(req.get("node"))
        if conn is None:
            return {"error": f"no node {req.get('node')!r} is connected"}
        if conn.url in self.closing:
            return {"error": f"the node {conn.peer_id} is a module that is being stopped"}
        port = conn.peer_inputs.get(req.get("port"))
        if port is None or port.id not in conn.outputs:
            return {"error": f"the node {conn.peer_id} has no input {req.get('port')!r}"}
        data, kind = req.get("data", ""), req.get("type")
        if not kind:
            concrete = [t for t in port.types if patchbay.parse_type(t)]
            if concrete:
                kind = concrete[0]
            else:
                try:
                    json.loads(data)
                    kind = "application/json"
                except ValueError:
                    kind = "text/plain"
        media = patchbay.parse_type(kind)
        if media is None or not any(patchbay.matches(pattern, kind) for pattern in port.types):
            return {"error": f"the input {port.id} accepts {port.types}, not {kind!r}"}
        if media[:2] == ("application", "json") or media[1].endswith("+json"):
            data = json.loads(data)
        elif media[0] != "text":
            data = __import__("base64").b64decode(data)
        if not conn.send(port.id, Signal(kind, data, time=time.time())):
            return {"error": f"the node {conn.peer_id} has not subscribed to {port.id} yet"}
        return {"ok": True, "type": kind}

    # ----------------------------------------------------------------------------------------------- turns

    @property
    def busy(self):
        return bool(self.sent)

    def written(self):
        """The pending signals written to the agent, in a turn not yet settled."""
        return {path for message in self.sent.values() for path in message["paths"]}

    def now(self):
        return datetime.now(self.zone)

    def session(self):
        """The one session. A new one gets a new ID and a snapshot of the identity layer."""
        session = self.state["session"]
        if session is None:
            session = {"id": str(uuid.uuid4()), "started": self.now().isoformat(), "turns": 0, "context_tokens": 0, "awake_seconds": 0}
            self.awake_unsaved = 0.0
            self.state.update(session=session)
        system = self.runtime / "session" / f"{session['id']}.md"
        if not system.exists():
            system.parent.mkdir(parents=True, exist_ok=True)
            for old in system.parent.glob("*.md"):
                old.unlink()
            system.write_text(prompt.system(self.home, self.facts()))
        return session, system

    def facts(self, **more):
        """The facts about the environment that the templates may name, beside the settings."""

        def ago(iso):
            return prompt.span(time.time() - datetime.fromisoformat(iso).timestamp() if iso else None)

        session = self.state["session"] or {}
        return {
            **self.config,
            "now": f"{self.now():%Y-%m-%d %H:%M %a}",
            "session": {"turn": session.get("turns", 0) + 1},
            "since": {
                "turn": ago(self.state["last_turn"]),
                "dream": ago(self.state["last_dream"]),
                "birth": ago(self.state.data.get("born_at")),
            },
            "dreams": self.state["dreams"],
            "context": {
                "used": f"{session.get('context_tokens', 0) // 1000}k",
                "limit": f"{limit // 1000}k" if (limit := self.config["dream"].get("context_tokens")) else "不设限",
            },
            "nodes": sorted(conn.peer_id for conn in self.node.conns if conn.peer_id),
            "where": (f"在 {here}" + ("（揣着）" if self.pocketed() else "")) if (here := self.here()) else "不在任何身体里",
            "badges": self.badge_line(),
            "asked": "",  # the template `asked`, when someone talks to the mind in the signals of this message
            **more,
        }

    async def write(self, text, paths=(), kind="awake"):
        """Give the agent a message. It reads it at once when it is idle; when it is at work, after the tool call
        in progress or at the end of its answer."""
        if not self.agent.alive:
            session, system = self.session()
            await self.agent.start(session["id"], session["turns"] > 0, system, self.on_agent)
        if not self.sent:
            if self.turn is None:  # not a turn the agent began by itself
                self.turn = {"started": time.time(), "prompts": [], "wrote": [], "said": [], "context": 0}
            self.last_event = time.monotonic()
            self.set_status({"dream": "dreaming", "birth": "birth"}.get(kind, "awake"))
        tag = self.agent.send(text)
        self.sent[tag] = {"paths": list(paths), "text": text, "read": False}
        self.record("prompt", text, {"prompt.kind": kind, "prompt.tag": tag, "prompt.signals": len(paths)})

    def on_agent(self, event, data):
        """What the agent's process reports. It catches everything: an exception here would end the reading of the
        agent's output, and the kernel would hear nothing more of it."""
        try:
            self.handle(event, data)
        except Exception:
            log.exception("the kernel could not handle the agent's %s", event)
        self.wake.set()

    def handle(self, event, data):
        self.last_event = time.monotonic()
        if self.turn is None and event in ("text", "context", "result"):
            # a turn nobody wrote for: the agent went on by itself, e.g. when a helper it left in the background
            # finished. It is a turn like any other.
            self.turn = {"started": time.time(), "prompts": [], "wrote": [], "said": [], "context": 0}
            self.set_status("awake")
        if event == "block":
            self.record_block(data)
        elif event == "read":
            if data in self.sent:
                self.sent[data]["read"] = True
                self.turn["prompts"].append(self.sent[data]["text"])
        elif event == "text":
            if self.turn is not None:  # the agent's own thinking, kept in the record; it says only what it says with `pb say`
                self.turn["wrote"].append(data)
        elif event == "context":
            if self.turn is not None:
                self.turn["context"] = data
        elif event == "rate_limit":
            self.state.update(rate_limit=data)
            self.record("limits", data)
            self.node.send("agent", patchbay.jsonsig({"event": "limits", "limits": data}, time=time.time()))
        elif event == "result":
            self.settle(data["ok"], data["error"], data)
        elif event == "exit":
            attrs = {"agent.exit_code": data["code"], "agent.expected": data["expected"]}
            self.record("agent_exit", data["error"], attrs, "INFO" if data["expected"] else "ERROR")
            if self.sent and not data["expected"]:
                self.settle(False, data["error"] or f"the agent exited with status {data['code']}")

    def settle(self, ok, error="", report=None):
        """A turn has ended. If it succeeded, the messages it read are done with. If it failed, everything written
        is pending again, and `step` starts the process afresh."""
        turn, session, kind = self.turn, self.state["session"], self.special or "awake"
        number = session["turns"] + 1 if session else None
        report = report or {}
        total, before = report.get("total_cost_usd") or 0.0, (session or {}).get("cost_usd", 0.0)
        cost = round(total - before if total >= before else total, 6)  # the agent reports the cost of the session so far
        if session:
            session = {**session, "cost_usd": total or before}
            self.state.update(session=session)
        if ok:
            for tag in [tag for tag, message in self.sent.items() if message["read"]]:
                self.inbox.ack([(path, None) for path in self.sent.pop(tag)["paths"]])
            session = {**session, "turns": session["turns"] + 1}
            session["context_tokens"] = turn["context"] or session["context_tokens"]
            self.state.update(session=session, last_turn=self.now().isoformat())
            (self.runtime / "healthy").touch()
        else:
            self.last_failure = error
            # what the agent read in the turn that failed is written again; it is marked, since the agent may have
            # done what it asked already (a failed turn's work is not undone, and a resumed session remembers it)
            for message in self.sent.values():
                if message["read"]:
                    for path in message["paths"]:
                        self.inbox.mark_shown(path)
            self.sent.clear()
            if session and session["turns"] == 0:
                self.state.update(session=None)  # a session that never completed a turn cannot be resumed
        record = {
            "time": self.now().isoformat(timespec="seconds"),
            "kind": kind,
            "ok": ok,
            "seconds": round(time.time() - turn["started"], 1),
            "context_tokens": turn["context"],
            "cost_usd": cost,
            "tokens": report.get("tokens") or {},
            "error": error,
            "prompts": turn["prompts"],
            "wrote": turn["wrote"],  # what the agent wrote: its own thinking, heard by nobody
            "said": turn["said"],  # what it said with `pb say`
        }
        told = {k: record[k] for k in ("kind", "ok", "seconds", "context_tokens", "cost_usd", "tokens")}
        attrs = {f"turn.{k}": v for k, v in told.items() if k != "tokens"}
        attrs.update({f"turn.tokens.{k}": v for k, v in record["tokens"].items()})
        attrs.update({"turn.number": number, "turn.error": error or None, "turn.models": report.get("models") or None})
        attrs.update({"turn.prompts": len(turn["prompts"]), "turn.wrote": len(turn["wrote"]), "turn.said": len(turn["said"])})
        if session:
            attrs["session.id"] = session["id"]
        self.record("turn", "\n\n".join(turn["wrote"]), attrs, "INFO" if ok else "ERROR")
        if not ok:
            self.record("failure", error, {"failure.kind": "turn", "turn.number": number}, "ERROR")
        billing = getattr(self.agent, "billing", None)  # what the resource module accounts the turn against
        self.node.send("agent", patchbay.jsonsig({"event": "turn", **told, "models": report.get("models") or [], "billing": billing}, time=time.time()))
        with open(self.runtime / "logs" / "turns.jsonl", "a") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
        log.info("%s turn: %s in %.0fs, context %d", kind, "ok" if ok else error, record["seconds"], turn["context"])
        self.ended.append((kind, ok))
        self.rested_at = time.monotonic()
        if self.sent:  # written during the agent's last answer: it goes straight on with it
            self.turn = {"started": time.time(), "prompts": [], "wrote": [], "said": [], "context": 0}
        else:
            self.turn = None
            self.set_status("idle")

    async def begin(self, kind, **facts):
        """Start the turn of a birth or of a dream. Until it ends, nothing else is written to the agent."""
        facts = self.facts(**facts)
        self.special = kind
        self.record(kind, facts.get("reason", ""), {"special.kind": kind, "special.phase": "begin"})
        await self.write(prompt.render("turn", facts) + "\n" + prompt.render(kind, facts), kind=kind)

    async def follow_up(self, kind, ok):
        """What a turn that has ended asks of the kernel."""
        if ok:
            self.failures, self.failing_since = 0, None
            self.nudged.clear()
            if self.trouble:
                self.recovered()
        else:
            self.failures += 1
            self.failing_since = self.failing_since or time.time()
            reset = limit_reset(self.last_failure, self.state.data.get("rate_limit"), time.time(), self.zone)
            if reset is not None:
                self.rest(reset + REST_MARGIN)
            else:
                if self.failures >= TROUBLE or self.trouble:
                    self.unwell()
                delay = min(self.config["agent"]["retry_seconds"] * 2 ** (self.failures - 1), 600)
                log.warning("a turn failed (%d in a row); trying again in %ds", self.failures, delay)
                self.retry_at, self.failed_at = time.monotonic() + delay, time.time()
                asyncio.get_running_loop().call_later(delay, self.wake.set)
            await self.agent.stop()
        if kind != self.special:
            return
        self.special = None
        if not ok:
            if kind == "dream":
                self.dream_retry_at = time.monotonic() + 600
            return
        await self.agent.stop()  # the session is over
        if kind == "birth":
            self.commit(f"birth: {self.config['mind']['name']}")
            self.awake_unsaved = 0.0
            self.state.update(born=True, born_at=self.now().isoformat(), session=None)
        else:
            self.commit(f"dream: {self.now():%Y-%m-%d %H:%M}")
            self.night_missed, self.awake_unsaved = False, 0.0
            self.state.update(session=None, last_dream=self.now().isoformat(), dreams=self.state["dreams"] + 1, night_missed=False)

    @staticmethod
    def trouble_kind(error):
        """What a failed turn's error says of the cause: auth, limit, network, or other."""
        return next((kind for kind, pattern in TROUBLES if pattern.search(error or "")), "other")

    def rest(self, until):
        """The subscription's limit is reached, and it is known when it resets: the kernel tries again only then
        (`until`, wall clock, a margin past the reset). Retrying sooner would fail again, so a person who speaks
        meanwhile waits too; heartbeats and mail wait in the inbox, and no dream begins. The mind is unwell at once,
        resting until then, and hears of it (`kernel/trouble`) with what waited."""
        self.resting_until, self.retry_at, self.failed_at = until, 0.0, time.time()
        log.warning("the usage limit is reached; resting until %s", datetime.fromtimestamp(until, self.zone).isoformat(timespec="seconds"))
        self.unwell(resting_until=until)
        asyncio.get_running_loop().call_later(max(until - time.time(), 0), self.wake.set)

    def unwell(self, resting_until=None):
        """Turns keep failing: the mind cannot think. Its state says so (`unwell`, with `trouble`), for the faces
        and `mindform status`; it hears of it when it can think again. Resting for a limit: until when."""
        error = (self.last_failure or "")[:300]
        when = lambda t: datetime.fromtimestamp(t, self.zone).isoformat(timespec="seconds")  # noqa: E731
        since = (self.trouble or {}).get("since") or when(self.failing_since or time.time())
        trouble = {"kind": "limit" if resting_until else self.trouble_kind(error), "since": since, "failures": self.failures, "error": error}
        if resting_until:
            trouble["resting_until"] = when(resting_until)
        if self.trouble is None:
            log.error("the mind cannot think: %d turns failed in a row (%s): %s", self.failures, trouble["kind"], error)
            self.record("trouble", error, {"trouble.kind": trouble["kind"], "trouble.failures": self.failures}, "ERROR")
        self.trouble = trouble
        self.set_status("idle")

    def tell_trouble(self):
        """Before the kernel tries again while the mind is unwell: what it could not do, and since when. It is a
        state (`flush`), read with the signals that waited; when that turn succeeds, the mind has heard of it."""
        trouble = self.trouble
        since = datetime.fromisoformat(trouble["since"]).timestamp()
        waited = sum(1 for _, item in self.inbox.pending() if not item.get("flush"))
        data = {**trouble, "until": self.now().isoformat(timespec="seconds"), "minutes": round((time.time() - since) / 60), "waited": waited}
        self.inbox.put("kernel", "trouble", {"type": "application/json", "data": data, "time": time.time(), "flush": True})

    def recovered(self):
        trouble, self.trouble = self.trouble, None
        log.info("the mind can think again, after %s (%s)", trouble.get("since"), trouble.get("kind"))
        self.record("recovered", json.dumps(trouble, ensure_ascii=False), {"trouble.kind": trouble.get("kind")})
        if self.busy:
            self.state.update(trouble=None)
        else:
            self.set_status("idle")

    async def step(self):
        """Do what can be done now. Runs whenever something has changed."""
        while self.ended:
            await self.follow_up(*self.ended.pop(0))
        if self.special or self.exit_code is not None:
            return
        if self.resting_until is not None:
            if time.time() < self.resting_until:
                return  # the limit is reached: nothing can be answered before it resets, not even a person
            self.resting_until = None
            log.info("the limit has reset: trying again")
        if time.monotonic() < self.retry_at:
            # turns are failing and the kernel waits before it tries again; a person who has spoken since the last
            # failure is worth one try at once (the network may be back)
            nudge = self.person_waiting(since=self.failed_at)
            if nudge is None:
                return
            self.nudged.add(nudge)
            log.info("a person spoke while the kernel waited to try again: trying at once")
        if not self.busy:
            if self.restart_requested:
                self.exit_code = RESTART
                return
            if not self.state["born"]:
                return await self.begin("birth")
            if reason := self.dream_due():
                self.dream_request = None
                return await self.begin("dream", reason=reason)
        written = self.written()
        waiting = [
            path
            for path, item in self.inbox.pending()
            if path not in written and (item["node"], item["output"]) != ("kernel", "trouble") and not item.get("quiet")
        ]
        if self.trouble and not self.busy and waiting:
            self.tell_trouble()
        batch = [
            (path, item)
            for path, item in self.inbox.pending()
            if path not in written and not (self.busy and item.get("flush"))  # a state waits until the agent is idle
        ]
        if all(item.get("quiet") for _, item in batch):
            batch = []  # quiet signals alone start no turn: they wait for the next one
        if batch:
            facts = self.facts()
            # someone talks to the mind: the template `asked` reminds it that only `pb say` answers
            if any(self.from_a_person(item, words=True) for _, item in batch) and (prompt.PROMPTS / "asked.md").exists():
                facts["asked"] = prompt.render("asked", facts).strip()
            parts = [prompt.render("turn", facts)]
            for _, item in batch:
                when = datetime.fromtimestamp(item.get("time") or item["received"], self.zone)
                parts.append(prompt.signal(self.home, item, facts, when))
            await self.write("\n".join(parts), [path for path, _ in batch])

    def from_a_person(self, item, words=False):
        """Is a pending signal someone turning to the mind directly: the console, or the owner at the body it is in
        (what he types, a touch, a call)? With `words`, only someone talking to it: what is typed, not a touch or a
        call, which want no answer in words. States (`flush`) are not."""
        if item.get("flush"):
            return False
        if item["node"] == "console":
            return True
        conn = self.body_conn()
        bodies = set(store.bodies(self.config)) | ({conn.peer_id} if conn is not None else set())
        return item["node"] in bodies and item["output"] in (("text",) if words else ("text", "touch", "call"))

    def person_waiting(self, since=None):
        """The path of a pending signal from a person (`from_a_person`), or None. With `since`, only one received
        after that time that has not cut a wait short before."""
        for path, item in self.inbox.pending():
            if since is not None and (item.get("received", 0) <= since or path in self.nudged):
                continue
            if self.from_a_person(item):
                return path
        return None

    # ---------------------------------------------------------------------------------------------- dreams

    def dream_due(self):
        """The reason to dream now, or None."""
        session = self.state["session"]
        if not session or not session["turns"]:
            self.dream_request = None  # nothing has happened that a dream could be about
            return None
        if self.dream_request:
            return self.dream_request
        if self.person_waiting():
            return None  # someone is talking to the mind: they are answered first, the dream comes at the next rest
        if time.monotonic() < self.dream_retry_at:
            return None
        cfg = self.config["dream"]
        if cfg.get("context_tokens") and session["context_tokens"] >= cfg["context_tokens"]:
            return "the context is nearly full"
        # the time the kernel ran in this session: a sleep of the host and a kernel that was down are not time awake
        awake = self.awake()
        if awake >= cfg["max_awake_hours"] * 3600:
            return "awake for a long time"
        if awake < cfg["min_awake_hours"] * 3600:
            return None
        now = time.monotonic()
        since = lambda at: now - at if at is not None else float("inf")  # noqa: E731
        # not over the owner: no console, nobody has spoken to the mind lately, and the host has not just woken
        # (the lid was opened: someone is there)
        alone = self.node.peer("console") is None and since(self.person_at) >= QUIET and since(self.resumed_at) >= SETTLED
        if alone and store.in_window(cfg["window"], self.now()):
            return "it is night for the owner"
        # a laptop that slept through the night: the first long rest of the day, rather than wait for max_awake
        if self.night_missed and alone and since(self.rested_at) >= SETTLED and since(self.person_at) >= SETTLED:
            return "the night passed while the host slept"
        return None

    def awake(self):
        """Seconds the kernel has run in this session. A session of before they were counted counts from its start."""
        session = self.state["session"] or {}
        if "awake_seconds" not in session:
            started = session.get("started")
            return time.time() - datetime.fromisoformat(started).timestamp() if started else 0.0
        return session["awake_seconds"] + self.awake_unsaved

    def lived(self, seconds):
        """The kernel ran for `seconds` in the session: counted, and written to the state about once a minute."""
        session = self.state["session"]
        if not session:
            self.awake_unsaved = 0.0
            return
        self.awake_unsaved += seconds
        if self.awake_unsaved >= 60 or "awake_seconds" not in session:
            awake = self.awake()
            self.awake_unsaved = 0.0
            self.state.update(session={**self.state["session"], "awake_seconds": round(awake, 1)})

    def commit(self, message):
        """Commit whatever the agent left uncommitted. The git history is the log of the life."""
        try:
            subprocess.run(["git", "add", "-A"], cwd=self.home, check=True, capture_output=True)
            dirty = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=self.home).returncode != 0
            if dirty:
                subprocess.run(["git", "commit", "-q", "-m", message], cwd=self.home, check=True, capture_output=True)
                head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.home, capture_output=True, text=True).stdout.strip()
                stat = subprocess.run(["git", "show", "--stat", "--format=", "HEAD"], cwd=self.home, capture_output=True, text=True).stdout
                self.record("commit", f"{message}\n\n{stat}", {"commit.sha": head, "commit.message": message})
        except (OSError, subprocess.CalledProcessError) as exc:
            log.error("git commit failed: %s", getattr(exc, "stderr", exc))
            self.record("failure", f"git commit failed: {getattr(exc, 'stderr', exc)}", {"failure.kind": "commit"}, "ERROR")

    # ------------------------------------------------------------------------------------------------ life

    def boot_signal(self):
        """Tell the mind that its kernel has started, with whatever the launcher left to say."""
        notices = []
        for path in sorted((self.runtime / "notices").glob("*.md")):
            notices.append(path.read_text().strip())
            path.unlink()
        if self.state.restored:
            notices.append(self.state.restored)
        data = {"event": "the kernel started", "notices": notices}
        if self.down is not None:
            data["down"] = self.down
        wire = {"type": "application/json", "data": data, "flush": True}
        self.inbox.put("kernel", "boot", wire)
        self.record_signal("kernel", "boot", wire)

    async def live(self):
        self.wake.set()
        while self.exit_code is None:
            await self.wake.wait()
            self.wake.clear()
            try:
                await self.step()
            except (OSError, RuntimeError) as exc:  # the agent's process could not be started or written to
                log.error("the agent is not reachable: %s", exc)
                self.record("failure", f"the agent is not reachable: {type(exc).__name__}: {exc}", {"failure.kind": "agent"}, "ERROR")
                if self.sent or self.special:
                    self.turn = self.turn or {"started": time.time(), "prompts": [], "wrote": [], "said": [], "context": 0}
                    self.settle(False, f"{type(exc).__name__}: {exc}")
                else:
                    self.ended.append(("awake", False))
                self.wake.set()

    def downtime(self):
        """How long the kernel was down before this start, from the last pulse of the one before (`alive`): a span
        like that of `kernel/slept`, or None for a short restart or a first start."""
        try:
            last = (self.runtime / "alive").stat().st_mtime
        except OSError:
            return None
        return self.span(last, time.time()) if time.time() - last > SLEPT else None

    def span(self, began, ended):
        when = lambda t: datetime.fromtimestamp(t, self.zone).isoformat(timespec="seconds")  # noqa: E731
        return {"from": when(began), "to": when(ended), "minutes": round((ended - began) / 60)}

    def tell_slept(self, began, ended):
        """The host slept (or the kernel was stopped) from `began` to `ended`, wall-clock seconds. The mind is told
        with its next turn: a state (`flush`) that does not start a turn by itself. Sleeps it has not been told of
        yet are taken together."""
        data, times = self.span(began, ended), 1
        for path, item in self.inbox.pending():
            if (item["node"], item["output"]) == ("kernel", "slept") and isinstance(item.get("data"), dict):
                before = item["data"]
                data["from"] = min(before.get("from", data["from"]), data["from"])
                data["minutes"] += before.get("minutes", 0)
                times += before.get("times", 1)
        if times > 1:
            data["times"] = times
        log.info("the host slept: %s", json.dumps(data))
        self.record("slept", json.dumps(data), {"slept.minutes": data["minutes"]})
        wire = {"type": "application/json", "data": data, "time": ended, "flush": True}
        self.inbox.put("kernel", "slept", wire)
        self.record_signal("kernel", "slept", wire)
        if self.failures:  # the turns that failed before the sleep say little about the network after it
            self.failures, self.retry_at = 0, 0.0
            self.wake.set()

    def missed_night(self, began, ended):
        """The host slept, or the kernel was down, from `began` to `ended`: if that covered part of the owner's night
        (`[dream] window`), the dream the mind would have had then is had at the first long rest of the day."""
        start, end = store.parse_window(self.config["dream"]["window"])
        began_at, ended_at = (datetime.fromtimestamp(t, self.zone) for t in (began, ended))
        day = began_at.replace(hour=0, minute=0, second=0, microsecond=0)
        while day <= ended_at:
            opens = day + timedelta(minutes=start)
            closes = day + timedelta(minutes=end if end > start else end + 1440)
            for night in ((opens - timedelta(days=1), closes - timedelta(days=1)), (opens, closes)):
                if night[0] < ended_at and night[1] > began_at and not self.night_missed:
                    self.night_missed = True
                    self.state.update(night_missed=True)
                    log.info("the host slept through the owner's night: the dream comes at the first long rest")
            day += timedelta(days=1)

    def took_pulse(self, wall, mono, last_wall, last_mono):
        """One pulse. A pulse that comes much later than PULSE after the last one means the kernel did not run in
        between: the host slept (the wall clock jumped, the monotonic clock stood still or jumped with it) or the
        process was stopped. Then the mind is told, and a turn in progress is given time afresh: its silence was the
        sleep's. Otherwise a turn whose agent has been silent for too long is given up."""
        gap = max(wall - last_wall, mono - last_mono) - PULSE
        if gap > SLEPT:
            self.tell_slept(wall - gap, wall)
            self.resumed_at = mono
            self.missed_night(wall - gap, wall)
            if self.sent:
                self.last_event = mono
        self.lived(min(max(mono - last_mono, 0), PULSE) if gap > SLEPT else max(mono - last_mono, 0))
        if self.resting_until is not None and wall >= self.resting_until:
            self.wake.set()  # the limit has reset (also after a sleep of the host, which the loop's timer does not count)
        if self.sent and mono - self.last_event > self.config["agent"]["turn_timeout_minutes"] * 60:
            self.settle(False, "the agent was silent for too long")
            self.wake.set()

    async def pulse(self):
        """Show that the kernel is alive (`alive`), notice when the host slept, and give up on an agent that has
        been silent for too long."""
        wall, mono = time.time(), time.monotonic()
        while True:
            (self.runtime / "alive").touch()
            now_wall, now_mono = time.time(), time.monotonic()
            self.took_pulse(now_wall, now_mono, wall, mono)
            wall, mono = now_wall, now_mono
            await asyncio.sleep(PULSE)

    def stop(self):
        self.exit_code = 0 if self.exit_code is None else self.exit_code
        self.wake.set()

    async def run(self):
        use_zone(self.config["owner"]["timezone"])
        for name in ("logs", "notices", "modules"):
            (self.runtime / name).mkdir(parents=True, exist_ok=True)
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, self.stop)
        host, _, port = self.config["patchbay"]["listen"].rpartition(":")
        await self.node.listen(host, int(port))
        socket_path = self.runtime / "kernel.sock"
        socket_path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self.control, path=str(socket_path))
        self.down = self.downtime()  # before the first pulse touches `alive`
        if self.down is not None:
            self.missed_night(datetime.fromisoformat(self.down["from"]).timestamp(), datetime.fromisoformat(self.down["to"]).timestamp())
        self.tasks.append(asyncio.create_task(self.pulse()))
        self.enter(self.choose_body(self.config))
        for name, letter in self.letters.untold:  # opened while a body module kept the letters, and never told
            self.tell_read(name, {"id": letter["id"], "title": letter["title"], "time": letter["read"]})
        for name, cfg in self.enabled(self.config, self.body).items():
            self.start_module(name, cfg, self.secrets)
        for url in self.config["patchbay"]["peers"]:
            self.node.dial(url)
        await self.modules_ready()
        modules = sorted(name for name, cfg in self.config["modules"].items() if cfg.get("enabled"))
        peers = sorted(conn.peer_id for conn in self.node.conns if conn.peer_id)
        self.record("boot", json.dumps({"pid": os.getpid(), "modules": modules, "peers": peers}), {"boot.peers": peers or None})
        self.boot_signal()
        self.set_status("idle")
        log.info("kernel of %s is up, Patchbay on %s:%s", self.node.id, host, port)
        try:
            await self.live()
        finally:
            await self.agent.stop()
            async with self.changing:
                await asyncio.gather(*(self.stop_module(mod) for mod in self.modules.values()))
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.node.close()
            server.close()
            socket_path.unlink(missing_ok=True)
            self.record("stop", "", {"exit_code": self.exit_code or 0})
            if self.telemetry is not None:
                await asyncio.to_thread(self.telemetry.close, 5)
        return self.exit_code or 0


def check(home):
    """Can this kernel start? Loads the settings and compiles the code of the kernel and the enabled modules."""
    home = Path(home)
    config = store.load_config(home)
    if not patchbay._ID.match(config["mind"]["name"]):
        raise ValueError("mind.name must be 1 to 64 characters of A-Z a-z 0-9 _ -")
    if config["agent"]["substrate"] not in agents.SUBSTRATES:
        raise ValueError(f"unknown agent substrate {config['agent']['substrate']!r}")
    for name in ("system", "turn", "signal", "birth", "dream"):
        if not (prompt.PROMPTS / f"{name}.md").exists():
            raise FileNotFoundError(f"kernel/prompts/{name}.md")
    listen = int(config["patchbay"]["listen"].rpartition(":")[2])
    ports = {}
    for name, cfg in config["modules"].items():
        if cfg.get("enabled"):
            port = int(cfg["port"])
            if port == listen:
                raise ValueError(f"modules.{name}.port {port} is the port of patchbay.listen")
            if port in ports:
                raise ValueError(f"modules.{name}.port {port} is also the port of modules.{ports[port]}")
            ports[port] = name
            script = module_code(home, name, cfg)
            if script is not None and (not cfg.get("command") or script.exists()):
                compile(script.read_text(), str(script), "exec")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(KERNEL.parent))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        check(args.home)
        return 0
    logs = Path(args.home) / ".mindform" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(logs / "kernel.log")],
    )
    mind = None
    try:
        mind = Mind(args.home)
    except store.StateBroken as exc:
        log.error("the kernel does not start: %s", exc)
        return UNREADABLE
    except Exception:
        log.exception("the kernel died")
        return 1
    try:
        if mind.telemetry is not None:
            logging.getLogger().addHandler(otlp.Handler(mind.telemetry, "mindform.log"))
        return asyncio.run(mind.run())
    except Exception:
        log.exception("the kernel died")
        if mind is not None and mind.telemetry is not None:
            mind.telemetry.close(5)
        return 1


if __name__ == "__main__":
    sys.exit(main())
