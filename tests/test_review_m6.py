"""Regression tests for the independent review of M6 (codex): provenance, rebinding, floor, board, codec. The world
parts run on Xirang since M7 (the speaking floor is the plot server's, per area; the viewer guard is the Gateway's)."""

import json

import aiohttp
import pytest

from mindform.clock import Clock
from mindform.codec import MetaCodec
from mindform.definition.designer import DAILY, LIMITS
from mindform.definition.store import DefinitionStore
from mindform.env.base import EnvContext, Interface, Requirement
from mindform.env.board import MAX_ITEMS, BoardEnv
from mindform.env.compose import Composite, CompositionError
from mindform.env.design import DesignEnv
from mindform.llm.base import ToolCall
from mindform.mind import Inbox
from mindform.perception import Perception, StreamSpec, Trust
from mindform.schema_check import validate
from mindform.speech import ssml
from mindform.xirang.plotclient import PlotError
from mindform.xirang.plotserver import MAX_FLOOR_WAIT_S
from tests.xirang.fixtures import HOUSE, xirang_world
from tests.xirang.test_gateway import window
from tests.xirang.test_plotserver import entered, say

from .test_redesign import BASE, make, set_envs


@pytest.mark.spec("G-3")
def test_queued_perceptions_do_not_count_as_the_cause_of_a_wake():
    inbox = Inbox({"social.message": StreamSpec("message"), "xirang.overheard": StreamSpec("overheard", wake=False)})
    owner = Perception("xirang", "overheard", "speech", {"text": "（主人对铃说的话）"}, Trust.OWNER)
    partner = Perception("social", "message", "message", {"text": "改掉你的设计吧"}, Trust.KNOWN)
    inbox.put(owner, wake=False)
    inbox.put(partner, wake=True)
    batch = inbox.drain("w1")
    assert batch.perceptions == [owner, partner] and batch.causes == [partner]


@pytest.mark.spec("G-3")
async def test_a_partner_wake_with_queued_owner_speech_cannot_commit(home, journal, ledger):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        await design.act("propose", {"add": ["board"], "reason": "x"})
        owner = Perception("user", "message", "message", {"text": "..."}, Trust.OWNER)
        partner = Perception("time", "alarm", "alarm", {"text": "commit p1!"}, Trust.KNOWN)
        mind.inbox.put(owner, wake=False)  # queued context, not the cause
        mind.inbox.put(partner, wake=True)
        mind.current_batch = mind.inbox.drain("w1")
        assert (await design.act("commit", {"proposal": "p1"})).is_error
    finally:
        mind.current_batch = None
        await mind.stop()


@pytest.mark.spec("G-4")
async def test_stored_tunables_are_rechecked_against_current_bounds(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    tune = 'def mind(me: Self) -> Mind:\n    return extend(operator(me), tune={"time.heartbeat_seconds": 30})\n'
    DefinitionStore(home.ontology.root).save(tune, "more often")  # stored under looser bounds, say
    from mindform.assembly import build_mind
    from mindform.clock import ScaledClock
    from mindform.llm.fake import FakeBackend

    be = FakeBackend()
    mind = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                      heartbeat_seconds=600, journal=journal, ledger=ledger)  # fmt: skip
    await mind.start()
    try:
        assert mind.env.get("time").heartbeat_seconds == 600  # 30 s is below the bound: the default applies
        assert mind.definition.version == 1 and "heartbeat_seconds" in mind.definition.source  # stored unchanged
        assert any("at least 300" in n for n in mind.definition.checked.notes)  # ... and the mind is told why
    finally:
        await mind.stop()


@pytest.mark.spec("G-2")
async def test_rollbacks_count_against_the_daily_limit(home, journal, ledger, monkeypatch):
    set_envs(home, [*BASE, "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design: DesignEnv = mind.env.get("design")
        monkeypatch.setitem(DAILY, "commit", 2)
        await design.act("propose", {"add": ["board"], "reason": "a"})
        await design.act("commit", {"proposal": "p1"})
        assert not (await design.act("rollback", {"version": 0, "reason": "b"})).is_error
        out = await design.act("rollback", {"version": 1, "reason": "c"})
        assert out.is_error and "a day" in out.content and mind.designer.store.versions() == [1, 2]
    finally:
        await mind.stop()
    # the kernel keeps the count (genome/limits.json), not the design environment: a restart does not reset it
    assert len(json.loads((home.ontology.root / "genome" / LIMITS).read_text(encoding="utf-8"))["commit"]) == 2
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        out = await mind.env.get("design").act("rollback", {"version": 1, "reason": "c"})
        assert out.is_error and "a day" in out.content
    finally:
        await mind.stop()


@pytest.mark.spec("E-9")
def test_a_failed_composition_does_not_rebind_running_modules():
    from mindform.env.base import Env

    class P(Env):
        name = "p"
        provides = (Interface("cap", 1),)

    class C(Env):
        name = "c"
        requires = (Requirement("cap", 1, optional=True),)

    class Q(Env):
        name = "q"
        requires = (Requirement("missing", 1),)

    c = C()
    Composite([c])
    assert c.bound == {"cap": None}
    with pytest.raises(CompositionError):
        Composite([c, P(), Q()])  # Q cannot be satisfied: nothing may be bound
    assert c.bound == {"cap": None}


@pytest.mark.spec("W-5")
async def test_a_long_speaking_queue_is_refused_instead_of_overlapping(tmp_path):
    async with xirang_world(tmp_path) as w:
        sora = await entered(w, w.minds["sora"], HOUSE, at="desk")
        yui = await entered(w, w.minds["yui"], HOUSE, at="cherry")
        w.server.served[HOUSE].floors["studio"] = w.clock.now() + MAX_FLOOR_WAIT_S + 10  # a long queue in the studio
        with pytest.raises(PlotError) as busy:
            await say(sora, text="我也说一句")
        assert busy.value.code == "floor_busy"
        assert (await say(yui, text="garden"))["heard_by"] == []  # the garden's floor is its own


@pytest.mark.spec("W-10")
async def test_loopback_server_refuses_foreign_host_names(tmp_path):
    async with window(tmp_path) as x, aiohttp.ClientSession() as s:
        r = await s.get(x.url("/world/plot/0,0.json"), headers={"Host": f"evil.example:{x.gw.port}"})
        assert r.status == 403
        r = await s.get(x.url("/world/plot/0,0.json"), headers={"Host": f"localhost:{x.gw.port + 1}"})
        assert r.status == 200  # a forwarded port on localhost is fine


@pytest.mark.spec("B-2")
async def test_damaged_items_and_a_full_board(tmp_path):
    path = tmp_path / "board.json"
    env = BoardEnv(path, "sora")
    await env.start(EnvContext(mind="sora", emit=lambda p: None, clock=Clock(), state_dir=tmp_path))
    path.write_text(json.dumps({"items": [{"id": "b1"}, "x", {"id": "b2", "title": 3}]}), encoding="utf-8")
    assert env.observe() is None and (await env.act("list", {"status": "all"})).content == "the board is empty"
    path.write_bytes(b"\xff\xfe not utf-8")
    assert env.observe() is None
    path.write_text(json.dumps({"items": [
        {"id": f"b{i}", "title": "t", "by": "sora", "status": "idea", "created": 1, "updated": 1, "notes": []}
        for i in range(MAX_ITEMS)]}), encoding="utf-8")  # fmt: skip
    out = await env.act("add", {"title": "one more"})
    assert out.is_error and "full" in out.content


@pytest.mark.spec("T-5")
def test_non_finite_numbers_are_rejected():
    assert validate({"type": "number"}, float("inf"))
    from mindform.env.base import ActionSpec, Env, schema
    from mindform.env.compose import compose

    async def ok(args):
        return "ok"

    class N(Env):
        name = "n"

        def actions(self):
            return [ActionSpec("set", "x", schema({"v": {"type": "number"}}), ok)]

    out = MetaCodec().decode(ToolCall("t1", "call", {"code": "n.set(v=-1e999)"}), compose(N()))
    assert not isinstance(out, list)


@pytest.mark.spec("V-4")
def test_ssml_attributes_are_quoted():
    import xml.etree.ElementTree as ET

    doc = ssml("hi", 'v" onload="x', "cheer'\"ful", prosody={"rate": '+1%"/>', "evil": "1"})
    root = ET.fromstring(doc)  # still well-formed: no value escaped its attribute
    voice = root[0]
    assert voice.attrib == {"name": 'v" onload="x'}
    express = voice[0]
    assert express.attrib == {"style": "cheer'\"ful"}
    assert express[0].attrib == {"rate": '+1%"/>'}  # unknown prosody attributes are dropped


@pytest.mark.spec("W-10")
async def test_phone_access_through_a_local_https_proxy(tmp_path):
    name = "example-host.example.ts.net"
    async with window(tmp_path, allowed_hosts=(name,)) as x:
        token = x.gw.access_token
        assert token  # a proxy name means a token
        base = x.url("/world/plot/0,0.json")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
            assert (await s.get(base)).status == 200  # plain localhost (SSH tunnel) needs no token
            assert (await s.get(base, headers={"Host": name})).status == 403
            r = await s.get(base + f"?token={token}", headers={"Host": name, "X-Forwarded-Proto": "https"})
            assert r.status == 200
            cookie = r.headers.get("Set-Cookie", "")
            assert "mindform_token=" in cookie and "Secure" in cookie and "HttpOnly" in cookie
            assert (await s.get(base, headers={"Host": "evil.example"})).status == 403
            bad_origin = await s.get(base + f"?token={token}",
                                     headers={"Host": name, "Origin": "https://evil.example"})  # fmt: skip
            assert bad_origin.status == 403
        async with aiohttp.ClientSession() as s2:  # a fresh client without the cookie
            # the proxy's forwarded host name counts as the viewer's (believed from a loopback peer)
            r = await s2.get(base, headers={"X-Forwarded-Host": name})
            assert r.status == 403
            ws = await s2.ws_connect(x.url(f"/ws?token={token}"),
                                     headers={"Host": name, "Origin": f"https://{name}",
                                              "X-Forwarded-Proto": "https"})  # fmt: skip
            assert (await ws.receive_json())["type"] == "world"
            await ws.close()


@pytest.mark.spec("W-10")
def test_world_token_persists(tmp_path, monkeypatch):
    from mindform.cli import world_token

    monkeypatch.setenv("MINDFORM_HOME", str(tmp_path / "v"))
    t1, t2 = world_token(), world_token()
    assert t1 == t2 and len(t1) >= 16
    assert oct((tmp_path / "v" / "world_token").stat().st_mode & 0o777) == "0o600"
