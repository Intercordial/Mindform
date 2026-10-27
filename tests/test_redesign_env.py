"""R2: the design environment (Redesign : Fn[Self, Env]) over a stub `mind v1` (docs/design/R2.md §6, §7)."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from mindform.definition.bounds import check_bounds
from mindform.definition.check import check
from mindform.definition.eval import evaluate
from mindform.definition.interface import Definition, DesignReport, MindSelf, TrialReport
from mindform.definition.runtime import Checked
from mindform.definition.store import INITIAL, blob_ref
from mindform.definition.syntax import DefinitionError, parse
from mindform.env.base import EnvContext
from mindform.env.design import DesignEnv
from mindform.organizer import WakeInput
from mindform.perception import Perception, Trust
from tests.test_definition import OP, OPERATOR, B, G

POLICY = (Path(__file__).resolve().parents[1] / "src/mindform/assets/organizer.default.toml").read_text(
    encoding="utf-8"
)


class StubSelf:
    """`mind v1` over the language's test catalog: versions in a list, blobs in a dict."""

    def __init__(self) -> None:
        self.versions = [Definition(0, parse(INITIAL).source, "the initial design", self.check(INITIAL))]
        self.applied = 0
        self.blobs: dict[str, str] = {}
        self.trials: list[tuple[Checked, list]] = []
        self.limited: set[str] = set()

    @property
    def definition(self) -> Definition:
        return self.versions[self.applied]

    @property
    def pending(self) -> Definition | None:
        return self.versions[-1] if len(self.versions) - 1 > self.applied else None

    def design_history(self):
        return [(d.version, d.reason) for d in self.versions[1:]]

    def design_version(self, n: int) -> Definition:
        if not 0 <= n < len(self.versions):
            raise DefinitionError(f"there is no design version {n}")
        return self.versions[n]

    def operator_source(self) -> str:
        return parse(OPERATOR).source

    def bounds(self):
        return B

    def check(self, source: str, blobs=None) -> Checked:
        program = parse(source)
        plan = evaluate(check(program, G), G, OP)
        for m in plan.members.values():
            ref = m.args.get("policy")
            if ref and ref not in (blobs or {}) and ref not in getattr(self, "blobs", {}):
                raise DefinitionError(f"there is no blob {ref}")
        run, notes = check_bounds(plan, B, strict=True)
        return Checked(program.source, plan, run, tuple(notes))

    def dry_run(self, checked: Checked, blobs=None) -> DesignReport:
        now = set(self.definition.checked.run.envs())
        then = checked.run.envs()
        return DesignReport(tuple(then), tuple(n for n in then if n not in now), tuple(n for n in now if n not in then))

    async def trial(self, checked, blobs, situations) -> TrialReport:
        self.trials.append((checked, situations))
        rows = (
            {
                "situation": "the owner says hello",
                "now": {"text": "hi"},
                "then": {"text": "hello!", "calls": ["library.search"]},
            },
        )
        return TrialReport(rows, 0.0012)

    def adopt(self, source: str, reason: str, blobs=None) -> int:
        self.blobs.update(blobs or {})
        n = len(self.versions)
        self.versions.append(Definition(n, parse(source).source, reason, self.check(source)))
        return n

    def allow(self, kind: str) -> str | None:
        return f"at most N {kind}s a day" if kind in self.limited else None

    def members(self):
        return []

    def apply(self) -> None:  # the next wake boundary
        self.applied = len(self.versions) - 1


@dataclass
class Wake:
    causes: list


def env_with(me: StubSelf, trust: Trust = Trust.OWNER) -> DesignEnv:
    env = DesignEnv()
    env.bind("mind", me)
    wake = WakeInput("w", [Perception("user", "message", "message", {"text": "x"}, trust)])
    env.ctx = EnvContext(mind="t", emit=lambda p: None, clock=None, state_dir=None, current_wake=lambda: wake)  # type: ignore[arg-type]
    return env


def test_the_stub_is_a_mind_self():
    assert isinstance(StubSelf(), MindSelf)


async def test_show_propose_commit_rollback():
    me = StubSelf()
    env = env_with(me)
    shown = (await env.act("show", {})).content
    assert "def mind(me: Self) -> Mind:" in shown and "your operator's design" in shown
    assert "you may add: computer_net, library" in shown and "time.heartbeat_seconds" in shown
    out = await env.act(
        "propose", {"add": ["library"], "tune": [{"key": "time.active_every", "value": 2}], "reason": "read"}
    )
    assert not out.is_error and "proposal p1 passes" in out.content
    assert "extend(operator(me), add=[library()], tune={'time.active_every': 2})" in out.content
    assert "adding: library" in out.content
    out = await env.act("commit", {"proposal": "p1"})
    assert "design version 1" in out.content and me.pending is not None and me.definition.version == 0
    assert "v1 pending" in env.observe()
    # a short change builds on the pending version
    out = await env.act("propose", {"remove": ["social"], "reason": "quiet"})
    assert "add=[library()], remove=['social']" not in out.content  # extend's order: remove, add, tune
    assert "remove=['social'], add=[library()]" in out.content
    await env.act("commit", {"proposal": "p2"})
    me.apply()
    assert me.definition.version == 2 and "social" not in me.definition.checked.run.envs()
    out = await env.act("rollback", {"version": 0, "reason": "back"})
    assert "design version 3 = version 0" in out.content
    assert (await env.act("rollback", {"version": 9, "reason": "x"})).is_error


async def test_a_whole_definition_and_a_new_policy():
    me = StubSelf()
    env = env_with(me)
    src = (
        "def with_lib(m: Mind) -> Mind:\n    return extend(m, add=[library()])\n\n"
        "def mind(me: Self) -> Mind:\n    return with_lib(operator(me))"
    )
    out = await env.act("propose", {"definition": src, "organizer": POLICY, "reason": "my own functor, my policy"})
    ref = blob_ref(POLICY)
    assert not out.is_error and f"organizer=organizer(policy=blob('{ref}'))" in out.content
    assert ref not in me.blobs  # written at commit
    await env.act("commit", {"proposal": "p1"})
    assert me.blobs[ref] == POLICY


@pytest.mark.parametrize(
    "args, says",
    [
        ({"reason": ""}, "give a reason"),
        ({"reason": "x"}, "changes nothing"),
        ({"add": ["board"], "reason": "x"}, "not available to you"),
        ({"remove": ["design"], "reason": "x"}, "part of your kernel"),
        (
            {"definition": "def mind(me: Self) -> Mind:\n    return extend(me)", "reason": "x"},
            "expected Mind, got Self",
        ),
        (
            {"definition": "def mind(me: Self) -> Mind:\n    return operator(me)", "add": ["library"], "reason": "x"},
            "not both",
        ),
        ({"organizer": "this is not toml [", "reason": "x"}, "organizer policy rejected"),
        ({"tune": [{"key": "time.heartbeat_seconds", "value": 1}], "reason": "x"}, "at least 60"),
    ],
)
async def test_refused_proposals_say_why(args, says):
    out = await env_with(StubSelf()).act("propose", args)
    assert out.is_error and says in out.content


async def test_others_cannot_make_me_change_and_the_kernel_keeps_the_limits():
    me = StubSelf()
    env = env_with(me, Trust.KNOWN)
    await env.act("propose", {"add": ["library"], "reason": "a partner asked"})
    for action, args in (("commit", {"proposal": "p1"}), ("trial", {"proposal": "p1"}), ("rollback", {"version": 0})):
        out = await env.act(action, args)
        assert out.is_error and "caused only by messages from others" in out.content
    env = env_with(me)
    await env.act("propose", {"add": ["library"], "reason": "mine"})
    me.limited = {"commit"}
    out = await env.act("commit", {"proposal": "p1"})
    assert out.is_error and "a day" in out.content


async def test_trial_runs_through_the_mind_and_reports_both_sides():
    me = StubSelf()
    env = env_with(me)
    await env.act("propose", {"add": ["library"], "reason": "read"})
    out = await env.act("trial", {"proposal": "p1", "situations": [{"source": "owner", "text": "x" * 999}]})
    assert not out.is_error and "nothing was said or done" in out.content
    assert "current: says 'hi'" in out.content and "proposed: says 'hello!'; calls library.search" in out.content
    [(checked, situations)] = me.trials
    assert "library" in checked.run.envs() and len(situations[0].text) == 300
