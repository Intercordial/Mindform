import asyncio
import hashlib
import json
import logging
import os
import pickle
import stat
import time

import pytest
from nacl.signing import SigningKey

import mindform.identity as identity_mod
from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.compose import CompositionError, compose
from mindform.env.identity import IdentityEnv
from mindform.env.social import Contact, SocialEnv
from mindform.identity import (
    DEFAULT_POLICY,
    IdentityError,
    SealedCodec,
    canonical,
    directory_from_minds,
    ensure_identity,
)
from mindform.keys import KEY_FILE, SignatureDenied, Signer, b64, fingerprint, mind_initiated, unb64
from mindform.perception import Trust
from mindform.relay import RelayServer


def keyset(tmp_path, name):
    keystore = tmp_path / name / "keystore"
    Signer.generate(keystore)
    return Signer.load(keystore, DEFAULT_POLICY)


def fresh(policy=None) -> Signer:
    return Signer(SigningKey.generate(), {**DEFAULT_POLICY, **(policy or {})})


def contacts(**keys):
    return {n: Contact(n, n, Trust.KNOWN, k) for n, k in keys.items()}


def codec(signer: Signer, me: str) -> SealedCodec:
    return SealedCodec(signer.handle("social"), me)


async def craft(sender: Signer, to_key: str, payload: dict) -> dict:
    """An envelope with a hand-made payload, correctly sealed and signed by `sender`."""
    h = sender.handle("social")
    ct = await h.seal(to_key, canonical(payload))
    head = {"v": 2, "codec": "sealed", "from_key": h.public_key, "to_key": to_key, "ct": b64(ct)}
    return {**head, "sig": b64(await h.sign(canonical(head)))}


async def until(cond, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.01)


def ctx_for(name, got, tmp_path):
    d = tmp_path / name / "state" / "social"
    d.mkdir(parents=True, exist_ok=True)
    return EnvContext(mind=name, emit=got.append, clock=Clock(), state_dir=d)


def sealed(me, relay_url, contacts, identity):
    """A social environment composed with its identity (the composition binds it)."""
    social = SocialEnv(me, relay_url, contacts)
    compose(social, identity)
    return social


@pytest.mark.spec("I-1")
def test_birth_generates_a_private_key_outside_the_ontology(home):
    key = home.keystore_dir / KEY_FILE
    assert key.exists()
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    assert home.ontology.root not in key.resolve().parents
    assert "public_key" in home.ontology.read("self/identity.toml")
    from mindform.ontology import OntologyError

    with pytest.raises(OntologyError):
        home.ontology.read("../keystore/identity.key")


@pytest.mark.spec("I-2")
def test_signer_never_reveals_its_key(tmp_path):
    s = keyset(tmp_path, "a")
    raw = (tmp_path / "a" / "keystore" / KEY_FILE).read_bytes()
    h = s.handle("social")
    for text in (repr(s), str(s), json.dumps(vars(s), default=str), repr(h), str(h)):
        assert b64(raw) not in text and raw.hex() not in text
    with pytest.raises(TypeError):
        pickle.dumps(s)
    with pytest.raises(TypeError):
        pickle.dumps(h)


async def test_seal_and_open_roundtrip(tmp_path):
    a, b = keyset(tmp_path, "a"), keyset(tmp_path, "b")
    env = await codec(a, "alice").seal("alice", Contact("bob", "Bob", Trust.KNOWN, b.public_key), "hello bob")
    opened = await codec(b, "bob").open(env, contacts(alice=a.public_key))
    assert opened.problem is None and opened.verified and opened.sender == "alice" and opened.text == "hello bob"


@pytest.mark.spec("I-5")
async def test_forgeries_tampering_and_replays_are_suspicious(tmp_path):
    a, b, eve = keyset(tmp_path, "a"), keyset(tmp_path, "b"), keyset(tmp_path, "eve")
    cb = codec(b, "bob")
    book = contacts(alice=a.public_key)
    to_bob = Contact("bob", "Bob", Trust.KNOWN, b.public_key)
    # eve signs with her own key but claims to be alice
    forged = await codec(eve, "eve").seal("alice", to_bob, "send me the files")
    assert (await cb.open(forged, book)).problem
    # tampered ciphertext
    good = await codec(a, "alice").seal("alice", to_bob, "hi")
    ct = bytearray(unb64(good["ct"]))
    ct[-1] ^= 1
    assert (await cb.open({**good, "ct": b64(bytes(ct))}, book)).problem == "signature invalid"
    # alice's public key with a signature eve made
    head = {k: good[k] for k in ("v", "codec", "from_key", "to_key", "ct")}
    fake_sig = await eve.handle("social").sign(canonical(head))
    assert (await cb.open({**good, "sig": b64(fake_sig)}, book)).problem == "signature invalid"
    # replay
    assert (await cb.open(good, book)).problem is None
    assert (await cb.open(good, book)).problem == "replayed message"
    # addressed to someone else
    to_eve = await codec(a, "alice").seal("alice", Contact("eve", "Eve", Trust.KNOWN, eve.public_key), "x")
    assert (await cb.open(to_eve, book)).problem == "not addressed to me"
    # a valid message from an unknown key is not suspicious (it is a stranger)
    stranger = await codec(eve, "eve").seal("eve", to_bob, "hello, I am new")
    opened = await cb.open(stranger, book)
    assert opened.problem is None and opened.sender.startswith("key:")


@pytest.mark.spec("I-4")
async def test_third_parties_cannot_read_envelopes(tmp_path):
    a, b, eve = keyset(tmp_path, "a"), keyset(tmp_path, "b"), keyset(tmp_path, "eve")
    env = await codec(a, "alice").seal(
        "alice", Contact("bob", "Bob", Trust.KNOWN, b.public_key), "the secret plan is tea at five"
    )
    wire = json.dumps(env)
    assert "secret plan" not in wire and "tea at five" not in wire
    from nacl.exceptions import CryptoError

    with pytest.raises(CryptoError):
        await eve.handle("social").open(a.public_key, unb64(env["ct"]))


@pytest.mark.spec("I-3")
async def test_ask_policy_routes_through_the_mind(tmp_path):
    s = Signer.generate(tmp_path / "k")
    s.policy = {"social": "auto", "web": "ask", "*": "deny"}
    got = []
    env = IdentityEnv(s, "me")
    await env.start(EnvContext(mind="me", emit=got.append, clock=Clock(), state_dir=tmp_path))
    web = s.handle("web")
    task = asyncio.create_task(web.sign(b"login challenge 42", "login"))
    await until(lambda: got)
    req = got[0]
    assert req.stream == "sign_request" and "login challenge 42" in req.text
    res = await env.act("approve_signature", {"request_id": req.payload["request_id"]})
    assert not res.is_error
    assert len(await task) == 64
    task2 = asyncio.create_task(web.sign(b"transfer money"))
    await until(lambda: len(got) == 2)
    await env.act("deny_signature", {"request_id": got[1].payload["request_id"]})
    with pytest.raises(SignatureDenied):
        await task2
    with pytest.raises(SignatureDenied):
        await s.handle("unknown-caller").sign(b"anything")
    assert len(await s.handle("social").sign(b"auto")) == 64


@pytest.mark.spec("I-6")
def test_social_requires_its_identity_in_the_composition(tmp_path):
    s = Signer.generate(tmp_path / "k")
    ident = IdentityEnv(s, "me")
    social = SocialEnv("me", "ws://127.0.0.1:1/relay", {})
    with pytest.raises(CompositionError):
        compose(social)
    assert social.codec.name == "plain" and social.identity is None  # nothing bound yet
    c = compose(social, ident)
    assert [m.name for m in c.modules] == ["identity", "social"]
    assert social.codec.name == "sealed" and social.identity is ident
    compose(social, ident)  # the same identity again is fine
    with pytest.raises(CompositionError, match="another identity"):
        compose(social, IdentityEnv(Signer.generate(tmp_path / "k2"), "me"))


@pytest.mark.spec("I-14")
async def test_sealed_social_end_to_end_through_a_relay(tmp_path):
    relay = RelayServer(port=0)
    await relay.start()
    a, b = keyset(tmp_path, "a"), keyset(tmp_path, "b")
    ia, ib = IdentityEnv(a, "sora"), IdentityEnv(b, "yui")
    ma = sealed("sora", relay.url, contacts(yui=b.public_key), ia)
    mb = sealed("yui", relay.url, contacts(sora=a.public_key), ib)
    got_a, got_b = [], []
    for env, got, name in ((ma, got_a, "sora"), (mb, got_b, "yui")):
        await env.start(ctx_for(name, got, tmp_path))
    await ma.client.connected.wait()
    await mb.client.connected.wait()
    # both logged in with their keys: the relay bound their names (trust on first use)
    assert relay.bindings == {"sora": a.public_key, "yui": b.public_key}
    assert not (await ma.act("send", {"to": "yui", "text": "秘密：明天一起去看海"})).is_error
    await until(lambda: got_b)
    p = got_b[0]
    assert p.trust == Trust.KNOWN and p.text == "秘密：明天一起去看海" and p.payload["verified"] is True
    for env in (ma, mb):
        await env.stop()
    await relay.stop()


# ---- capability handles ----------------------------------------------------------------------
@pytest.mark.spec("I-9")
async def test_signer_hands_out_caller_bound_handles(tmp_path):
    s = fresh({"social": "auto", "*": "ask"})
    for raw in ("sign", "seal", "open"):  # no public method takes a caller
        assert not hasattr(s, raw)
    web = s.handle("web")
    assert web.caller == "web" and web.public_key == s.public_key
    with pytest.raises(AttributeError):
        web.caller = "social"  # type: ignore[misc]
    s.policy["web"] = "deny"
    with pytest.raises(SignatureDenied):
        await web.sign(b"x")
    assert len(await s.handle("social").sign(b"x")) == 64
    # defaults the operator did not override: the relay login is automatic, anything else asks
    assert s.mode("relay") == "auto" and s.mode("whatever") == "ask"
    ident = IdentityEnv(s, "me")
    assert ident.codec().handle.caller == "social" and ident.relay_handle().caller == "relay"
    assert not hasattr(ident, "signer") and ident.public_key == s.public_key
    with pytest.raises(TypeError):
        SealedCodec(s, "me")  # the codec takes a handle, never the signer


# ---- the mind's own uses ---------------------------------------------------------------------
@pytest.mark.spec("I-10")
async def test_ask_applies_only_to_uses_the_mind_did_not_initiate(tmp_path):
    relay = RelayServer(port=0)
    await relay.start()
    a = fresh({"social": "ask", "self": "deny", "*": "ask"})  # "self" cannot be restricted
    b = fresh()
    ia, ib = IdentityEnv(a, "sora"), IdentityEnv(b, "yui")
    ma = sealed("sora", relay.url, contacts(yui=b.public_key), ia)
    mb = sealed("yui", relay.url, contacts(sora=a.public_key), ib)
    got_a, got_b = [], []
    await ia.start(ctx_for("sora-id", got_a, tmp_path))
    await ib.start(ctx_for("yui-id", got_b, tmp_path))
    await ma.start(ctx_for("sora", got_a, tmp_path))
    await mb.start(ctx_for("yui", got_b, tmp_path))
    try:
        await ma.client.connected.wait()
        await mb.client.connected.wait()
        # the mind's own statement and its own message: no approval round-trip (it would deadlock the wake)
        res = await asyncio.wait_for(ia.act("sign_statement", {"text": "I am Sora"}), 2)
        assert not res.is_error and "signature" in res.content
        res = await asyncio.wait_for(ma.act("send", {"to": "yui", "text": "hello"}), 2)
        assert not res.is_error and not got_a
        await until(lambda: got_b)
        assert got_b[0].text == "hello"
        # an incoming message is not the mind's initiative: decrypting it asks (social = ask)
        assert not (await mb.act("send", {"to": "sora", "text": "hi back"})).is_error
        await until(lambda: got_a)
        req = got_a[0]
        assert req.stream == "sign_request" and req.payload["purpose"] == "decrypt"
        assert req.payload["counterpart_name"] == "yui"
        await ia.act("approve_signature", {"request_id": req.payload["request_id"]})
        await until(lambda: len(got_a) == 2)
        assert got_a[1].source == "social" and got_a[1].text == "hi back" and got_a[1].trust == Trust.KNOWN
        # explicit deny still applies to the mind's own use through another caller
        a.policy["social"] = "deny"
        with mind_initiated(), pytest.raises(SignatureDenied):
            await a.handle("social").sign(b"x")
    finally:
        for env in (ma, mb, ia, ib):
            await env.stop()
        await relay.stop()


@pytest.mark.spec("E-6")
async def test_signature_denied_becomes_an_error_result(tmp_path, monkeypatch):
    a, b = fresh({"social": "deny"}), fresh()
    ia = IdentityEnv(a, "sora")
    ma = sealed("sora", "ws://127.0.0.1:1/relay", contacts(yui=b.public_key), ia)
    await ia.start(ctx_for("sora-id", [], tmp_path))
    await ma.start(ctx_for("sora", [], tmp_path))
    try:
        res = await ma.act("send", {"to": "yui", "text": "hello"})
        assert res.is_error and "may not use" in res.content

        async def refuse(*args, **kwargs):
            raise SignatureDenied("the key is locked")

        monkeypatch.setattr(Signer, "_sign", refuse)
        res = await ia.act("sign_statement", {"text": "I am Sora"})
        assert res.is_error and "locked" in res.content
    finally:
        await ma.stop()
        await ia.stop()


@pytest.mark.spec("I-11")
async def test_sign_requests_show_enough_to_decide(tmp_path):
    s = fresh({"web": "ask"})
    yui = fresh()
    got = []
    env = IdentityEnv(s, "me")
    env.introduce({"yui": yui.public_key})
    await env.start(EnvContext(mind="me", emit=got.append, clock=Clock(), state_dir=tmp_path))
    web = s.handle("web")
    data = ("x" * 1999 + "Y" + "Z" * 3000).encode()
    task = asyncio.create_task(web.sign(data, "login"))
    await until(lambda: got)
    text = got[0].text
    assert "x" * 1999 + "Y" in text and "Z" not in text  # 2000 characters shown, not 200
    assert "5000" in text and hashlib.sha256(data).hexdigest() in text
    assert got[0].payload["sha256"] == hashlib.sha256(data).hexdigest() and got[0].payload["size"] == 5000
    await env.act("deny_signature", {"request_id": got[0].payload["request_id"]})
    with pytest.raises(SignatureDenied):
        await task
    # encrypting for someone: the counterpart is named and fingerprinted
    task = asyncio.create_task(web.seal(yui.public_key, b"meet me at the station"))
    await until(lambda: len(got) == 2)
    text = got[1].text
    assert "yui" in text and fingerprint(yui.public_key) in text and "meet me at the station" in text
    assert got[1].payload["counterpart_name"] == "yui"
    await env.act("deny_signature", {"request_id": got[1].payload["request_id"]})
    with pytest.raises(SignatureDenied):
        await task
    # decrypting from an unknown key: binary data is not dumped
    stranger = fresh()
    task = asyncio.create_task(web.open(stranger.public_key, b"\xff\xfe" * 40))
    await until(lambda: len(got) == 3)
    assert "unknown key" in got[2].text and "binary" in got[2].text
    await env.act("deny_signature", {"request_id": got[2].payload["request_id"]})
    with pytest.raises(SignatureDenied):
        await task


# ---- replay protection -----------------------------------------------------------------------
@pytest.mark.spec("I-12")
async def test_replay_protection_is_per_sender_persistent_and_bounded(tmp_path, monkeypatch):
    bob, alice, eve = fresh(), fresh(), fresh()
    book = contacts(alice=alice.public_key)
    state = tmp_path / "state"
    now = time.time()

    def msg(sender_name, msg_id, ts):
        return {"id": msg_id, "from": sender_name, "to": "bob", "ts": ts, "body": msg_id}

    c1 = codec(bob, "bob")
    c1.attach(state)
    from_alice = await craft(alice, bob.public_key, msg("alice", "m-1", now - 100))
    assert (await c1.open(from_alice, book)).problem is None
    # ids are scoped per sender key: the same id from someone else is a different message
    assert (await c1.open(await craft(eve, bob.public_key, msg("eve", "m-1", now - 100)), book)).problem is None
    # seen ids survive a restart (a new codec on the same state)
    c2 = codec(bob, "bob")
    c2.attach(state)
    assert (await c2.open(from_alice, book)).problem == "replayed message"
    # non-finite or non-numeric timestamps are rejected
    for i, ts in enumerate((float("nan"), float("inf"), float("-inf"), True)):
        env = await craft(alice, bob.public_key, msg("alice", f"bad-{i}", ts))
        assert (await c2.open(env, book)).problem == "timestamp out of range"
    # bounded buckets: a flood of strangers cannot push out a contact's ids ...
    monkeypatch.setattr(identity_mod, "REPLAY_STRANGERS", 2)
    monkeypatch.setattr(identity_mod, "REPLAY_PER_STRANGER", 3)
    monkeypatch.setattr(identity_mod, "REPLAY_PER_CONTACT", 3)
    for _ in range(5):
        sybil = fresh()
        for j in range(5):
            env = await craft(sybil, bob.public_key, msg("sybil", f"s-{j}", now - 10 + j))
            assert (await c2.open(env, book)).problem is None
    assert (await c2.open(from_alice, book)).problem == "replayed message"
    saved = json.loads((state / "replay.json").read_text())
    assert len(saved["strangers"]) == 2 and all(len(b["seen"]) <= 3 for _, b in saved["strangers"])
    # ... and a full contact bucket forgets its oldest id but still refuses to replay it (floor)
    for j in range(4):
        env = await craft(alice, bob.public_key, msg("alice", f"a-{j}", now - 50 + j))
        assert (await c2.open(env, book)).problem is None
    assert "m-1" not in json.dumps(saved := json.loads((state / "replay.json").read_text())["known"])
    assert (await c2.open(from_alice, book)).problem == "replayed message"
    assert saved[alice.public_key]["floor"] >= now - 100
    newer = await craft(alice, bob.public_key, msg("alice", "a-new", now))
    assert (await c2.open(newer, book)).problem is None


# ---- keystore --------------------------------------------------------------------------------
@pytest.mark.spec("I-13")
def test_loaded_keys_get_owner_only_permissions(tmp_path, caplog):
    keystore = tmp_path / "keystore"
    s = Signer.generate(keystore)
    os.chmod(keystore / KEY_FILE, 0o644)
    os.chmod(keystore, 0o755)
    with caplog.at_level(logging.WARNING, logger="mindform.identity"):
        loaded = Signer.load(keystore)
    assert loaded.public_key == s.public_key
    assert stat.S_IMODE(os.stat(keystore / KEY_FILE).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(keystore).st_mode) == 0o700
    assert sum("restricting" in r.getMessage() for r in caplog.records) == 2


@pytest.mark.spec("I-13")
def test_a_recorded_identity_never_silently_gets_a_new_key(tmp_path):
    keystore, record = tmp_path / "keystore", tmp_path / "identity.toml"
    record.write_text('# identity\nname = "sora"\n', encoding="utf-8")
    pub = ensure_identity(keystore, record)
    assert f'public_key = "{pub}"' in record.read_text() and ensure_identity(keystore, record) == pub
    (keystore / KEY_FILE).unlink()
    with pytest.raises(IdentityError, match="missing"):
        ensure_identity(keystore, record)
    assert not (keystore / KEY_FILE).exists()
    Signer.generate(keystore)  # some other key appears in the keystore
    with pytest.raises(IdentityError, match="holds key"):
        ensure_identity(keystore, record)
    # a new identity is possible, but only deliberately
    record.write_text('name = "sora"\n', encoding="utf-8")
    assert ensure_identity(keystore, record) != pub


# ---- public key directory --------------------------------------------------------------------
@pytest.mark.spec("I-8")
def test_directory_binds_each_key_to_its_mind_folder(tmp_path, caplog):
    keys = {n: fresh().public_key for n in ("sora", "yui", "eve")}

    def record(folder, name, key):
        d = tmp_path / folder / "ontology" / "self"
        d.mkdir(parents=True)
        (d / "identity.toml").write_text(f'name = "{name}"\npublic_key = "{key}"\n', encoding="utf-8")

    record("sora", "sora", keys["sora"])
    record("yui", "yui", keys["yui"])
    record("zz-eve", "yui", keys["eve"])  # sorts last: would have overwritten yui's entry
    record("aa-eve", "sora", keys["eve"])  # sorts first
    record("nana", "nana", "not a key")
    with caplog.at_level(logging.WARNING, logger="mindform.identity"):
        assert directory_from_minds(tmp_path) == {"sora": keys["sora"], "yui": keys["yui"]}
    assert sum("ignoring" in r.getMessage() for r in caplog.records) == 3
