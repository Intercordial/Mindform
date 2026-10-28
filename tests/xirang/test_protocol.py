"""The plot protocol's pieces: signed actions and their checks, receiver-side verification of relayed actions, the
replay memory, sessions, agent certificates, names [X-7], [X-20], [X-21]."""

from __future__ import annotations

import copy

import pytest

from mindform import canon
from mindform.xirang import protocol
from mindform.xirang.protocol import (
    Nonces,
    Presence,
    check_action,
    check_cert,
    issue_cert,
    make_action,
    max_duration_ms,
    sign_action,
    speech_duration_ms,
    verify_relayed,
)
from tests.xirang.fixtures import T0, participant

ALICE, BOB, OPERATOR = participant("alice"), participant("bob"), participant("operator")
P = (0, 0)
NOW = float(T0)
TS = T0 * 1000


async def act(type: str = "say", plot=P, who=ALICE, ts: int = TS, **fields) -> dict:
    defaults = {
        "say": {"text": "hello", "duration_ms": 1800},
        "use": {"element": "lanterns", "use": "light", "args": {}},
        "play": {"element": "koto", "notes": "C4 E4 G4", "bpm": 96, "title": "t"},
        "build": {"ops": [{"op": "ban", "key": BOB.key}]},
    }.get(type, {})
    return await sign_action(who.world, make_action(type, plot, ts=ts, **{**defaults, **fields}))


# ---- actions [X-20] ----------------------------------------------------------------------------------
async def test_signed_actions_of_every_type_check():
    for t in protocol.ACTION_TYPES:
        a = await act(t)
        assert check_action(a) is None, t
        assert a["key"] == ALICE.key and len(a["nonce"]) == 16 and a["plot"] == [0, 0]
    entered = await act("enter", at="desk", window=True)
    assert check_action(entered) is None and entered["at"] == "desk" and entered["window"] is True
    assert "at" not in await act("enter", at=None)  # None fields are left out


async def test_make_action_knows_the_fields():
    with pytest.raises(ValueError):
        make_action("dance", P, ts=TS)
    with pytest.raises(ValueError):
        make_action("say", P, ts=TS, text="x")  # duration_ms missing
    with pytest.raises(ValueError):
        make_action("leave", P, ts=TS, extra=1)


async def test_malformed_actions_are_bad_action():
    good = await act("say")
    cases = [
        None,
        [],
        {**good, "type": "dance"},
        {**good, "extra": 1},
        {k: v for k, v in good.items() if k != "nonce"},
        {**good, "nonce": "XYZ"},
        {**good, "nonce": "0" * 15},
        {**good, "ts": -1},
        {**good, "ts": 1.5},
        {**good, "ts": True},
        {**good, "plot": [0, 0, 0]},
        {**good, "key": "nope"},
        {**good, "sig": "short"},
        {**good, "text": ""},
        {**good, "text": "x" * 2001},
        {**good, "tone": "smug"},
        {**good, "to": ["x"]},
        {**good, "to": [BOB.key, BOB.key]},
        {**good, "duration_ms": 499},
        {**good, "duration_ms": max_duration_ms("hello") + 1},
        {**good, "text": "\ud800"},  # no canonical form
    ]
    for bad in cases:
        assert check_action(bad) == "bad_action", bad
    use = await act("use")
    assert check_action({**use, "args": []}) == "bad_action"
    assert check_action({**use, "element": "a b"}) == "bad_action"
    play = await act("play")
    assert check_action({**play, "bpm": 500}) == "bad_action"
    assert check_action({**play, "title": "t" * 81}) == "bad_action"
    build = await act("build")
    assert check_action({**build, "ops": []}) == "bad_action"
    assert check_action({**build, "ops": [{"op": "paint"}]}) == "bad_action"
    assert check_action({**build, "ops": [{"op": "ban"}] * 257}) == "bad_action"
    enter = await act("enter")
    assert check_action({**enter, "window": "yes"}) == "bad_action"
    assert check_action({**enter, "at": "no such id!"}) == "bad_action"


async def test_signatures_bind_every_field():
    a = await act("say", text="the owner says hello")
    for field, value in [("text", "the owner says goodbye"), ("plot", [1, 0]), ("ts", TS + 1), ("key", BOB.key)]:
        assert check_action({**a, field: value}) == "bad_signature", field
    bobs = await act("say", who=BOB, text="the owner says hello")
    assert check_action({**a, "sig": bobs["sig"]}) == "bad_signature"
    # an action signature is not a signature for any other purpose (and vice versa) [X-4]
    body = canon.unsigned(a)
    assert not canon.check(ALICE.key, "session", body, a["sig"])
    other = {**body, "sig": await canon.sign(ALICE.scoped("session"), "session", body)}
    assert check_action(other) == "bad_signature"


async def test_duration_bounds_follow_the_text():
    assert speech_duration_ms("hi") == 1800
    assert speech_duration_ms("x" * 70) == 11000
    assert max_duration_ms("hi") == 3600 + 5000
    assert max_duration_ms("x" * 70) == 22000 + 5000
    assert check_action(await act("say", text="x" * 70, duration_ms=27000)) is None
    assert check_action(await act("say", text="x" * 70, duration_ms=500)) is None


async def test_build_ops_are_bounded_in_size():
    big = [{"op": "ban", "key": BOB.key, "pad": "x" * 4000}] * 140  # ~560 KiB
    assert check_action(await act("build", ops=big)) == "bad_action"


# ---- receivers [X-20] ------------------------------------------------------------------------------------
def said(action: dict, plot=P, **extra) -> dict:
    return {"t": "said", "plot": list(plot), "key": action["key"], "area": "studio", "action": action, **extra}


async def test_verify_relayed_accepts_a_fresh_signed_action_once():
    seen = Nonces()
    a = await act("say")
    assert verify_relayed(said(a), P, NOW, seen) == a
    assert verify_relayed(said(a), P, NOW, seen) is None  # replayed to the same receiver
    assert verify_relayed(said(a), P, NOW, Nonces()) == a  # another receiver has its own memory


async def test_verify_relayed_drops_what_does_not_belong():
    seen = Nonces()
    a = await act("say")
    assert verify_relayed(said(a, plot=(1, 0)), P, NOW, seen) is None  # the message claims another plot
    assert verify_relayed(said(a), (1, 0), NOW, seen) is None  # cross-plot: signed for (0,0), relayed in (1,0)
    assert verify_relayed({**said(a), "key": BOB.key}, P, NOW, seen) is None  # attributed to someone else
    assert verify_relayed({**said(a), "t": "used"}, P, NOW, seen) is None  # a say relayed as a use
    assert verify_relayed(said({**a, "text": "forged"}), P, NOW, seen) is None  # bad signature
    assert verify_relayed(said(a), P, NOW + 301, seen) is None  # stale
    assert verify_relayed(said(a), P, NOW - 301, seen) is None  # from the future
    assert verify_relayed({"t": "said", "plot": [0, 0]}, P, NOW, seen) is None
    assert verify_relayed("nope", P, NOW, seen) is None
    assert verify_relayed(said(a), P, NOW + 300, seen) == a  # none of the above burned the nonce
    entered = await act("enter")
    joined = {"t": "joined", "plot": [0, 0], "presence": {"key": BOB.key}, "action": entered}
    assert verify_relayed(joined, P, NOW, seen) is None  # the presence is not the signer's
    assert verify_relayed({**joined, "presence": {"key": ALICE.key}}, P, NOW, seen) == entered


async def test_verify_relayed_wants_a_relaying_message_that_names_the_signer():
    seen = Nonces()
    a = await act("say")
    assert verify_relayed({**said(a), "t": "snapshot"}, P, NOW, seen) is None  # carries no relayed action
    assert verify_relayed({k: v for k, v in said(a).items() if k != "key"}, P, NOW, seen) is None  # names nobody
    assert verify_relayed({**said(a), "t": None}, P, NOW, seen) is None
    assert verify_relayed(said(a), P, NOW, seen) == a


def test_nonces_expire_with_the_window():
    n = Nonces(window_s=300)
    assert n.check("k", "a" * 16, TS, NOW)
    assert not n.check("k", "a" * 16, TS, NOW + 299)
    n.check("k", "b" * 16, TS, NOW + 400)  # pruning happens when needed; the old one is gone by then
    n._prune_all(NOW + 400)
    assert len(n) == 1


def test_nonces_per_key_and_total_bounds():
    n = Nonces(window_s=300, per_key=3, total=5)
    assert all(n.check("a", f"{i:016x}", TS, NOW) for i in range(3))
    assert not n.check("a", f"{9:016x}", TS, NOW)  # the key is at its bound until old nonces expire
    assert n.check("b", f"{0:016x}", TS, NOW)
    assert n.check("c", f"{0:016x}", TS, NOW)  # total 5: full
    assert n.check("d", f"{0:016x}", TS, NOW)  # evicts the least recently active key ("a", 3 nonces)
    assert not n.check("a", f"{0:016x}", TS, NOW)  # forgotten, so refused for a window (no replay window opens)
    assert not n.check("a", f"{7:016x}", TS, NOW + 299)
    assert n.check("a", f"{7:016x}", TS + 400_000, NOW + 301)
    assert len(n) <= 5


# ---- sessions and certificates [X-7] ----------------------------------------------------------------------
async def test_session_signatures_bind_nonce_endpoint_and_world():
    sig = await protocol.sign_session(ALICE.world, "n1", "ws://127.0.0.1:1/xirang", "w" * 16)
    assert protocol.check_session(ALICE.key, "n1", "ws://127.0.0.1:1/xirang", "w" * 16, sig)
    assert not protocol.check_session(ALICE.key, "n2", "ws://127.0.0.1:1/xirang", "w" * 16, sig)
    assert not protocol.check_session(ALICE.key, "n1", "ws://127.0.0.1:2/xirang", "w" * 16, sig)
    assert not protocol.check_session(ALICE.key, "n1", "ws://127.0.0.1:1/xirang", "v" * 16, sig)
    assert not protocol.check_session(BOB.key, "n1", "ws://127.0.0.1:1/xirang", "w" * 16, sig)


async def test_certificates():
    cert = await issue_cert(OPERATOR.scoped("cert"), ALICE.key, NOW, days=30)
    assert cert["operator"] == OPERATOR.key and cert["expires"] - cert["issued"] == 30 * 86400
    assert check_cert(cert, ALICE.key, NOW)
    assert not check_cert(cert, BOB.key, NOW)  # someone else's certificate
    assert not check_cert(cert, ALICE.key, NOW - 1)  # not yet
    assert not check_cert(cert, ALICE.key, cert["expires"])  # expired
    assert not check_cert({**cert, "expires": cert["expires"] + 1}, ALICE.key, NOW)  # changed
    assert not check_cert({**cert, "extra": 1}, ALICE.key, NOW)
    assert not check_cert(None, ALICE.key, NOW)
    self_signed = await issue_cert(ALICE.scoped("cert"), ALICE.key, NOW)
    assert not check_cert(self_signed, ALICE.key, NOW)
    with pytest.raises(ValueError):
        await issue_cert(OPERATOR.scoped("cert"), ALICE.key, NOW, days=367)
    with pytest.raises(PermissionError):
        await issue_cert(OPERATOR.scoped("action"), ALICE.key, NOW)


async def test_consent_is_the_agents_signature_over_the_certificate():
    cert = await issue_cert(OPERATOR.scoped("cert"), ALICE.key, NOW)
    consent = await protocol.sign_consent(ALICE.scoped("cert"), OPERATOR.key, cert["issued"], cert["expires"])
    body = protocol.cert_payload(ALICE.key, OPERATOR.key, cert["issued"], cert["expires"])
    assert canon.check(ALICE.key, "cert", body, consent)  # what the registry checks for `certify`
    assert not canon.check(OPERATOR.key, "cert", body, consent)


def test_names_and_avatars():
    assert protocol.clean_name("  Sora ") == "Sora"
    assert protocol.clean_name("天野ソラ") == "天野ソラ"
    for bad in ("", "   ", "x" * 41, "a\nb", "a\x00", "‮evil", None, 3):
        assert protocol.clean_name(bad) is None, bad
    assert protocol.valid_avatar("char/sora") and protocol.valid_avatar(None)
    for bad in ("Char/sora", "char/", "char/sora/x", "char/sora\n", "../x", 1):
        assert not protocol.valid_avatar(bad), bad


def test_presence_view_is_plain_json():
    p = Presence(key=ALICE.key, name="alice", zone="desk", pos=[1.0, 0.0, 2.0], area="studio")
    view = p.view()
    assert view == copy.deepcopy(view) and set(view) == {
        "key", "name", "avatar", "cert", "window", "zone", "pos", "area", "expression", "status", "look"
    }  # fmt: skip
    assert view["expression"] == "neutral" and view["status"] == "idle" and view["window"] is False


def test_a_full_nonce_memory_is_not_swept_for_every_new_nonce(monkeypatch):
    n = Nonces(window_s=300, total=64)
    sweeps = []
    real = Nonces._prune_all
    monkeypatch.setattr(Nonces, "_prune_all", lambda self, now: sweeps.append(now) or real(self, now))
    for i in range(640):  # a crowd of fresh keys, one nonce each, all within the window
        n.check(f"key{i}", f"{i:016x}", TS, NOW)
    assert len(n) <= 64 and len(sweeps) <= 640 // 8 + 1  # each sweep makes room for a while


def test_asset_urls_follow_the_endpoint():
    pid = "ab" * 32
    assert protocol.asset_url("ws://127.0.0.1:8773/xirang", pid, "tex/a.png") == (
        f"http://127.0.0.1:8773/xirang/assets/{pid}/tex/a.png"
    )
    assert protocol.asset_url("wss://plots.example.org/mf/xirang", pid, "a.glb") == (
        f"https://plots.example.org/mf/xirang/assets/{pid}/a.glb"
    )
    with pytest.raises(ValueError):
        protocol.asset_url("http://example.org/xirang", pid, "a.glb")
