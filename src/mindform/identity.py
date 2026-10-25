"""Identity: a private key that never leaves the mind's inside, and the codec built on it.

`Signer` holds an Ed25519 signing key generated at birth (stored in the mind's
keystore, outside the ontology). It only offers capabilities: its public key,
signing, and authenticated encryption/decryption (X25519 derived from the same
key). A per-caller policy decides whether a capability is used automatically or
only after the mind approves.
"""

from __future__ import annotations

import base64
import json
import os
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from nacl.encoding import RawEncoder
from nacl.exceptions import BadSignatureError, CryptoError
from nacl.public import Box, PublicKey
from nacl.signing import SigningKey, VerifyKey

from mindform.journal import register_secret
from mindform.perception import new_id

KEY_FILE = "identity.key"
MAX_AGE_S = 24 * 3600
MAX_SKEW_S = 300


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def fingerprint(public_key_b64: str) -> str:
    import hashlib

    return hashlib.sha256(unb64(public_key_b64)).hexdigest()[:16]


class SignatureDenied(Exception):
    pass


Approver = Callable[[str, str, bytes], Awaitable[bool]]  # (caller, purpose, data) -> approved?


class Signer:
    """The only holder of a mind's private key. Exposes capabilities, never the key."""

    def __init__(self, signing_key: SigningKey, policy: dict[str, str] | None = None) -> None:
        self.__sk = signing_key
        self.__box_sk = signing_key.to_curve25519_private_key()
        self.public_key = b64(signing_key.verify_key.encode())
        self.policy = dict(policy or {"social": "auto", "*": "ask"})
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
        raw = (keystore / KEY_FILE).read_bytes()
        return cls(SigningKey(raw, encoder=RawEncoder), policy)

    # ---- capabilities -------------------------------------------------------------------
    async def _authorize(self, caller: str, purpose: str, data: bytes) -> None:
        mode = self.policy.get(caller, self.policy.get("*", "ask"))
        if mode == "auto":
            return
        if mode == "deny" or self.approver is None:
            raise SignatureDenied(f"{caller} may not use the identity key ({purpose})")
        if not await self.approver(caller, purpose, data):
            raise SignatureDenied(f"the mind declined: {caller} ({purpose})")

    async def sign(self, data: bytes, caller: str, purpose: str = "sign") -> bytes:
        await self._authorize(caller, purpose, data)
        return self.__sk.sign(data).signature

    async def seal(self, recipient_pub: str, plaintext: bytes, caller: str) -> bytes:
        await self._authorize(caller, "encrypt", plaintext)
        box = Box(self.__box_sk, _box_public(recipient_pub))
        return bytes(box.encrypt(plaintext))

    async def open(self, sender_pub: str, ciphertext: bytes, caller: str) -> bytes:
        await self._authorize(caller, "decrypt", ciphertext)
        box = Box(self.__box_sk, _box_public(sender_pub))
        return box.decrypt(ciphertext)


def _box_public(ed25519_pub_b64: str) -> PublicKey:
    return VerifyKey(unb64(ed25519_pub_b64)).to_curve25519_public_key()


def verify(public_key_b64: str, data: bytes, signature: bytes) -> bool:
    try:
        VerifyKey(unb64(public_key_b64)).verify(data, signature)
        return True
    except (BadSignatureError, ValueError, TypeError):
        return False


def canonical(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class SealedCodec:
    """Signed and end-to-end encrypted envelopes (see docs/design/M2.md)."""

    name = "sealed"

    def __init__(self, signer: Signer, me: str, directory: dict[str, str] | None = None) -> None:
        self.signer = signer
        self.me = me
        self.directory = dict(directory or {})  # name -> public key, for contacts without an explicit key
        self._seen: OrderedDict[str, None] = OrderedDict()

    def key_of(self, contact) -> str | None:
        return contact.key or self.directory.get(contact.name)

    async def seal(self, me: str, to, text: str) -> dict[str, Any]:
        to_key = self.key_of(to)
        if not to_key:
            raise ValueError(f"no public key known for {to.name}")
        payload = canonical({"id": new_id("m"), "from": me, "to": to.name, "ts": time.time(), "body": text})
        ct = await self.signer.seal(to_key, payload, caller="social")
        head = {"v": 2, "codec": "sealed", "from_key": self.signer.public_key, "to_key": to_key, "ct": b64(ct)}
        sig = await self.signer.sign(canonical(head), caller="social", purpose="sign message")
        return {**head, "sig": b64(sig)}

    async def open(self, envelope: dict[str, Any], contacts: dict) -> Any:
        from mindform.env.social import Opened

        def bad(problem: str, sender: str = "unknown") -> Opened:
            return Opened(sender, "", str(envelope.get("id", "")), False, problem)

        try:
            head = {k: envelope[k] for k in ("v", "codec", "from_key", "to_key", "ct")}
            sig = unb64(envelope["sig"])
            ct = unb64(head["ct"])
        except (KeyError, TypeError, ValueError):
            return bad("malformed envelope")
        from_key = head["from_key"]
        if not isinstance(from_key, str) or not verify(from_key, canonical(head), sig):
            return bad("signature invalid")
        if head["to_key"] != self.signer.public_key:
            return bad("not addressed to me")
        try:
            payload = json.loads(await self.signer.open(from_key, ct, caller="social"))
        except (CryptoError, ValueError, json.JSONDecodeError):
            return bad("cannot decrypt")
        known = next((c for c in contacts.values() if self.key_of(c) == from_key), None)
        claimed = str(payload.get("from", ""))
        msg_id = str(payload.get("id", ""))
        text = payload.get("body") if isinstance(payload.get("body"), str) else ""
        if known is not None and claimed != known.name:
            return bad(f"sender key belongs to {known.name} but the message claims to be from {claimed!r}", claimed)
        if known is None and claimed in contacts:
            return bad(f"claims to be {claimed!r} but is signed by an unknown key", claimed)
        ts = payload.get("ts")
        now = time.time()
        if not isinstance(ts, (int, float)) or now - ts > MAX_AGE_S or ts - now > MAX_SKEW_S:
            return bad("timestamp out of range", claimed)
        if msg_id in self._seen:
            return bad("replayed message", claimed)
        self._seen[msg_id] = None
        while len(self._seen) > 5000:
            self._seen.popitem(last=False)
        sender = known.name if known else f"key:{fingerprint(from_key)}"
        return Opened(sender, text, msg_id, verified=True)


def directory_from_minds(minds_root: Path) -> dict[str, str]:
    """Public keys of minds on this host, read from their identity files (operator introduction)."""
    import tomllib

    out = {}
    for ident in sorted(minds_root.glob("*/ontology/self/identity.toml")):
        try:
            data = tomllib.loads(ident.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if data.get("public_key"):
            out[data.get("name", ident.parents[2].name)] = data["public_key"]
    return out


def ensure_identity(keystore: Path, identity_toml: Path) -> str:
    """Generate the identity key if this mind has none yet, and record its public key in identity.toml."""
    signer = Signer.load(keystore) if (keystore / KEY_FILE).exists() else Signer.generate(keystore)
    text = identity_toml.read_text(encoding="utf-8") if identity_toml.exists() else ""
    if "public_key" not in text:
        lines = text.splitlines()
        i = 0
        while i < len(lines) and (lines[i].startswith("#") or not lines[i].strip()):
            i += 1
        lines.insert(i, f'public_key = "{signer.public_key}"')
        identity_toml.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return signer.public_key
