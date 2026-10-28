"""Key capabilities: an Ed25519 key that never leaves its holder, and caller-bound handles to it.

`Signer` holds a signing key (generated into a keystore, or given). It only hands
out capability handles (`Signer.handle(caller)`), each bound to one caller: a
handle offers the public key, signing and authenticated encryption/decryption
(X25519 derived from the same key). A per-caller policy (`auto`, `ask` or `deny`;
`*` for every other caller, `ask` by default) decides whether a use is automatic
or only happens after the holder's approver agrees; uses inside `mind_initiated()`
skip `ask`. The holder decides the policy table: a mind's is
`identity.DEFAULT_POLICY` merged with the operator's entries.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import stat
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from nacl.encoding import RawEncoder
from nacl.exceptions import BadSignatureError
from nacl.public import Box, PublicKey
from nacl.signing import SigningKey, VerifyKey

from mindform.redact import register_secret

log = logging.getLogger("mindform.keys")

KEY_FILE = "identity.key"
SELF = "self"  # the holder itself (its own identity actions): always automatic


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
        self.policy = {"*": "ask", **(policy or {})}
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
