"""The tool loop of one activation: sessions (prefix/first/anchor), interruptions, yielding, the fake backend."""

import asyncio
import time

import pytest

from mindform.env.base import ActionSpec, Env, schema
from mindform.env.compose import compose
from mindform.harness import run_wake
from mindform.llm.base import (
    AssistantTurn,
    EffortTurn,
    LLMParams,
    LLMRequest,
    Segment,
    Tier,
    ToolResultsTurn,
    UserTurn,
)
from mindform.llm.fake import FakeBackend, FakeReply, render_neutral

SEGS = [Segment(Tier.STABLE, "c", "constitution"), Segment(Tier.DYNAMIC, "perceptions", "first perceptions")]


class T(Env):
    name = "t"

    def __init__(self):
        super().__init__()
        self.n = 0

    def actions(self):
        async def a(args):
            self.n += 1
            return f"done {self.n}"

        return [ActionSpec("a", "a", schema({}), a)]


def news(text):
    return UserTurn([Segment(Tier.DYNAMIC, "perceptions", text)])


async def wake(journal, be, **kw):
    return await run_wake(
        backend=be,
        segments=kw.pop("segments", SEGS),
        tools=[],
        act=compose(kw.pop("module", T())).act,
        params=LLMParams(),
        journal=journal,
        ledger=None,
        wake_id="w",
        mind="t",
        **kw,
    )


def steps_then_stop(n):
    """Call t.a in each of the first n steps of the activation, then stop."""
    return lambda req: FakeReply(calls=[("t__a", {})] if len(req.current_turns) < 2 * n + 1 else [])


def test_request_helpers_find_the_current_activation_and_the_newest_perceptions():
    req = LLMRequest(SEGS, [], [])
    assert req.first_step and req.current_turns == [] and req.latest("perceptions").content == "first perceptions"
    assert req.latest("nope") is None
    act1 = [AssistantTurn("", []), ToolResultsTurn([])]
    later = LLMRequest(SEGS, [*act1, EffortTurn("low"), news("second")], [], anchor=2)
    assert later.first_step and later.latest("perceptions").content == "second"
    assert later.current_turns == later.turns[2:]
    step2 = LLMRequest(SEGS, [*later.turns, *act1], [], anchor=2)
    assert not step2.first_step and step2.latest("perceptions").content == "second"
    assert not LLMRequest(SEGS, act1, []).first_step


@pytest.mark.spec("H-9")
async def test_an_interruption_follows_the_tool_results_of_its_step(journal):
    asked = []

    async def interrupt():
        asked.append(len(asked))
        return news("the owner: wait!") if len(asked) == 1 else None

    be = FakeBackend(steps_then_stop(2))
    out = await wake(journal, be, interrupt=interrupt)
    assert out.error is None and out.interrupts == 1 and len(asked) == 2  # after each step with tools
    second = be.requests[1].turns
    assert isinstance(second[-2], ToolResultsTurn) and second[-1] == news("the owner: wait!")
    assert be.requests[1].latest("perceptions").content == "the owner: wait!"
    assert [type(t).__name__ for t in out.turns] == [
        "AssistantTurn",
        "ToolResultsTurn",
        "UserTurn",
        "AssistantTurn",
        "ToolResultsTurn",
        "AssistantTurn",
    ]
    wire = render_neutral(be.requests[1])["turns"]
    assert wire[-2]["role"] == "tool" and "wait" not in str(wire[-2]) and wire[-1]["role"] == "user"


async def test_no_interruption_is_taken_when_the_activation_ends_anyway(journal):
    asked = []

    async def interrupt():
        asked.append(1)
        return news("late")

    forever = FakeBackend(lambda req: FakeReply(calls=[("t__a", {})]))
    out = await wake(journal, forever, interrupt=interrupt, max_steps=1)
    assert out.error == "step limit (1) reached" and asked == []  # nothing is taken from the inbox for nothing
    out = await wake(journal, FakeBackend(lambda req: FakeReply()), interrupt=interrupt)
    assert asked == [] and out.steps == 1  # no tools, no step boundary


async def test_should_yield_ends_after_the_step_without_an_error(journal):
    module = T()
    flags = iter([False, True])
    be = FakeBackend(lambda req: FakeReply(calls=[("t__a", {})]))
    out = await wake(journal, be, module=module, should_yield=lambda: next(flags))
    assert out.yielded and out.error is None and out.steps == 2 and module.n == 2
    assert isinstance(out.turns[-1], ToolResultsTurn)


@pytest.mark.spec("O-10")
async def test_a_session_activation_appends_to_the_prefix(journal):
    prefix = [AssistantTurn("", []), ToolResultsTurn([]), AssistantTurn("bye", [])]
    first = [EffortTurn("medium"), news("second")]
    be = FakeBackend(steps_then_stop(1))
    out = await wake(journal, be, prefix=prefix, first=first, anchor=True, session="s-1")
    assert out.turns[:2] == first and len(out.turns) == 5  # the activation's own turns (not the prefix)
    for r in be.requests:
        assert r.turns[:5] == prefix + first and r.anchor == 3 and r.moving_ttl == "1h"
    assert be.requests[1].turns[: len(be.requests[0].turns)] == be.requests[0].turns
    call = journal.last_calls(1)[0]
    assert call["session"] == "s-1" and call["anchor"] == 3
    one_shot = FakeBackend(steps_then_stop(1))
    await wake(journal, one_shot)
    assert one_shot.requests[0].anchor is None and one_shot.requests[0].moving_ttl == "5m"


@pytest.mark.spec("H-4")
async def test_thinking_and_text_are_published_as_separate_steps(journal):
    events = []
    be = FakeBackend(lambda req: FakeReply(text="  plain  ", thinking=" thinking ", calls=[]))
    out = await wake(journal, be, on_step=lambda kind, data: events.append((kind, data)))
    assert out.thoughts == ["thinking"] and out.texts == ["plain"]
    assert events == [("thought", "thinking"), ("text", "plain")]
    quiet = await wake(journal, FakeBackend(lambda req: FakeReply()))
    assert quiet.thoughts == [] and quiet.texts == []


async def test_the_fake_backend_reports_cost_and_waits():
    be = FakeBackend(lambda req: FakeReply(cost_usd=0.25, delay_s=0.05, thinking="hm"))
    t0 = time.monotonic()
    resp = await be.complete(LLMRequest(SEGS, [], []))
    assert time.monotonic() - t0 >= 0.05 and resp.cost_usd == 0.25 and resp.thinking == "hm"
    assert resp.wire_response["thinking"] == "hm"
    task = asyncio.create_task(be.complete(LLMRequest(SEGS, [], [])))
    await asyncio.sleep(0)
    assert not task.done()  # an activation can be acted upon while the "model" thinks
    await task


async def test_the_fake_cache_simulation_reads_a_continued_session_from_the_cache():
    be = FakeBackend(lambda req: FakeReply())
    act1 = [AssistantTurn("hello", []), ToolResultsTurn([])]
    first = await be.complete(LLMRequest(SEGS, act1, [], anchor=0))
    assert first.usage.cache_read_tokens == 0
    second = await be.complete(LLMRequest(SEGS, [*act1, AssistantTurn("bye", []), news("again")], [], anchor=3))
    whole = second.usage.total_input
    assert second.usage.cache_read_tokens >= first.usage.total_input - 1 and second.usage.input_tokens < whole
    other = await be.complete(LLMRequest([Segment(Tier.STABLE, "c", "constitution")], [news("x")], []))
    assert other.usage.cache_read_tokens < second.usage.cache_read_tokens  # only the shared start is read
