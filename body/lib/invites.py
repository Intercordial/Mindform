"""Invitations of a Mindform: the token, and the one register of them that the modules of a body share.

A token is MindGate's `mindgate-invite://<base64url of a signed JSON>`: the gate signs it with the Mindform's key,
and eidopsyche's MindGate reads it. The same token is redeemed over Nostr (a kind 25001 rumor to the issuer: the
redeemer becomes a contact of the gate) and on the pet's page `/join#<token>` (the redeemer becomes a guest of the
pet). How often, until when, and whether it was taken back is counted in one place: the register, a file of the body
that both modules reach (`.mindform/social/invites.json`), changed only under a lock on the file beside it.

The pet has no key: it verifies a token with the Mindform's public key, looks the invitation up and notes its use.
The page's link carries the short form of the token, `<id>.<signature>` (both base64url): the rest of what was signed
is in the register, which keeps everything of a token but its signature. Who reads the register (a backup, a list in
a log) therefore holds no invitation.

    {"v": 1, "invites": {"<id>": {"tier": "acquaintance" | "friend" | "master", "uses": 1, "used": 0, "created",
      "expires": 0 for never, "revoked": false, "name": "", "via": "", "payload": {the token without "sig"},
      "by": [{"who": npub | a guest's name, "where": "nostr" | "web", "time"}]}}}

`master` is never the Mindform's to give: such an entry counts only with the owner's signed grant for its id (see
nostr.master_grant), which the gate checks when it is redeemed, and no page redeems it.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import json
import os
import time
from pathlib import Path

import durable
import nostr

INVITE_SCHEME = "mindgate-invite://"
INVITE_FIELDS = ("v", "issuer_npub", "issuer_relay", "issuer_label_hint", "redeemer_label_hint", "id", "expires_at", "max_uses")
TIERS = ("acquaintance", "friend")  # what a Mindform can invite to
WHERE = ("nostr", "web")
FOLDER = Path(".mindform") / "social"  # in the body: what its modules share about the people the Mindform knows
TOKEN_LIMIT = 4096  # characters of a token: more is not read


def go_json(obj):
    """JSON as Go's encoding/json writes a map: sorted keys, no spaces, <>& and U+2028/9 escaped. Invite
    signatures are over this form, so that MindGate and this module verify each other's tokens."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    for char, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(char, escaped)
    return text


def invite_digest(payload):
    return hashlib.sha256(go_json({**{k: payload[k] for k in INVITE_FIELDS}, "sig": ""}).encode()).digest()


def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def token_of(payload):
    return INVITE_SCHEME + _b64(json.dumps(payload, separators=(",", ":")).encode())


def short_of(payload):
    """The short form of a token, for a link: `<id>.<signature>`. Whoever holds the register reads it."""
    return f"{_b64(bytes.fromhex(payload['id']))}.{_b64(bytes.fromhex(payload['sig']))}"


def make_invite(sk, relay, issuer_label, redeemer_label, expires_at, max_uses):
    payload = {
        "v": 1, "issuer_npub": nostr.npub(nostr.public_key(sk)), "issuer_relay": relay, "issuer_label_hint": issuer_label,
        "redeemer_label_hint": redeemer_label, "id": os.urandom(32).hex(), "expires_at": expires_at, "max_uses": max_uses,
    }  # fmt: skip
    payload["sig"] = nostr.schnorr_sign(sk, invite_digest(payload)).hex()
    return payload, token_of(payload)


def signed(payload):
    """Is the payload's signature its issuer's? False for anything that is not a payload."""
    try:
        issuer = nostr.pubkey_hex(payload["issuer_npub"])
        return bool(nostr.schnorr_verify(bytes.fromhex(issuer), invite_digest(payload), bytes.fromhex(payload["sig"])))
    except (ValueError, KeyError, TypeError):
        return False


def parse_invite(token):
    """-> the payload of a whole token whose signature is its issuer's, expired or not. Raises ValueError."""
    if not isinstance(token, str) or len(token) > TOKEN_LIMIT:
        raise ValueError("not an invitation")
    body = token.strip().removeprefix(INVITE_SCHEME)
    try:
        payload = json.loads(_unb64(body))
        nostr.pubkey_hex(payload["issuer_npub"])
        bytes.fromhex(payload["sig"]), invite_digest(payload)
    except (ValueError, KeyError, TypeError):
        raise ValueError("not an invitation") from None
    if not isinstance(payload.get("id"), str) or not signed(payload):
        raise ValueError("the invitation's signature is not its issuer's")
    return payload


def read_invite(token):
    """-> the payload of a token whose signature is its issuer's and that has not expired. Raises ValueError."""
    payload = parse_invite(token)
    if payload["expires_at"] and payload["expires_at"] <= time.time():
        raise ValueError("the invitation has expired")
    return payload


def why_not(entry, now=None):
    """Why an invitation of the register invites no one now: revoked, expired, used up; None when it does."""
    now = time.time() if now is None else now
    if entry.get("revoked"):
        return "revoked"
    if entry.get("expires") and entry["expires"] <= now:
        return "expired"
    if entry.get("uses") and entry.get("used", 0) >= entry["uses"]:
        return "used up"
    return None


class Refused(ValueError):
    """An invitation that cannot be used; `reason` is short: unknown invitation, revoked, expired, used up, ..."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Register:
    """The invitations of one body. Every change reads the file anew under the lock: two processes share it."""

    def __init__(self, home):
        self.folder = Path(home) / FOLDER
        self.path = self.folder / "invites.json"

    def read(self):
        """id -> entry, as the file has it now."""
        data, _ = durable.load_json(self.path, {}, dict)
        invites = data.get("invites")
        return {i: e for i, e in invites.items() if isinstance(e, dict)} if isinstance(invites, dict) else {}

    @contextlib.contextmanager
    def change(self):
        """The invitations, to change: written back when the block ends without an error."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(os.open(self.folder / "invites.lock", os.O_RDWR | os.O_CREAT, 0o600)) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            invites = self.read()
            yield invites
            durable.write_json(self.path, {"v": 1, "invites": invites}, backup=True, indent=1)
            os.chmod(self.path, 0o600)

    def add(self, payload, tier, name="", via="", now=None):
        """Enter an invitation that was just signed. Everything of the token but its signature is kept."""
        if tier not in TIERS + ("master",):
            raise ValueError(f"an invitation is to {' or '.join(TIERS)}")
        entry = {"tier": tier, "uses": payload["max_uses"], "used": 0, "created": int(time.time() if now is None else now),
                 "expires": payload["expires_at"], "revoked": False, "name": name, "via": via,
                 "payload": {k: payload[k] for k in INVITE_FIELDS}, "by": []}  # fmt: skip
        with self.change() as invites:
            invites[payload["id"]] = entry
        return entry

    def find(self, token, issuer=None):
        """(id, entry) of the invitation a token is for, whole or short, when its signature is the issuer's of the
        entry (and that issuer is `issuer`, a key in hex, when given). (None, None) for anything else: a token
        that is no token, one of another key, one this register does not know."""
        if not isinstance(token, str) or not token or len(token) > TOKEN_LIMIT:
            return None, None
        invites = self.read()
        try:
            head, dot, tail = token.strip().partition(".")
            if dot:  # the short form: the signature, and the id of what it signs
                invite_id, sig = _unb64(head).hex(), _unb64(tail).hex()
            else:
                given = json.loads(_unb64(head.removeprefix(INVITE_SCHEME)))
                invite_id, sig = given["id"], given["sig"]
            entry = invites.get(invite_id)
            if entry is None:
                return None, None
            if dot or entry["payload"] is not None:  # what was signed is what the register kept
                payload = {**entry["payload"], "sig": sig}
                if not dot and {k: given.get(k) for k in INVITE_FIELDS} != entry["payload"]:
                    return None, None
            else:  # an invitation from before the register kept that: the whole token says it
                payload = given
            if issuer is not None and nostr.pubkey_hex(payload["issuer_npub"]) != issuer:
                return None, None
        except (ValueError, KeyError, TypeError, AttributeError):
            return None, None
        return (invite_id, entry) if signed(payload) else (None, None)

    def use(self, invite_id, who, where, now=None, allow=lambda entry: None):
        """Note one use of an invitation, when it still invites: -> the entry after it. Raises Refused with the
        reason. `allow(entry)` may give a reason of the caller's own (it is asked under the lock, before the others)."""
        now = time.time() if now is None else now
        with self.change() as invites:
            entry = invites.get(invite_id)
            if entry is None:
                raise Refused("unknown invitation")
            reason = allow(entry) or why_not(entry, now)
            if reason in (None, "used up") and where == "nostr" and any(b.get("who") == who and b.get("where") == "nostr" for b in entry["by"]):
                reason = "already redeemed by this key"
            if reason:
                raise Refused(reason)
            entry["used"] = entry.get("used", 0) + 1
            entry["by"].append({"who": who, "where": where, "time": int(now)})
            return json.loads(json.dumps(entry))

    def revoke(self, start):
        """Take back the one invitation whose id starts with `start`: -> its id. Raises ValueError."""
        with self.change() as invites:
            matches = [i for i in invites if isinstance(start, str) and start and i.startswith(start)]
            if len(matches) != 1:
                raise ValueError("no single invitation has that ID")
            invites[matches[0]]["revoked"] = True
            return matches[0]

    def listing(self, now=None):
        """The invitations, oldest first, without what was signed: who used each, where, and through whom."""
        entries = sorted(self.read().items(), key=lambda item: item[1].get("created", 0))
        return [{"id": i, **{k: v for k, v in e.items() if k != "payload"}, "state": why_not(e, now) or "open"} for i, e in entries]
