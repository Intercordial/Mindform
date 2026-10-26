"""Identity: a private key that never leaves the mind's inside, and the codec built on it.

`Signer` holds an Ed25519 signing key generated at birth (stored in the mind's
keystore, outside the ontology). It only hands out capability handles
(`Signer.handle(caller)`), each bound to one caller: a handle offers the public
key, signing and authenticated encryption/decryption (X25519 derived from the
same key). A per-caller policy decides whether a use is automatic or only
happens after the mind approves it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import stat
import time
import tomllib
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from nacl.encoding import RawEncoder
from nacl.exceptions import BadSignatureError, CryptoError
from nacl.public import Box, PublicKey
from nacl.signing import SigningKey, VerifyKey

from mindform.journal import register_secret
from mindform.perception import new_id

log = logging.getLogger("mindform.identity")

KEY_FILE = "identity.key"
MAX_AGE_S = 24 * 3600
MAX_SKEW_S = 300
SELF = "self"  # the mind itself (its own identity actions): always automatic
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


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def fingerprint(public_key_b64: str) -> str:
    return hashlib.sha256(unb64(public_key_b64)).hexdigest()[:16]


def valid_public_key(public_key_b64: Any) -> bool:
    try:
        VerifyKey(unb64(public_key_b64))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


class SignatureDenied(Exception):
    pass


class IdentityError(RuntimeError):
    """The keystore and the identity record of a mind do not fit together."""


# (caller, purpose, data, counterpart public key or None) -> approved?
Approver = Callable[[str, str, bytes, str | None], Awaitable[bool]]

_MIND_INITIATED: ContextVar[bool] = ContextVar("mindform_mind_initiated", default=False)


@contextmanager
def mind_initiated() -> Iterator[None]:
    """Marks key uses that result from the mind's own action (its decision): `ask` does not apply to them."""
    token = _MIND_INITIATED.set(True)
    try:
        yield
    finally:
        _MIND_INITIATED.reset(token)


class Signer:
    """The only holder of a mind's private key. Hands out caller-bound handles, never the key."""

    def __init__(self, signing_key: SigningKey, policy: dict[str, str] | None = None) -> None:
        self.__sk = signing_key
        self.__box_sk = signing_key.to_curve25519_private_key()
        self.public_key = b64(signing_key.verify_key.encode())
        self.policy = {**DEFAULT_POLICY, **(policy or {})}
        self.approver: Approver | None = None
        for secret in (signing_key.encode(), bytes(self.__box_sk)):
            register_secret(b64(secret))
            register_secret(secret.hex())

    def __repr__(self) -> str:
        return f"Signer(public_key={self.public_key!r})"

    __str__ = __repr__

    def __getstate__(self) -> None:  # never picklable
        raise TypeError("Signer cannot be serialized")

    # ---- keystore ------------------------------------------------------------------
    @classmethod
    def generate(cls, keystore: Path) -> Signer:
        keystore.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = keystore / KEY_FILE
        if path.exists():
            raise FileExistsError(f"{path} already exists")
        sk = SigningKey.generate()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(sk.encode())
        return cls(sk)

    @classmethod
    def load(cls, keystore: Path, policy: dict[str, str] | None = None) -> Signer:
        path = keystore / KEY_FILE
        _restrict(keystore, 0o700)
        _restrict(path, 0o600)
        return cls(SigningKey(path.read_bytes(), encoder=RawEncoder), policy)

    # ---- capabilities -------------------------------------------------------------------
    def handle(self, caller: str) -> SignerHandle:
        """A capability to use the key on behalf of `caller` (whose policy applies to every use)."""
        if not caller or not isinstance(caller, str):
            raise ValueError("a signer handle needs a caller name")
        return SignerHandle(self, caller)

    def mode(self, caller: str) -> str:
        if caller == SELF:
            return "auto"
        return self.policy.get(caller, self.policy.get("*", "ask"))

    async def _authorize(self, caller: str, purpose: str, data: bytes, counterpart: str | None = None) -> None:
        mode = self.mode(caller)
        if mode == "auto" or (mode != "deny" and _MIND_INITIATED.get()):
            return
        if mode == "deny" or self.approver is None:
            raise SignatureDenied(f"{caller} may not use the identity key ({purpose})")
        if not await self.approver(caller, purpose, data, counterpart):
            raise SignatureDenied(f"the mind declined: {caller} ({purpose})")

    async def _sign(self, caller: str, data: bytes, purpose: str) -> bytes:
        await self._authorize(caller, purpose, data)
        return self.__sk.sign(data).signature

    async def _seal(self, caller: str, recipient_pub: str, plaintext: bytes) -> bytes:
        await self._authorize(caller, "encrypt", plaintext, recipient_pub)
        box = Box(self.__box_sk, _box_public(recipient_pub))
        return bytes(box.encrypt(plaintext))

    async def _open(self, caller: str, sender_pub: str, ciphertext: bytes) -> bytes:
        await self._authorize(caller, "decrypt", ciphertext, sender_pub)
        box = Box(self.__box_sk, _box_public(sender_pub))
        return box.decrypt(ciphertext)


class SignerHandle:
    """Use of one Signer's key on behalf of one fixed caller. The caller cannot be chosen per call."""

    __slots__ = ("__signer", "__caller")

    def __init__(self, signer: Signer, caller: str) -> None:
        self.__signer = signer
        self.__caller = caller

    @property
    def caller(self) -> str:
        return self.__caller

    @property
    def public_key(self) -> str:
        return self.__signer.public_key

    def __repr__(self) -> str:
        return f"SignerHandle(caller={self.__caller!r}, public_key={self.public_key!r})"

    __str__ = __repr__

    def __getstate__(self) -> None:
        raise TypeError("SignerHandle cannot be serialized")

    async def sign(self, data: bytes, purpose: str = "sign") -> bytes:
        return await self.__signer._sign(self.__caller, data, purpose)

    async def seal(self, recipient_pub: str, plaintext: bytes) -> bytes:
        return await self.__signer._seal(self.__caller, recipient_pub, plaintext)

    async def open(self, sender_pub: str, ciphertext: bytes) -> bytes:
        return await self.__signer._open(self.__caller, sender_pub, ciphertext)


def _restrict(path: Path, mode: int) -> None:
    """Owner-only permissions for key material: repair (with a warning) if group/others have access."""
    current = stat.S_IMODE(path.stat().st_mode)
    if current & 0o077:
        log.warning("%s had permissions %03o; restricting to %03o", path, current, mode)
        os.chmod(path, mode)


def _box_public(ed25519_pub_b64: str) -> PublicKey:
    return VerifyKey(unb64(ed25519_pub_b64)).to_curve25519_public_key()


def verify(public_key_b64: str, data: bytes, signature: bytes) -> bool:
    try:
        VerifyKey(unb64(public_key_b64)).verify(data, signature)
        return True
    except (BadSignatureError, ValueError, TypeError, AttributeError):
        return False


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
