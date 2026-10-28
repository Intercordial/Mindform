"""Script host: transactions over the QuickJS worker process (design §5; [X-23]..[X-25])."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import signal
import time
from pathlib import Path

import pytest

from mindform import canon
from xirang import script as script_mod
from xirang import scriptworker, vocab
from xirang.script import MAX_CALLS, ScriptHost, Trigger, TxContext, TxResult

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "uv.lock").is_file())  # the repository
STD = vocab.STD_DIR
PLOTS = ROOT / "world" / "plots"
HOLDER = "H" * 43 + "="
ACTOR = {"key": "K" * 43 + "=", "name": "Yui", "agent": True}
OPEN = {"type": "object"}
T0 = 1_793_000_000_000

COUNTER = """
export function onUse(state, input, ctx) {
  return {state: {n: (state.n || 0) + 1}, events: [{text: ctx.actor.name + " " + input.use, effect: "poke"}]};
}
"""
# relays its params.fan as messages and counts what it receives
FAN = """
const fan = (state, ctx) => ({
  state: {n: (state.n || 0) + 1},
  events: [{text: ctx.element.id}],
  send: (ctx.element.params.fan || []).map((to) => ({to, msg: {}})),
});
export const onUse = (state, input, ctx) => fan(state, ctx);
export const onMessage = (state, input, ctx) => fan(state, ctx);
"""


def kind(name: str, src: str | None, *, state: dict = OPEN, initial: dict | None = None) -> dict:
    k = {
        "id": f"plot/{name}",
        "label": name,
        "params": OPEN,
        "state": state,
        "initial": {} if initial is None else initial,
        "bbox": [1, 1, 1],
        "uses": [{"id": "poke", "label": "Poke", "args": OPEN}],
        "author": HOLDER,
    }
    if src is not None:
        k["script"] = src
    return k


def plot(*elements, states=None, timers=None, disabled=(), time_ms=T0, kinds=None) -> TxContext:
    """elements: (id, KindDef, params)."""
    table = {k["id"]: k for _, k, _ in elements} | (kinds or {})
    return TxContext(
        plot=(0, 0),
        holder=HOLDER,
        utc_offset=480,
        time_ms=time_ms,
        kinds=table.get,
        elements={eid: {"id": eid, "kind": k["id"], "params": params or {}} for eid, k, params in elements},
        states=dict(states or {}),
        role=lambda key: "holder" if key == HOLDER else "agent" if key == ACTOR["key"] else "visitor",
        timers=dict(timers or {}),
        disabled=lambda kid: kid in disabled,
    )


def poke(element: str = "e", actor: dict | None = ACTOR, args: dict | None = None) -> Trigger:
    return Trigger(element, "onUse", {"use": "poke", "args": args or {}}, actor)


def one(src: str, **kw) -> TxContext:
    return plot(("e", kind("k", src, **kw), {}))


def returning(expr: str) -> TxContext:
    return one(f"function onUse(state, input, ctx) {{ return {expr}; }}")


@pytest.fixture
async def host():
    h = ScriptHost({})
    await h.start()
    yield h
    await h.stop()


# -- calls and conventions -----------------------------------------------------------------------------------------


@pytest.mark.spec("X-23")
async def test_use_runs_the_kind_script(host):
    r = await host.run(one(COUNTER), poke())
    assert r == TxResult(
        ok=True, states={"e": {"n": 1}}, events=[("e", {"text": "Yui poke", "effect": "poke"})], chain=["e"]
    )
    r = await host.run(plot(("e", kind("k", COUNTER), {}), states={"e": {"n": 4}}), poke())
    assert r.states == {"e": {"n": 5}}


@pytest.mark.parametrize(
    "src",
    [
        "function onUse(s) { return {state: {ok: 1}}; }",
        "export function onUse(s) { return {state: {ok: 1}}; }",
        "export const onUse = (s) => ({state: {ok: 1}});",
        "  export   let onUse = function (s) { return {state: {ok: 1}}; };",
        "var onUse = (s) => ({state: {ok: 1}});",
    ],
)
async def test_handler_forms(host, src):
    r = await host.run(one(src), poke())
    assert r.ok and r.states == {"e": {"ok": 1}}
    assert await host.handlers(src) == {"onUse"}


async def test_handlers_report():
    h = ScriptHost({})
    try:
        assert await h.handlers(FAN) == {"onUse", "onMessage"}
        assert await h.handlers("export const onTimer = () => 0; function onPresence() {}") == {"onTimer", "onPresence"}
        assert await h.handlers("throw new Error('top level');") == frozenset()
        assert await h.handlers("const x = 1;") == frozenset()
    finally:
        await h.stop()


@pytest.mark.spec("X-24")
async def test_handler_cache_does_not_change_outcomes(host):
    broken = "export const onTimer = (s) => ({state: s});\nthrow new Error('top level');"
    timer = Trigger("e", "onTimer", {"name": "tick"}, None)
    before = await host.run(one(broken), timer)
    assert await host.handlers(broken) == frozenset()
    after = await host.run(one(broken), timer)
    assert before == after and not after.ok and after.error_kind == "throw"
    quiet = "export const onTimer = (s) => ({state: s});"
    first = await host.run(one(quiet), poke())  # uncached: the worker reports the missing onUse
    assert first == await host.run(one(quiet), poke())  # cached: skipped without a call, same result
    assert not first.ok and first.error_kind == "invalid"


@pytest.mark.parametrize(
    "src",
    [  # accessors that answer differently on each read: the worker reads each handler exactly once
        "var n = 0; Object.defineProperty(globalThis, 'onUse', {get() { n++; return n === 1 ? 5 : RUN; }});",
        "var n = 0; Object.defineProperty(globalThis, 'onUse', {get() { n++; return n === 1 ? RUN : 5; }});",
        "var n = 0; Object.defineProperty(globalThis, 'onUse', {get() { n++; if (n > 1) throw 1; return RUN; }});",
        "Object.defineProperty(globalThis, 'onUse', {get() { throw new Error('no'); }});",
    ],
)
@pytest.mark.spec("X-24")
async def test_handler_cache_matches_what_runs(src):
    src = "const RUN = function () { return {state: {ran: true}}; };\n" + src
    fresh = ScriptHost({})
    cached = ScriptHost({})
    try:
        uncached = await fresh.run(one(src), poke())
        names = await cached.handlers(src)
        results = [await cached.run(one(src), poke()) for _ in range(2)]
    finally:
        await fresh.stop()
        await cached.stop()
    assert results == [uncached, uncached]  # the remembered handlers never change an outcome
    assert uncached.ok == ("onUse" in names)  # the reported handlers are the ones that run


async def test_handler_this_is_undefined(host):
    r = await host.run(one("function onUse(s) { 'use strict'; return {state: {t: typeof this}}; }"), poke())
    assert r.states["e"] == {"t": "undefined"}  # called as a plain function, not as a method of host internals


async def test_ctx_contents_and_actor_role(host):
    src = "export const onUse = (state, input, ctx) => ({state: {ctx: {...ctx, random: typeof ctx.random}, input}});"
    tx = plot(("e", kind("k", src), {"colour": "red"}))
    r = await host.run(tx, poke(args={"x": 1}))
    assert r.states["e"] == {
        "ctx": {
            "element": {"id": "e", "kind": "plot/k", "params": {"colour": "red"}},
            "actor": {"key": ACTOR["key"], "name": "Yui", "agent": True, "role": "agent"},
            "time": T0,
            "utc_offset": 480,
            "plot": {"plot": [0, 0], "holder": HOLDER},
            "random": "function",
        },
        "input": {"use": "poke", "args": {"x": 1}},
    }


async def test_ctx_is_frozen(host):
    src = """
    export function onUse(state, input, ctx) {
      'use strict';
      const tries = [() => { ctx.time = 0; }, () => { ctx.element.params.x = 2; }, () => { ctx.random = null; }];
      return {state: {errors: tries.map((f) => { try { f(); return 'mutated'; } catch (e) { return e.name; } })}};
    }
    """
    r = await host.run(one(src), poke())
    assert r.states["e"] == {"errors": ["TypeError", "TypeError", "TypeError"]}


# -- determinism [X-24] --------------------------------------------------------------------------------------------

RANDOM = "export const onUse = (s, i, ctx) => ({state: {r: [ctx.random(), ctx.random(), ctx.random()]}});"


@pytest.mark.spec("X-24")
async def test_same_input_same_result(host):
    tx = one(RANDOM)
    a = await host.run(tx, poke())
    b = await host.run(tx, poke())
    other = ScriptHost({})
    try:
        c = await other.run(tx, poke())  # another worker, started lazily
    finally:
        await other.stop()
    assert a == b == c and a.ok
    values = a.states["e"]["r"]
    assert len(set(values)) == 3 and all(0 <= v < 1 for v in values)
    later = await host.run(plot(("e", kind("k", RANDOM), {}), time_ms=T0 + 1), poke())
    assert later.states["e"]["r"] != values  # the seed covers the time
    other_input = await host.run(tx, poke(args={"x": 1}))
    assert other_input.states["e"]["r"] != values  # ... and the input


@pytest.mark.parametrize("expr", ["Date.now()", "new Date()", "Math.random()", "__date_clock()"])
@pytest.mark.spec("X-24")
async def test_no_clock_or_randomness(host, expr):
    r = await host.run(returning(f"{{state: {{v: {expr}}}}}"), poke())
    assert not r.ok and r.error_kind == "throw" and r.blamed == "plot/k"


@pytest.mark.spec("X-24")
async def test_no_ambient_globals(host):
    names = ["Date", "__date_clock", "setTimeout", "setInterval", "console", "require", "fetch", "WeakRef", "print"]
    r = await host.run(returning("{state: {t: [" + ", ".join(f"typeof {n}" for n in names) + "]}}"), poke())
    assert r.states["e"] == {"t": ["undefined"] * len(names)}


@pytest.mark.spec("X-24")
async def test_no_state_leaks_between_calls(host):
    src = """
    var calls = 0;
    export function onUse(state, input, ctx) {
      calls += 1;
      globalThis.seen = (globalThis.seen || 0) + 1;
      const polluted = ({}).polluted;
      Object.prototype.polluted = 'yes';
      JSON.stringify = () => '{"state": {"hijacked": true}}';
      return {state: {calls, seen: globalThis.seen, polluted: polluted === undefined ? 'no' : polluted}};
    }
    """
    for _ in range(3):
        r = await host.run(one(src), poke())
        assert r.states == {"e": {"calls": 1, "seen": 1, "polluted": "no"}}
    assert (await host.run(one(COUNTER), poke())).states == {"e": {"n": 1}}  # other kinds see a clean world too


# -- bounds [X-25] -------------------------------------------------------------------------------------------------


@pytest.mark.spec("X-25")
async def test_infinite_loop_is_stopped(host):
    r = await host.run(returning("(() => { while (true) {} })()"), poke())
    assert not r.ok and r.error_kind in ("limit", "timeout") and r.blamed == "plot/k"
    assert (await host.run(one(COUNTER), poke())).ok


@pytest.mark.parametrize("ticks", [[0.0, 0.051], [0.0, 0.02, 0.051]], ids=["top-level", "lookup"])
@pytest.mark.spec("X-25")
def test_top_level_and_handler_share_one_cpu_budget(monkeypatch, ticks):
    clock = iter(ticks)  # CPU seconds at the start, after the top level, after the handler lookup
    monkeypatch.setattr(scriptworker.time, "process_time", lambda: next(clock, 1.0))
    req = {"script": COUNTER, "handler": "onUse", "state": {}, "input": {"use": "poke"}, "ctx": {"actor": ACTOR}}
    resp = scriptworker.call({**req, "seed": 1, "limits": {"ms": 50, "bytes": 16 << 20}})
    assert resp == {"ok": False, "kind": "limit", "error": "time limit exceeded"}


@pytest.mark.spec("X-25")
async def test_top_level_loop_is_stopped(host):
    r = await host.run(one("while (true) {}\nfunction onUse(s) { return {state: s}; }"), poke())
    assert not r.ok and r.error_kind in ("limit", "timeout")


@pytest.mark.spec("X-25")
async def test_catastrophic_regex_is_killed_by_wall_clock(host):
    before = host.pid
    started = time.monotonic()
    r = await host.run(returning("{state: {m: /^(a+)+$/.test('a'.repeat(40) + 'b')}}"), poke())
    assert not r.ok and r.error_kind == "timeout" and r.blamed == "plot/k"
    assert time.monotonic() - started < 2
    assert (await host.run(one(COUNTER), poke())).states == {"e": {"n": 1}}  # a new worker took over
    assert host.pid != before and host.restarts == 1


@pytest.mark.spec("X-25")
async def test_throw_with_a_looping_to_string_is_stopped(host):
    before = host.pid
    r = await host.run(returning("(() => { throw {toString() { while (true) {} }}; })()"), poke())
    assert not r.ok and r.error_kind in ("limit", "timeout") and r.blamed == "plot/k"
    assert (await host.run(one(COUNTER), poke())).ok
    assert r.error_kind == "limit" or host.pid != before


@pytest.mark.spec("X-25")
async def test_memory_bomb(host):
    r = await host.run(
        returning("(() => { const a = []; while (true) a.push('x'.repeat(65536) + a.length); })()"), poke()
    )
    assert not r.ok and r.error_kind == "memory" and r.blamed == "plot/k"
    r = await host.run(returning("(() => { let s = 'x'; while (true) s = s + s; })()"), poke())
    assert not r.ok and r.error_kind == "memory"
    assert (await host.run(one(COUNTER), poke())).ok


@pytest.mark.spec("X-25")
async def test_stack_overflow(host):
    r = await host.run(
        one("function f(n) { return f(n + 1) + 1; }\nfunction onUse(s) { return {state: {v: f(0)}}; }"), poke()
    )
    assert not r.ok and r.error_kind == "limit"


@pytest.mark.spec("X-25")
async def test_throw_is_reported(host):
    r = await host.run(returning("(() => { throw new RangeError('no lantern oil'); })()"), poke())
    assert not r.ok and r.error_kind == "throw" and r.blamed == "plot/k"
    assert "plot/k" in r.error and "no lantern oil" in r.error


@pytest.mark.spec("X-25")
async def test_state_bounds(host):
    r = await host.run(returning("{state: {s: 'x'.repeat(5000)}}"), poke())
    assert not r.ok and r.error_kind == "limit" and "4096" in r.error
    schema = {"type": "object", "properties": {"lit": {"type": "boolean"}}, "required": ["lit"]}
    r = await host.run(one("const onUse = () => ({state: {lit: 'yes'}});", state=schema), poke())
    assert not r.ok and r.error_kind == "invalid" and "schema" in r.error


@pytest.mark.spec("X-25")
async def test_all_states_bound():
    h = ScriptHost({"states_bytes": 3000, "state_bytes": 1200})
    try:
        grow = kind("grow", "const onUse = () => ({state: {s: 'y'.repeat(1100)}});")
        rock = kind("rock", None)
        big = {"s": "x" * 1000}
        tx = plot(("a", rock, {}), ("b", rock, {}), ("c", grow, {}), states={"a": big, "b": big})
        r = await h.run(tx, poke("c"))
        assert not r.ok and r.error_kind == "limit" and r.blamed == "plot/grow"
        r = await h.run(plot(("b", rock, {}), ("c", grow, {}), states={"b": big}), poke("c"))
        assert r.ok and len(r.states["c"]["s"]) == 1100
    finally:
        await h.stop()


@pytest.mark.spec("X-25")
async def test_states_size_running_total():
    h = ScriptHost({"states_bytes": 3000, "state_bytes": 1200})
    try:
        grow = kind("grow", "const onUse = (s, input) => ({state: {s: 'y'.repeat(input.args.n)}});")
        rock = kind("rock", None)
        states = {"a": {"s": "x" * 1000}, "b": {"s": "x" * 900}}
        for n, old in ((500, None), (800, {"s": "y" * 10})):
            st = dict(states) if old is None else {**states, "c": old}
            tx = plot(("a", rock, {}), ("b", rock, {}), ("c", grow, {}), states=st)
            tx.states_size = len(canon.canonical(tx.states))
            r = await h.run(tx, poke("c", args={"n": n}))
            assert r.ok and r.states_size == len(canon.canonical({**st, **r.states}))
        tx = plot(("a", rock, {}), ("b", rock, {}), ("c", grow, {}), states=states)
        tx.states_size = len(canon.canonical(tx.states))
        r = await h.run(tx, poke("c", args={"n": 1100}))  # 3000 < 2 + 2 * 1010 + ... + 1112
        assert not r.ok and r.error_kind == "limit" and r.blamed == "plot/grow" and r.states_size is None
        assert (await h.run(plot(("c", grow, {})), poke("c", args={"n": 1}))).states_size is None  # not kept
        unchanged = kind("same", "const onUse = () => ({state: {lit: false}});", initial={"lit": False})
        tx = plot(("a", rock, {}), ("d", unchanged, {}), states={"a": {"s": "x"}})
        tx.states_size = len(canon.canonical(tx.states))
        r = await h.run(tx, poke("d"))
        assert r.ok and r.states == {} and r.states_size == tx.states_size  # what is not stored is not counted
    finally:
        await h.stop()


async def test_bad_stored_state_is_not_an_exception():
    h = ScriptHost({"states_bytes": 3000, "state_bytes": 1200})
    try:
        grow = kind("grow", "const onUse = () => ({state: {s: 'y'.repeat(1100)}});")
        rock = kind("rock", None)
        tx = plot(("a", rock, {}), ("b", rock, {}), ("c", grow, {}), states={"a": {"v": float("nan")}, "b": {}})
        r = await h.run(tx, poke("c"))
        assert not r.ok and r.error_kind == "invalid" and r.blamed is None
    finally:
        await h.stop()


@pytest.mark.parametrize(
    "expr",
    [
        "{state: {}, events: Array.from({length: 9}, (_, i) => ({text: 'e' + i}))}",
        "{state: {}, send: Array.from({length: 9}, () => ({to: 'e', msg: {}}))}",
        "{state: {}, timers: Array.from({length: 5}, (_, i) => ({after_ms: 1000, name: 't' + i}))}",
        "{state: {}, send: [{to: 'e', msg: {s: 'x'.repeat(5000)}}]}",
    ],
    ids=["events", "messages", "timers", "message-size"],
)
@pytest.mark.spec("X-25")
async def test_too_many_events_messages_timers(host, expr):
    r = await host.run(returning(expr), poke())
    assert not r.ok and r.error_kind == "limit" and r.blamed == "plot/k"
    assert r.states == {} and r.events == [] and r.timers == []


@pytest.mark.parametrize(
    "expr",
    [
        "undefined",
        "42",
        "'text'",
        "[]",
        "{}",
        "{state: 1}",
        "{state: [1]}",
        "{state: {}, extra: 1}",
        "{state: {}, events: 'boom'}",
        "{state: {}, events: [{text: 5}]}",
        "{state: {}, events: [{effect: 'x'}]}",
        "{state: {}, events: [{text: 'a', colour: 'red'}]}",
        "{state: {}, events: [{text: 'x'.repeat(501)}]}",
        "{state: {}, events: [{text: 'a', effect: 'x'.repeat(33)}]}",
        "{state: {}, send: [{to: 'e'}]}",
        "{state: {}, send: [{to: 3, msg: {}}]}",
        "{state: {}, send: [{to: 'e', msg: 'hi'}]}",
        "{state: {}, timers: [{after_ms: 10}]}",
        "{state: {}, timers: [{after_ms: 1000.5}]}",
        "{state: {}, timers: [{after_ms: 604800001}]}",
        "{state: {}, timers: [{after_ms: '1000'}]}",
        "{state: {}, timers: [{after_ms: 1000, name: 'x'.repeat(33)}]}",
        "{state: {}, timers: [{after_ms: 1000, when: 1}]}",
        "{state: {big: 2 ** 60}}",
        "{state: {s: '\\ud800'}}",
        "(async () => ({state: {}}))()",
        "(() => { const o = {}; o.self = o; return {state: o}; })()",
        "{state: {n: 1n}}",
    ],
)
@pytest.mark.spec("X-25")
async def test_invalid_result_shapes(host, expr):
    r = await host.run(returning(expr), poke())
    assert not r.ok and r.blamed == "plot/k", r
    assert r.error_kind in ("invalid", "throw")  # cycles and BigInt make JSON.stringify throw
    assert r.states == {} and r.events == [] and r.timers == []


@pytest.mark.spec("X-25")
async def test_deeply_nested_result_is_invalid(host):
    deep = "(() => { let a = []; for (let i = 0; i < 60; i++) a = [a]; return {state: {d: a}}; })()"
    r = await host.run(returning(deep), poke())
    assert not r.ok and r.error_kind == "invalid" and r.blamed == "plot/k" and "nested too deeply" in r.error
    assert scriptworker._too_deep([[[]]], 2) and not scriptworker._too_deep([[]], 2)


async def test_unparsable_worker_reply_never_raises(host, monkeypatch):
    class Shim:  # the host's parser gives up on a reply (as on one nested beyond Python's recursion limit)
        dumps = staticmethod(json.dumps)

        @staticmethod
        def loads(text, *a, **kw):
            if b"POISON" in (text if isinstance(text, bytes) else text.encode()):
                raise RecursionError("maximum recursion depth exceeded")
            return json.loads(text, *a, **kw)

    monkeypatch.setattr(script_mod, "json", Shim)
    r = await host.run(returning("{state: {s: 'POISON'}}"), poke())
    assert not r.ok and r.states == {}
    assert (await host.run(one(COUNTER), poke())).ok


async def test_null_lists_are_absent(host):
    r = await host.run(returning("{state: {a: 1}, events: null, send: null, timers: null}"), poke())
    assert r.ok and r.states == {"e": {"a": 1}}


async def test_floats_are_canonical(host):
    r = await host.run(returning("{state: {x: 0.1 + 0.2, y: 2.0, z: -0.0001}}"), poke())
    assert r.states["e"] == {"x": 0.3, "y": 2, "z": 0}
    assert isinstance(r.states["e"]["y"], int)


async def test_unchanged_state_is_not_reported(host):
    r = await host.run(
        plot(
            ("e", kind("k", "const onUse = (s) => ({state: s, events: [{text: 'hum'}]});"), {}), states={"e": {"a": 1}}
        ),
        poke(),
    )
    assert r.ok and r.states == {} and r.events == [("e", {"text": "hum"})] and r.chain == ["e"]
    r = await host.run(one("const onUse = (s) => ({state: {lit: false}});", initial={"lit": False}), poke())
    assert r.ok and r.states == {}  # equal to the kind's initial state


# -- message chains [X-25] -----------------------------------------------------------------------------------------


@pytest.mark.spec("X-25")
async def test_messages_run_breadth_first(host):
    k = kind("fan", FAN)
    tx = plot(
        ("A", k, {"fan": ["B", "C"]}), ("B", k, {"fan": ["D"]}), ("C", k, {"fan": ["E"]}), ("D", k, {}), ("E", k, {})
    )
    r = await host.run(tx, poke("A"))
    assert r.ok
    assert [e for e, _ in r.events] == ["A", "B", "C", "D", "E"]
    assert r.chain == ["A", "B", "C", "D", "E"]
    assert r.states == {x: {"n": 1} for x in "ABCDE"}


async def test_message_input_names_the_sender(host):
    sender = kind("s", "const onUse = () => ({state: {}, send: [{to: 'r', msg: {lit: true}}]});")
    receiver = kind("r", "const onMessage = (s, input, ctx) => ({state: {got: input, actor: ctx.actor.name}});")
    r = await host.run(plot(("s", sender, {}), ("r", receiver, {})), poke("s"))
    assert r.states == {"r": {"got": {"from": "s", "msg": {"lit": True}}, "actor": "Yui"}}


@pytest.mark.spec("X-25")
async def test_chain_depth():
    h = ScriptHost({})
    try:

        def chain(n: int) -> TxContext:  # e0 -> e1 -> ... -> e{n}, each element its own kind
            ids = [f"e{i}" for i in range(n + 1)]
            return plot(*[(x, kind(f"r{i}", FAN), {"fan": ids[i + 1 : i + 2]}) for i, x in enumerate(ids)])

        r = await h.run(chain(4), poke("e0"))  # four hops: the bound (script_depth = 4)
        assert r.ok and r.chain == [f"e{i}" for i in range(5)]
        r = await h.run(chain(5), poke("e0"))
        assert not r.ok and r.error_kind == "limit" and r.blamed == "plot/r4"
        assert r.states == {} and r.events == []
    finally:
        await h.stop()


@pytest.mark.spec("X-25")
async def test_max_calls_per_transaction(host):
    k = kind("fan", FAN)

    def tree(last_fan: int) -> TxContext:  # R -> c0..c7; c0..c6 -> L x3; c7 -> L x last_fan
        children = [f"c{i}" for i in range(8)]
        nodes = [("R", k, {"fan": children}), ("L", k, {})]
        nodes += [(c, k, {"fan": ["L"] * (3 if i < 7 else last_fan)}) for i, c in enumerate(children)]
        return plot(*nodes)

    r = await host.run(tree(2), poke("R"))  # 1 + 8 + 23 = 32 calls
    assert MAX_CALLS == 32 and r.ok and r.states["L"] == {"n": 23}  # every call sees the previous one's state
    r = await host.run(tree(3), poke("R"))  # 33
    assert not r.ok and r.error_kind == "limit" and r.blamed == "plot/fan"


@pytest.mark.spec("X-25")
async def test_failure_deep_in_chain_has_no_effect(host):
    a = kind(
        "a",
        "const onUse = () => ({state: {lit: true}, events: [{text: 'lit'}], timers: [{after_ms: 5000}],"
        " send: [{to: 'b', msg: {}}]});",
    )
    b = kind("b", "const onMessage = () => ({state: {heard: true}, send: [{to: 'c', msg: {}}]});")
    c = kind("c", "const onMessage = () => { throw new Error('cracked'); };")
    tx = plot(("a", a, {}), ("b", b, {}), ("c", c, {}), states={"a": {"lit": False}})
    snapshot = copy.deepcopy((tx.states, tx.elements, dict(tx.timers)))
    r = await host.run(tx, poke("a"))
    assert not r.ok and r.error_kind == "throw" and r.blamed == "plot/c" and "cracked" in r.error
    assert r.states == {} and r.events == [] and r.timers == []
    assert (tx.states, tx.elements, dict(tx.timers)) == snapshot  # the host never mutates its inputs


async def test_unrunnable_targets_are_skipped(host):
    src = "const onUse = () => ({state: {}, send: ['ghost', 'rock', 'off', 'deaf'].map((to) => ({to, msg: {}}))});"
    tx = plot(
        ("e", kind("k", src), {}),
        ("rock", kind("rock", None), {}),
        ("off", kind("off", FAN), {}),
        ("deaf", kind("deaf", "const onUse = (s) => ({state: s});"), {}),
        disabled={"plot/off"},
    )
    r = await host.run(tx, poke())
    assert r.ok and r.chain == ["e"]


async def test_trigger_preconditions(host):
    tx = plot(
        ("e", kind("k", COUNTER), {}),
        ("rock", kind("rock", None), {}),
        ("quiet", kind("quiet", "const onTimer = (s) => ({state: s});"), {}),
        disabled={"plot/k"},
    )
    r = await host.run(tx, poke("e"))
    assert not r.ok and r.error_kind == "disabled" and r.blamed == "plot/k"
    r = await host.run(tx, poke("rock"))
    assert not r.ok and r.error_kind == "invalid" and r.blamed == "plot/rock"
    r = await host.run(tx, poke("quiet"))
    assert not r.ok and r.error_kind == "invalid" and r.blamed == "plot/quiet"
    r = await host.run(tx, Trigger("quiet", "onPresence", {"event": "enter", "who": {}}, None))
    assert r.ok and r.chain == []  # a handler the script does not define does nothing
    r = await host.run(tx, poke("nowhere"))
    assert not r.ok and r.error_kind == "invalid" and r.blamed is None
    r = await host.run(tx, Trigger("rock", "onWhatever", {}, None))
    assert not r.ok and r.error_kind == "invalid" and r.blamed is None


# -- timers --------------------------------------------------------------------------------------------------------

TIMERS = "const onUse = (s, input) => ({state: {}, timers: input.args.timers});"


async def test_timers_dedup_by_element_and_name(host):
    timers = [{"after_ms": 1000, "name": "a"}, {"after_ms": 2000}, {"after_ms": 5000, "name": "a"}]
    r = await host.run(one(TIMERS), poke(args={"timers": timers}))
    assert r.ok and r.timers == [("e", T0 + 2000, ""), ("e", T0 + 5000, "a")]
    pinger = kind(
        "p",
        "const onUse = () => ({state: {}, timers: [{after_ms: 3000, name: 'x'}], send: [{to: 'p', msg: {}}]});"
        "const onMessage = () => ({state: {}, timers: [{after_ms: 9000, name: 'x'}]});",
    )
    r = await host.run(plot(("p", pinger, {})), poke("p"))
    assert r.ok and r.timers == [("p", T0 + 9000, "x")]  # the later call replaced it


@pytest.mark.spec("X-25")
async def test_pending_timer_bounds(host):
    pending = {("e", f"t{i}"): T0 + 1000 for i in range(7)}
    two_new = [{"after_ms": 1000, "name": "x"}, {"after_ms": 1000, "name": "y"}]
    r = await host.run(plot(("e", kind("k", TIMERS), {}), timers=pending), poke(args={"timers": two_new}))
    assert not r.ok and r.error_kind == "limit" and r.blamed == "plot/k"
    one_new_one_old = [{"after_ms": 1000, "name": "x"}, {"after_ms": 4000, "name": "t0"}]
    r = await host.run(plot(("e", kind("k", TIMERS), {}), timers=pending), poke(args={"timers": one_new_one_old}))
    assert r.ok and len(r.timers) == 2
    crowded = {(f"o{i // 8}", f"t{i % 8}"): T0 for i in range(1023)}
    r = await host.run(plot(("e", kind("k", TIMERS), {}), timers=crowded), poke(args={"timers": two_new}))
    assert not r.ok and r.error_kind == "limit"


async def test_on_timer_init(host):
    src = """
    const again = [{after_ms: 60000, name: 'tick'}];
    export function onTimer(state, input, ctx) {
      if (input.name === 'init') return {state: {armed: true, actor: ctx.actor}, timers: again};
      return {state: {...state, ticks: (state.ticks || 0) + 1}, events: [{text: 'tick'}], timers: again};
    }
    """
    assert "onTimer" in await host.handlers(src)
    tx = one(src, initial={"armed": False})
    r = await host.run(tx, Trigger("e", "onTimer", {"name": "init"}, None))
    assert r.ok and r.states == {"e": {"armed": True, "actor": None}} and r.timers == [("e", T0 + 60000, "tick")]
    tick = plot(("e", kind("k", src), {}), states=r.states, time_ms=T0 + 60000)
    r = await host.run(tick, Trigger("e", "onTimer", {"name": "tick"}, None))
    assert r.ok and r.states["e"]["ticks"] == 1 and r.timers == [("e", T0 + 120000, "tick")]


# -- the worker process ----------------------------------------------------------------------------------------------


async def test_host_survives_the_worker_dying(host):
    os.kill(host.pid, signal.SIGKILL)  # between calls
    await asyncio.sleep(0.05)
    assert (await host.run(one(COUNTER), poke())).ok
    slow = ScriptHost({"script_ms": 5000})
    try:
        await slow.start()
        first = slow.pid
        busy = "(() => { let x = 0; for (let i = 0; i < 6e6; i++) x += i % 7; return {state: {x}}; })()"
        task = asyncio.create_task(slow.run(returning(busy), poke()))
        await asyncio.sleep(0.05)
        os.kill(first, signal.SIGKILL)  # most likely mid-call: the call is retried on a new worker
        r = await task
        assert r.ok and r.states["e"]["x"] > 0 and slow.pid != first
    finally:
        await slow.stop()


async def test_worker_is_recycled_before_its_cpu_limit(host, monkeypatch):
    monkeypatch.setattr(script_mod, "RECYCLE_CPU_S", 0.0)
    pids = set()
    for _ in range(3):
        assert (await host.run(one(COUNTER), poke())).states == {"e": {"n": 1}}
        pids.add(host._worker.proc.pid)
    assert len(pids) == 3 and host.restarts >= 2


@pytest.mark.skipif(not Path("/proc/self/limits").exists(), reason="needs /proc")
async def test_worker_is_confined(monkeypatch):
    monkeypatch.setenv("MINDFORM_TEST_SECRET", "s3cret_test_only")
    h = ScriptHost({})
    try:
        await h.start()
        limits = Path(f"/proc/{h.pid}/limits").read_text()
        environ = Path(f"/proc/{h.pid}/environ").read_bytes()
    finally:
        await h.stop()
    rows = {line[:26].strip(): line[26:].split() for line in limits.splitlines()[1:]}
    assert rows["Max address space"][:2] == ["536870912", "536870912"]
    assert rows["Max cpu time"][:2] == ["60", "60"]
    assert rows["Max open files"][:2] == ["0", "0"]
    assert rows["Max processes"][:2] == ["0", "0"]
    assert b"s3cret_test_only" not in environ  # the sandbox gets no environment secrets


async def test_stopped_host_runs_nothing():
    h = ScriptHost({})
    await h.start()
    await h.stop()
    r = await h.run(one(COUNTER), poke())
    assert not r.ok and r.blamed is None
    assert await h.handlers(COUNTER + "\n") == frozenset()


async def test_stop_while_a_worker_starts_leaves_no_process(monkeypatch):
    real = script_mod._Worker.spawn
    gate, started = asyncio.Event(), []

    async def slow_spawn(cls):
        await gate.wait()
        started.append(await real())
        return started[-1]

    monkeypatch.setattr(script_mod._Worker, "spawn", classmethod(slow_spawn))
    h = ScriptHost({})
    task = asyncio.create_task(h.run(one(COUNTER), poke()))
    await asyncio.sleep(0.01)
    await h.stop()  # the run is inside spawn
    gate.set()
    r = await task
    assert not r.ok and r.blamed is None
    assert started and started[0].proc.returncode is not None and h.pid is None


async def test_a_worker_cancelled_while_starting_is_reaped(monkeypatch):
    procs = []
    real_exec = asyncio.create_subprocess_exec

    async def exec_(*args, **kw):
        procs.append(await real_exec(*args, **kw))
        return procs[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    task = asyncio.create_task(script_mod._Worker.spawn())
    while not procs:
        await asyncio.sleep(0.001)
    task.cancel()  # e.g. a plot server stopping while its first transaction starts the worker
    with pytest.raises(asyncio.CancelledError):
        await task
    assert procs[0].returncode is not None  # waited for, not left to outlive the event loop


async def test_transactions_are_serial(host):
    tx = one(COUNTER)
    results = await asyncio.gather(*(host.run(tx, poke()) for _ in range(10)))
    assert all(r.ok and r.states == {"e": {"n": 1}} for r in results)


# -- the standard vocabulary (written by the vocabulary module; skipped until its scripts exist) ------------------


def _std_kinds() -> dict[str, dict]:
    kinds = {}
    for path in sorted(STD.glob("*.json")):
        k = json.loads(path.read_text(encoding="utf-8"))
        js = path.with_suffix(".js")
        if js.exists():
            k["script"] = js.read_text(encoding="utf-8")
        kinds[k["id"]] = k
    return kinds


def _example(schema: dict) -> object:
    """A small value that fits a schema (required keys only)."""
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    t = t[0] if isinstance(t, list) else t
    if t == "object":
        props = schema.get("properties") or {}
        return {k: _example(props.get(k) or {}) for k in schema.get("required") or []}
    if t == "array":
        return [_example(schema.get("items") or {}) for _ in range(schema.get("minItems", 0))]
    if t == "string":
        return "smoke test"[: schema.get("maxLength", 10)].ljust(schema.get("minLength", 0), "x")
    if t in ("integer", "number"):
        return schema.get("minimum", 1)
    if t == "boolean":
        return True
    return None


needs_std_scripts = pytest.mark.skipif(
    not STD.is_dir() or not any(STD.glob("*.js")), reason="xirang/std has no scripts yet"
)


@needs_std_scripts
@pytest.mark.spec("X-23")
async def test_std_scripts_smoke(host):
    kinds = _std_kinds()
    scripted = {kid: k for kid, k in kinds.items() if k.get("script")}
    assert scripted
    for kid, k in scripted.items():
        tx = plot(("e", k, _example(k.get("params") or {})))
        if "onTimer" in await host.handlers(k["script"]):
            r = await host.run(tx, Trigger("e", "onTimer", {"name": "init"}, None))
            assert r.ok, (kid, r)
        for u in k.get("uses") or []:
            trig = Trigger(
                "e", "onUse", {"use": u["id"], "args": _example(u.get("args") or {})}, {**ACTOR, "key": HOLDER}
            )
            r = await host.run(tx, trig)
            assert r.ok, (kid, u["id"], r)


@needs_std_scripts
@pytest.mark.parametrize("template", ["house", "meadow"])
@pytest.mark.spec("X-23")
async def test_std_scripts_in_the_plot_templates(host, template):
    kinds = _std_kinds()
    info = json.loads((PLOTS / f"{template}.json").read_text(encoding="utf-8"))
    elements = {e["id"]: e for e in info["elements"] if e["kind"] in kinds}
    tx = TxContext(
        plot=(0, 0),
        holder=HOLDER,
        utc_offset=info.get("utc_offset", 0),
        time_ms=T0,
        kinds=kinds.get,
        elements=elements,
        states={eid: kinds[e["kind"]].get("initial") or {} for eid, e in elements.items()},
        role=lambda key: "holder",
    )
    for eid, e in elements.items():
        k = kinds[e["kind"]]
        if not k.get("script"):
            continue
        if "onTimer" in await host.handlers(k["script"]):
            r = await host.run(tx, Trigger(eid, "onTimer", {"name": "init"}, None))
            assert r.ok, (eid, r)
        for u in k.get("uses") or []:
            trig = Trigger(
                eid, "onUse", {"use": u["id"], "args": _example(u.get("args") or {})}, {**ACTOR, "key": HOLDER}
            )
            r = await host.run(tx, trig)
            assert r.ok, (eid, u["id"], r)
