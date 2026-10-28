"""Regression tests for issues found in the M0 independent review."""

import asyncio
import json

import pytest

from mindform.assembly import build_mind
from mindform.budget import Ledger
from mindform.clock import ScaledClock
from mindform.env.user import QueueFrontend
from mindform.history import Episode, History
from mindform.journal import Journal
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.mind import Inbox
from mindform.organizer import PolicyError, WakeInput, parse_policy
from mindform.perception import Perception, StreamSpec, Trust
from mindform.redact import register_secret

P_OK = '[[segments]]\nkey="p"\ntier="dynamic"\nsource="wake:perceptions"\n'


async def until(cond, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.01)


def _mind(home, journal, ledger, policy, factor=60.0):
    fe = QueueFrontend()
    be = FakeBackend(policy)
    m = build_mind(
        home,
        frontends=[fe],
        backends={"interactive": be, "background": be},
        clock=ScaledClock(factor),
        heartbeat_seconds=0,
        journal=journal,
        ledger=ledger,
    )
    return m, fe, be


@pytest.mark.spec("O-4")
def test_policy_parameters_are_type_checked():
    bad = P_OK + '[[segments]]\nkey="r"\ntier="semi"\nsource="history:recent"\nmin="invalid"\n'
    with pytest.raises(PolicyError):
        parse_policy(bad)
    with pytest.raises(PolicyError):
        parse_policy(P_OK + '[[segments]]\nkey="r"\ntier="semi"\nsource="history:recent"\nmin=30\nmax=10\n')


@pytest.mark.spec("O-6")
@pytest.mark.spec("O-8")
def test_external_sources_cannot_enter_the_system_prompt():
    for src in ("wake:perceptions", "module:observe", "env:observe", "recall:notes", "diary:today"):
        with pytest.raises(PolicyError):
            parse_policy(P_OK + f'[[segments]]\nkey="x"\ntier="stable"\nsource="{src}"\n')
    with pytest.raises(PolicyError):
        parse_policy(P_OK + '[[segments]]\nkey="h"\ntier="stable"\nsource="history:recent"\n')


@pytest.mark.spec("O-5")
def test_at_most_three_breakpoints(home):
    from mind_tests.test_organizer import _org

    pol = '[cache]\nstable_ttl="1h"\nsemi_ttl="1h"\n'
    for i in range(4):
        home.ontology.write(f"self/f{i}.md", f"file {i}")
        pol += f'[[segments]]\nkey="f{i}"\ntier="stable"\nsource="file:self/f{i}.md"\nbreakpoint="1h"\n'
    pol += '[[segments]]\nkey="m"\ntier="semi"\nsource="file:memory/MEMORY.md"\n' + P_OK
    home.ontology.write("organizer.toml", pol)
    segs = _org(home).organize(WakeInput("w", []))
    marks = [s.key for s in segs if s.cache_ttl]
    assert len(marks) == 3 and marks[-1] == "m"


@pytest.mark.spec("M-6")
async def test_a_crashing_source_or_organizer_does_not_kill_the_mind(home, journal, ledger, monkeypatch):
    def policy(req):
        return FakeReply() if not req.first_step else FakeReply(calls=[("user__say", {"text": "ok"})])

    mind, fe, be = _mind(home, journal, ledger, policy)
    calls = {"n": 0}
    real = mind.organizer.organize

    def flaky(batch, policy=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("organizer exploded")
        return real(batch, policy, **kw)

    monkeypatch.setattr(mind.organizer, "organize", flaky)
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("first")
        await until(lambda: mind.wakes == 1)
        assert not mind.busy and "organizer exploded" in mind.history.recent(1)[0]["error"]
        fe.send("second")
        assert await fe.next_reply(5) == "ok"
    finally:
        await mind.stop()


def test_broken_source_becomes_a_note(home, monkeypatch):
    from mind_tests.test_organizer import _org

    org = _org(home)
    monkeypatch.setattr(org, "_recall", lambda wake, limit: 1 / 0)
    segs = org.organize(WakeInput("w", [Perception("user", "message", "m", {"text": "hi"}, trust=Trust.OWNER)]))
    note = next(s for s in segs if s.key == "organizer_note")
    assert "recall" in note.content and segs[-1].key == "perceptions"


@pytest.mark.spec("N-1")
def test_temp_file_symlink_cannot_redirect_writes(home, tmp_path):
    outside = tmp_path / "victim.txt"
    outside.write_text("original")
    (home.ontology.root / "memory" / "note.md.tmp").symlink_to(outside)
    home.ontology.write("memory/note.md", "new content")
    assert outside.read_text() == "original"
    assert home.ontology.read("memory/note.md") == "new content"


@pytest.mark.spec("N-1")
def test_symlinked_diary_files_are_ignored(home, tmp_path):
    from mind_tests.test_organizer import _org

    secret = tmp_path / "outside.md"
    secret.write_text("OUTSIDE-SECRET")
    d = home.ontology.root / "memory" / "episodic" / "2020" / "01"
    d.mkdir(parents=True)
    (d / "2020-01-01.md").symlink_to(secret)
    segs = _org(home).organize(WakeInput("w", []))
    assert not any("OUTSIDE-SECRET" in s.content for s in segs)


def test_unknown_model_fails_before_any_paid_call():
    from mindform.llm.anthropic import AnthropicBackend
    from mindform.llm.deepseek import DeepSeekBackend
    from mindform.llm.pricing import UnknownModel

    with pytest.raises(UnknownModel):
        AnthropicBackend("claude-imaginary-9")
    with pytest.raises(UnknownModel):
        DeepSeekBackend("deepseek-imaginary")


@pytest.mark.spec("H-6")
def test_secrets_are_redacted_in_history_pending_and_prompts(home, journal, ledger, monkeypatch):
    from mind_tests.test_organizer import _org

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-only-SECRET-123456789")
    p = Perception("user", "message", "m", {"text": "my key is sk-test-only-SECRET-123456789"}, trust=Trust.OWNER)
    History(home.history_dir).append(Episode("w0", 1.0, 2.0, "interactive", "fake", [p.to_json()]))
    assert "SECRET-123456789" not in (home.history_dir / "episodes.jsonl").read_text()
    segs = _org(home).organize(WakeInput("w1", [p]))
    assert not any("SECRET-123456789" in s.content for s in segs)
    mind, _, _ = _mind(home, journal, ledger, lambda r: FakeReply())
    mind.perceive(
        Perception(
            "user", "message", "m", {"text": "sk-test-only-SECRET-123456789", "sender": "x"}, trust=Trust.STRANGER
        )
    )
    assert "SECRET-123456789" not in (home.state_dir / "pending.jsonl").read_text()


@pytest.mark.spec("H-6")
def test_multiline_secret_redacted_after_json_escaping(tmp_path):
    key = "-----BEGIN TEST KEY-----\nAAAABBBBCCCCDDDD\n-----END TEST KEY-----"
    register_secret(key)
    j = Journal("t", root=tmp_path)
    j.llm_call({"blob": key})
    assert "AAAABBBBCCCCDDDD" not in j.llm_path.read_text()


@pytest.mark.spec("M-2")
async def test_time_perceptions_count_against_the_global_limit(home, journal, ledger):
    mind, _, _ = _mind(home, journal, ledger, lambda r: FakeReply())
    mind.gate.limiter.global_limit = 1
    mind.gate.limiter.consume({None})
    hb = Perception("time", "heartbeat", "tick", {"text": "heartbeat"})
    decision = mind.perceive(hb)
    assert decision == "queue" and mind._deferred is not None
    mind._deferred.cancel()


@pytest.mark.spec("M-4")
async def test_budget_exhaustion_mid_wake_keeps_the_partial_episode(home, journal, tmp_path):
    led = Ledger(tmp_path / "ledger.jsonl", cap_usd=0.05, margin_usd=0.0)

    class Costly(FakeBackend):
        is_real = True

        async def complete(self, req):
            r = await super().complete(req)
            r.cost_usd = 0.06
            return r

    be = Costly(lambda req: FakeReply(calls=[("user__say", {"text": "hello"})]))
    fe = QueueFrontend()
    mind = build_mind(
        home,
        frontends=[fe],
        backends={"interactive": be, "background": be},
        clock=ScaledClock(60),
        heartbeat_seconds=0,
        journal=journal,
        ledger=led,
    )
    await mind.start()
    try:
        await until(lambda: fe._on_message is not None)
        fe.send("hi")
        await until(lambda: mind.wakes == 1)
    finally:
        await mind.stop()
    ep = mind.history.recent(1)[0]
    assert [a["name"] for a in ep["actions"]] == ["user.say"] and ep["cost_usd"] == 0.06
    assert "budget" in ep["error"] and mind.paused_reason


@pytest.mark.spec("M-5")
async def test_buffered_perceptions_survive_a_restart(home, journal, ledger):
    seen = []

    def policy(req):
        if req.first_step:
            seen.append(req.latest("perceptions").content)
        return FakeReply()

    mind, _, _ = _mind(home, journal, ledger, policy)
    mind.coalesce_seconds = 3600  # the wake would only start much later
    await mind.start()
    mind.perceive(Perception("time", "alarm", "alarm", {"text": "water the plants", "alarm_id": "a1"}))
    await asyncio.sleep(0.1)
    await mind.stop()
    assert (home.state_dir / "inbox.jsonl").exists()
    mind2, _, _ = _mind(home, journal, ledger, policy)
    await mind2.start()
    try:
        await until(lambda: mind2.wakes == 1)
    finally:
        await mind2.stop()
    assert "water the plants" in seen[-1]


@pytest.mark.spec("P-5")
def test_inbox_preserves_arrival_order_across_streams():
    streams = {"a.x": StreamSpec("x"), "b.y": StreamSpec("y")}
    inbox = Inbox(streams)
    a1 = Perception("a", "x", "k", {"text": "a1"}, ts=5.0)
    b1 = Perception("b", "y", "k", {"text": "b1"}, ts=5.0)
    a2 = Perception("a", "x", "k", {"text": "a2"}, ts=5.0)
    for p in (a1, b1, a2):
        inbox.put(p, wake=True)
    assert [p.text for p in inbox.drain("w").perceptions] == ["a1", "b1", "a2"]


def test_history_and_pending_files_are_valid_json(home):
    History(home.history_dir).append(Episode("w0", 1.0, 2.0, "interactive", "fake", []))
    assert json.loads((home.history_dir / "episodes.jsonl").read_text())["wake_id"] == "w0"
