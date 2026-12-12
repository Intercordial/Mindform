"""Nostr for Mindform, in pure Python: secp256k1 and BIP-340 signatures, NIP-19 keys, NIP-01 events,
NIP-44 v2 encryption, NIP-59 gift wraps for NIP-17 messages, and the identity documents of a Mindform
(delegation certificate, revocation, succession; see docs/MindformSpec.md, "身份").

Everything here is the standard library. The arithmetic is not constant-time: fine for a handful of messages
on a machine the keys already live on, not for a signing service.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time

# ------------------------------------------------------------------------------------------------ secp256k1

P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)


def _double(p):
    x, y, z = p
    if not y:
        return (0, 1, 0)
    s = 4 * x * y * y % P
    m = 3 * x * x % P
    nx = (m * m - 2 * s) % P
    return nx, (m * (s - nx) - 8 * pow(y, 4, P)) % P, 2 * y * z % P


def _add(p, q):
    if not p[2]:
        return q
    if not q[2]:
        return p
    z1z1, z2z2 = p[2] * p[2] % P, q[2] * q[2] % P
    u1, u2 = p[0] * z2z2 % P, q[0] * z1z1 % P
    s1, s2 = p[1] * q[2] * z2z2 % P, q[1] * p[2] * z1z1 % P
    if u1 == u2:
        return _double(p) if s1 == s2 else (0, 1, 0)
    h, r = (u2 - u1) % P, (s2 - s1) % P
    hh = h * h % P
    hhh = h * hh % P
    v = u1 * hh % P
    nx = (r * r - hhh - 2 * v) % P
    return nx, (r * (v - nx) - s1 * hhh) % P, h * p[2] * q[2] % P


def _affine(p):
    if not p[2]:
        return None
    zi = pow(p[2], -1, P)
    return p[0] * zi * zi % P, p[1] * zi * zi * zi % P


def point_mul(k, point=G):
    """k·point in affine coordinates; None for the point at infinity."""
    result, addend = (0, 1, 0), (point[0], point[1], 1)
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _double(addend)
        k >>= 1
    return _affine(result)


def point_add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return _affine(_add((a[0], a[1], 1), (b[0], b[1], 1)))


def lift_x(x):
    """The point with x-coordinate x and an even y (BIP-340), or None."""
    if not 0 <= x < P:
        return None
    c = (pow(x, 3, P) + 7) % P
    y = pow(c, (P + 1) // 4, P)
    if y * y % P != c:
        return None
    return x, y if y % 2 == 0 else P - y


def _int(b):
    return int.from_bytes(b, "big")


def _bytes(i):
    return i.to_bytes(32, "big")


def _secret(sk):
    """A secret key as an integer in [1, N-1]; accepts 32 bytes, hex or an nsec."""
    if isinstance(sk, str):
        sk = decode_nsec(sk) if sk.startswith("nsec1") else bytes.fromhex(sk)
    d = _int(sk)
    if len(sk) != 32 or not 0 < d < N:
        raise ValueError("not a secret key")
    return d


# --------------------------------------------------------------------------------------------- BIP-340


def tagged_hash(tag, data):
    t = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(t + t + data).digest()


def public_key(sk):
    """The x-only public key of a secret key, as 64 hex characters."""
    return _bytes(point_mul(_secret(sk))[0]).hex()


def generate_key():
    """A new secret key, as 64 hex characters."""
    while True:
        sk = secrets.token_bytes(32)
        if 0 < _int(sk) < N:
            return sk.hex()


def schnorr_sign(sk, msg, aux=None):
    d0 = _secret(sk)
    pk = point_mul(d0)
    d = d0 if pk[1] % 2 == 0 else N - d0
    aux = os.urandom(32) if aux is None else aux
    t = _bytes(d ^ _int(tagged_hash("BIP0340/aux", aux)))
    k0 = _int(tagged_hash("BIP0340/nonce", t + _bytes(pk[0]) + msg)) % N
    if not k0:
        raise ValueError("nonce is zero")
    r = point_mul(k0)
    k = k0 if r[1] % 2 == 0 else N - k0
    e = _int(tagged_hash("BIP0340/challenge", _bytes(r[0]) + _bytes(pk[0]) + msg)) % N
    return _bytes(r[0]) + _bytes((k + e * d) % N)


def schnorr_verify(pk, msg, sig):
    """pk: 32 bytes x-only; sig: 64 bytes."""
    if len(pk) != 32 or len(sig) != 64:
        return False
    point = lift_x(_int(pk))
    r, s = _int(sig[:32]), _int(sig[32:])
    if point is None or r >= P or s >= N:
        return False
    e = _int(tagged_hash("BIP0340/challenge", sig[:32] + pk + msg)) % N
    rr = point_add(point_mul(s), point_mul(N - e, point))
    return rr is not None and rr[1] % 2 == 0 and rr[0] == r


# ------------------------------------------------------------------------------------------- NIP-19 bech32

_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values):
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (b >> i) & 1 else 0
    return chk


def _hrp_expand(hrp):
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convert(data, frombits, tobits, pad):
    acc = bits = 0
    out, maxv = [], (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if pad and bits:
        out.append((acc << (tobits - bits)) & maxv)
    elif not pad and (bits >= frombits or (acc << (tobits - bits)) & maxv):
        raise ValueError("bad padding")
    return out


def bech32_encode(hrp, data):
    words = _convert(data, 8, 5, True)
    poly = _polymod(_hrp_expand(hrp) + words + [0] * 6) ^ 1
    return hrp + "1" + "".join(_CHARSET[d] for d in words + [(poly >> 5 * (5 - i)) & 31 for i in range(6)])


def bech32_decode(text):
    """-> (hrp, bytes). Raises ValueError."""
    if text.lower() != text and text.upper() != text:
        raise ValueError("mixed case")
    text = text.lower()
    pos = text.rfind("1")
    if pos < 1 or pos + 7 > len(text) or any(c not in _CHARSET for c in text[pos + 1 :]):
        raise ValueError("not bech32")
    hrp, words = text[:pos], [_CHARSET.find(c) for c in text[pos + 1 :]]
    if _polymod(_hrp_expand(hrp) + words) != 1:
        raise ValueError("bad checksum")
    return hrp, bytes(_convert(words[:-6], 5, 8, False))


def npub(pk_hex):
    return bech32_encode("npub", bytes.fromhex(pk_hex))


def nsec(sk_hex):
    return bech32_encode("nsec", bytes.fromhex(sk_hex))


def decode_nsec(text):
    hrp, data = bech32_decode(text.strip())
    if hrp != "nsec" or len(data) != 32:
        raise ValueError("not an nsec")
    return data


def pubkey_hex(text):
    """An npub or 64 hex characters -> 64 lowercase hex characters, of a point on the curve. Raises ValueError."""
    text = (text or "").strip()
    if text.startswith("npub1"):
        hrp, data = bech32_decode(text)
        if hrp != "npub" or len(data) != 32:
            raise ValueError("not an npub")
        text = data.hex()
    if len(text) != 64 or lift_x(int(text, 16)) is None:
        raise ValueError("not a public key")
    return text.lower()


# ------------------------------------------------------------------------------------------ NIP-01 events


def serialize(event):
    return json.dumps(
        [0, event["pubkey"], event["created_at"], event["kind"], event["tags"], event["content"]],
        separators=(",", ":"),
        ensure_ascii=False,
    )


def event_id(event):
    return hashlib.sha256(serialize(event).encode()).hexdigest()


def sign_event(sk, kind, content, tags=(), created_at=None):
    event = {
        "pubkey": public_key(sk),
        "created_at": int(time.time()) if created_at is None else int(created_at),
        "kind": kind,
        "tags": [list(tag) for tag in tags],
        "content": content,
    }
    event["id"] = event_id(event)
    event["sig"] = schnorr_sign(sk, bytes.fromhex(event["id"])).hex()
    return event


def _hex(value, length):
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def well_formed(event):
    return (
        isinstance(event, dict)
        and _hex(event.get("id"), 64)
        and _hex(event.get("pubkey"), 64)
        and isinstance(event.get("created_at"), int)
        and isinstance(event.get("kind"), int)
        and isinstance(event.get("tags"), list)
        and all(isinstance(t, list) and all(isinstance(v, str) for v in t) for t in event["tags"])
        and isinstance(event.get("content"), str)
    )


def verify_event(event):
    """The event is well formed, its ID is its hash and its signature is its author's."""
    if not well_formed(event) or not _hex(event.get("sig"), 128) or event_id(event) != event["id"]:
        return False
    return schnorr_verify(bytes.fromhex(event["pubkey"]), bytes.fromhex(event["id"]), bytes.fromhex(event["sig"]))


def tag(event, name):
    """The first value of the first tag called `name`, or None."""
    return next((t[1] for t in event.get("tags", []) if len(t) > 1 and t[0] == name), None)


# ------------------------------------------------------------------------------------------- NIP-44 v2


def conversation_key(sk, pk_hex):
    """HKDF-extract(salt "nip44-v2", the shared x). Raises ValueError for a bad key on either side."""
    point = lift_x(int(pk_hex, 16)) if _hex(pk_hex.lower(), 64) else None
    if point is None:
        raise ValueError("not a public key")
    shared = point_mul(_secret(sk), point)
    return hmac.new(b"nip44-v2", _bytes(shared[0]), hashlib.sha256).digest()


def message_keys(conversation, nonce):
    """HKDF-expand(conversation key, info nonce, 76) -> (chacha key, chacha nonce, hmac key)."""
    okm, block = b"", b""
    for counter in range(1, 4):
        block = hmac.new(conversation, block + nonce + bytes([counter]), hashlib.sha256).digest()
        okm += block
    return okm[:32], okm[32:44], okm[44:76]


def padded_length(n):
    if n <= 32:
        return 32
    step = 1 << (n - 1).bit_length()
    chunk = 32 if step <= 256 else step // 8
    return chunk * ((n - 1) // chunk + 1)


def _rotl(v, c):
    return ((v << c) & 0xFFFFFFFF) | (v >> (32 - c))


def _chacha_block(key_words, counter, nonce_words):
    state = [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574, *key_words, counter, *nonce_words]
    x = list(state)
    for _ in range(10):
        for a, b, c, d in ((0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
                           (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14)):  # fmt: skip
            x[a] = (x[a] + x[b]) & 0xFFFFFFFF
            x[d] = _rotl(x[d] ^ x[a], 16)
            x[c] = (x[c] + x[d]) & 0xFFFFFFFF
            x[b] = _rotl(x[b] ^ x[c], 12)
            x[a] = (x[a] + x[b]) & 0xFFFFFFFF
            x[d] = _rotl(x[d] ^ x[a], 8)
            x[c] = (x[c] + x[d]) & 0xFFFFFFFF
            x[b] = _rotl(x[b] ^ x[c], 7)
    return struct.pack("<16I", *((x[i] + state[i]) & 0xFFFFFFFF for i in range(16)))


def chacha20(key, nonce, data):
    """ChaCha20 (RFC 8439), counter from 0."""
    key_words, nonce_words = struct.unpack("<8I", key), struct.unpack("<3I", nonce)
    stream = b"".join(_chacha_block(key_words, i, nonce_words) for i in range((len(data) + 63) // 64))
    return (int.from_bytes(data, "little") ^ int.from_bytes(stream[: len(data)], "little")).to_bytes(len(data), "little")


def nip44_encrypt(plaintext, conversation, nonce=None):
    data = plaintext.encode()
    if not 1 <= len(data) <= 65535:
        raise ValueError("plaintext must be 1 to 65535 bytes")
    nonce = os.urandom(32) if nonce is None else nonce
    ckey, cnonce, hkey = message_keys(conversation, nonce)
    padded = struct.pack(">H", len(data)) + data + bytes(padded_length(len(data)) - len(data))
    ciphertext = chacha20(ckey, cnonce, padded)
    mac = hmac.new(hkey, nonce + ciphertext, hashlib.sha256).digest()
    return base64.b64encode(b"\x02" + nonce + ciphertext + mac).decode()


def nip44_decrypt(payload, conversation):
    """Raises ValueError for anything but a payload made with this conversation key."""
    if not payload or payload[0] == "#":
        raise ValueError("unknown encryption version")
    if not 132 <= len(payload) <= 87472:
        raise ValueError("invalid payload size")
    try:
        data = base64.b64decode(payload, validate=True)
    except ValueError:
        raise ValueError("invalid base64") from None
    if not 99 <= len(data) <= 65603 or data[0] != 2:
        raise ValueError("unknown version or invalid size")
    nonce, ciphertext, mac = data[1:33], data[33:-32], data[-32:]
    ckey, cnonce, hkey = message_keys(conversation, nonce)
    if not hmac.compare_digest(hmac.new(hkey, nonce + ciphertext, hashlib.sha256).digest(), mac):
        raise ValueError("invalid MAC")
    padded = chacha20(ckey, cnonce, ciphertext)
    length = struct.unpack(">H", padded[:2])[0]
    if not length or len(padded) != 2 + padded_length(length) or any(padded[2 + length :]):
        raise ValueError("invalid padding")
    return padded[2 : 2 + length].decode()


# ---------------------------------------------------------------------------------- NIP-59 and NIP-17

KIND_SEAL, KIND_WRAP, KIND_CHAT = 13, 1059, 14
TWO_DAYS = 2 * 24 * 3600


def _past():
    """A time up to two days back: wraps and seals do not tell when they were made."""
    return int(time.time()) - secrets.randbelow(TWO_DAYS)


def rumor(pk_hex, kind, content, tags=(), created_at=None):
    """An unsigned event: deniable once it is out of its seal."""
    event = {
        "pubkey": pk_hex,
        "created_at": int(time.time()) if created_at is None else created_at,
        "kind": kind,
        "tags": [list(t) for t in tags],
        "content": content,
    }
    event["id"] = event_id(event)
    return event


def wrap(sender_sk, recipient_pk, inner):
    """Seal a rumor with the sender's key and gift-wrap it for one recipient with a fresh key -> kind 1059."""
    seal = sign_event(
        sender_sk, KIND_SEAL, nip44_encrypt(json.dumps(inner, ensure_ascii=False), conversation_key(sender_sk, recipient_pk)),
        created_at=_past(),
    )  # fmt: skip
    once = generate_key()
    return sign_event(
        once, KIND_WRAP, nip44_encrypt(json.dumps(seal, ensure_ascii=False), conversation_key(once, recipient_pk)),
        tags=[["p", recipient_pk]], created_at=_past(),
    )  # fmt: skip


def unwrap(recipient_sk, gift):
    """Open a gift wrap -> the rumor, whose `pubkey` is the sealer's: proven by the seal's signature.
    Raises ValueError for anything that is not a gift wrap for this key, sealed by the author of its rumor."""
    if not isinstance(gift, dict) or gift.get("kind") != KIND_WRAP or not verify_event(gift):
        raise ValueError("not a gift wrap")
    if tag(gift, "p") != public_key(recipient_sk):
        raise ValueError("not addressed to this key")
    try:
        seal = json.loads(nip44_decrypt(gift["content"], conversation_key(recipient_sk, gift["pubkey"])))
    except ValueError as exc:
        raise ValueError(f"cannot open the wrap: {exc}") from None
    if not isinstance(seal, dict) or seal.get("kind") != KIND_SEAL or not verify_event(seal):
        raise ValueError("not a seal")
    try:
        inner = json.loads(nip44_decrypt(seal["content"], conversation_key(recipient_sk, seal["pubkey"])))
    except ValueError as exc:
        raise ValueError(f"cannot open the seal: {exc}") from None
    if not well_formed(inner) or inner["pubkey"] != seal["pubkey"] or event_id(inner) != inner["id"]:
        raise ValueError("the rumor is not the sealer's")
    return inner


# --------------------------------------------------------------------------------- Mindform identity

KIND_DELEGATION = 30570  # addressable: the owner's latest certificate for a key replaces the earlier one
KIND_REVOCATION = 1570
KIND_SUCCESSION = 1571
SKEW = 600  # seconds a clock may be ahead


def _content(event):
    try:
        body = json.loads(event["content"])
    except ValueError:
        return None
    return body if isinstance(body, dict) and body.get("v") == 1 else None


def delegation(owner_sk, mind_pk, scopes=("chat",), days=365, issued=None):
    """The owner's certificate that the key `mind_pk` is their Mindform's."""
    issued = int(time.time()) if issued is None else int(issued)
    expires = issued + int(days * 86400)
    owner_pk = public_key(owner_sk)
    body = {"v": 1, "mindform": npub(mind_pk), "owner": npub(owner_pk), "scopes": list(scopes), "issued": issued, "expires": expires}
    tags = [["d", mind_pk], ["p", mind_pk], ["expiration", str(expires)], ["alt", f"Mindform delegation: {body['owner']} -> {body['mindform']}"]]
    return sign_event(owner_sk, KIND_DELEGATION, json.dumps(body, separators=(",", ":")), tags, created_at=issued)


def revocation(owner_sk, mind_pk, reason="", at=None):
    """The owner withdraws every certificate they issued for `mind_pk` up to now."""
    owner_pk = public_key(owner_sk)
    body = {"v": 1, "mindform": npub(mind_pk), "owner": npub(owner_pk), "reason": reason}
    tags = [["p", mind_pk], ["alt", f"Mindform key revoked by {body['owner']}: {body['mindform']}"]]
    return sign_event(owner_sk, KIND_REVOCATION, json.dumps(body, separators=(",", ":"), ensure_ascii=False), tags, created_at=at)


def succession(old_sk, new_pk, at=None):
    """The old key of a Mindform names its new key."""
    body = {"v": 1, "old": npub(public_key(old_sk)), "new": npub(new_pk)}
    tags = [["p", new_pk], ["alt", f"Mindform key {body['old']} is now {body['new']}"]]
    return sign_event(old_sk, KIND_SUCCESSION, json.dumps(body, separators=(",", ":")), tags, created_at=at)


def revokes(revocation_event, certificate):
    """Does this revocation void this certificate? Same owner, same key, made no earlier than the certificate."""
    body = _content(revocation_event) if verify_event(revocation_event) else None
    return bool(
        body
        and revocation_event["kind"] == KIND_REVOCATION
        and revocation_event["pubkey"] == certificate["pubkey"]
        and tag(revocation_event, "p") == tag(certificate, "d")
        and revocation_event["created_at"] >= certificate["created_at"]
    )


class Invalid(ValueError):
    pass


def check_delegation(cert, mind_pk=None, owner_pk=None, now=None, revocations=()):
    """-> {"mindform", "owner", "scopes", "issued", "expires"} (keys as hex) of a valid certificate.
    Raises Invalid with the reason: bad signature or form, another key or owner, not yet valid, expired, revoked."""
    now = time.time() if now is None else now
    if not isinstance(cert, dict) or cert.get("kind") != KIND_DELEGATION or not verify_event(cert):
        raise Invalid("not a signed delegation certificate")
    body = _content(cert)
    try:
        mind, owner = pubkey_hex(body["mindform"]), pubkey_hex(body["owner"])
        scopes, issued, expires = body["scopes"], body["issued"], body["expires"]
    except (TypeError, KeyError, ValueError):
        raise Invalid("malformed certificate") from None
    if owner != cert["pubkey"] or mind != tag(cert, "d") or mind != tag(cert, "p") or issued != cert["created_at"]:
        raise Invalid("the certificate contradicts itself")
    if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes) or not isinstance(expires, int):
        raise Invalid("malformed certificate")
    if mind_pk is not None and mind != mind_pk:
        raise Invalid("the certificate is for another key")
    if owner_pk is not None and owner != owner_pk:
        raise Invalid("the certificate is by another owner")
    if issued > now + SKEW:
        raise Invalid("the certificate is not valid yet")
    if expires <= now:
        raise Invalid("the certificate has expired")
    if any(revokes(r, cert) for r in revocations):
        raise Invalid("the key was revoked")
    return {"mindform": mind, "owner": owner, "scopes": scopes, "issued": issued, "expires": expires}


def check_succession(event):
    """-> (old hex, new hex) of a valid succession. Raises Invalid."""
    body = _content(event) if isinstance(event, dict) and event.get("kind") == KIND_SUCCESSION and verify_event(event) else None
    try:
        old, new = pubkey_hex(body["old"]), pubkey_hex(body["new"])
    except (TypeError, KeyError, ValueError):
        raise Invalid("not a signed succession") from None
    if old != event["pubkey"] or new != tag(event, "p"):
        raise Invalid("the succession contradicts itself")
    return old, new


# ------------------------------------------------------------------------------------- masters of a Mindform

KIND_MASTER = 30571  # addressable: the owner's latest grant for a subject replaces the earlier one
KIND_MASTER_WITHDRAWN = 1572


def _subject(body):
    """What a grant or a withdrawal is about: a key in hex, or `invite:<id>`. Raises as its parts do."""
    if "master" in body:
        return pubkey_hex(body["master"])
    if not isinstance(body["invite"], str) or not body["invite"]:
        raise ValueError("no subject")
    return "invite:" + body["invite"]


def master_grant(owner_sk, mind_pk, master_pk=None, invite=None, days=365, issued=None):
    """The owner's grant that, to the Mindform `mind_pk`, a key is a master like the owner: the key `master_pk`,
    or the key of whoever redeems the invitation `invite` (its id) while the grant holds."""
    issued = int(time.time()) if issued is None else int(issued)
    expires = issued + int(days * 86400)
    owner = npub(public_key(owner_sk))
    body = {"v": 1, "mindform": npub(mind_pk), "owner": owner, **({"master": npub(master_pk)} if master_pk else {"invite": invite}), "issued": issued, "expires": expires}
    whom = body.get("master") or f"whoever redeems invitation {invite[:12]}"
    tags = [["d", f"{mind_pk}:{_subject(body)}"], ["p", mind_pk], ["expiration", str(expires)], ["alt", f"Mindform master: {owner} lets {whom} be a master of {body['mindform']}"]]
    return sign_event(owner_sk, KIND_MASTER, json.dumps(body, separators=(",", ":")), tags, created_at=issued)


def master_withdrawal(owner_sk, mind_pk, master_pk=None, invite=None, at=None):
    """The owner withdraws every grant up to now that made a key, or an invitation, a master's of `mind_pk`."""
    owner = npub(public_key(owner_sk))
    body = {"v": 1, "mindform": npub(mind_pk), "owner": owner, **({"master": npub(master_pk)} if master_pk else {"invite": invite})}
    tags = [["p", mind_pk], ["alt", f"Mindform master withdrawn by {owner} for {body['mindform']}"]]
    return sign_event(owner_sk, KIND_MASTER_WITHDRAWN, json.dumps(body, separators=(",", ":")), tags, created_at=at)


def withdraws(event, grant, master_pk=None):
    """Does this event void this grant? A withdrawal by the same owner, for the same Mindform and the same subject
    (or, for the grant of an invitation, for the key `master_pk` that redeemed it), or the owner's revocation of
    the master's key; made no earlier than the grant."""
    if not isinstance(event, dict) or not verify_event(event) or event["pubkey"] != grant["pubkey"] or event["created_at"] < grant["created_at"]:
        return False
    body, granted = _content(event), _content(grant)
    try:
        subject = _subject(granted)
        keys = {subject, master_pk} - {None}
        if event["kind"] == KIND_REVOCATION:
            return tag(event, "p") in keys
        return event["kind"] == KIND_MASTER_WITHDRAWN and body["mindform"] == granted["mindform"] and _subject(body) in keys
    except (TypeError, KeyError, ValueError):
        return False


def check_master(grant, mind_pk, owner_pk, now=None, withdrawals=(), master_pk=None):
    """-> {"master": key in hex or None, "invite": id or None, "issued", "expires"} of a valid grant by `owner_pk`
    for the Mindform `mind_pk`. `now` is when it has to hold (for an invitation: when it was redeemed), and
    `master_pk` the key that redeemed an invitation. Raises Invalid with the reason."""
    now = time.time() if now is None else now
    if not isinstance(grant, dict) or grant.get("kind") != KIND_MASTER or not verify_event(grant):
        raise Invalid("not a signed grant")
    body = _content(grant)
    try:
        mind, owner, subject = pubkey_hex(body["mindform"]), pubkey_hex(body["owner"]), _subject(body)
        issued, expires = body["issued"], body["expires"]
    except (TypeError, KeyError, ValueError):
        raise Invalid("malformed grant") from None
    if owner != grant["pubkey"] or tag(grant, "d") != f"{mind}:{subject}" or mind != tag(grant, "p") or issued != grant["created_at"] or not isinstance(expires, int):
        raise Invalid("the grant contradicts itself")
    if mind != mind_pk:
        raise Invalid("the grant is for another Mindform")
    if owner != owner_pk:
        raise Invalid("the grant is by another owner")
    if issued > now + SKEW:
        raise Invalid("the grant is not valid yet")
    if expires <= now:
        raise Invalid("the grant has expired")
    if any(withdraws(w, grant, master_pk) for w in withdrawals):
        raise Invalid("the grant was withdrawn")
    invite = subject.removeprefix("invite:") if subject.startswith("invite:") else None
    return {"master": None if invite else subject, "invite": invite, "issued": issued, "expires": expires}
