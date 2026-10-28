"""The plot protocol: constants, signed actions and their verification, sessions and agent certificates
([X-7], [X-20]; design M7 6.1, 6.3).

Content-bearing actions (enter, leave, say, use, play, build) are signed by the actor
(`sign(key, "action", action without sig)`), bound to one plot, a time (`ts`, integer milliseconds) and a nonce. The
plot server checks each one before acting on it and relays it with its signature; every receiver checks it again
(`verify_relayed`) with its own replay memory, so a plot server can drop an action but never forge or replay one
([X-20]). Movement, looking and emotes travel over the authenticated session without signatures.

A session is authenticated by the client's signature over the server's nonce, the endpoint the client dialed and
the client's world, so a session cannot be relayed to another server or another world. A mind's key carries an
agent certificate signed by its operator ([X-7]).
"""

from __future__ import annotations

import re
import secrets
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from mindform import canon
from mindform.canon import CanonError, ScopedSigner
from mindform.xirang import music
from mindform.xirang.geometry import is_plot
from mindform.xirang.records import int_in, valid_key, valid_sig

__all__ = [
    "ACTION_TYPES",
    "EXPRESSIONS",
    "GESTURES",
    "STATUSES",
    "TONES",
    "Nonces",
    "Presence",
    "check_action",
    "check_cert",
    "issue_cert",
    "make_action",
    "sign_action",
    "speech_duration_ms",
    "verify_relayed",
]

PROTOCOL_VERSION = 1
SERVER_NAME = "mindform-plot/1"
PATH = "/xirang"  # the WebSocket path of a plot server
ASSETS_PATH = "/xirang/assets"  # GET <ASSETS_PATH>/<package>/<path>

EXPRESSIONS = ("neutral", "happy", "sad", "angry", "surprised", "relaxed")
GESTURES = ("none", "wave", "nod", "shake_head", "think", "bow", "cheer", "clap", "stretch", "dance", "shy", "laugh")
STATUSES = ("idle", "thinking", "speaking", "sleeping", "working")

MAX_FRAME = 8 * 1024 * 1024
MAX_RID = 32
TS_WINDOW_S = 300  # |ts - now| of an action, and how long its nonce is remembered
NONCES_PER_KEY = 4096
NONCES_TOTAL = 65536
MAX_TEXT = 2000
MAX_TO = 16
MAX_NOTES = 2000
MAX_TITLE = 80
MAX_OPS = 256
MAX_BUILD_BYTES = 512 * 1024  # canonical size of a build's ops
MAX_ACTION_BYTES = 16 * 1024  # canonical size of any other action
MIN_DURATION_MS = 500
FLOOR_GAP_S = 0.4  # the pause a plot server keeps after a line or performance: its floor is its length plus this
MAX_VISITOR_LINE_MS = 60_000  # a visitor's line holds its area's floor at most this long (others: max_duration_ms)
MAX_NAME = 40
MAX_CERT_DAYS = 366
NONCE_RE = re.compile(r"^[0-9a-f]{16}\Z")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
AVATAR_RE = re.compile(r"^[a-z0-9]+/[a-z0-9_]{1,40}\Z")

ACTION_TYPES = ("enter", "leave", "say", "use", "play", "build")
COMMON = ("type", "plot", "key", "ts", "nonce", "sig")
ACTION_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {  # (required, optional) beyond COMMON
    "enter": ((), ("at", "window")),
    "leave": ((), ()),
    "say": (("text", "duration_ms"), ("to", "tone")),
    "use": (("element", "use", "args"), ()),
    "play": (("element", "notes", "bpm", "title"), ()),
    "build": (("ops",), ()),
}
OPS = (
    "place",
    "blueprint",
    "move",
    "params",
    "remove",
    "kind",
    "enable",
    "area",
    "floor",
    "zone",
    "asset",
    "unasset",
    "grant",
    "revoke",
    "ban",
    "unban",
)
# relayed message type -> the action type it carries
RELAYED = {"joined": "enter", "left": "leave", "said": "say", "used": "use", "played": "play", "built": "build"}

ERRORS = (
    "bad_request",
    "not_served",
    "not_present",
    "refused",
    "bad_action",
    "bad_signature",
    "replayed",
    "unknown_zone",
    "not_on_floor",
    "unreachable_zone",
    "unknown_element",
    "unknown_use",
    "bad_args",
    "too_far",
    "not_permitted",
    "floor_busy",
    "speech_cut",
    "script_error",
    "script_disabled",
    "invalid_plot",
    "too_large",
    "bad_asset",
    "rate_limited",
    "capacity",
    "banned",
    "suspended",
    "denylisted",
    "internal",
)

# the tones a line may be said in (`say.tone`); a renderer or a voice maps them to its own styles
TONES = ("neutral", "cheerful", "excited", "gentle", "sad", "serious", "shy", "angry", "fearful")


# ---- small syntax --------------------------------------------------------------------------------------------
def valid_id(value: Any) -> bool:
    return isinstance(value, str) and ID_RE.match(value) is not None


def clean_name(value: Any) -> str | None:
    """A display name with surrounding white space removed: 1..40 printable characters (None if it is not one)."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    return name if 0 < len(name) <= MAX_NAME and name.isprintable() else None


def valid_avatar(value: Any) -> bool:
    """`<kind>/<name>` (e.g. char/sora) or None."""
    return value is None or (isinstance(value, str) and AVATAR_RE.match(value) is not None)


def speech_duration_ms(text: str) -> int:
    """How long a line takes when nobody synthesized it: about 7 characters per second (as in M6)."""
    return int(max(1.8, len(text) / 7 + 1.0) * 1000)


def max_duration_ms(text: str) -> int:
    """The longest `duration_ms` a say may claim (a TTS clip may run longer than the estimate, but not forever)."""
    return max(2 * speech_duration_ms(text), 3000) + 5000


def now_ms(seconds: float) -> int:
    return int(seconds * 1000)


def asset_url(endpoint: str, package: str, path: str) -> str:
    """The HTTP(S) URL of a file of an asset package at a plot server: its endpoint (ws -> http, wss -> https)
    followed by `/assets/<package>/<path>`, as the reference server serves files at ASSETS_PATH beside PATH (so the
    rule also holds behind a proxy that mounts the server under a prefix). For the Gateway's proxy (design 4.4)."""
    scheme, sep, rest = endpoint.partition("://")
    if not sep or scheme not in ("ws", "wss"):
        raise ValueError(f"not a plot endpoint: {endpoint!r}")
    return f"{'https' if scheme == 'wss' else 'http'}://{rest.rstrip('/')}/assets/{package}/{path}"


# ---- signed actions [X-20] -----------------------------------------------------------------------------------
def make_action(type: str, plot: Any, *, ts: int, nonce: str | None = None, **fields: Any) -> dict[str, Any]:
    """An unsigned action of `type` in `plot` at `ts` (integer ms); `sign_action` adds the key and the signature.
    The nonce is 16 random hex digits unless given."""
    if type not in ACTION_TYPES:
        raise ValueError(f"unknown action type {type!r}")
    required, optional = ACTION_FIELDS[type]
    missing = [f for f in required if f not in fields]
    extra = sorted(set(fields) - set(required) - set(optional))
    if missing or extra:
        raise ValueError(f"{type}: missing {missing}, unexpected {extra}")
    body = {"type": type, "plot": [int(plot[0]), int(plot[1])], "ts": int(ts), "nonce": nonce or secrets.token_hex(8)}
    return canon.normalize({**body, **{k: v for k, v in fields.items() if v is not None}})


async def sign_action(signer: ScopedSigner, action: dict[str, Any]) -> dict[str, Any]:
    """The action with `key` set to the signer and its signature (purpose `action`)."""
    body = canon.normalize({**{k: v for k, v in action.items() if k != "sig"}, "key": signer.public_key})
    return {**body, "sig": await canon.sign(signer, "action", body)}


def _fields_problem(action: dict[str, Any]) -> str | None:
    t = action["type"]
    if t == "enter":
        at, window = action.get("at"), action.get("window", False)
        if at is not None and not valid_id(at):
            return "enter.at must be a zone id or null"
        if not isinstance(window, bool):
            return "enter.window must be true or false"
    elif t == "say":
        text, to = action["text"], action.get("to", [])
        if not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT:
            return f"say.text must be 1..{MAX_TEXT} characters"
        if not isinstance(to, list) or len(to) > MAX_TO or len(set(map(str, to))) != len(to):
            return f"say.to must be at most {MAX_TO} distinct keys"
        if not all(valid_key(k) for k in to):
            return "say.to must hold public keys"
        if "tone" in action and action["tone"] not in TONES:
            return f"say.tone must be one of {', '.join(TONES)}"
        d = action["duration_ms"]
        if not int_in(d, MIN_DURATION_MS, max_duration_ms(text) + 1):
            return f"say.duration_ms must be {MIN_DURATION_MS}..{max_duration_ms(text)} for this text"
    elif t == "use":
        if not valid_id(action["element"]) or not valid_id(action["use"]):
            return "use.element and use.use must be ids"
        if not isinstance(action["args"], dict):
            return "use.args must be an object"
    elif t == "play":
        if not valid_id(action["element"]):
            return "play.element must be an id"
        notes, title = action["notes"], action["title"]
        if not isinstance(notes, str) or not 0 < len(notes) <= MAX_NOTES:
            return f"play.notes must be 1..{MAX_NOTES} characters"
        if not int_in(action["bpm"], music.MIN_BPM, music.MAX_BPM + 1):
            return f"play.bpm must be {music.MIN_BPM}..{music.MAX_BPM}"
        if not isinstance(title, str) or len(title) > MAX_TITLE:
            return f"play.title must be at most {MAX_TITLE} characters"
    elif t == "build":
        ops = action["ops"]
        if not isinstance(ops, list) or not 0 < len(ops) <= MAX_OPS:
            return f"build.ops must be a list of 1..{MAX_OPS} operations"
        if not all(isinstance(op, dict) and op.get("op") in OPS for op in ops):
            return f"every build operation is an object whose op is one of {', '.join(OPS)}"
        if len(canon.canonical(ops)) > MAX_BUILD_BYTES:
            return f"build.ops are larger than {MAX_BUILD_BYTES} bytes"
    return None


def check_action(action: Any) -> str | None:
    """None if `action` is a well-formed action signed by its key; otherwise the error code ("bad_action" or
    "bad_signature"). Whether it is fresh, unseen and for the right plot and session is the caller's part."""
    if not isinstance(action, dict) or not all(isinstance(k, str) for k in action):
        return "bad_action"
    t = action.get("type")
    if not isinstance(t, str) or t not in ACTION_FIELDS:
        return "bad_action"
    required, optional = ACTION_FIELDS[t]
    keys = set(action)
    if not set(COMMON) | set(required) <= keys or keys - set(COMMON) - set(required) - set(optional):
        return "bad_action"
    if not (
        is_plot(action["plot"])
        and valid_key(action["key"])
        and int_in(action["ts"], 0, canon.MAX_SAFE)
        and isinstance(action["nonce"], str)
        and NONCE_RE.match(action["nonce"])
        and valid_sig(action["sig"])
    ):
        return "bad_action"
    try:
        if _fields_problem(action) is not None:
            return "bad_action"
        size = len(canon.canonical(action))
    except (CanonError, UnicodeError, RecursionError, TypeError, ValueError):
        return "bad_action"
    if size > (MAX_BUILD_BYTES + MAX_ACTION_BYTES if t == "build" else MAX_ACTION_BYTES):
        return "bad_action"
    if not canon.check_signed(action["key"], "action", action):
        return "bad_signature"
    return None


def action_problem(action: Any) -> str | None:
    """A readable reason for `check_action`'s verdict (for error messages), or None."""
    code = check_action(action)
    if code is None:
        return None
    if code == "bad_signature":
        return "the action's signature does not verify"
    if isinstance(action, dict) and action.get("type") in ACTION_FIELDS:
        try:
            why = _fields_problem(action)
        except (KeyError, CanonError, UnicodeError, RecursionError, TypeError, ValueError):
            why = None
        if why:
            return why
    return "malformed action (fields, key, ts, nonce or size)"


class Nonces:
    """Replay memory of signed actions: the nonces seen per key, each until its ts is out of the window.

    At most `per_key` nonces per key (beyond that the key's new actions are refused until old ones expire) and
    `total` overall; when full, the least recently active key is forgotten and its actions are refused for one
    window, so forgetting never opens a replay."""

    def __init__(self, window_s: float = TS_WINDOW_S, per_key: int = NONCES_PER_KEY, total: int = NONCES_TOTAL) -> None:
        self.window_s = window_s
        self.per_key = per_key
        self.total = total
        self._keys: OrderedDict[str, dict[str, float]] = OrderedDict()  # key -> nonce -> forget after (s)
        self._count = 0
        self._blocked: dict[str, float] = {}  # key -> refused until (s)

    def __len__(self) -> int:
        return self._count

    def _prune_key(self, key: str, now: float) -> None:
        seen = self._keys.get(key)
        if not seen:
            return
        expired = [n for n, until in seen.items() if until < now]
        for n in expired:
            del seen[n]
        self._count -= len(expired)
        if not seen:
            del self._keys[key]

    def _prune_all(self, now: float) -> None:
        for key in list(self._keys):
            self._prune_key(key, now)
        self._blocked = {k: t for k, t in self._blocked.items() if t > now}

    def check(self, key: str, nonce: str, ts_ms: int, now: float) -> bool:
        """True (and remembered) if this (key, nonce) is new; False for a replay or a refused key."""
        blocked = self._blocked.get(key)
        if blocked is not None:
            if blocked > now:
                return False
            del self._blocked[key]
        seen = self._keys.get(key)
        if seen is not None and nonce in seen:
            return False
        if seen is not None and len(seen) >= self.per_key:
            self._prune_key(key, now)
            seen = self._keys.get(key)
            if seen is not None and len(seen) >= self.per_key:
                return False
        if self._count >= self.total:
            # full: drop what expired, then forget the least recently active keys down to 7/8 of the bound, so that
            # this whole pass (linear in the memory) runs once per total/8 new nonces, not for every one of them
            self._prune_all(now)
            low = self.total - max(1, self.total // 8)
            while self._count > low and self._keys:
                old, nonces = self._keys.popitem(last=False)
                self._count -= len(nonces)
                self._blocked[old] = now + self.window_s
            if key in self._blocked:  # the key itself was the oldest
                return False
        seen = self._keys.setdefault(key, {})
        self._keys.move_to_end(key)
        seen[nonce] = max(ts_ms / 1000, now) + self.window_s
        self._count += 1
        return True


def fresh(action: Mapping[str, Any], now: float) -> bool:
    """Is the action's ts within TS_WINDOW_S of `now` (seconds)?"""
    return abs(action["ts"] - now * 1000) <= TS_WINDOW_S * 1000


def verify_relayed(msg: Any, expect_plot: Any, now: float, seen: Nonces) -> dict[str, Any] | None:
    """The signed action a relayed message carries, if it may be believed ([X-20], design 6.3): well-formed and
    signed by its key, of the type the message announces, for `expect_plot` (= the message's plot), by the key the
    message names, fresh (|ts - now| <= 300 s) and not seen before by this receiver. None otherwise."""
    if not isinstance(msg, dict) or not isinstance(msg.get("t"), str) or msg["t"] not in RELAYED:
        return None  # only the messages that relay an action of their own type carry one
    action = msg.get("action")
    if check_action(action) is not None or action["type"] != RELAYED[msg["t"]]:
        return None
    plot = [int(expect_plot[0]), int(expect_plot[1])]
    if action["plot"] != plot or msg.get("plot") != plot:
        return None
    presence = msg.get("presence")
    named = (presence.get("key") if isinstance(presence, dict) else None) if msg["t"] == "joined" else msg.get("key")
    if named != action["key"]:  # the message must name the signer (that is whom receivers attribute it to)
        return None
    if not fresh(action, now):
        return None
    if not seen.check(action["key"], action["nonce"], action["ts"], now):
        return None
    return action


# ---- sessions [X-20] -----------------------------------------------------------------------------------------
def session_payload(nonce: str, key: str, endpoint: str, world: str) -> dict[str, str]:
    """What a client signs (purpose `session`) to open a session: the server's nonce, its own key, the normalized
    endpoint it dialed and its own registry's world id."""
    return {"nonce": nonce, "key": key, "endpoint": endpoint, "world": world}


async def sign_session(signer: ScopedSigner, nonce: str, endpoint: str, world: str) -> str:
    return await canon.sign(signer, "session", session_payload(nonce, signer.public_key, endpoint, world))


def check_session(key: str, nonce: str, endpoint: str, world: str, sig: Any) -> bool:
    return canon.check(key, "session", session_payload(nonce, key, endpoint, world), sig)


# ---- agent certificates [X-7] --------------------------------------------------------------------------------
CERT_FIELDS = frozenset({"agent", "operator", "issued", "expires", "sig"})


def cert_payload(agent: str, operator: str, issued: int, expires: int) -> dict[str, Any]:
    """What the operator signs (purpose `cert`); the agent signs the same to consent to a `certify` record."""
    return {"agent": agent, "operator": operator, "issued": int(issued), "expires": int(expires)}


async def issue_cert(operator: ScopedSigner, agent_key: str, now: float, days: int = 30) -> dict[str, Any]:
    """An agent certificate for `agent_key` signed by the operator, valid from `now` for `days` (<= 366)."""
    if not 0 < days <= MAX_CERT_DAYS:
        raise ValueError(f"a certificate lasts 1..{MAX_CERT_DAYS} days")
    issued = int(now)
    body = cert_payload(agent_key, operator.public_key, issued, issued + days * 86400)
    return {**body, "sig": await canon.sign(operator, "cert", body)}


async def sign_consent(agent: ScopedSigner, operator_key: str, issued: int, expires: int) -> str:
    """The agent's consent to be certified by `operator_key` (the `consent` field of a `certify` record)."""
    return await canon.sign(agent, "cert", cert_payload(agent.public_key, operator_key, issued, expires))


def check_cert(cert: Any, key: str, now: float) -> bool:
    """Is `cert` a certificate of `key` as an agent, signed by its operator, valid at `now`?"""
    if not isinstance(cert, dict) or set(cert) != CERT_FIELDS:
        return False
    agent, operator, issued, expires = cert["agent"], cert["operator"], cert["issued"], cert["expires"]
    if agent != key or not valid_key(agent) or not valid_key(operator) or operator == agent:
        return False
    if not int_in(issued, 0, canon.MAX_SAFE) or not int_in(expires, 0, canon.MAX_SAFE):
        return False
    if not issued < expires <= issued + MAX_CERT_DAYS * 86400 or not issued <= now < expires:
        return False
    return canon.check(operator, "cert", cert_payload(agent, operator, issued, expires), cert["sig"])


# ---- presences -----------------------------------------------------------------------------------------------
@dataclass
class Presence:
    """Someone in a plot (design 6.4). A window presence (the holder's open window) has no position."""

    key: str
    name: str
    avatar: str | None = None
    cert: dict[str, Any] | None = None  # only a certificate that verified when the session opened
    window: bool = False
    zone: str | None = None
    pos: list[float] | None = None
    area: str | None = None
    expression: str = "neutral"
    status: str = "idle"
    look: str | None = None

    def view(self) -> dict[str, Any]:
        return presence_view(self)


def presence_view(p: Presence) -> dict[str, Any]:
    """The JSON form of a presence, as plot servers send it."""
    return {
        "key": p.key,
        "name": p.name,
        "avatar": p.avatar,
        "cert": p.cert,
        "window": p.window,
        "zone": p.zone,
        "pos": list(p.pos) if p.pos is not None else None,
        "area": p.area,
        "expression": p.expression,
        "status": p.status,
        "look": p.look,
    }
