"""Tool codecs (native / meta), the meta parser, and their integration in the harness."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

from mindform.codec import (
    MAX_CALLS,
    MAX_CODE_CHARS,
    META_TOOL,
    Call,
    CodecError,
    MetaCodec,
    NativeCodec,
    apply_codec,
    make_codec,
    parse_calls,
    wire_schema,
)
from mindform.env.base import ActionError, ActionSpec, Module, schema
from mindform.env.compose import compose
from mindform.harness import MAX_RESULT_CHARS, run_wake
from mindform.llm.base import LLMParams, Segment, Tier, ToolCall
from mindform.llm.fake import FakeBackend, FakeReply, ScriptedBackend

TONES = ["neutral", "cheerful"]


class World(Module):
    name = "world"

    def __init__(self) -> None:
        super().__init__()
        self.log: list[tuple[str, dict[str, Any]]] = []

    def actions(self) -> list[ActionSpec]:
        def rec(name, reply=lambda a: "ok"):
            def handler(args):
                self.log.append((name, args))
                return reply(args)

            return handler

        def fail(args):
            raise ActionError("the door is locked")

        return [
            ActionSpec(
                "say",
                "Say something out loud.\nShort and spoken.",
                schema({"tone": {"type": "string", "enum": TONES}, "text": {"type": "string"}}, required=["text"]),
                rec("say", lambda a: f"said {a['text']}"),
            ),
            ActionSpec(
                "move_to",
                "Walk somewhere.",
                schema({"zone": {"type": "string", "enum": ["desk", "sofa"]}}),
                rec("move_to"),
            ),
            ActionSpec("open", "Open the door.", schema({}), fail),
            ActionSpec("dump", "A long result.", schema({}), lambda a: "x" * (MAX_RESULT_CHARS + 100)),
        ]


class Notes(Module):
    name = "notes"

    def __init__(self) -> None:
        super().__init__()
        self.log: list[dict[str, Any]] = []

    def actions(self) -> list[ActionSpec]:
        params = schema(
            {
                "title": {"type": "string", "description": "a short title", "maxLength": 40},
                "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "meta": schema(
                    {"priority": {"type": "integer", "minimum": 1, "maximum": 5}, "due": {"type": "string"}},
                    required=["priority"],
                ),
                "count": {"type": ["integer", "null"]},
            },
            required=["title", "tags"],
        )
        return [ActionSpec("add", "Add a note.", params, lambda a: self.log.append(a) or "added")]


def _env():
    w, n = World(), Notes()
    return compose(w, n), w, n


def _actions(env):
    return {q: spec for q, (_, spec) in env.actions().items()}


# ---- codec selection and the internal representation ------------------------------------------------------


@pytest.mark.spec("T-1")
def test_both_codecs_decode_to_the_same_internal_calls():
    env, _, _ = _env()
    native = NativeCodec().decode(ToolCall("1", "world__say", {"text": "hi", "tone": "cheerful"}), env)
    meta = MetaCodec().decode(ToolCall("2", META_TOOL, {"code": 'world.say(text="hi", tone="cheerful")'}), env)
    assert native == meta == [Call("world.say", {"text": "hi", "tone": "cheerful"})]
    assert make_codec("native").name == "native" and make_codec("meta").name == "meta"
    with pytest.raises(ValueError, match="native, meta"):
        make_codec("xml")


@pytest.mark.spec("T-1")
def test_encode_and_decode_round_trip():
    env, _, _ = _env()
    calls = [
        Call("world.say", {"text": 'quote " and\nnewline ✓', "tone": "neutral"}),
        Call("notes.add", {"title": "t", "tags": ["a", "b"], "meta": {"priority": 2}, "count": None}),
    ]
    code = MetaCodec().encode(calls)
    assert parse_calls(code, _actions(env)) == calls


# ---- type checking (T-2) ------------------------------------------------------------------------------------


@pytest.mark.spec("T-2")
def test_native_schemas_drop_strict_unsupported_keywords_into_descriptions():
    env, _, _ = _env()
    tools = {t.name: t for t in NativeCodec().tools(env)}
    assert list(tools) == sorted(tools)
    add = tools["notes__add"].input_schema
    assert "maxLength" not in add["properties"]["title"]
    assert add["properties"]["title"]["description"] == "a short title (maxLength 40)"
    assert add["properties"]["tags"]["description"] == "(minItems 1)"
    prio = add["properties"]["meta"]["properties"]["priority"]
    assert prio == {"type": "integer", "description": "(minimum 1, maximum 5)"}
    say = env.actions()["world.say"][1].params
    assert tools["world__say"].input_schema == say  # nothing to drop: unchanged
    assert wire_schema({"properties": {"minimum": {"type": "integer"}}}) == {
        "properties": {"minimum": {"type": "integer"}}
    }


async def _wake(journal, replies, codec=None, env=None, **kw):
    be = ScriptedBackend(replies)
    steps: list[tuple[str, Any]] = []
    out = await run_wake(
        backend=be,
        segments=[Segment(Tier.DYNAMIC, "p", "go")],
        params=LLMParams(),
        journal=journal,
        ledger=None,
        wake_id="w",
        mind="t",
        on_step=lambda kind, data: steps.append((kind, data)),
        codec=codec,
        env=env,
        **kw,
    )
    return out, be, steps


def _results(out):
    return [r for t in out.turns if hasattr(t, "results") for r in t.results]


@pytest.mark.spec("T-2")
async def test_native_calls_are_type_checked_before_they_run(journal):
    env, w, n = _env()
    replies = [
        FakeReply(calls=[("world__say", {"text": 5}), ("notes__add", {"title": "t", "tags": [], "meta": {}})]),
        FakeReply(calls=[("world__say", {"text": "hi", "tone": "cheerful"})]),
    ]
    out, be, steps = await _wake(journal, replies, env=env)
    r = _results(out)
    assert r[0].is_error and r[0].content.startswith(
        "invalid arguments for world.say: text: expected string, got integer"
    )
    assert "Nothing was executed" in r[0].content
    assert r[1].is_error and "tags: has 0 items, fewer than the minimum 1" in r[1].content
    assert 'meta: missing required key "priority"' in r[1].content
    assert not r[2].is_error and r[2].content == "said hi"
    assert w.log == [("say", {"text": "hi", "tone": "cheerful"})] and n.log == []
    assert [s for s in steps if s[0] == "action"] == [("action", {"name": "world.say", "args": w.log[0][1]})]
    assert be.requests[0].tools == NativeCodec().tools(env)


@pytest.mark.spec("T-2")
async def test_native_without_env_checks_against_the_tool_schemas(journal):
    env, w, _ = _env()
    replies = [FakeReply(calls=[("world__move_to", {"zone": "roof"})])]
    out, _, _ = await _wake(journal, replies, tools=NativeCodec().tools(env), act=env.act)
    assert out.actions[0].is_error and 'expected one of "desk", "sofa"; got "roof"' in out.actions[0].result
    assert w.log == []


# ---- the meta tool set and the signature segment (T-3, T-4) ---------------------------------------------------


@pytest.mark.spec("T-3")
def test_meta_tools_do_not_depend_on_the_environments():
    env, _, _ = _env()
    small = compose(World())
    meta = MetaCodec()
    assert meta.tools(env) == meta.tools(small) == meta.tools(compose())
    [tool] = meta.tools(env)
    assert tool.name == META_TOOL and tool.input_schema["required"] == ["code"]
    assert NativeCodec().tools(env) != NativeCodec().tools(small)
    assert meta.segments(env) != meta.segments(small)  # hot-plugging changes the segment instead


@pytest.mark.spec("T-4")
def test_signature_segment_renders_python_like_stubs():
    env, _, _ = _env()
    [seg] = MetaCodec().segments(env)
    assert seg.tier == Tier.STABLE and seg.key == "actions"
    text = seg.content
    assert (
        'world.say(text: str, tone: Literal["neutral", "cheerful"] = ...) -> str\n'
        "    Say something out loud.\n"
        "    Short and spoken."
    ) in text
    assert 'world.move_to(zone: Literal["desk", "sofa"]) -> str\n    Walk somewhere.' in text
    assert "world.open() -> str" in text
    add = (
        'notes.add(title: str, tags: list[str], meta: {"priority": int, "due"?: str} = ..., '
        "count: int | None = ...) -> str\n"
        "    Add a note.\n"
        "    title: a short title (maxLength 40)\n"
        "    tags: (minItems 1)\n"
    )
    assert add in text
    assert text.index("## notes") < text.index("## world")
    assert (
        text.index("world.dump(") < text.index("world.move_to(") < text.index("world.open(") < text.index("world.say(")
    )


@pytest.mark.spec("T-4")
def test_signature_segment_is_deterministic_and_takes_the_stable_breakpoint():
    a = MetaCodec().segments(compose(World(), Notes()))
    b = MetaCodec().segments(compose(Notes(), World()))
    assert a == b
    segs = [
        Segment(Tier.STABLE, "constitution", "c"),
        Segment(Tier.STABLE, "environments", "e", "1h"),
        Segment(Tier.SEMI, "memory", "m", "1h"),
        Segment(Tier.DYNAMIC, "perceptions", "p"),
    ]
    env = compose(World())
    out = apply_codec(segs, env, MetaCodec())
    assert [s.key for s in out] == ["constitution", "environments", "actions", "memory", "perceptions"]
    assert [s.cache_ttl for s in out] == [None, None, "1h", "1h", None]
    assert apply_codec(segs, env, NativeCodec()) == segs
    assert [s.key for s in apply_codec(segs[2:], env, MetaCodec())] == ["actions", "memory", "perceptions"]


# ---- the meta parser (T-5) -------------------------------------------------------------------------------------


@pytest.mark.spec("T-5")
def test_parser_accepts_literal_calls():
    env, _, _ = _env()
    code = """
# a comment
world.say("hi", "cheerful")
world.move_to(zone='desk'); world.open()
notes.add("t", ["a"], meta={"priority": 2, "due": "fri"}, count=null)
notes.add(title='''multi
line''', tags=("x",), count=-3)
notes.add(title="b", tags=[], meta={'priority': +1}, count=true)
"""
    calls = parse_calls(code, _actions(env))
    assert calls == [
        Call("world.say", {"text": "hi", "tone": "cheerful"}),  # positional: required parameters first
        Call("world.move_to", {"zone": "desk"}),
        Call("world.open", {}),
        Call("notes.add", {"title": "t", "tags": ["a"], "meta": {"priority": 2, "due": "fri"}, "count": None}),
        Call("notes.add", {"title": "multi\nline", "tags": ["x"], "count": -3}),
        Call("notes.add", {"title": "b", "tags": [], "meta": {"priority": 1}, "count": True}),
    ]
    fenced = '```python\nworld.say(text="hi")\n```'
    assert parse_calls(fenced, _actions(env)) == [Call("world.say", {"text": "hi"})]


def _err(code: str) -> str:
    env, _, _ = _env()
    res = parse_calls(code, _actions(env))
    assert isinstance(res, CodecError), res
    assert "Nothing was executed" in res.message
    return res.message


@pytest.mark.spec("T-5")
def test_parser_rejects_anything_but_literal_calls_and_points_at_the_line():
    assert "line 2 `world.say(text=greeting)`: argument 'text': `greeting` is a name, not a value" in _err(
        'world.move_to(zone="desk")\nworld.say(text=greeting)'
    )
    assert "attribute access is not allowed" in _err("world.say(text=os.environ)")
    assert "calls cannot be nested" in _err('world.say(text=notes.add(title="t", tags=["a"]))')
    assert "`**kwargs` is not allowed" in _err("world.say(**{'text': 'hi'})")
    assert "`*args` is not allowed" in _err("world.say(*['hi'])")
    assert "assignments are not allowed" in _err('x = world.say(text="hi")')
    assert "f-strings are not allowed" in _err('world.say(text=f"hi {1}")')
    assert "expressions are not allowed" in _err('world.say(text="a" + "b")')
    assert "`import` are not allowed" in _err("import os")
    assert "only calls of the form `module.action(...)`" in _err('"just a string"')
    assert "call an action as `module.action(...)`" in _err('say(text="hi")')
    assert "`...` only marks optional parameters" in _err('world.say(text="hi", tone=...)')
    assert "dict keys must be strings" in _err('notes.add(title="t", tags=["a"], meta={1: 2})')
    assert "takes at most 2 positional arguments (text, tone), got 3" in _err('world.say("a", "neutral", "x")')
    assert "argument 'text' is given twice" in _err('world.say("a", text="b")')
    assert "no calls found" in _err("# nothing\n")


@pytest.mark.spec("T-5")
def test_parser_reports_syntax_errors_unknown_names_and_limits():
    msg = _err('world.say(text="hi")\nworld.say(text="unclosed)')
    assert msg.startswith("syntax error at line 2") and '  2 | world.say(text="unclosed)' in msg
    assert "'world' has no action 'sya'; did you mean world.say?" in _err('world.sya(text="hi")')
    assert "there is no module 'wrld'; did you mean world.say?" in _err('wrld.say(text="hi")')
    assert "modules: notes, world" in _err("garden.water()")
    assert f"at most {MAX_CALLS} calls" in _err("world.open()\n" * (MAX_CALLS + 1))
    assert f"at most {MAX_CODE_CHARS} are allowed" in _err('world.say(text="' + "x" * MAX_CODE_CHARS + '")')
    two = _err('world.sya(text="a")\nworld.say(text=b)')
    assert "line 1" in two and "line 2" in two  # every problem is reported at once


@pytest.mark.spec("T-5")
def test_meta_decode_checks_the_tool_and_its_input():
    env, _, _ = _env()
    meta = MetaCodec()
    wrong = meta.decode(ToolCall("1", "world__say", {"text": "hi"}), env)
    assert isinstance(wrong, CodecError) and "write `world.say(...)` inside its code" in wrong.message
    bad = meta.decode(ToolCall("1", META_TOOL, {"source": "world.open()"}), env)
    assert isinstance(bad, CodecError) and 'missing required argument "code"' in bad.message


def test_python_keyword_names_get_a_trailing_underscore():
    class Odd(Module):
        name = "lib"

        def actions(self):
            return [ActionSpec("import", "Import a book.", schema({"id": {"type": "string"}}), lambda a: "ok")]

    env = compose(Odd())
    assert "lib.import_(id: str) -> str" in MetaCodec().segments(env)[0].content
    assert parse_calls('lib.import_(id="x")', _actions(env)) == [Call("lib.import", {"id": "x"})]
    assert MetaCodec().encode([Call("lib.import", {"id": "x"})]) == 'lib.import_(id="x")'


# ---- the harness in meta mode (T-6, T-7) ----------------------------------------------------------------------


def _meta(code: str) -> FakeReply:
    return FakeReply(calls=[(META_TOOL, {"code": code})])


@pytest.mark.spec("T-6")
async def test_meta_calls_run_in_order_and_stop_at_the_first_failure(journal):
    env, w, _ = _env()
    replies = [_meta('world.say(text="hi")\nworld.open()\nworld.move_to(zone="desk")'), FakeReply()]
    out, be, _ = await _wake(journal, replies, codec=MetaCodec(), env=env)
    [result] = _results(out)
    assert result.is_error and result.name == META_TOOL
    assert result.content == (
        "[1] world.say: said hi\n"
        "[2] world.open failed: the door is locked\n"
        "[3] world.move_to: not executed (call 2 failed)"
    )
    assert w.log == [("say", {"text": "hi"})]


@pytest.mark.spec("T-6")
async def test_a_type_error_anywhere_means_nothing_runs(journal):
    env, w, _ = _env()
    replies = [_meta('world.say(text="hi")\nworld.move_to(zone="roof")\nworld.say(text=1)'), FakeReply()]
    out, _, steps = await _wake(journal, replies, codec=MetaCodec(), env=env)
    [result] = _results(out)
    assert result.is_error and w.log == [] and not [s for s in steps if s[0] == "action"]
    assert result.content.splitlines() == [
        "Type check failed, so nothing was executed. Fix these and send all 3 calls again:",
        '[2] invalid arguments for world.move_to: zone: expected one of "desk", "sofa"; got "roof"',
        "[3] invalid arguments for world.say: text: expected string, got integer 1",
    ]
    assert [(a.name, a.is_error) for a in out.actions] == [("world.move_to", True), ("world.say", True)]


@pytest.mark.spec("T-7")
async def test_each_meta_call_has_its_own_event_and_record(journal):
    env, w, n = _env()
    replies = [
        _meta('world.say(text="hi", tone="cheerful")\nnotes.add(title="t", tags=["a"])'),
        _meta("world.dump()"),
        FakeReply(),
    ]
    out, _, steps = await _wake(journal, replies, codec=MetaCodec(), env=env)
    assert [s for s in steps if s[0] == "action"] == [
        ("action", {"name": "world.say", "args": {"text": "hi", "tone": "cheerful"}}),
        ("action", {"name": "notes.add", "args": {"title": "t", "tags": ["a"]}}),
        ("action", {"name": "world.dump", "args": {}}),
    ]
    assert [(a.name, a.result, a.is_error) for a in out.actions[:2]] == [
        ("world.say", "said hi", False),
        ("notes.add", "added", False),
    ]
    assert len(out.actions[2].result) < MAX_RESULT_CHARS + 100 and "truncated" in out.actions[2].result
    first, dump = _results(out)
    assert first.content == "[1] world.say: said hi\n[2] notes.add: added" and not first.is_error
    assert dump.content.startswith("[1] world.dump: xxx")


@pytest.mark.spec("T-7")
async def test_undecodable_meta_tool_uses_are_recorded_once_and_run_nothing(journal):
    env, w, _ = _env()
    replies = [_meta('world.say(text="oops)'), _meta("world.say(text=hello)"), FakeReply()]
    out, _, steps = await _wake(journal, replies, codec=MetaCodec(), env=env)
    assert [a.name for a in out.actions] == ["call", "call"] and all(a.is_error for a in out.actions)
    assert out.actions[0].args == {"code": 'world.say(text="oops)'}
    r = _results(out)
    assert r[0].content.startswith("syntax error at line 1") and "`hello` is a name" in r[1].content
    assert w.log == [] and not [s for s in steps if s[0] == "action"]


async def test_meta_keeps_the_truncation_and_invalid_json_guards(journal):
    env, w, _ = _env()

    class Cut(FakeBackend):
        async def complete(self, req):
            r = await super().complete(req)
            if not req.turns:
                r.stop_reason = "max_tokens"
            return r

    be = Cut(lambda req: FakeReply() if req.turns else _meta('world.say(text="hi")'))
    out = await run_wake(
        backend=be,
        segments=[Segment(Tier.DYNAMIC, "p", "x")],
        params=LLMParams(),
        journal=journal,
        ledger=None,
        wake_id="w",
        mind="t",
        codec=MetaCodec(),
        env=env,
    )
    assert w.log == [] and out.actions[0].name == "call" and "cut off" in out.actions[0].result
    out2, _, _ = await _wake(
        journal, [FakeReply(calls=[(META_TOOL, {"__invalid_json__": "{"})])], codec=MetaCodec(), env=env
    )
    assert w.log == [] and "not valid JSON" in out2.actions[0].result


async def test_meta_needs_the_environment(journal):
    with pytest.raises(ValueError, match="needs `env`"):
        await _wake(journal, [], codec=MetaCodec(), tools=[], act=None)


@pytest.mark.spec("T-3")
async def test_a_full_wake_in_meta_mode_with_the_fake_backend(journal):
    """The model sees one constant tool and the stubs; it acts, reads a result, and acts on it."""
    env, w, n = _env()
    codec = make_codec("meta")
    segments = apply_codec(
        [Segment(Tier.STABLE, "constitution", "You act through tools.", "1h"), Segment(Tier.DYNAMIC, "p", "go")],
        env,
        codec,
    )

    def policy(req):
        assert [t.name for t in req.tools] == [META_TOOL]
        system = [s.content for s in req.segments if s.tier == Tier.STABLE]
        assert any("world.say(text: str" in s for s in system)
        step = len(req.turns) // 2
        if step == 0:
            return FakeReply(text="let me greet", calls=[(META_TOOL, {"code": 'world.say("hello")'})])
        if step == 1:
            last = req.turns[-1].results[0].content
            assert last == "[1] world.say: said hello"
            return FakeReply(
                calls=[(META_TOOL, {"code": 'notes.add(title="greeted", tags=["log"])\nworld.move_to("sofa")'})]
            )
        return FakeReply(text="done")

    be = FakeBackend(policy)
    out = await run_wake(
        backend=be,
        segments=segments,
        params=LLMParams(),
        journal=journal,
        ledger=None,
        wake_id="w",
        mind="t",
        codec=codec,
        env=env,
    )
    assert out.error is None and out.steps == 3 and out.thoughts == ["let me greet", "done"]
    assert w.log == [("say", {"text": "hello"}), ("move_to", {"zone": "sofa"})]
    assert n.log == [{"title": "greeted", "tags": ["log"]}]
    assert [a.name for a in out.actions] == ["world.say", "notes.add", "world.move_to"]
    for a, b in zip(be.requests, be.requests[1:], strict=False):  # append-only transcript, constant tools
        assert a.segments == b.segments and a.tools == b.tools and b.turns[: len(a.turns)] == a.turns
    logged = journal.last_calls(3)
    assert all(c["tools"] == [META_TOOL] for c in logged)


async def test_the_codec_experiment_runs_offline(journal):
    """scripts/exp_codec.py with scripted fake replies: every task passes in both codecs."""
    path = Path(__file__).resolve().parents[1] / "scripts" / "exp_codec.py"
    spec = importlib.util.spec_from_file_location("exp_codec", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["exp_codec"] = mod
    try:
        spec.loader.exec_module(mod)
        fake = lambda task, codec: mod.FakeExpBackend(mod.scripted(task, codec))  # noqa: E731
        runs = [await mod.run_one(t, c, fake, journal, None) for t in mod.TASKS for c in mod.CODECS]
    finally:
        del sys.modules["exp_codec"]
    assert [(r.task.id, r.codec) for r in runs if not r.ok] == []
    assert len(mod.Composite(mod.build_envs(mod.House(), True)).actions()) > 20
    assert {r.codec: r.invalid for r in runs if r.task.id == "recover"} == {"native": 1, "meta": 1}
    assert "| **total** | 10 tasks | **meta** | **10/10** |" in mod.table(runs, list(mod.CODECS))
