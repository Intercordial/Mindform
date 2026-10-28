"""Registry record grammar [X-2]: fixed fields, strict types, keys, endpoints. Also the shared test helpers of the
registry tests (keys, genesis, signed records)."""

from __future__ import annotations

import base64
import copy
import hashlib
import random
from typing import Any

import pytest
from nacl.signing import SigningKey

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.keys import Signer, b64
from mindform.xirang import records
from mindform.xirang.records import FIELDS, Rejected, make, normalize_endpoint, sign_record, valid_endpoint, valid_key
from mindform.xirang.registry import Genesis, make_genesis

# ---- shared helpers (imported by test_registry, test_node, test_regclient) -----------------------------
T0 = 1_800_000_000
ENDPOINT = "ws://127.0.0.1:8773/xirang"
OTHER_ENDPOINT = "ws://127.0.0.1:8774/xirang"
PURPOSES = {"record", "snapshot", "vocab", "denylist", "session", "cert"}


def key(name: str) -> ScopedSigner:
    """A deterministic test key (from its name) able to sign everything the registry tests need."""
    signer = Signer(SigningKey(hashlib.sha256(name.encode()).digest()), {"*": "auto"})
    return ScopedSigner(signer.handle("test"), PURPOSES)


STEWARD, PROBER, ALICE, BOB, CAROL, DAVE = (key(n) for n in ("steward", "prober", "alice", "bob", "carol", "dave"))


def genesis_doc(**params: int) -> dict[str, Any]:
    return make_genesis(STEWARD.public_key, PROBER.public_key, ENDPOINT, time=T0, params=params)


WORLD = Genesis.parse(genesis_doc()).world


async def signed(signer: ScopedSigner, type: str, seq: int, world: str = WORLD, **fields: Any) -> dict[str, Any]:
    return await sign_record(signer, make(type, world=world, **fields), seq)


async def snapshot_of(holder: ScopedSigner, plot: tuple[int, int], version: int = 1) -> dict[str, Any]:
    """A minimal holder-signed snapshot (enough for the registry's structural and signature checks)."""
    body = {
        "plot": list(plot),
        "version": version,
        "time": T0,
        "holder": holder.public_key,
        "info": {"plot": list(plot), "version": version},
        "states": {},
        "writers": {},
    }
    return {**body, "sig": await canon.sign(holder, "snapshot", body)}


def evidence(first: int, last: int, count: int, *, max_gap: int = 3600, codes: dict | None = None, snap=None):
    return {
        "first": first,
        "last": last,
        "count": count,
        "max_gap": max_gap,
        "codes": codes if codes is not None else {"unreachable": count},
        "probes": "0" * 64,
        "snapshot": snap,
    }


# ---- samples ---------------------------------------------------------------------------------------
GENESIS = Genesis.parse(genesis_doc())
FAKE_SIG = b64(bytes(64))
HASH = "ab" * 32
SAMPLE_FIELDS: dict[str, Any] = {
    "plot": [1, -2],
    "endpoint": "wss://plots.example.org/xirang",
    "to": BOB.public_key,
    "snapshot": HASH,
    "evidence": evidence(T0, T0 + 7200, 2),
    "target": {"plot": [1, 0]},
    "reason": "spam",
    "doc": "vocab",
    "version": 3,
    "hash": HASH,
    "agent": BOB.public_key,
    "issued": T0,
    "expires": T0 + 30 * 86400,
    "consent": FAKE_SIG,
}


def sample(type: str) -> dict[str, Any]:
    r = {"type": type, "world": WORLD, "signer": ALICE.public_key, "seq": 1, "sig": FAKE_SIG}
    r.update({f: copy.deepcopy(SAMPLE_FIELDS[f]) for f in FIELDS[type]})
    return r


def malformed(record: Any, genesis: Genesis = GENESIS) -> bool:
    try:
        records.validate(record, genesis)
    except Rejected as e:
        assert e.code == "malformed"
        return True
    return False


PAIRS = [(t, f) for t in FIELDS for f in (*records.COMMON, *FIELDS[t]) if f != "type"]
GENERIC_BAD = [True, False, 1.5, "", [], {}, 2**53, -1, "x" * 300, [0, 0, 0], {"a": 1}]
SMALL_ORDER = [bytes(32), bytes([1]) + bytes(31), bytes([0xEC]) + b"\xff" * 30 + b"\x7f"]
SPECIFIC_BAD: dict[str, list[Any]] = {
    "world": ["A" * 16, "0" * 15, "0" * 17, "g" * 16, WORLD + "\n"],
    "plot": [[1, True], [2**31, 0], [0, -(2**31)], [1.0, 0], ["1", 0], [1], (1, 2, 3)],
    "endpoint": [
        "http://example.org",
        "ws://Example.org",
        "ws://example.org:80",
        "wss://example.org:443",
        "ws://example.org:0",
        "ws://example.org:65536",
        "ws://example.org:08773",
        "ws://127.1",
        "ws://2130706433",
        "ws://1.2.3.04",
        "ws://a..org",
        "ws://-a.org",
        "ws://a-.org",
        "ws://example.org/x?q=1",
        "ws://example.org/#x",
        "ws://user@example.org",
        "ws://example.org/ü",
        "ws://" + "a" * 64 + ".org",
        "ws://example.org/" + "x" * 200,
        "ws://[::1",
        "ws://example.org\n",  # "$" would let a final newline through
        "ws://example.org/x\n",
        "ws://127.0.0.1:8773\n",
    ],
    "signer": [base64.b64encode(p).decode() for p in SMALL_ORDER]
    + [ALICE.public_key[:-1], ALICE.public_key + "=", b64(bytes(31)), b64(b"\xff" * 32)],
    "seq": [0, 2**53, "1", 1.0],
    "sig": [FAKE_SIG[:-2], b64(bytes(63)), b64(bytes(65)), "!" * 88],
    "target": [{"plot": [0, 0], "key": BOB.public_key}, {"plots": [0, 0]}, {"key": "abc"}, {"plot": [0]}],
    "reason": ["other", "SPAM"],
    "doc": ["vocabulary", "Vocab"],
    "version": [0, 2**31],
    "hash": ["AB" * 32, "a" * 63, "g" * 64, None, HASH + "\n"],
    "snapshot": ["a" * 63, "AB" * 32, HASH + "\n"],
    "issued": [T0 + 30 * 86400, None],  # not before expires
    "expires": [T0, T0 + 366 * 86400 + 1, T0 - 1],
}
SPECIFIC_BAD["to"] = SPECIFIC_BAD["agent"] = SPECIFIC_BAD["signer"]
SPECIFIC_BAD["consent"] = SPECIFIC_BAD["sig"]


def _non_canonical(key_b64: str) -> str:
    """The same 32 bytes in base64 with non-zero padding bits (decodes, but is not canonical)."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    last = alphabet.index(key_b64[-2])
    return key_b64[:-2] + alphabet[last | 1] + "="  # canonical encodings leave the low two bits zero


# ---- grammar -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("type", list(FIELDS))
@pytest.mark.spec("X-2")
def test_samples_are_well_formed(type):
    assert not malformed(sample(type))


@pytest.mark.parametrize("type,field", PAIRS)
@pytest.mark.spec("X-2")
def test_missing_field_is_malformed(type, field):
    r = sample(type)
    del r[field]
    assert malformed(r)


@pytest.mark.parametrize("type", list(FIELDS))
@pytest.mark.spec("X-2")
def test_extra_or_foreign_field_is_malformed(type):
    assert malformed({**sample(type), "note": "free text is not stored"})
    foreign = next(f for f in SAMPLE_FIELDS if f not in FIELDS[type])
    assert malformed({**sample(type), foreign: SAMPLE_FIELDS[foreign]})
    assert malformed({**sample(type), "type": "grant"})


@pytest.mark.parametrize("type,field", PAIRS)
@pytest.mark.spec("X-2")
def test_ill_typed_field_is_malformed(type, field):
    for bad in GENERIC_BAD + SPECIFIC_BAD.get(field, []):
        r = sample(type)
        r[field] = bad
        assert malformed(r), (type, field, bad)


@pytest.mark.spec("X-2")
def test_null_snapshot_and_key_target_are_allowed():
    assert not malformed({**sample("transfer"), "snapshot": None})
    assert not malformed({**sample("release"), "snapshot": None})
    assert not malformed({**sample("suspend"), "target": {"key": BOB.public_key}})
    assert not malformed({**sample("lapse"), "evidence": {**SAMPLE_FIELDS["evidence"], "snapshot": HASH}})


@pytest.mark.parametrize(
    "change",
    [
        {"first": -1},
        {"count": True},
        {"max_gap": 1.5},
        {"codes": {"gone": 1}},
        {"codes": {"timeout": -1}},
        {"codes": []},
        {"probes": None},
        {"probes": HASH + "\n"},
        {"snapshot": "x"},
        {"extra": 1},
    ],
)
@pytest.mark.spec("X-2")
def test_ill_formed_evidence(change):
    r = sample("lapse")
    r["evidence"].update(change)
    assert malformed(r)
    r = sample("lapse")
    del r["evidence"]["probes"]
    assert malformed(r)


@pytest.mark.spec("X-2")
def test_non_objects_and_unknown_types_are_malformed():
    for bad in (None, [], "claim", 3, {"type": "mint"}, {1: 2}, {"type": None}):
        assert malformed(bad)


@pytest.mark.spec("X-2")
def test_record_size_bound(monkeypatch):
    monkeypatch.setattr(records, "MAX_RECORD_BYTES", 200)
    assert malformed(sample("claim"))


@pytest.mark.spec("X-2")
def test_random_mutations_only_ever_raise_malformed():
    rng = random.Random(7)
    values = [None, True, 0, 1, -3, 2**31, 2**53, 0.5, float("nan"), "", "x", HASH, ALICE.public_key, [], [1, 2]]
    values += [{}, {"plot": [0, 0]}, [[1]], {"a": {"b": [None]}}, "ws://a.org", "spam", "vocab"]
    for _ in range(3000):
        r = sample(rng.choice(list(FIELDS)))
        for _ in range(rng.randint(1, 3)):
            op = rng.random()
            if op < 0.3 and r:
                del r[rng.choice(list(r))]
            elif op < 0.5:
                r[rng.choice(["note", "x", "plot", "to", "evidence"])] = rng.choice(values)
            else:
                r[rng.choice(list(r) or ["type"])] = rng.choice(values)
        malformed(r)  # never anything but Rejected("malformed") or acceptance


# ---- keys --------------------------------------------------------------------------------------------
@pytest.mark.spec("X-2")
def test_valid_keys():
    assert valid_key(ALICE.public_key)
    assert not valid_key(_non_canonical(ALICE.public_key))
    for point in SMALL_ORDER:
        assert not valid_key(base64.b64encode(point).decode())
    for bad in (None, 1, "", ALICE.public_key.encode(), ALICE.public_key[:-1], " " + ALICE.public_key[1:]):
        assert not valid_key(bad)


@pytest.mark.spec("X-2")
def test_non_canonical_base64_is_malformed():
    r = sample("claim")
    r["signer"] = _non_canonical(ALICE.public_key)
    assert base64.b64decode(r["signer"]) == base64.b64decode(ALICE.public_key)
    assert malformed(r)


# ---- endpoints ---------------------------------------------------------------------------------------
def test_endpoint_grammar_and_local_addresses():
    for ok in ("wss://plots.example.org", "ws://example.org:8773/xirang", "wss://a-b.c0.example/x_y/z.v-1"):
        assert valid_endpoint(ok) and valid_endpoint(ok, local=True)
    for private in (
        "ws://127.0.0.1:8773/xirang",
        "ws://10.1.2.3:9000",
        "ws://192.168.1.20",
        "ws://169.254.3.4",
        "ws://100.64.0.1",
        "ws://0.0.0.0:1",
        "ws://[::1]:8773",
        "ws://[fe80::1]",
        "ws://[fd00::1]",
        "ws://localhost:8773",
        "ws://pc.localhost",
    ):
        assert not valid_endpoint(private), private
        assert valid_endpoint(private, local=True), private
    for bad in SPECIFIC_BAD["endpoint"]:
        assert not valid_endpoint(bad, local=True), bad
    assert not valid_endpoint("ws://[0:0:0:0:0:0:0:1]", local=True)  # IPv6 in its compressed form only


@pytest.mark.spec("X-2")
@pytest.mark.spec("X-9")
def test_public_addresses_follow_a_fixed_rule():  # the same answer on every Python version
    for public in ("ws://8.8.8.8", "wss://1.1.1.1:8443/x", "ws://[2606:4700::1111]", "ws://[2a00:1450::1]:9000"):
        assert valid_endpoint(public), public
    for hidden in (
        "ws://192.0.2.1",  # documentation
        "ws://198.18.0.1",  # benchmarking
        "ws://224.0.0.1",  # multicast
        "ws://240.0.0.1",
        "ws://255.255.255.255",
        "ws://[::7f00:1]",  # IPv4-compatible: embeds 127.0.0.1
        "ws://[64:ff9b::a00:1]",  # NAT64 of 10.0.0.1
        "ws://[2002:7f00:1::]",  # 6to4 of 127.0.0.1
        "ws://[2001::1]",  # Teredo
        "ws://[2001:db8::1]",
        "ws://[100::1]",
        "ws://[ff02::1]",
        "ws://[::]",
    ):
        assert not valid_endpoint(hidden), hidden
        assert valid_endpoint(hidden, local=True), hidden
    # IPv4-mapped addresses are no endpoint hosts in any genesis: Python 3.13 spells their compressed form
    # "::ffff:1.2.3.4", 3.12 "::ffff:102:304", and a log must replay the same everywhere
    for mapped in ("ws://[::ffff:a00:1]", "ws://[::ffff:102:304]:9000/x", "ws://[::ffff:1.2.3.4]", "ws://[::ffff:0:0]"):
        assert not valid_endpoint(mapped) and not valid_endpoint(mapped, local=True), mapped
        with pytest.raises(ValueError):
            normalize_endpoint(mapped)


def test_local_genesis_accepts_loopback_endpoints():
    local = Genesis.parse(make_genesis(STEWARD.public_key, PROBER.public_key, ENDPOINT, time=T0, local=True))
    public = Genesis.parse(
        make_genesis(STEWARD.public_key, PROBER.public_key, "wss://plots.example.org", time=T0, local=False)
    )
    r = {**sample("claim"), "endpoint": ENDPOINT}
    assert not malformed(r, local)
    assert malformed(r, public)


def test_normalize_endpoint():
    assert normalize_endpoint("WS://Example.ORG:80/Path") == "ws://example.org/Path"
    assert normalize_endpoint("wss://example.org:443") == "wss://example.org"
    assert normalize_endpoint("ws://127.0.0.1:08773/xirang") == ENDPOINT
    assert normalize_endpoint(" ws://[0:0:0:0:0:0:0:1]:8773 ") == "ws://[::1]:8773"
    assert normalize_endpoint("ws://[::1]:8773") == "ws://[::1]:8773"
    for bad in ("http://example.org", "ws://127.1", "ws://example.org:99999", "ws://a.org/x?y", "", "ws://"):
        with pytest.raises(ValueError):
            normalize_endpoint(bad)
    with pytest.raises(ValueError):
        normalize_endpoint("ws://127.0.0.1:8773", local=False)
    for url in (ENDPOINT, "wss://plots.example.org/x"):
        assert normalize_endpoint(url) == url and valid_endpoint(normalize_endpoint(url), local=True)


# ---- make and sign -----------------------------------------------------------------------------------
@pytest.mark.spec("X-4")
async def test_sign_record_fills_signer_seq_and_signature():
    r = await signed(ALICE, "claim", 5, plot=(1, 0), endpoint=ENDPOINT)
    assert r["plot"] == [1, 0] and r["signer"] == ALICE.public_key and r["seq"] == 5
    assert canon.check_signed(ALICE.public_key, "record", r)
    assert not canon.check(ALICE.public_key, "action", canon.unsigned(r), r["sig"])
    again = await sign_record(BOB, r, 6)  # re-signing replaces signer, seq and sig
    assert again["signer"] == BOB.public_key and canon.check_signed(BOB.public_key, "record", again)
    records.validate(again, GENESIS)


def test_make_checks_the_field_set():
    with pytest.raises(ValueError):
        make("claim", world=WORLD, plot=[1, 0])
    with pytest.raises(ValueError):
        make("claim", world=WORLD, plot=[1, 0], endpoint=ENDPOINT, note="x")
    with pytest.raises(ValueError):
        make("mint", world=WORLD)
