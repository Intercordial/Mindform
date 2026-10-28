"""Identity: a mind's key (a `keys.Signer` generated at birth into its keystore, outside the ontology), the
policy its callers get by default, and the codec built on it.

The key holder itself (`Signer`, caller-bound handles, `mind_initiated`) is the kit's `keys.py`; here are what
a mind adds: `DEFAULT_POLICY` (merged under the operator's entries when the identity environment is built), the
keystore/record checks of birth, replay protection and the sealed message codec.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
import tomllib
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nacl.exceptions import CryptoError

from mindform.keys import (
    KEY_FILE,
    SignatureDenied,
    Signer,
    SignerHandle,
    b64,
    fingerprint,
    unb64,
    valid_public_key,
    verify,
)
from mindform.perception import new_id

log = logging.getLogger("mindform.identity")

MAX_AGE_S = 24 * 3600
MAX_SKEW_S = 300
# operator entries override these; xirang_land (registry records, grants) asks unless the mind initiated it [X-40]
DEFAULT_POLICY = {
    "social": "auto",
    "relay": "auto",
    "xirang": "auto",
    "xirang_host": "auto",
    "xirang_land": "ask",
    "*": "ask",
}

MAX_MSG_ID = 64
REPLAY_PER_CONTACT = 1000  # message ids remembered per contact key (older ones are covered by a floor)
REPLAY_PER_STRANGER = 50  # ... per stranger key
REPLAY_STRANGERS = 128  # stranger keys remembered (the least recently seen is forgotten first)


class IdentityError(RuntimeError):
    """The keystore and the identity record of a mind do not fit together."""


def canonical(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


# ---- replay protection ----------------------------------------------------------------------
class _Bucket:
    __slots__ = ("floor", "seen")

    def __init__(self, floor: float = 0.0, seen: OrderedDict[str, float] | None = None) -> None:
        self.floor = floor  # messages of this sender with ts <= floor are rejected (their ids were forgotten)
        self.seen: OrderedDict[str, float] = seen if seen is not None else OrderedDict()

    def dump(self) -> dict[str, Any]:
        return {"floor": self.floor, "seen": [[i, t] for i, t in self.seen.items()]}

    @classmethod
    def parse(cls, d: dict[str, Any]) -> _Bucket:
        seen = OrderedDict((str(i), float(t)) for i, t in d["seen"])
        return cls(float(d["floor"]), seen)


class ReplayGuard:
    """Message ids seen per sender key within the acceptance window, persisted in a state file.

    Buckets are per sender key and bounded, so one sender can never push out another
    sender's ids: contacts' buckets are never evicted, stranger buckets are kept in a
    bounded LRU of their own. When a bucket is full its oldest id is forgotten and the
    bucket's floor rises to that message's timestamp, so the forgotten message still
    cannot be replayed.
    """

    def __init__(self, now: Callable[[], float] = time.time) -> None:
        self.path: Path | None = None
        self._now = now
        self._known: dict[str, _Bucket] = {}
        self._strangers: OrderedDict[str, _Bucket] = OrderedDict()

    def load(self, path: Path) -> None:
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            known = {str(k): _Bucket.parse(b) for k, b in data["known"].items()}
            strangers = OrderedDict((str(k), _Bucket.parse(b)) for k, b in data["strangers"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("ignoring unreadable replay state %s: %s", path, exc)
            return
        self._known, self._strangers = known, strangers
        cutoff = self._now() - MAX_AGE_S
        for buckets in (self._known, self._strangers):
            for key in list(buckets):
                self._prune(buckets[key], cutoff)
                if not buckets[key].seen and buckets[key].floor < cutoff:
                    del buckets[key]
        while len(self._strangers) > REPLAY_STRANGERS:
            self._strangers.popitem(last=False)

    def check(self, sender_key: str, msg_id: str, ts: float, known: bool) -> str | None:
        """The problem with this message, or None after remembering its id."""
        bucket = self._bucket(sender_key, known)
        if msg_id in bucket.seen or ts <= bucket.floor:
            return "replayed message"
        bucket.seen[msg_id] = ts
        cap = REPLAY_PER_CONTACT if known else REPLAY_PER_STRANGER
        if len(bucket.seen) > cap:
            self._prune(bucket, self._now() - MAX_AGE_S)
            while len(bucket.seen) > cap:
                _, old_ts = bucket.seen.popitem(last=False)
                bucket.floor = max(bucket.floor, old_ts)
        self._save()
        return None

    def _bucket(self, key: str, known: bool) -> _Bucket:
        if known:
            if key not in self._known:
                self._known[key] = self._strangers.pop(key, None) or _Bucket()
            return self._known[key]
        if key not in self._strangers:
            self._strangers[key] = self._known.pop(key, None) or _Bucket()
        self._strangers.move_to_end(key)
        while len(self._strangers) > REPLAY_STRANGERS:
            self._strangers.popitem(last=False)
        return self._strangers[key]

    @staticmethod
    def _prune(bucket: _Bucket, cutoff: float) -> None:
        """Ids older than the window can go: such a message fails the timestamp check anyway."""
        for msg_id in [i for i, t in bucket.seen.items() if t < cutoff]:
            del bucket.seen[msg_id]

    def _save(self) -> None:
        if self.path is None:
            return
        data = {
            "v": 1,
            "known": {k: b.dump() for k, b in self._known.items()},
            "strangers": [[k, b.dump()] for k, b in self._strangers.items()],
        }
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("cannot persist replay state to %s: %s", self.path, exc)


# ---- codec ------------------------------------------------------------------------------------
class SealedCodec:
    """Signed and end-to-end encrypted envelopes (see docs/design/M2.md)."""

    name = "sealed"

    def __init__(
        self,
        handle: SignerHandle,
        me: str,
        directory: dict[str, str] | None = None,
        *,
        now: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(handle, SignerHandle):
            raise TypeError("SealedCodec needs a SignerHandle (signer.handle('social'))")
        self.handle = handle
        self.me = me
        self.directory = dict(directory or {})  # name -> public key, for contacts without an explicit key
        self._now = now
        self.replay = ReplayGuard(now)

    def attach(self, state_dir: Path) -> None:
        """Persist replay protection in the communication environment's state directory."""
        self.replay.load(state_dir / "replay.json")

    def key_of(self, contact) -> str | None:
        return contact.key or self.directory.get(contact.name)

    async def seal(self, me: str, to, text: str) -> dict[str, Any]:
        to_key = self.key_of(to)
        if not to_key:
            raise ValueError(f"no public key known for {to.name}")
        payload = canonical({"id": new_id("m"), "from": me, "to": to.name, "ts": self._now(), "body": text})
        ct = await self.handle.seal(to_key, payload)
        head = {"v": 2, "codec": "sealed", "from_key": self.handle.public_key, "to_key": to_key, "ct": b64(ct)}
        sig = await self.handle.sign(canonical(head), "sign message")
        return {**head, "sig": b64(sig)}

    async def open(self, envelope: dict[str, Any], contacts: dict) -> Any:
        from mindform.env.social import Opened

        def bad(problem: str, sender: str = "unknown") -> Opened:
            return Opened(sender, "", str(envelope.get("id", "")), False, problem)

        try:
            head = {k: envelope[k] for k in ("v", "codec", "from_key", "to_key", "ct")}
            sig = unb64(envelope["sig"])
            ct = unb64(head["ct"])
        except (KeyError, TypeError, ValueError, AttributeError):
            return bad("malformed envelope")
        from_key = head["from_key"]
        if not isinstance(from_key, str) or not verify(from_key, canonical(head), sig):
            return bad("signature invalid")
        if head["to_key"] != self.handle.public_key:
            return bad("not addressed to me")
        try:
            payload = json.loads(await self.handle.open(from_key, ct))
        except SignatureDenied:
            return bad("decryption denied by the identity policy")
        except (CryptoError, ValueError):
            return bad("cannot decrypt")
        if not isinstance(payload, dict):
            return bad("malformed message")
        known = next((c for c in contacts.values() if self.key_of(c) == from_key), None)
        claimed = str(payload.get("from", ""))
        msg_id = payload.get("id")
        text = payload.get("body") if isinstance(payload.get("body"), str) else ""
        if known is not None and claimed != known.name:
            return bad(f"sender key belongs to {known.name} but the message claims to be from {claimed!r}", claimed)
        if known is None and claimed in contacts:
            return bad(f"claims to be {claimed!r} but is signed by an unknown key", claimed)
        if not isinstance(msg_id, str) or not 0 < len(msg_id) <= MAX_MSG_ID:
            return bad("malformed message id", claimed)
        ts = payload.get("ts")
        now = self._now()
        if (
            isinstance(ts, bool)
            or not isinstance(ts, (int, float))
            or not math.isfinite(ts)
            or now - ts > MAX_AGE_S
            or ts - now > MAX_SKEW_S
        ):
            return bad("timestamp out of range", claimed)
        problem = self.replay.check(from_key, msg_id, float(ts), known is not None)
        if problem:
            return bad(problem, claimed)
        sender = known.name if known else f"key:{fingerprint(from_key)}"
        return Opened(sender, text, msg_id, verified=True)


# ---- host-level helpers -----------------------------------------------------------------------
def directory_from_minds(minds_root: Path) -> dict[str, str]:
    """Public keys of minds on this host, read from their identity files (operator introduction).

    Each entry is bound to the mind's home folder name: a file that declares another
    name is skipped, so one mind cannot claim another's name in the directory.
    """
    out: dict[str, str] = {}
    for ident in sorted(minds_root.glob("*/ontology/self/identity.toml")):
        folder = ident.parents[2].name
        try:
            data = tomllib.loads(ident.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        key = data.get("public_key")
        if not key:
            continue
        if data.get("name") != folder:
            log.warning("ignoring %s: it declares name %r but belongs to mind %r", ident, data.get("name"), folder)
            continue
        if not valid_public_key(key):
            log.warning("ignoring %s: invalid public key", ident)
            continue
        out[folder] = key
    return out


def recorded_public_key(identity_toml: Path) -> str | None:
    if not identity_toml.exists():
        return None
    try:
        data = tomllib.loads(identity_toml.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise IdentityError(f"{identity_toml} is not valid TOML: {exc}") from None
    key = data.get("public_key")
    return key if isinstance(key, str) and key else None


def ensure_identity(keystore: Path, identity_toml: Path) -> str:
    """Generate the identity key if this mind has none yet, and record its public key in identity.toml.

    A mind whose identity.toml already records a public key never silently gets a new key:
    a missing or different key file is an error (a new key would be a different identity).
    """
    recorded = recorded_public_key(identity_toml)
    key_path = keystore / KEY_FILE
    if key_path.exists():
        signer = Signer.load(keystore)
        if recorded and recorded != signer.public_key:
            raise IdentityError(
                f"{identity_toml} records public key {fingerprint(recorded)} but {key_path} holds key "
                f"{fingerprint(signer.public_key)}; restore the matching key file"
            )
    elif recorded:
        raise IdentityError(
            f"{identity_toml} records public key {fingerprint(recorded)} but the private key file {key_path} "
            "is missing. Restore it from a backup. Generating a new key would create a different identity; "
            "to do that deliberately, remove public_key from identity.toml first."
        )
    else:
        signer = Signer.generate(keystore)
    if not recorded:
        text = identity_toml.read_text(encoding="utf-8") if identity_toml.exists() else ""
        lines = text.splitlines()
        i = 0
        while i < len(lines) and (lines[i].startswith("#") or not lines[i].strip()):
            i += 1
        lines.insert(i, f'public_key = "{signer.public_key}"')
        identity_toml.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return signer.public_key
