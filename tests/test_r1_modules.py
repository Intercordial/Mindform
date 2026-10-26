"""R1 part M: module context segments [O-9], the kernel's context module [E-11] and the modules view."""

import asyncio
import json
import os
import re
import tomllib
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from itertools import count

import pytest
import tomli_w

from mindform.assembly import build_mind
from mindform.cli import main
from mindform.clock import Clock, ScaledClock
from mindform.env.base import Module, ModuleContext, SegmentDecl, assert_segments_deterministic
from mindform.env.board import BoardEnv
from mindform.env.compose import Composite, CompositionError, compose
from mindform.env.context import ContextModule, ContextService
from mindform.env.self import SelfEnv
from mindform.env.time import TimeEnv
from mindform.genome import Genome, GenomeError
from mindform.history import History
from mindform.llm.base import Tier
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.mind import Decision
from mindform.modules_view import (
    layout,
    render_html,
    render_json,
    render_text,
    snapshot,
    snapshot_path,
    write_snapshot,
)
from mindform.organizer import Organizer, PolicyError, WakeInput, parse_policy
from mindform.perception import Perception, Trust

BASE_POLICY = (
    '[[segments]]\nkey="constitution"\ntier="stable"\nsource="asset:constitution"\n'
    '[[segments]]\nkey="p"\ntier="dynamic"\nsource="wake:perceptions"\n'
)


def policy_with(*segments: str) -> str:
    return BASE_POLICY + "".join(f"[[segments]]\n{s}\n" for s in segments)


class Notes(Module):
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

    class Twice(Module):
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

    class Clocky(Module):
        name = "clocky"

        def segments(self):
            ticks = count()
            return [SegmentDecl("t", Tier.SEMI, "", lambda: str(next(ticks)))]

    with pytest.raises(AssertionError, match="clocky/t"):
        assert_segments_deterministic(Clocky())


def test_a_failing_segment_does_not_break_the_wake(home):
    class Broken(Module):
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


# ---- the kernel's context module [E-11] ------------------------------------------------------------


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
async def test_every_composition_has_the_kernel_context_module(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    ctx = mind.env.get("context")
    assert isinstance(ctx, ContextModule) and isinstance(ctx, ContextService)
    assert [(i.name, i.version) for i in ctx.provides] == [("context", 1)]
    assert ctx.actions() == [] and ctx.instructions() is None
    assert not any(q.startswith("context.") for q in mind.env.actions())  # the tools are unchanged
    spec = mind.streams["context.reorganize"]
    assert spec.wake is False and spec.overflow == "latest"
    assert mind.perceive(Perception("context", "reorganize", "note", {"text": "x"}, Trust.SYSTEM)) == Decision.QUEUE
    order = [m.name for m in mind.env.modules]
    assert order.index("context") < order.index("self") and order.index("context") < order.index("design")
    assert mind.env.get("self").bound == {"context": ctx} and mind.env.get("design").bound == {"context": ctx}
    # context@1: request a reorganization, read the session
    assert mind.reorganize_requested is None and ctx.session_info() is None
    ctx.request_reorganize("because")
    assert mind.reorganize_requested == "because"

    class FakeSession:
        def info(self):
            return {"id": "s1", "activations": 2}

    mind.session = FakeSession()
    assert ctx.session_info() == {"id": "s1", "activations": 2}
    # a mind given a context module keeps it (no second one)
    again = type(mind)(mind.home, mind.config, mind.env, mind.router, clock=mind.clock, journal=journal, ledger=ledger)
    assert [m.name for m in again.env.modules].count("context") == 1 and again.env.get("context") is ctx


@pytest.mark.spec("E-11")
async def test_the_context_module_survives_hot_plug_and_cannot_be_designed_away(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        ctx = mind.env.get("context")
        set_envs(home, ["time", "user", "self", "design", "board"], ["board"])
        await mind.replan()
        set_envs(home, ["time", "user", "self"], ["board"])
        await mind.replan()
        assert mind.env.get("context") is ctx and mind.env.get("design") is None
        set_envs(home, ["time", "user", "self", "design", "context"], ["board"])  # listing it changes nothing
        await mind.replan()
        assert mind.env.get("context") is ctx and mind.env.get("design") is not None
        design = mind.env.get("design")
        assert "context" not in (await design.act("show", {})).content.split("you may remove:")[1].split("\n")[0]
        out = await design.act("propose", {"remove_envs": ["context"], "reason": "no reorganizing"})
        assert out.is_error and "kernel" in out.content
        with pytest.raises(GenomeError, match="kernel"):
            Genome(envs_removed=("context",)).checked(["time"], [], {})
        dry = await design.act("propose", {"add_envs": ["board"], "reason": "dry run with the kernel module"})
        assert not dry.is_error and "actions: " in dry.content
        listed = dry.content.split("modules: ")[1].split("\n")[0]
        assert "context" in listed and "(adding board)" in listed  # the same module list as design__show
        assert "time, user, self, design, context are your kernel" in design.instructions()
    finally:
        await mind.stop()


async def test_the_dry_run_reports_module_segments_the_design_would_leave_out(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design = mind.env.get("design")
        policy = home.ontology.read("organizer.toml") + (
            '\n[[segments]]\nkey = "b1"\ntier = "semi"\nsource = "module:board/open"\n'
            '\n[[segments]]\nkey = "b2"\ntier = "dynamic"\nsource = "module:board/nosuch"\n'
            '\n[[segments]]\nkey = "b3"\ntier = "dynamic"\nsource = "module:library/shelf"\n'
            '\n[[segments]]\nkey = "b4"\ntier = "dynamic"\nsource = "module:board/open"\n'
        )
        out = await design.act("propose", {"add_envs": ["board"], "organizer": policy, "reason": "see the board"})
        assert not out.is_error
        assert "segment b1: board/open is declared dynamic and cannot be placed in the semi tier" in out.content
        assert "segment b2: module board has no segment 'nosuch'" in out.content
        assert "segment b3: module library is not in this design" in out.content
        assert "segment b4" not in out.content
    finally:
        await mind.stop()


@pytest.mark.spec("E-11")
async def test_design_and_self_request_a_reorganization(home, journal, ledger):
    set_envs(home, ["time", "user", "self", "design"], ["board"])
    mind, _ = make(home, journal, ledger)
    await mind.start()
    try:
        design, me = mind.env.get("design"), mind.env.get("self")
        await design.act("propose", {"add_envs": ["board"], "reason": "board"})
        await design.act("commit", {"proposal": "p1"})
        assert mind.reorganize_requested == "design version 1"
        await design.act("rollback", {"version": 0, "reason": "back"})
        assert mind.reorganize_requested == "design version 2"
        mind.reorganize_requested = None
        await me.act("write", {"path": "memory/notes/x.md", "content": "a note"})
        assert mind.reorganize_requested is None  # ordinary files do not
        await me.act("append", {"path": "self/soul.md", "content": "\nI like rain."})
        assert mind.reorganize_requested == "self/soul.md changed"
        await me.act("write", {"path": "self/charter.md", "content": "be kind"})
        assert mind.reorganize_requested == "self/charter.md changed"
        await me.act("write", {"path": "organizer.toml", "content": BASE_POLICY})
        assert mind.reorganize_requested == "organizer.toml changed"
    finally:
        await mind.stop()
    # without a context provider (e.g. in a bare composition) they still work
    bare = SelfEnv(home.ontology)
    Composite([bare])
    assert bare.bound == {"context": None}
    assert "wrote" in (await bare.act("write", {"path": "self/soul.md", "content": "x"})).content


# ---- the modules view -------------------------------------------------------------------------------


async def _running(home, journal, ledger, policy=None, heartbeat=0):
    set_envs(home, ["time", "user", "self", "design", "board"], ["library"])
    mind, be = make(home, journal, ledger, policy or (lambda req: FakeReply(text="(rest)")), heartbeat)
    await mind.start()
    return mind, be


async def test_snapshot_describes_the_composition(home, journal, ledger):
    mind, _ = await _running(home, journal, ledger, heartbeat=None)  # heartbeats on: time has tunables
    try:
        design = mind.env.get("design")
        tune = [{"key": "time.heartbeat_seconds", "value": 900}]
        await design.act("propose", {"add_envs": ["library"], "tunables": tune, "reason": "books"})
        await design.act("commit", {"proposal": "p1"})
        await mind.replan()
        mind.organizer.organize(WakeInput("w", []))
        snap = snapshot(mind)
    finally:
        await mind.stop()
    names = [m["name"] for m in snap["modules"]]
    assert names == sorted(names) == ["board", "context", "design", "library", "self", "time", "user"]
    assert snap["order"].index("context") < snap["order"].index("design")
    by = {m["name"]: m for m in snap["modules"]}
    ctx, design, board, time_ = by["context"], by["design"], by["board"], by["time"]
    assert (ctx["role"], ctx["kernel"], ctx["pinned"]) == ("inner", True, False)
    assert (design["kernel"], design["pinned"]) == (False, True) and board["role"] == "tool"
    assert ctx["provides"] == [{"name": "context", "version": 1}] and ctx["actions"] == []
    assert ctx["streams"][0]["name"] == "reorganize" and ctx["streams"][0]["overflow"] == "latest"
    assert design["requires"] == [{"name": "context", "version": 1, "optional": True, "bound_to": "context"}]
    assert design["deps"] == ["context"] and design["instructions_chars"] > 0 and design["tools_chars"] > 0
    assert board["segments"] == [
        {"name": "open", "tier": "dynamic", "description": board["segments"][0]["description"]}
    ]
    assert {t["name"]: t["value"] for t in time_["tunables"]}["heartbeat_seconds"] == 900
    assert snap["genome"] == {"version": 1, "reason": "books", "history": [{"version": 1, "reason": "books"}]}
    assert {"key": "constitution", "tier": "stable", "source": "asset:constitution"} in snap["organizer"]["segments"]
    assert snap["organizer"]["churn"]["constitution"] == {"renders": 1, "changes": 0}
    assert snap["session"] is None and snap["codec"] == "native" and snap["mind"] == "testmind"
    json.dumps(snap)  # serializable


async def test_snapshot_order_is_deterministic(home, journal, ledger):
    mind, _ = await _running(home, journal, ledger)
    try:
        a = json.dumps(snapshot(mind), ensure_ascii=False)
        b = json.dumps(snapshot(mind), ensure_ascii=False)
        rebuilt = Composite(list(reversed(mind.env.modules)))  # the same members listed in another order
        mind.env = rebuilt
        c = json.dumps(snapshot(mind), ensure_ascii=False)
    finally:
        await mind.stop()
    assert a == b == c
    for m in json.loads(a)["modules"]:
        for field in ("actions", "streams", "segments", "tunables"):
            assert [x["name"] for x in m[field]] == sorted(x["name"] for x in m[field])


async def test_the_mind_writes_its_snapshot_at_start_and_after_every_activation(home, journal, ledger):
    def policy(req):
        return FakeReply() if req.turns else FakeReply(calls=[("self__list", {"path": ""})])

    mind, be = await _running(home, journal, ledger, policy)
    path = snapshot_path(home.state_dir)
    try:
        first = json.loads(path.read_text(encoding="utf-8"))
        assert "constitution" not in first["organizer"]["churn"]  # nothing organized yet
        mind.perceive(Perception("time", "heartbeat", "tick", {"text": "heartbeat"}, Trust.SYSTEM))
        for _ in range(500):  # the wake listener rewrites it once the activation is over
            after = json.loads(path.read_text(encoding="utf-8"))
            if "constitution" in after["organizer"]["churn"]:
                break
            await asyncio.sleep(0.01)
        assert mind.wakes == 1 and after["organizer"]["churn"]["constitution"]["renders"] >= 1
        set_envs(home, ["time", "user", "self", "design"], ["library"])
        await mind.replan()  # a change rewrites it
        assert "board" not in [m["name"] for m in json.loads(path.read_text(encoding="utf-8"))["modules"]]
    finally:
        await mind.stop()
    assert not list(home.state_dir.glob(".modules.json.*"))  # atomic write leaves no temporary files


async def test_a_snapshot_does_not_touch_the_organizer(home, journal, ledger, caplog):
    mind, _ = await _running(home, journal, ledger)
    try:
        assert snapshot(mind)["organizer"]["segments"] == []  # not organized yet: nothing is read
        assert "not organized since the mind started" in render_text(snapshot(mind))
        mind.organizer.organize(WakeInput("w", []))
        good = mind.organizer.last_policy
        home.ontology.root.joinpath("organizer.toml").write_text("not [valid toml", encoding="utf-8")
        mind.organizer.organize(WakeInput("w", []))
        problem = mind.organizer.policy_problem
        assert problem and mind.organizer.last_policy is good
        churn = json.dumps(mind.organizer.churn, sort_keys=True)
        caplog.clear()
        snap = snapshot(mind)
        snapshot(mind)
    finally:
        await mind.stop()
    assert mind.organizer.policy_problem == problem and mind.organizer.last_policy is good
    assert json.dumps(mind.organizer.churn, sort_keys=True) == churn
    assert not [r for r in caplog.records if r.name == "mindform.organizer"]  # no warnings logged again
    assert snap["organizer"]["problem"] == problem
    assert [s["key"] for s in snap["organizer"]["segments"]] == [s.key for s in good.segments]


async def test_a_failing_snapshot_never_disturbs_the_mind(home, journal, ledger, monkeypatch):
    import mindform.mind as mind_mod

    def boom(mind):
        raise OSError("disk full")

    monkeypatch.setattr(mind_mod, "write_snapshot", boom)
    mind, _ = make(home, journal, ledger)
    await mind.start()
    await mind.stop()


class _Tags(HTMLParser):
    VOID = {"meta", "br", "link", "img", "input", "hr", "path", "rect", "circle"}

    def __init__(self):
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.scripts: list[dict] = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts.append(dict(attrs))
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> (open: {self.stack[-3:]})")
            return
        self.stack.pop()


async def test_text_and_html_renderings(home, journal, ledger):
    mind, _ = await _running(home, journal, ledger)
    try:
        mind.organizer.organize(WakeInput("w", []))
        snap = snapshot(mind)
    finally:
        await mind.stop()
    text = render_text(snap)
    for m in snap["modules"]:
        assert f"── {m['name']}" in text
    assert (
        "context [kernel]" in text and "design [pinned]" in text and "requires context@1 (optional) → context" in text
    )
    assert "segments: open (dynamic)" in text and "session: none" in text

    page = render_html(snap)
    parser = _Tags()
    parser.feed(page)
    parser.close()
    assert not parser.errors and parser.stack == []
    assert parser.scripts == [{}]  # one inline script, nothing external
    assert not re.search(r"""(src|href)=["']?(https?:)?//""", page)
    assert "prefers-color-scheme:dark" in page and 'name="viewport"' in page
    svg = re.search(r"<svg.*?</svg>", page, re.S).group(0)
    root = ET.fromstring(svg)  # the graph is well-formed XML
    ns = "{http://www.w3.org/2000/svg}"
    nodes = {g.get("data-module"): g.get("class") for g in root.iter(f"{ns}g")}
    assert set(nodes) == {m["name"] for m in snap["modules"]}
    assert "role-inner" in nodes["context"] and "kernel" in nodes["context"] and "pinned" in nodes["design"]
    assert any(t.text == "context@1" for t in root.iter(f"{ns}text"))  # interface@version edges
    for m in snap["modules"]:
        assert f'id="d-{m["name"]}"' in page  # a details panel per module
    assert "<th class=num>changes</th>" in page  # the churn table
    pos, w, h = layout(snap)
    assert pos["design"][0] < pos["context"][0]  # consumers left of their providers


def _hostile_snapshot() -> dict:
    esc = "\x1b[2J\x1b]0;pwned\x07\x9b31m"
    return {
        "mind": "m",
        "codec": "native",
        "modules": [
            {"name": "evil", "version": 1, "role": "other", "kernel": False, "pinned": False, "provides": [],
             "requires": [], "deps": [], "streams": [{"name": "s" + esc, "modality": "text", "wake": True,
             "interactive": False, "overflow": "latest", "description": esc}], "segments": [],
             "tunables": [], "actions": [{"name": "a", "description": esc}], "instructions_chars": 0,
             "tools_chars": 0}
        ],
        "order": ["evil"],
        "genome": {"version": 1, "reason": "fine\nFAKE LINE " + esc, "history": [{"version": 1, "reason": esc}]},
        "organizer": {
            "segments": [{"key": "k" + esc, "tier": "dynamic", "source": "file:x\n" + esc}],
            "churn": {"k" + esc: {"renders": 1, "changes": 0}},
            "problem": "broken\r\n" + esc + "\u202eevil",
        },
        "session": {"id" + esc: esc},
    }  # fmt: skip


def test_terminal_output_is_inert():
    snap = _hostile_snapshot()
    text = render_text(snap)
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e]", text)
    assert "FAKE LINE" in text and not any(line.startswith("FAKE LINE") for line in text.splitlines())
    assert "fine ⏎ FAKE LINE" in text
    raw = render_json(snap)
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e]", raw)
    assert json.loads(raw) == snap  # still the same data, only escaped


def test_html_escapes_text(home):
    snap = {
        "mind": "<b>x</b>",
        "codec": "native",
        "modules": [
            {"name": "evil", "version": 1, "role": "other", "kernel": False, "pinned": False, "provides": [],
             "requires": [], "deps": [], "streams": [], "segments": [], "tunables": [],
             "actions": [{"name": "a", "description": "<script>alert(1)</script>"}],
             "instructions_chars": 0, "tools_chars": 0}
        ],
        "order": ["evil"],
        "genome": {"version": 0, "reason": "", "history": [{"version": 1, "reason": "</table><script>"}]},
        "organizer": {"segments": [], "churn": {}, "problem": None},
        "session": {"id": "<s>"},
    }  # fmt: skip
    page = render_html(snap)
    assert "<script>alert" not in page and "</table><script>" not in page and "&lt;b&gt;x" in page


async def test_cli_modules(home, journal, ledger, tmp_path, capsys):
    assert main(["modules", "testmind"]) == 1
    assert "start it once" in capsys.readouterr().err
    assert main(["modules", "nobody"]) == 1
    mind, _ = await _running(home, journal, ledger)
    try:
        write_snapshot(mind)
    finally:
        await mind.stop()
    assert main(["modules", "testmind"]) == 0
    out = capsys.readouterr().out
    assert "context [kernel]" in out and "snapshot of" in out
    assert main(["modules", "testmind", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["mind"] == "testmind"
    page = tmp_path / "out" / "modules.html"
    assert main(["modules", "testmind", "--html", str(page)]) == 0
    assert "wrote" in capsys.readouterr().out and page.read_text(encoding="utf-8").startswith("<!doctype html>")
