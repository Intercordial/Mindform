"""Canonical encoding, scoped signers and statement domain separation."""

import pytest
from nacl.signing import SigningKey

from mindform import canon
from mindform.canon import CanonError, ScopedSigner
from mindform.env.identity import IdentityEnv
from mindform.identity import DEFAULT_POLICY
from mindform.keys import Signer, unb64, verify


@pytest.mark.spec("X-4")
def test_canonical_numbers_match_javascript():
    assert canon.canonical({"b": [1.0, -0.0, 0.0625, -0.0625, 2.34567], "a": "é"}) == (
        '{"a":"é","b":[1,0,0.063,-0.063,2.346]}'.encode()
    )
    for bad in (float("nan"), float("inf"), 2.0**53, 2**53, {1: 2}):
        with pytest.raises(CanonError):
            canon.canonical(bad)


@pytest.mark.spec("X-4")
async def test_signatures_are_domain_separated():
    signer = Signer(SigningKey.generate(), {"t": "auto"})
    s = ScopedSigner(signer.handle("t"), {"record", "action"})
    value = {"type": "claim", "plot": [0, 1]}
    sig = await canon.sign(s, "record", value)
    assert canon.check(s.public_key, "record", value, sig)
    assert not canon.check(s.public_key, "action", value, sig)
    assert not canon.check(s.public_key, "record", {**value, "plot": [0, 2]}, sig)


@pytest.mark.spec("X-4")
@pytest.mark.spec("I-9")
async def test_scoped_signer_refuses_other_purposes():
    signer = Signer(SigningKey.generate(), DEFAULT_POLICY)
    world = ScopedSigner(signer.handle("xirang"), {"action"})
    with pytest.raises(PermissionError):
        await canon.sign(world, "record", {"x": 1})
    with pytest.raises(TypeError):
        await canon.sign(signer.handle("xirang"), "action", {"x": 1})  # raw handles are not accepted
    with pytest.raises(TypeError):
        import pickle

        pickle.dumps(world)


@pytest.mark.spec("X-40")
@pytest.mark.spec("I-3")
@pytest.mark.spec("I-9")
async def test_identity_mints_scoped_xirang_signers(tmp_path):
    signer = Signer(SigningKey.generate(), DEFAULT_POLICY)
    env = IdentityEnv(signer, "sora")
    xs = env.xirang_signers()
    assert xs.world.purposes == {"action", "session", "element", "kind", "asset", "cert"}
    assert xs.land.purposes == {"record", "grant"}
    assert xs.host.purposes == {"snapshot"}
    assert signer.mode("xirang") == "auto" and signer.mode("xirang_host") == "auto"
    assert signer.mode("xirang_land") == "ask"


@pytest.mark.spec("I-18")
async def test_statement_signatures_never_verify_for_xirang(tmp_path):
    signer = Signer(SigningKey.generate(), DEFAULT_POLICY)
    env = IdentityEnv(signer, "sora")
    record = {"type": "transfer", "plot": [0, 0], "to": signer.public_key}
    text = (canon.domain("record") + canon.canonical(record)).decode()
    res = await env.act("sign_statement", {"text": text})
    sig = res.content.rsplit(" ", 1)[1]
    assert not canon.check(signer.public_key, "record", record, sig)
    assert verify(signer.public_key, b"mindform/statement/v1\n" + text.strip().encode(), unb64(sig))
