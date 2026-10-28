"""R2: trial runs of a design — an isolated clone where nothing is executed (docs/design/R2.md §7)."""

from house_tests.test_kernel import BASE, make, set_envs
from mindform.definition.interface import Situation
from mindform.llm.base import LLMParams
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.organizer import parse_policy
from mindform.trial import NOT_EXECUTED, Side, run_trial


async def test_a_trial_runs_both_designs_and_executes_nothing(home, journal, ledger):
    set_envs(home, [*BASE, "design"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        policy = parse_policy(home.ontology.read_or("organizer.toml"))
        said = []
        mind.env.get("user").frontends.append(type("F", (), {"send": lambda self, t: said.append(t)})())
        now = Side("now", mind.env, policy, FakeBackend(lambda r: FakeReply(text="hi") if not r.turns else FakeReply()))
        loud = FakeBackend(lambda r: FakeReply(calls=[("user.say", {"text": "hello!"}), ("time.set_alarm", {})]))
        then = Side("then", mind.env, policy, loud)
        episodes = len(mind.history.all())
        report = await run_trial(
            now=now, then=then, situations=[Situation("owner", "hey"), Situation("partner", "x")],
            ontology=home.ontology, history=mind.history, clock=mind.clock, journal=journal, ledger=ledger,
            mind=mind.name, params=LLMParams(),
        )  # fmt: skip
        first, second = report.rows
        assert first["situation"] == "your owner says 'hey'"
        assert first["now"]["text"] == "hi" and first["now"]["calls"] == []
        assert first["then"]["calls"] == ["user.say", "time.set_alarm (refused)"]  # decoded, type-checked, never run
        assert "no way to receive this (partner)" in second["now"]["error"]  # this mind has no social environment
        assert said == [] and len(mind.history.all()) == episodes  # nothing said, nothing remembered
        calls = journal.last_calls(10)
        assert calls and all(c["wake_id"].startswith("trial-") for c in calls)
        results = [r for c in calls for r in (c.get("response") or {}).get("calls", [])]
        assert results  # the model's calls are journaled
        assert NOT_EXECUTED == "(trial: not executed)"
    finally:
        await mind.stop()
