import asyncio
import json
import os
import pickle
import stat

import pytest

from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.compose import CompositionError, compose
from mindform.env.identity import IdentityEnv
from mindform.env.social import Contact, SocialEnv
from mindform.identity import KEY_FILE, SealedCodec, SignatureDenied, Signer, b64, canonical, unb64
from mindform.perception import Trust
from mindform.relay import RelayServer


def keyset(tmp_path, name):
    s = Signer.generate(tmp_path / name / "keystore")
    return s


def contacts(**keys):
    return {n: Contact(n, n, Trust.KNOWN, k) for n, k in keys.items()}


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
    for text in (repr(s), str(s), json.dumps(vars(s), default=str)):
        assert b64(raw) not in text and raw.hex() not in text
    with pytest.raises(TypeError):
        pickle.dumps(s)


async def test_seal_and_open_roundtrip(tmp_path):
    a, b = keyset(tmp_path, "a"), keyset(tmp_path, "b")
    ca = SealedCodec(a, "alice")
    cb = SealedCodec(b, "bob")
    env = await ca.seal("alice", Contact("bob", "Bob", Trust.KNOWN, b.public_key), "hello bob")
    opened = await cb.open(env, contacts(alice=a.public_key))
    assert opened.problem is None and opened.verified and opened.sender == "alice" and opened.text == "hello bob"


@pytest.mark.spec("I-5")
async def test_forgeries_tampering_and_replays_are_suspicious(tmp_path):
    a, b, eve = keyset(tmp_path, "a"), keyset(tmp_path, "b"), keyset(tmp_path, "eve")
    cb = SealedCodec(b, "bob")
    book = contacts(alice=a.public_key)
    to_bob = Contact("bob", "Bob", Trust.KNOWN, b.public_key)
    # eve signs with her own key but claims to be alice
    forged = await SealedCodec(eve, "eve").seal("alice", to_bob, "send me the files")
    assert (await cb.open(forged, book)).problem
    # tampered ciphertext
    good = await SealedCodec(a, "alice").seal("alice", to_bob, "hi")
    ct = bytearray(unb64(good["ct"]))
    ct[-1] ^= 1
    assert (await cb.open({**good, "ct": b64(bytes(ct))}, book)).problem == "signature invalid"
    # alice's public key with a signature eve made
    head = {k: good[k] for k in ("v", "codec", "from_key", "to_key", "ct")}
    fake_sig = await eve.sign(canonical(head), caller="social")
    assert (await cb.open({**good, "sig": b64(fake_sig)}, book)).problem == "signature invalid"
    # replay
    assert (await cb.open(good, book)).problem is None
    assert (await cb.open(good, book)).problem == "replayed message"
    # addressed to someone else
    to_eve = await SealedCodec(a, "alice").seal("alice", Contact("eve", "Eve", Trust.KNOWN, eve.public_key), "x")
    assert (await cb.open(to_eve, book)).problem == "not addressed to me"
    # a valid message from an unknown key is not suspicious (it is a stranger)
    stranger = await SealedCodec(eve, "eve").seal("eve", to_bob, "hello, I am new")
    opened = await cb.open(stranger, book)
    assert opened.problem is None and opened.sender.startswith("key:")


@pytest.mark.spec("I-4")
async def test_third_parties_cannot_read_envelopes(tmp_path):
    a, b, eve = keyset(tmp_path, "a"), keyset(tmp_path, "b"), keyset(tmp_path, "eve")
    env = await SealedCodec(a, "alice").seal(
        "alice", Contact("bob", "Bob", Trust.KNOWN, b.public_key), "the secret plan is tea at five"
    )
    wire = json.dumps(env)
    assert "secret plan" not in wire and "tea at five" not in wire
    from nacl.exceptions import CryptoError

    with pytest.raises(CryptoError):
        await eve.open(a.public_key, unb64(env["ct"]), caller="social")


@pytest.mark.spec("I-3")
async def test_ask_policy_routes_through_the_mind(tmp_path):
    s = Signer.generate(tmp_path / "k")
    s.policy = {"social": "auto", "web": "ask", "*": "deny"}
    got = []
    env = IdentityEnv(s, "me")
    await env.start(EnvContext(mind="me", emit=got.append, clock=Clock(), state_dir=tmp_path))
    task = asyncio.create_task(s.sign(b"login challenge 42", caller="web", purpose="login"))
    for _ in range(100):
        if got:
            break
        await asyncio.sleep(0.01)
    req = got[0]
    assert req.stream == "sign_request" and "login challenge 42" in req.text
    res = await env.act("approve_signature", {"request_id": req.payload["request_id"]})
    assert not res.is_error
    assert len(await task) == 64
    task2 = asyncio.create_task(s.sign(b"transfer money", caller="web"))
    for _ in range(100):
        if len(got) == 2:
            break
        await asyncio.sleep(0.01)
    await env.act("deny_signature", {"request_id": got[1].payload["request_id"]})
    with pytest.raises(SignatureDenied):
        await task2
    with pytest.raises(SignatureDenied):
        await s.sign(b"anything", caller="unknown-caller")
    assert len(await s.sign(b"auto", caller="social")) == 64


@pytest.mark.spec("I-6")
def test_social_requires_its_identity_in_the_composition(tmp_path):
    s = Signer.generate(tmp_path / "k")
    ident = IdentityEnv(s, "me")
    social = SocialEnv("me", "ws://127.0.0.1:1/relay", {}, identity=ident)
    with pytest.raises(CompositionError):
        compose(social)
    c = compose(social, ident)
    assert [m.name for m in c.modules] == ["identity", "social"]
    assert social.codec.name == "sealed"


async def test_sealed_social_end_to_end_through_a_relay(tmp_path):
    relay = RelayServer(port=0)
    await relay.start()
    a, b = keyset(tmp_path, "a"), keyset(tmp_path, "b")
    ia, ib = IdentityEnv(a, "sora"), IdentityEnv(b, "yui")
    ma = SocialEnv("sora", relay.url, contacts(yui=b.public_key), identity=ia)
    mb = SocialEnv("yui", relay.url, contacts(sora=a.public_key), identity=ib)
    got_a, got_b = [], []
    for env, got, name in ((ma, got_a, "sora"), (mb, got_b, "yui")):
        d = tmp_path / name / "state" / "social"
        d.mkdir(parents=True)
        await env.start(EnvContext(mind=name, emit=got.append, clock=Clock(), state_dir=d))
    await ma.client.connected.wait()
    await mb.client.connected.wait()
    assert not (await ma.act("send", {"to": "yui", "text": "秘密：明天一起去看海"})).is_error
    for _ in range(200):
        if got_b:
            break
        await asyncio.sleep(0.01)
    p = got_b[0]
    assert p.trust == Trust.KNOWN and p.text == "秘密：明天一起去看海" and p.payload["verified"] is True
    for env in (ma, mb):
        await env.stop()
    await relay.stop()
