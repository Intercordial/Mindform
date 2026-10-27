"""R1 part M on M8: module context segments [O-9] and the kernel's context@1 [E-11]."""

import json
import os
import tomllib
from itertools import count

import pytest
import tomli_w

from mindform.assembly import build_mind
from mindform.clock import Clock, ScaledClock
from mindform.env.base import Env, Module, ModuleContext, SegmentDecl, assert_segments_deterministic
from mindform.env.board import BoardEnv
from mindform.env.compose import Composite, CompositionError, compose
from mindform.env.context import ContextService
from mindform.env.self import SelfEnv
from mindform.env.time import TimeEnv
from mindform.history import History
from mindform.llm.base import Tier
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.organizer import Organizer, PolicyError, WakeInput, parse_policy

BASE_POLICY = (
    '[[segments]]\nkey="constitution"\ntier="stable"\nsource="asset:constitution"\n'
    '[[segments]]\nkey="p"\ntier="dynamic"\nsource="wake:perceptions"\n'
)


def policy_with(*segments: str) -> str:
    return BASE_POLICY + "".join(f"[[segments]]\n{s}\n" for s in segments)


class Notes(Env):
    """A module with one segment of each tier; `text` is its state."""

    name = "notes"

    def __init__(self) -> None:
        super().__init__()
        self.text = "first"
        self.ticks = count()

    def segments(self) -> list[SegmentDecl]:
        return [
            SegmentDecl("fixed", Tier.STABLE, "a stable segment", lambda: f"stable: {self.text}"),
            SegmentDecl("list", Tier.SEMI, "a semi segment", lambda: f"semi: {self.text}"),
            SegmentDecl("now", Tier.DYNAMIC, "a dynamic segment", lambda: f"tick {next(self.ticks)}"),
        ]


def _organizer(home, *modules: Module) -> Organizer:
    clock = Clock()
    env = compose(*modules)
    for m in env.modules:
        m.ctx = ModuleContext(mind="t", emit=lambda p: None, clock=clock, state_dir=home.state_dir)
    return Organizer(home.ontology, env, History(home.history_dir), clock)


def _organize(org: Organizer, *segments: str) -> dict[str, str]:
    pol = parse_policy(policy_with(*segments))
    org.ontology.write("organizer.toml", policy_with(*segments))
    assert not pol.warnings
    return {s.key: s.content for s in org.organize(WakeInput("w", []))}


def _board(tmp_path, agent="sora") -> BoardEnv:
    return BoardEnv(tmp_path / "shared" / "board.json", agent)


# ---- segments declared by modules [O-9] -------------------------------------------------------------


def test_segment_declarations_are_named_and_composed():
    with pytest.raises(ValueError, match="segment name"):
        SegmentDecl("Bad Name", Tier.SEMI, "x", lambda: "")
    n = Notes()
    segs = Composite([n, TimeEnv(heartbeat_seconds=0)]).segments()
    assert list(segs) == ["notes/fixed", "notes/list", "notes/now"]
    assert segs["notes/list"][0] is n and segs["notes/list"][1].tier == Tier.SEMI

    class Twice(Env):
        name = "twice"

        def segments(self):
            return [SegmentDecl("a", Tier.SEMI, "", lambda: "1"), SegmentDecl("a", Tier.SEMI, "", lambda: "2")]

    with pytest.raises(CompositionError, match="segment name conflict: twice/a"):
        Composite([Twice()])  # checked when the composition is formed
    with pytest.raises(CompositionError, match="segment name conflict"):
        Composite([Twice()], bind=False)  # ... also in a dry run


@pytest.mark.spec("O-9")
def test_module_segment_sources_parse_by_syntax_only():
    ok = parse_policy(policy_with('key="b"\ntier="stable"\nsource="module:nosuch/thing"'))
    assert ok.segments[-1].source == "module:nosuch/thing"  # whether it exists is decided per wake
    for bad in ("module:Board/open", "module:board/", "module:/open", "module:board/open/x", "module:a__b/open"):
        with pytest.raises(PolicyError, match="unknown source"):
            parse_policy(policy_with(f'key="b"\ntier="semi"\nsource="{bad}"'))


@pytest.mark.spec("O-9")
def test_module_segments_are_placed_in_their_tier_or_a_less_stable_one(home):
    notes = Notes()
    org = _organizer(home, notes)
    out = _organize(
        org,
        'key="fixed"\ntier="stable"\nsource="module:notes/fixed"\ntitle="Fixed"',
        'key="list"\ntier="dynamic"\nsource="module:notes/list"\nmax_chars=4',  # less stable than declared: fine
    )
    assert out["fixed"] == "# Fixed\n\nstable: first"
    assert out["list"].startswith("semi") and "rest omitted" in out["list"]
    assert "organizer_note" not in out
    # more stable than declared: left out, and the mind is told
    out = _organize(org, 'key="list"\ntier="stable"\nsource="module:notes/list"')
    assert "list" not in out and "notes/list may only be placed in the semi tier" in out["organizer_note"]
    out = _organize(org, 'key="now"\ntier="semi"\nsource="module:notes/now"')
    assert "now" not in out and "dynamic tier" in out["organizer_note"]
    # a segment the module does not declare: left out with a note
    out = _organize(org, 'key="x"\ntier="dynamic"\nsource="module:notes/missing"')
    assert "x" not in out and "has no segment 'missing'" in out["organizer_note"]
    # a module that is not attached (hot-plug): silently skipped
    out = _organize(org, 'key="x"\ntier="semi"\nsource="module:board/open"')
    assert "x" not in out and "organizer_note" not in out


@pytest.mark.spec("O-9")
def test_stable_and_semi_segments_must_render_deterministically(tmp_path):
    assert_segments_deterministic(Notes())  # the dynamic one may change between renders

    class Clocky(Env):
        name = "clocky"

        def segments(self):
            ticks = count()
            return [SegmentDecl("t", Tier.SEMI, "", lambda: str(next(ticks)))]

    with pytest.raises(AssertionError, match="clocky/t"):
        assert_segments_deterministic(Clocky())


def test_a_failing_segment_does_not_break_the_wake(home):
    class Broken(Env):
        name = "broken"

        def segments(self):
            return [
                SegmentDecl("raises", Tier.SEMI, "", lambda: 1 / 0),
                SegmentDecl("number", Tier.SEMI, "", lambda: 42),
            ]

    org = _organizer(home, Broken())
    out = _organize(
        org,
        'key="a"\ntier="semi"\nsource="module:broken/raises"',
        'key="b"\ntier="semi"\nsource="module:broken/number"',
    )
    assert "a" not in out and "b" not in out
    assert "ZeroDivisionError" in out["organizer_note"] and "rendered int" in out["organizer_note"]


def test_churn_counts_renders_and_changes_of_cached_segments(home):
    notes = Notes()
    org = _organizer(home, notes)
    segs = (
        'key="fixed"\ntier="stable"\nsource="module:notes/fixed"',
        'key="now"\ntier="dynamic"\nsource="module:notes/now"',
    )
    _organize(org, *segs)
    _organize(org, *segs)
    notes.text = "second"
    _organize(org, *segs)
    _organize(org, *segs)
    assert org.churn["fixed"]["renders"] == 4 and org.churn["fixed"]["changes"] == 1
    assert org.churn["constitution"] == {**org.churn["constitution"], "renders": 4, "changes": 0}
    assert "now" not in org.churn and "p" not in org.churn  # dynamic segments change every wake anyway
    org.organize(WakeInput("dry", []), parse_policy(policy_with(*segs)))  # an explicit policy (a dry run)
    assert org.churn["fixed"]["renders"] == 4  # ... is not counted


@pytest.mark.spec("O-8")
@pytest.mark.spec("O-9")
def test_board_offers_its_open_items_as_a_dynamic_segment(tmp_path, home):
    board = _board(tmp_path)
    (decl,) = board.segments()
    assert (decl.name, decl.tier) == ("open", Tier.DYNAMIC)  # titles written by others: dynamic only
    assert decl.render() is None  # empty board
    items = [
        {"id": "b1", "title": "春庭之歌 lyrics", "status": "idea", "by": "nana", "created": 1.0, "updated": 9.0,
         "notes": [{"by": "nana", "ts": 9.0, "text": "a note that must not show"}]},
        {"id": "b2", "title": "fix «the» lantern", "status": "doing", "by": "yui", "created": 2.0, "updated": 3.0},
        {"id": "b3", "title": "old thing", "status": "done", "by": "sora", "created": 0.5, "updated": 1.0},
        {"id": "b4", "title": "arrange", "status": "idea", "by": "sora", "created": 3.0, "updated": 4.0},
    ]  # fmt: skip
    board.path.parent.mkdir(parents=True)
    board.path.write_text(json.dumps({"items": items}), encoding="utf-8")
    text = decl.render()
    assert text.splitlines() == [
        "- b2 [doing] «fix ‹the› lantern»",
        "- b1 [idea] «春庭之歌 lyrics»",
        "- b4 [idea] «arrange»",
    ]
    assert decl.render() == text  # deterministic all the same: a continued session gets it only when it changes
    org = _organizer(home, board)
    out = _organize(org, 'key="board"\ntier="dynamic"\nsource="module:board/open"')
    assert "春庭之歌" in out["board"]
    for tier in ("semi", "stable"):  # never in the cached prefix
        out = _organize(org, f'key="board"\ntier="{tier}"\nsource="module:board/open"')
        assert "board" not in out and "board/open may only be placed in the dynamic tier" in out["organizer_note"]


@pytest.mark.spec("O-9")
def test_the_default_policy_does_not_place_the_board_segment():
    from mindform.organizer import default_policy

    assert not any(s.source.startswith("module:board/") for s in default_policy().segments)


# ---- the kernel's context@1 [E-11] ------------------------------------------------------------


def set_envs(home, enabled, available=None):
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": enabled, **({"available": available} if available is not None else {})}
    before = home.config_path.stat().st_mtime
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    os.utime(home.config_path, (before + 5, before + 5))


def make(home, journal, ledger, policy=lambda req: FakeReply(text="(rest)"), heartbeat=0):
    be = FakeBackend(policy)
    mind = build_mind(
        home,
        backends={"interactive": be, "background": be},
        clock=ScaledClock(60.0),
        heartbeat_seconds=heartbeat,
        journal=journal,
        ledger=ledger,
    )
    return mind, be


@pytest.mark.spec("E-11")
async def test_the_kernel_provides_context_and_design_and_self_are_bound_to_it(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    kernel = mind.kernel
    assert isinstance(kernel, ContextService) and ("context", 1) in [(i.name, i.version) for i in kernel.provides]
    assert mind.env.get("context") is None and not any(q.startswith("context.") for q in mind.env.actions())
    assert mind.env.get("self").bound["context"] is kernel and mind.env.get("design").bound["context"] is kernel
    # context@1: request a reorganization, read the session (both kept by the organizer)
    assert mind.organizer.reorganize_requested is None and kernel.session_info() is None
    kernel.request_reorganize("because")
    assert mind.organizer.reorganize_requested == "because"

    class FakeSession:
        def info(self):
            return {"id": "s1", "activations": 2}

    mind.organizer.session = FakeSession()
    assert kernel.session_info() == {"id": "s1", "activations": 2}


@pytest.mark.spec("E-11")
async def test_the_context_provider_survives_hot_plug(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        set_envs(home, ["time", "user", "self", "design", "board"], ["board"])
        await mind.replan()
        set_envs(home, ["time", "user", "self"], ["board"])
        await mind.replan()
        assert mind.env.get("design") is None and mind.env.get("self").bound["context"] is mind.kernel
        set_envs(home, ["time", "user", "self", "design"], ["board"])
        await mind.replan()
        assert mind.env.get("design").bound["context"] is mind.kernel
    finally:
        await mind.stop()


@pytest.mark.spec("E-11")
async def test_design_and_self_request_a_reorganization(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    asked = lambda: mind.organizer.reorganize_requested  # noqa: E731
    try:
        design, me = mind.env.get("design"), mind.env.get("self")
        await design.act("propose", {"add": ["board"], "reason": "board"})
        await design.act("commit", {"proposal": "p1"})
        assert asked() == "design version 1"
        await design.act("rollback", {"version": 0, "reason": "back"})
        assert asked() == "design version 2"
        mind.organizer.reorganize_requested = None
        await me.act("write", {"path": "memory/notes/x.md", "content": "a note"})
        assert asked() is None  # ordinary files do not
        await me.act("append", {"path": "self/soul.md", "content": "\nI like rain."})
        assert asked() == "self/soul.md changed"
        await me.act("write", {"path": "self/charter.md", "content": "be kind"})
        assert asked() == "self/charter.md changed"
        mind.organizer.reorganize_requested = None
        out = await me.act("write", {"path": "organizer.toml", "content": BASE_POLICY})
        assert out.is_error and "read-only" in out.content and asked() is None  # part of the design (R2)
        out = await design.act("propose", {"organizer": BASE_POLICY, "reason": "a smaller context"})
        assert not out.is_error, out.content
        await design.act("commit", {"proposal": "p2"})
        assert asked() == "design version 3"  # a new organizer policy comes with a new design
    finally:
        await mind.stop()
    # without a context provider (e.g. in a bare composition) they still work
    bare = SelfEnv(home.ontology)
    Composite([bare])
    assert bare.bound.get("context") is None
    assert "wrote" in (await bare.act("write", {"path": "self/soul.md", "content": "x"})).content
