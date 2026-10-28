"""R2: a running mind as the fixed point of its definition — the knot, stages, the organizer policy as part of the
design, trials, the harness's bounds, a higher-order definition end to end, and a stored design under a stricter
operator (docs/design/R2.md §3–§7)."""

import tomllib

import pytest
import tomli_w

from mindform.assembly import build_mind
from mindform.clock import ScaledClock
from mindform.definition.syntax import DefinitionError
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import ORGANIZER_PATH

ENVS = ["time", "user", "self", "design"]


def configure(home, enabled=ENVS, available=("library", "board")) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": list(enabled), "available": list(available)}
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


def make(home, journal, ledger, policy=lambda req: FakeReply(text="(rest)")):
    be = FakeBackend(policy)
    mind = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                      heartbeat_seconds=0, journal=journal, ledger=ledger)  # fmt: skip
    return mind, be


async def act(mind, action, **args):
    out = await mind.env.get("design").act(action, args)
    return out


@pytest.mark.spec("D-6")
async def test_the_knot_is_tied_when_the_composition_starts(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    design = mind.env.get("design")
    assert design.bound["mind"] is mind.kernel  # design(me): bound to the kernel's mind interface
    with pytest.raises(DefinitionError, match="not started"):
        _ = mind.kernel.definition  # nothing reads the mind's own design while it is being built
    await mind.start()
    try:
        assert mind.kernel.definition.version == 0 and "operator(me)" in mind.kernel.definition.source
    finally:
        await mind.stop()


@pytest.mark.spec("D-7")
async def test_a_committed_definition_is_the_next_stage(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        out = await act(mind, "propose", add=["library"], reason="more books")
        assert not out.is_error and "adding: library" in out.content
        out = await act(mind, "commit", proposal="p1")
        assert "design version 1" in out.content
        assert mind.definition.version == 0 and mind.designer.pending.version == 1  # pending within this wake
        assert mind.env.get("library") is None
        notes = await mind.replan()  # the wake boundary
        assert mind.env.get("library") is not None and mind.definition.version == 1
        assert any(n.startswith("design version 1 is in effect: more books") for n in notes)
        assert "extend(operator(me), add=[library()])" in mind.definition.source
        out = await act(mind, "rollback", version=0, reason="too many books")
        await mind.replan()
        assert mind.env.get("library") is None and mind.definition.version == 2
    finally:
        await mind.stop()


@pytest.mark.spec("G-5")
async def test_the_organizer_policy_is_part_of_the_design(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        policy = home.ontology.read(ORGANIZER_PATH)
        out = await mind.env.get("self").act("write", {"path": ORGANIZER_PATH, "content": policy})
        assert out.is_error and "read-only" in out.content and "design.propose(organizer=" in out.content
        new = policy + "\n# my own policy\n"
        out = await act(mind, "propose", organizer=new, reason="my policy")
        assert not out.is_error and "organizer=organizer(policy=blob('sha256:" in out.content
        await act(mind, "commit", proposal="p1")
        assert home.ontology.read(ORGANIZER_PATH) == policy  # the mirror changes at the wake boundary, not now
        await mind.replan()
        assert home.ontology.read(ORGANIZER_PATH) == new
    finally:
        await mind.stop()


@pytest.mark.spec("G-6")
async def test_a_trial_on_a_running_mind_executes_nothing(home, journal, ledger):
    configure(home)

    def policy(req):
        return FakeReply(calls=[("user.say", {"text": "hello!"})]) if req.first_step else FakeReply()

    mind, _ = make(home, journal, ledger, policy)
    await mind.start()
    try:
        said = []
        frontend = type("F", (), {"name": "test", "send": lambda self, t: said.append(t)})()
        mind.env.get("user").frontends.append(frontend)
        await act(mind, "propose", add=["library"], reason="try books")
        episodes = len(mind.history.all())
        out = await act(mind, "trial", proposal="p1", situations=[{"source": "owner", "text": "hi"}])
        assert not out.is_error and "nothing was said or done" in out.content
        assert "calls user.say" in out.content
        assert said == [] and len(mind.history.all()) == episodes and mind.env.get("library") is None
        assert all(c["wake_id"].startswith("trial-") for c in journal.last_calls(2))
    finally:
        await mind.stop()


async def test_the_harness_caps_may_only_be_lowered(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        base = "def mind(me: Self) -> Mind:\n    return extend(operator(me), harness=harness({}))"
        for arg, says in (("budget_interactive=5.0", "at most 1"), ("budget_interactive=0", "at least 0.01")):
            out = await act(mind, "propose", definition=base.format(arg), reason="x")
            assert out.is_error and says in out.content
        out = await act(mind, "propose", definition=base.format("budget_interactive=0.25"), reason="spend less")
        assert not out.is_error
        assert not (await act(mind, "commit", proposal="p1")).is_error  # refused proposals take no number
        await mind.replan()
        assert mind.harness.activation_budget("interactive") == 0.25
        assert mind.harness.activation_budget("background") == 0.5  # the operator's
    finally:
        await mind.stop()


async def test_a_higher_order_definition_runs(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        src = (
            "def twice(f: Fn[[], Env]) -> list[Env]:\n"
            '    """Two instances of one functor: generative application."""\n'
            "    return [f(name='shelf_a'), f(name='shelf_b')]\n\n"
            "def mind(me: Self) -> Mind:\n"
            "    return extend(operator(me), add=twice(library))"
        )
        out = await act(mind, "propose", definition=src, reason="two shelves")
        assert out.is_error and "at most 1 instance(s) of library" in out.content  # the operator's bound
        cfg = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
        cfg["definition"] = {"instances": {"library": 2}}
        home.config_path.write_text(tomli_w.dumps(cfg), encoding="utf-8")
        await mind.replan()  # the operator's change is read at a wake boundary
        out = await act(mind, "propose", definition=src, reason="two shelves")
        assert not out.is_error, out.content
        assert not (await act(mind, "commit", proposal="p1")).is_error
        await mind.replan()
        assert mind.env.get("shelf_a") is not None and mind.env.get("shelf_b") is not None
        assert mind.env.get("shelf_a") is not mind.env.get("shelf_b")
    finally:
        await mind.stop()


@pytest.mark.spec("D-10")
async def test_a_stored_design_under_a_stricter_operator_is_skipped_not_lost(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        await act(mind, "propose", add=["library"], reason="r")
        await act(mind, "commit", proposal="p1")
        await mind.replan()
    finally:
        await mind.stop()
    configure(home, available=("board",))  # the operator takes the library away
    mind2, _ = make(home, journal, ledger)
    assert mind2.definition.version == 1 and mind2.env.get("library") is None  # skipped, not rolled back
    assert any("library" in n for n in mind2.definition.checked.notes)
    configure(home)  # and gives it back: the stored version applies again
    mind3, _ = make(home, journal, ledger)
    assert mind3.env.get("library") is not None and mind3.definition.version == 1


@pytest.mark.spec("G-4")
async def test_an_operator_change_that_breaks_a_pinned_member_falls_back_at_the_boundary(home, journal, ledger):
    configure(home, enabled=["time", "user", "design"], available=("library",))  # no self environment yet
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        whole = "def mind(me: Self) -> Mind:\n    m = operator(me)\n    return extend(m, add=[library()])"
        assert not (await act(mind, "propose", definition=whole, reason="books")).is_error
        await act(mind, "commit", proposal="p1")
        await mind.replan()
        src = (
            "def mind(me: Self) -> Mind:\n    return compose(envs=[time(), user(), library(), design(me)], "
            "organizer=organizer(), harness=harness(), llm={'interactive': fake(), 'background': fake()})"
        )
        mind.designer.adopt(src, "my own, written out")  # a whole design without self (as the operator allowed)
        await mind.replan()
        assert mind.definition.version == 2 and mind.env.get("self") is None
        configure(home, enabled=["time", "user", "self", "design"], available=("library",))  # self is pinned now
        notes = await mind.replan()
        assert mind.env.get("self") is not None  # the stage falls back to one that has it
        assert mind.definition.version == 3 and mind.definition.reason.startswith("automatic rollback: v2 ")
        assert any("could not be applied after your operator's change" in n for n in notes)
    finally:
        await mind.stop()
