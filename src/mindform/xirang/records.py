"""Registry records: the fixed grammar of [X-2], keys, endpoints and reason codes (design M7 section 3.1).

Every record is a JSON object with a fixed set of fields, each of a fixed type with a strict grammar and a bounded
length. A missing, extra or ill-formed field makes the whole record `malformed`. The registry stores nothing else:
no free text, no media. The signature covers the record without `sig` (`canon.sign(signer, "record", ...)`).
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from typing import TYPE_CHECKING, Any

from nacl.bindings import crypto_core_ed25519_is_valid_point

from mindform.xirang import canon
from mindform.xirang.canon import CanonError, ScopedSigner
from mindform.xirang.geometry import is_plot

if TYPE_CHECKING:
    from mindform.xirang.registry import Genesis

# fields besides the common type, world, signer, seq, sig
FIELDS: dict[str, tuple[str, ...]] = {
    "claim": ("plot", "endpoint"),
    "update": ("plot", "endpoint"),
    "transfer": ("plot", "to", "snapshot"),
    "cancel": ("plot",),
    "accept": ("plot", "endpoint"),
    "release": ("plot", "snapshot"),
    "restore": ("plot", "endpoint"),
    "lapse": ("plot", "evidence"),  # signed by the genesis prober only
    "suspend": ("target", "reason"),
    "unsuspend": ("target", "reason"),
    "publish": ("doc", "version", "hash"),
    "certify": ("agent", "issued", "expires", "consent"),  # signed by the operator; consent signed by the agent
}
TYPES = tuple(FIELDS)
COMMON = ("type", "world", "signer", "seq", "sig")
REASONS = (
    "illegal_content",
    "abuse",
    "spam",
    "malware",
    "impersonation",
    "copyright",
    "privacy",
    "security",
    "appeal_granted",
    "mistake",
)
PROBE_CODES = ("ok", "unreachable", "refused", "timeout", "bad_snapshot", "wrong_holder")
FAILURE_CODES = PROBE_CODES[1:]
DOCS = ("vocab", "denylist")
EVIDENCE_FIELDS = frozenset({"first", "last", "count", "max_gap", "codes", "probes", "snapshot"})
CODES = (
    "malformed",
    "wrong_world",
    "bad_signature",
    "suspended",
    "stale_seq",
    "rate_limited",
    "not_entitled",
    "invalid",
)

MAX_RECORD_BYTES = 2048
MAX_ENDPOINT_BYTES = 200
MAX_SAFE = canon.MAX_SAFE
MAX_VERSION = 2**31
MAX_COUNT = 2**31
MAX_CERT_S = 366 * 86400
# \Z, not $: "$" also matches before a final newline, which would let "...\n" through the grammar [X-2]
WORLD_RE = re.compile(r"^[0-9a-f]{16}\Z")
HASH_RE = re.compile(r"^[0-9a-f]{64}\Z")
ENDPOINT_PATTERN = r"^(wss?)://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::([0-9]{1,5}))?(/[A-Za-z0-9/_.-]*)?\Z"
ENDPOINT_RE = re.compile(ENDPOINT_PATTERN)
LOOSE_ENDPOINT_RE = re.compile(ENDPOINT_PATTERN.replace("(wss?)", "((?i:wss?))"))  # for normalize_endpoint
LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
IPV4_RE = re.compile(r"^(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){3}\Z")
DEFAULT_PORT = {"ws": 80, "wss": 443}
# Addresses a public genesis refuses. A fixed list (IANA special-purpose registries), not ipaddress.is_global, whose
# answers change between Python versions: the grammar must stay the same for a log to replay [X-9].
NON_PUBLIC_V4 = tuple(
    ipaddress.IPv4Network(n)
    for n in (
        "0.0.0.0/8",  # "this network"
        "10.0.0.0/8",
        "100.64.0.0/10",  # carrier-grade NAT
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, broadcast
    )
)
PUBLIC_V6 = ipaddress.IPv6Network("2000::/3")  # global unicast; everything else (::1, ::ffff:0:0/96, NAT64, ULA,
# link-local, multicast, discard, ...) is refused
NON_PUBLIC_V6 = tuple(
    ipaddress.IPv6Network(n)
    for n in (
        "2001::/23",  # IETF protocol assignments (Teredo, benchmarking, ...)
        "2001:db8::/32",  # documentation
        "2002::/16",  # 6to4: embeds an IPv4 address
        "3fff::/20",  # documentation
    )
)


class Rejected(Exception):
    """A record (or document) the registry refuses; `code` is one of CODES."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


# ---- field grammars ---------------------------------------------------------------------------
def _canonical_b64(value: Any, size: int) -> bytes | None:
    """The bytes of a canonical base64 string of exactly `size` bytes, else None."""
    if not isinstance(value, str) or len(value) != 4 * ((size + 2) // 3) or not value.isascii():
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) != size or base64.b64encode(raw).decode("ascii") != value:
        return None
    return raw


def valid_key(value: Any) -> bool:
    """An Ed25519 public key: canonical base64 of 32 bytes, a valid point of the main subgroup, not of small order."""
    raw = _canonical_b64(value, 32)
    return raw is not None and bool(crypto_core_ed25519_is_valid_point(raw))


def valid_sig(value: Any) -> bool:
    """Canonical base64 of 64 bytes (whether it verifies is checked separately)."""
    return _canonical_b64(value, 64) is not None


def valid_hash(value: Any) -> bool:
    return isinstance(value, str) and HASH_RE.match(value) is not None


def int_in(value: Any, lo: int, hi: int) -> bool:
    """An integer (not a bool) with lo <= value < hi."""
    return isinstance(value, int) and not isinstance(value, bool) and lo <= value < hi


def valid_time(value: Any) -> bool:
    return int_in(value, 0, MAX_SAFE)


def _dns_name(host: str) -> bool:
    if len(host) > 253:
        return False
    labels = host.split(".")
    return all(LABEL_RE.match(label) for label in labels) and not labels[-1].isdigit()


IPV4_MAPPED = ipaddress.IPv6Network("::ffff:0:0/96")


def _host_problem(host: str, local: bool) -> str | None:
    """Why `host` (already in canonical form) is not acceptable, or None."""
    if host.startswith("["):
        try:
            ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return "bad IPv6 address"
        if ip in IPV4_MAPPED:  # (whose compressed form differs between Python versions: no replay could rely on it)
            return "an IPv4-mapped IPv6 address is not an endpoint host (write the IPv4 address)"
        if f"[{ip.compressed}]" != host:
            return "IPv6 address not in its compressed lower-case form"
    elif IPV4_RE.match(host):
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            return "bad IPv4 address"
    elif _dns_name(host):
        if not local and (host == "localhost" or host.endswith(".localhost")):
            return "localhost is not a public endpoint"
        return None
    else:
        return "host is not a lower-case DNS name, dotted IPv4 address or [IPv6] address"
    if not local and not public_address(ip):
        return "loopback, private, link-local and other non-public addresses need a local genesis"
    return None


def public_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """May a public genesis name this address (a fixed rule, the same on every Python version)?"""
    if isinstance(ip, ipaddress.IPv4Address):
        return not any(ip in net for net in NON_PUBLIC_V4)
    return ip in PUBLIC_V6 and not any(ip in net for net in NON_PUBLIC_V6)


def endpoint_problem(value: Any, local: bool = False) -> str | None:
    """Why `value` is not an endpoint in canonical form (None if it is one). Without `local`, only public hosts."""
    if not isinstance(value, str):
        return "not a string"
    if len(value.encode("utf-8")) > MAX_ENDPOINT_BYTES:
        return f"longer than {MAX_ENDPOINT_BYTES} bytes"
    m = ENDPOINT_RE.match(value)
    if not m:
        return "not ws[s]://host[:port][/path]"
    _scheme, host, port = m.group(1), m.group(2), m.group(3)
    if host != host.lower():
        return "host must be lower case"
    if port is not None:
        if port != str(int(port)) or not 1 <= int(port) <= 65535:
            return "port must be 1..65535 without leading zeros"
        if int(port) == DEFAULT_PORT[_scheme]:
            return "the scheme's default port must be left out"
    return _host_problem(host, local)


def valid_endpoint(value: Any, local: bool = False) -> bool:
    return endpoint_problem(value, local) is None


def normalize_endpoint(value: str, local: bool = True) -> str:
    """The canonical form of an endpoint URL (lower-case scheme and host, compressed IPv6, no default port, no
    leading zeros in the port); ValueError if it is not an acceptable endpoint."""
    m = LOOSE_ENDPOINT_RE.match(value.strip()) if isinstance(value, str) else None
    if not m:
        raise ValueError(f"not an endpoint (ws[s]://host[:port][/path]): {value!r}")
    scheme, host, port, path = m.group(1).lower(), m.group(2).lower(), m.group(3), m.group(4) or ""
    if host.startswith("["):
        try:
            host = f"[{ipaddress.IPv6Address(host[1:-1]).compressed}]"
        except ValueError as e:
            raise ValueError(f"bad IPv6 address in {value!r}") from e
    netloc = host
    if port is not None:
        n = int(port)
        if n != DEFAULT_PORT[scheme]:
            netloc = f"{host}:{n}"
    url = f"{scheme}://{netloc}{path}"
    problem = endpoint_problem(url, local)
    if problem:
        raise ValueError(f"bad endpoint {value!r}: {problem}")
    return url


def _target_problem(value: Any) -> str | None:
    if not isinstance(value, dict) or len(value) != 1:
        return "target must be {plot: [i, j]} or {key: KEY}"
    if "plot" in value:
        return None if is_plot(value["plot"]) else "bad target plot"
    if "key" in value:
        return None if valid_key(value["key"]) else "bad target key"
    return "target must be {plot: [i, j]} or {key: KEY}"


def _evidence_problem(value: Any) -> str | None:
    if not isinstance(value, dict) or set(value) != EVIDENCE_FIELDS:
        return f"evidence must have exactly the fields {sorted(EVIDENCE_FIELDS)}"
    for name in ("first", "last", "max_gap"):
        if not valid_time(value[name]):
            return f"evidence.{name} must be a non-negative integer"
    if not int_in(value["count"], 0, MAX_COUNT):
        return "evidence.count must be a non-negative integer"
    codes = value["codes"]
    if not isinstance(codes, dict) or not all(
        isinstance(k, str) and k in PROBE_CODES and int_in(n, 0, MAX_COUNT) for k, n in codes.items()
    ):
        return "evidence.codes must map probe codes to counts"
    if not valid_hash(value["probes"]):
        return "evidence.probes must be a hash"
    if value["snapshot"] is not None and not valid_hash(value["snapshot"]):
        return "evidence.snapshot must be a hash or null"
    return None


def _field_problem(name: str, value: Any, record: dict[str, Any], local: bool) -> str | None:
    if name == "world":
        ok = isinstance(value, str) and WORLD_RE.match(value) is not None
    elif name == "plot":
        ok = is_plot(value)
    elif name == "endpoint":
        return endpoint_problem(value, local)
    elif name in ("signer", "to", "agent"):
        ok = valid_key(value)
    elif name == "seq":
        ok = int_in(value, 1, MAX_SAFE)
    elif name == "sig":
        ok = valid_sig(value)
    elif name == "target":
        return _target_problem(value)
    elif name == "reason":
        ok = isinstance(value, str) and value in REASONS
    elif name == "doc":
        ok = isinstance(value, str) and value in DOCS
    elif name == "version":
        ok = int_in(value, 1, MAX_VERSION)
    elif name == "hash":
        ok = valid_hash(value)
    elif name == "snapshot":
        ok = value is None or valid_hash(value)
    elif name == "consent":
        ok = valid_sig(value)
    elif name == "issued":
        ok = valid_time(value)
    elif name == "expires":
        issued = record.get("issued")
        ok = valid_time(value) and valid_time(issued) and issued < value <= issued + MAX_CERT_S
    elif name == "evidence":
        return _evidence_problem(value)
    else:  # pragma: no cover - FIELDS and this function list the same names
        return "unknown field"
    return None if ok else "ill-formed"


def validate(record: Any, genesis: Genesis) -> None:
    """Raise Rejected("malformed", why) unless `record` follows the record grammar exactly ([X-2])."""
    if not isinstance(record, dict) or not all(isinstance(k, str) for k in record):
        raise Rejected("malformed", "a record is a JSON object")
    kind = record.get("type")
    if not isinstance(kind, str) or kind not in FIELDS:
        raise Rejected("malformed", f"type must be one of {', '.join(TYPES)}")
    expected = set(COMMON) | set(FIELDS[kind])
    if set(record) != expected:
        missing, extra = sorted(expected - set(record)), sorted(set(record) - expected)
        raise Rejected("malformed", f"{kind}: missing {missing}, unexpected {extra}")
    for name in sorted(expected - {"type"}):
        problem = _field_problem(name, record[name], record, genesis.local)
        if problem:
            raise Rejected("malformed", f"{kind}.{name}: {problem}")
    try:
        size = len(canon.canonical(record))
    except CanonError as e:
        raise Rejected("malformed", str(e)) from e
    if size > MAX_RECORD_BYTES:
        raise Rejected("malformed", f"canonical record longer than {MAX_RECORD_BYTES} bytes")


def make(type: str, **fields: Any) -> dict[str, Any]:
    """An unsigned record of `type` (fields: world and the type's own fields; tuples become lists)."""
    if type not in FIELDS:
        raise ValueError(f"unknown record type {type!r}")
    expected = {"world", *FIELDS[type]}
    if set(fields) != expected:
        raise ValueError(f"{type} needs exactly the fields {sorted(expected)}, got {sorted(fields)}")
    return {"type": type, **canon.normalize(fields)}


async def sign_record(signer: ScopedSigner, record: dict[str, Any], seq: int) -> dict[str, Any]:
    """The record with `signer`, `seq` and `sig` filled in (a signature for the purpose "record")."""
    body = {k: v for k, v in record.items() if k not in ("signer", "seq", "sig")}
    body = {**body, "signer": signer.public_key, "seq": seq}
    return {**body, "sig": await canon.sign(signer, "record", body)}
