"""Canonical encoding, hashes and domain-separated signatures ([X-4]).

Shared by Xirang and the module packages (`modpkg.py`). The domain prefix is
`xirang/` for every purpose, module packages included: it is part of the wire
format (signatures already made stay valid), not a statement of ownership.

Everything Xirang hashes or signs (registry records, plot information,
snapshots, element definitions, actions, certificates, grants) is first
normalized and encoded as canonical JSON: UTF-8, keys sorted, no insignificant
whitespace, every non-integer number rounded to millimetres (3 decimals) and
integral floats written as integers, so that any implementation (Python here,
JavaScript in a renderer) produces the same bytes. A signature covers
`xirang/<purpose>/v1\n` followed by those bytes, so a signature made for one
purpose never verifies for another.
"""

from __future__ import annotations

import hashlib
import json
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from mindform.keys import SignerHandle, b64, unb64, verify

MAX_SAFE = 2**53  # integers and numbers must stay below this in magnitude (exact in JavaScript too)
MM = Decimal("0.001")
PURPOSES = frozenset(
    {
        "record",
        "snapshot",
        "element",
        "kind",
        "action",
        "session",
        "cert",
        "grant",
        "vocab",
        "denylist",
        "asset",
        "probe",
        "module_package",  # an author over a module package's manifest (modpkg.py)
        "module_index",  # a publisher over a module index
    }
)
MAX_DEPTH = 32


class CanonError(ValueError):
    """A value that has no canonical encoding (NaN, infinity, non-string keys, unsupported types, too deep)."""


def normalize(value: Any, _depth: int = 0) -> Any:
    """The canonical form of a JSON-like value: floats rounded to millimetres, half away from zero on the exact
    binary value (as JavaScript's toFixed(3)), integral ones become ints, -0 becomes 0, tuples become lists.
    Numbers must be finite and below 2^53 in magnitude. Raises CanonError for anything that is not plain JSON."""
    if _depth > MAX_DEPTH:
        raise CanonError("nested too deeply")
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        if abs(value) >= MAX_SAFE:
            raise CanonError("integers must be below 2^53 in magnitude")
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or abs(value) >= MAX_SAFE:
            raise CanonError("numbers must be finite and below 2^53 in magnitude")
        r = Decimal(value).quantize(MM, rounding=ROUND_HALF_UP)
        if r == r.to_integral_value():
            return int(r)
        return float(r)
    if isinstance(value, list | tuple):
        return [normalize(v, _depth + 1) for v in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise CanonError(f"keys must be strings, not {type(k).__name__}")
            out[k] = normalize(v, _depth + 1)
        return out
    raise CanonError(f"cannot encode {type(value).__name__}")


def canonical(value: Any) -> bytes:
    """Canonical JSON bytes of a value (see the module docstring)."""
    return json.dumps(
        normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def digest(value: Any) -> str:
    """SHA-256 (hex) of the canonical encoding."""
    return hashlib.sha256(canonical(value)).hexdigest()


def domain(purpose: str) -> bytes:
    if purpose not in PURPOSES:
        raise ValueError(f"unknown signature purpose {purpose!r}")
    return f"xirang/{purpose}/v1\n".encode()


def signing_bytes(purpose: str, value: Any) -> bytes:
    return domain(purpose) + canonical(value)


def unsigned(obj: dict[str, Any], field: str = "sig") -> dict[str, Any]:
    """The object without its signature field (what the signature covers)."""
    return {k: v for k, v in obj.items() if k != field}


class ScopedSigner:
    """A key capability limited to some Xirang purposes.

    It signs canonical values for its purposes only and never raw bytes, so a capability meant for world actions
    cannot sign a registry record or a grant, and a hosting capability can sign snapshots and nothing else.
    """

    __slots__ = ("__handle", "__purposes")

    def __init__(self, handle: SignerHandle, purposes: set[str] | frozenset[str]) -> None:
        unknown = set(purposes) - PURPOSES
        if unknown:
            raise ValueError(f"unknown signature purposes {sorted(unknown)}")
        self.__handle = handle
        self.__purposes = frozenset(purposes)

    @property
    def public_key(self) -> str:
        return self.__handle.public_key

    @property
    def purposes(self) -> frozenset[str]:
        return self.__purposes

    def __repr__(self) -> str:
        return f"ScopedSigner(public_key={self.public_key!r}, purposes={sorted(self.__purposes)})"

    __str__ = __repr__

    def __getstate__(self) -> None:
        raise TypeError("ScopedSigner cannot be serialized")

    async def sign(self, purpose: str, value: Any) -> str:
        """Base64 signature of `value` for `purpose` (PermissionError if this signer may not sign it)."""
        if purpose not in self.__purposes:
            raise PermissionError(f"this key capability may not sign {purpose!r} (only {sorted(self.__purposes)})")
        return b64(await self.__handle.sign(signing_bytes(purpose, value), purpose=f"xirang {purpose}"))


async def sign(signer: ScopedSigner, purpose: str, value: Any) -> str:
    """Base64 signature of `value` for `purpose`, with a signer scoped to that purpose."""
    if not isinstance(signer, ScopedSigner):
        raise TypeError("Xirang signatures need a ScopedSigner")
    return await signer.sign(purpose, value)


def check(public_key: str, purpose: str, value: Any, signature: Any) -> bool:
    """Does `signature` (base64) by `public_key` cover `value` for `purpose`? Never raises."""
    if not isinstance(signature, str) or not isinstance(public_key, str):
        return False
    try:
        sig = unb64(signature)
        data = signing_bytes(purpose, value)
    except (ValueError, TypeError, CanonError):
        return False
    return len(sig) == 64 and verify(public_key, data, sig)


def check_signed(public_key: str, purpose: str, obj: dict[str, Any], field: str = "sig") -> bool:
    """Verify an object that carries its own signature in `field`."""
    return isinstance(obj, dict) and check(public_key, purpose, unsigned(obj, field), obj.get(field))
