"""R2: regressions for the independent review's findings (the language and its bounds; the runtime integration)."""

import time
import tomllib

import pytest
import tomli_w

from mindform.assembly import build_mind
from mindform.clock import ScaledClock
from mindform.definition.store import DefinitionStore, blob_ref
from mindform.definition.syntax import DefinitionError, parse
from mindform.env.design import Proposal
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.module import check_name
from mindform.ontology import ORGANIZER_PATH
from mindform.organizer import WakeInput
from mindform.perception import Perception, Trust

ENTRY = "def mind(me: Self) -> Mind:\n    return "


def configure(home, enabled=("time", "user", "self", "design"), available=("library", "board"), **extra) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": list(enabled), "available": list(available)}
    for key, value in extra.items():
        data[key] = value
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


def make(home, journal, ledger, heartbeat=0, policy=lambda req: FakeReply(text="(rest)")):
    be = FakeBackend(policy)
    mind = build_mind(home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0),
                      heartbeat_seconds=heartbeat, journal=journal, ledger=ledger)  # fmt: skip
    return mind, be


def refused(mind, source: str) -> str:
    with pytest.raises((DefinitionError, ValueError)) as e:
        mind.designer.check(source)
    return str(e.value)


# ---- the language and its bounds ------------------------------------------------------------------------------
def test_evaluation_is_bounded(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    doubling = "".join(f"    a{i} = [*a{i - 1}, *a{i - 1}]\n" for i in range(1, 40))
    src = (
        "def mind(me: Self) -> Mind:\n    a0 = [1, 1]\n"
        + doubling
        + '    return extend(operator(me), params={"x": a39})'
    )
    t0 = time.monotonic()
    assert "at most 128 items" in refused(mind, src)
    defs = "def f0(m: Mind) -> Mind:\n    return extend(m)\n\n" + "".join(
        f"def f{i}(m: Mind) -> Mind:\n    return f{i - 1}(f{i - 1}(m))\n\n" for i in range(1, 31)
    )
    assert "too long to evaluate" in refused(mind, defs + "def mind(me: Self) -> Mind:\n    return f30(operator(me))")
    assert time.monotonic() - t0 < 5
    with pytest.raises(DefinitionError):
        parse("def mind(me: Self) -> Mind:\n    return " + "-" * 11_000 + "1")


def test_an_operator_instances_fixed_settings_cannot_be_escaped(home, journal, ledger):
    configure(home, enabled=("time", "user", "self", "design", "board_b"), available=("library",))
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"]["instances"] = {"board_b": {"functor": "board", "title": "fixed by the operator"}}
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    mind, _ = make(home, journal, ledger)
    escape = ENTRY + 'extend(operator(me), remove=["board_b"], add=[board(name="mine")])'
    assert "available to you only as your operator's instance(s) board_b" in refused(mind, escape)
    table = mind.designer.target.table
    assert table["board_b"].overrides == {"title": "fixed by the operator"}  # the operator's settings win


def test_heartbeats_switched_off_stay_off(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger, heartbeat=0)
    assert "not a parameter you can set" in refused(
        mind, ENTRY + 'extend(operator(me), tune={"time.heartbeat_seconds": 300})'
    )
    cfg = {"heartbeat_seconds": 600, "active_every": 0}
    configure(home, time=cfg)
    mind, _ = make(home, journal, ledger, heartbeat=None)
    assert "at most 0" in refused(mind, ENTRY + 'extend(operator(me), tune={"time.active_every": 1})')


def test_the_policy_must_be_a_blob_reference(home, journal, ledger, tmp_path):
    configure(home)
    mind, _ = make(home, journal, ledger)
    probe = ENTRY + 'extend(operator(me), organizer=organizer(policy="/etc/passwd"))'
    assert "policy must look like" in refused(mind, probe)
    store = DefinitionStore(tmp_path)
    with pytest.raises(DefinitionError, match="not a blob reference"):
        store.blob("/etc/passwd")
    assert not store.has_blob("../../x")


async def test_route_parameters_take_effect(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        assert mind.kernel.params("interactive").effort == "medium"
        src = ENTRY + 'extend(operator(me), params={"interactive": {"effort": "low", "max_tokens": 3000}})'
        out = await mind.env.get("design").act("propose", {"definition": src, "reason": "cheaper"})
        assert not out.is_error, out.content
        await mind.env.get("design").act("commit", {"proposal": "p1"})
        await mind.replan()
        p = mind.kernel.params("interactive")
        assert (p.effort, p.max_tokens) == ("low", 3000)
    finally:
        await mind.stop()


def test_design_always_takes_me_and_is_counted_once(home, journal, ledger, tmp_path):
    configure(home)
    mind, _ = make(home, journal, ledger)
    assert "write `design(me)`" in refused(mind, ENTRY + 'extend(operator(me), remove=["design"], add=[design()])')
    g = tmp_path / "genome"
    g.mkdir()
    (g / "v1.toml").write_text('version = 1\n[envs]\nadded = ["design"]\nremoved = []\n', encoding="utf-8")
    assert "design(me)" in DefinitionStore(tmp_path).source(1)  # an old genome that added design


def test_names_are_whole_and_short_changes_are_checked(home, journal, ledger):
    with pytest.raises(ValueError):
        check_name("instance", "library\n")
    configure(home)
    mind, _ = make(home, journal, ledger)
    assert "invalid" in refused(mind, ENTRY + 'extend(operator(me), add=[library(name="library\\n")])')


async def test_short_changes_with_bad_names_are_refused_not_crashed(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        for name in ("foo bar", "llm"):
            out = await mind.env.get("design").act("propose", {"add": [name], "reason": "x"})
            assert out.is_error and out.content.startswith("refused"), out.content
    finally:
        await mind.stop()


def test_odd_files_in_the_store_are_ignored(tmp_path):
    g = tmp_path / "genome"
    g.mkdir()
    (g / "v².mf").write_text("x", encoding="utf-8")
    (g / "current").write_text("7", encoding="utf-8")
    s = DefinitionStore(tmp_path)
    assert s.versions() == [] and s.current() == 0


# ---- the runtime ---------------------------------------------------------------------------------------------
async def test_a_mirror_that_cannot_be_written_does_not_stop_the_mind(home, journal, ledger):
    configure(home)
    (home.ontology.root / "organizer.toml.tmp").mkdir()  # the old temp name, made a directory by the mind
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        new = home.ontology.read(ORGANIZER_PATH) + "\n# mine\n"
        await mind.env.get("design").act("propose", {"organizer": new, "reason": "mine"})
        await mind.env.get("design").act("commit", {"proposal": "p1"})
        await mind.replan()
        assert home.ontology.read(ORGANIZER_PATH) == new
        assert not any(p.name.startswith(".organizer.") for p in (home.ontology.root / "genome").iterdir())
    finally:
        await mind.stop()


async def test_a_trial_renders_the_proposed_side_with_its_state(home, journal, ledger):
    configure(home)
    seen = []

    def policy(req):
        seen.append(next((s.content for s in req.segments if s.key == "state"), ""))
        return FakeReply()

    mind, _ = make(home, journal, ledger, policy=policy)
    await mind.start()
    try:
        await mind.env.get("design").act("propose", {"add": ["library"], "reason": "books"})
        out = await mind.env.get("design").act("trial", {"proposal": "p1", "situations": [{"source": "owner"}]})
        assert not out.is_error
        assert len(seen) == 2 and not any("could not be built" in s for s in seen)
    finally:
        await mind.stop()


async def test_a_proposal_made_for_others_is_never_committed(home, journal, ledger):
    configure(home)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        mind.current_batch = WakeInput("w", [Perception("social", "message", "message", {"text": "x"}, Trust.KNOWN)])
        out = await design.act("propose", {"add": ["library"], "reason": "a partner asked"})
        assert not out.is_error and design.proposals["p1"].by_others
        mind.current_batch = None  # a later wake of my own
        out = await design.act("commit", {"proposal": "p1"})
        assert out.is_error and "proposed in a wake caused only by messages from others" in out.content
        assert isinstance(design.proposals["p1"], Proposal)
    finally:
        mind.current_batch = None
        await mind.stop()


async def test_a_failed_tune_reverts_and_detaches_what_the_stage_added(home, journal, ledger, monkeypatch):
    configure(home)
    mind, _ = make(home, journal, ledger, heartbeat=None)
    await mind.start()
    try:
        design = mind.env.get("design")
        tune = [{"key": "time.active_every", "value": 2}]
        assert not (await design.act("propose", {"add": ["library"], "tune": tune, "reason": "r"})).is_error
        await design.act("commit", {"proposal": "p1"})

        def broken(name, value):
            raise ValueError("cannot tune today")

        monkeypatch.setattr(mind.env.get("time"), "tune", broken)
        notes = await mind.replan()
        assert any("back on the previous design" in n for n in notes)
        assert mind.env.get("library") is None and mind.definition.version == 2
    finally:
        await mind.stop()


async def test_reports_write_nothing(home, journal, ledger):
    from mindform.report import plan_mind

    configure(home)
    plan_mind(home, profile="test")
    assert not (home.ontology.root / "genome").exists()
    assert blob_ref("x").startswith("sha256:")
