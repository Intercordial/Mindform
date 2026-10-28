"""The standard kinds' behaviour scripts, run in a small local QuickJS harness that follows the script conventions
of the M7 design (§5.2): a classic script with `export ` stripped, a fresh context per call, no Date, no
Math.random, a frozen ctx with a seeded `random`. (The real host is mindform.xirang.script.)"""

from __future__ import annotations

import bisect
import itertools
import json
import re
from typing import Any

import pytest
import quickjs

from mindform import canon, schema_check
from mindform.xirang import seed, vocab
from tests.xirang.fixtures import PLOTS

HANDLERS = ("onUse", "onMessage", "onTimer", "onPresence")
PRELUDE = """
globalThis.Date = undefined;
Math.random = function () { throw new Error("Math.random is not available: use ctx.random"); };
function __mulberry32(a) {
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
"""
DAY0 = 1793000000 // 86400 * 86400  # a UTC midnight (seconds)
HOUSE_OFFSET = 480  # minutes; the house template's utc_offset
STATE_BYTES = 4096  # genesis state_bytes
KINDS = {k["id"]: k for k in vocab.load_std()}
SCRIPTED = sorted(k for k, d in KINDS.items() if d.get("script"))


def lit(value: Any) -> str:
    """A JS expression for a JSON value (a string literal parsed at run time, as the host does)."""
    return f"JSON.parse({json.dumps(json.dumps(value))})"


def at_local(hour: float, offset: int = HOUSE_OFFSET) -> int:
    """Epoch milliseconds of local `hour` (whole minutes) on DAY0 in a zone `offset` minutes east of UTC."""
    return (DAY0 + (round(hour * 60) - offset) * 60) * 1000


def run(
    kind_id: str,
    handler: str,
    state: dict,
    inp: dict,
    *,
    params: dict | None = None,
    element: str = "el",
    actor: dict | None = None,
    time_ms: int | None = None,
    utc_offset: int = HOUSE_OFFSET,
    random: int | list[float] = 1,
) -> dict | None:
    """Call one handler of a standard kind in a fresh context; None if the script does not define it. `random`
    seeds mulberry32, or is a list of values ctx.random() returns in turn (cycled)."""
    kind = KINDS[kind_id]
    ctx = {
        "element": {"id": element, "kind": kind_id, "params": params or {}},
        "actor": actor,
        "time": at_local(12) if time_ms is None else time_ms,
        "utc_offset": utc_offset,
        "plot": {"plot": [0, 0], "holder": "holder-key"},
    }
    source = re.sub(r"^(\s*)export\s+", r"\1", kind["script"], flags=re.M)
    js = quickjs.Context()
    js.eval(PRELUDE)
    js.eval(source)
    if isinstance(random, list):
        rnd = f"(function (s) {{ let i = 0; return () => s[i++ % s.length]; }})({json.dumps(random)})"
    else:
        rnd = f"__mulberry32({int(random)})"
    js.eval(f"const __ctx = (function () {{ const c = {lit(ctx)}; c.random = {rnd}; return Object.freeze(c); }})();")
    if js.eval(f"typeof {handler} === 'function' ? {handler} : undefined") is None:
        return None
    out = json.loads(js.eval(f"JSON.stringify({handler}({lit(state)}, {lit(inp)}, __ctx))"))
    check_result(kind, out)
    return out


def check_result(kind: dict, out: Any) -> None:
    """The result bounds the script host enforces (M7 design §5.2, §5.3)."""
    assert isinstance(out, dict) and set(out) <= {"state", "events", "send", "timers"}
    assert schema_check.validate(kind["state"], out["state"]) == []
    assert len(canon.canonical(out)) >= 0  # a canonical form exists (no lone surrogates)
    assert len(canon.canonical(out["state"])) <= STATE_BYTES  # the genesis bound per element
    events = out.get("events", [])
    assert len(events) <= 8
    for ev in events:
        assert set(ev) <= {"text", "effect"} and 0 < len(ev["text"]) <= 500 and len(ev.get("effect", "")) <= 32
    assert len(out.get("send", [])) <= 8
    for m in out.get("send", []):
        assert set(m) == {"to", "msg"} and isinstance(m["to"], str) and isinstance(m["msg"], dict)
    assert len(out.get("timers", [])) <= 4
    for t in out.get("timers", []):
        assert 1000 <= t["after_ms"] <= 604800000 and len(t.get("name", "")) <= 32


@pytest.mark.spec("X-23")
def test_every_script_defines_handlers_for_its_kind():
    assert SCRIPTED == [f"std/{n}@1" for n in ("ambient", "computer", "koi_pond", "stone_lantern", "well", "window")]
    for kid in SCRIPTED:
        kind = KINDS[kid]
        source = re.sub(r"^(\s*)export\s+", r"\1", kind["script"], flags=re.M)
        js = quickjs.Context()
        js.eval(PRELUDE)
        js.eval(source)
        defined = {h for h in HANDLERS if js.eval(f"typeof {h} === 'function'")}
        assert defined, kid
        assert bool(kind["uses"]) == ("onUse" in defined), kid
        assert "Date" not in source and "Math.random" not in source  # [X-24]: only ctx.random
    for kid, kind in KINDS.items():
        assert not kind["uses"] or kind.get("script"), f"{kid} has uses but no script"


@pytest.mark.spec("X-24")
def test_harness_forbids_ambient_randomness():
    js = quickjs.Context()
    js.eval(PRELUDE)
    with pytest.raises(quickjs.JSException):
        js.eval("Math.random()")
    assert js.eval("typeof Date") == "undefined"


def test_computer_show_is_for_members_and_sets_the_screen():
    kind = KINDS["std/computer@1"]
    assert [(u["id"], u.get("who")) for u in kind["uses"]] == [("show", "members")]
    out = run("std/computer@1", "onUse", kind["initial"], {"use": "show", "args": {"title": "exec", "text": "$ ls"}})
    assert out == {"state": {"on": True, "title": "exec", "text": "$ ls"}}
    out = run("std/computer@1", "onUse", out["state"], {"use": "show", "args": {"text": "$ pwd"}})
    assert out["state"] == {"on": True, "title": "exec", "text": "$ pwd"}  # the title stays when not given


def test_window_opens_and_closes():
    state = KINDS["std/window@1"]["initial"]
    assert state == {"open": False}
    state = run("std/window@1", "onUse", state, {"use": "open", "args": {}})["state"]
    assert state == {"open": True}
    assert run("std/window@1", "onUse", state, {"use": "close", "args": {}}) == {"state": {"open": False}}


@pytest.mark.parametrize(("kid", "use", "effect"), [("std/koi_pond@1", "feed", "feed"), ("std/well@1", "draw", "draw")])
@pytest.mark.spec("X-26")
def test_using_fires_an_event_without_changing_state(kid, use, effect):
    out = run(kid, "onUse", {}, {"use": use, "args": {}}, random=7)
    assert out["state"] == {} and len(out["events"]) == 1
    assert out["events"][0]["effect"] == effect and out["events"][0]["text"]
    assert run(kid, "onUse", {}, {"use": use, "args": {}}, random=7) == out  # [X-24]: same inputs, same result
    texts = {run(kid, "onUse", {}, {"use": use, "args": {}}, random=[r])["events"][0]["text"] for r in (0, 0.5, 0.99)}
    assert len(texts) > 1  # variety comes from ctx.random


def test_stone_lantern_notifies_on_change_and_at_init():
    params = {"label": "Stone lanterns", "notify": ["ambient_garden", "ambient_studio"]}
    kid = "std/stone_lantern@1"
    state = KINDS[kid]["initial"]
    out = run(kid, "onUse", state, {"use": "light", "args": {}}, params=params)
    assert out["state"] == {"lit": True}
    assert out["send"] == [
        {"to": "ambient_garden", "msg": {"lit": True}},
        {"to": "ambient_studio", "msg": {"lit": True}},
    ]
    again = run(kid, "onUse", out["state"], {"use": "light", "args": {}}, params=params)
    assert again == {"state": {"lit": True}}  # no change, no message
    out = run(kid, "onUse", out["state"], {"use": "douse", "args": {}}, params=params)
    assert out["state"] == {"lit": False} and [m["msg"] for m in out["send"]] == [{"lit": False}] * 2
    init = run(kid, "onTimer", {"lit": True}, {"name": "init"}, params=params)
    assert init["state"] == {"lit": True} and [m["msg"] for m in init["send"]] == [{"lit": True}] * 2
    assert run(kid, "onTimer", {"lit": False}, {"name": "init"}, params={})["send"] == []
    assert "send" not in run(kid, "onTimer", {"lit": False}, {"name": "other"}, params=params)


@pytest.mark.spec("W-9")
def test_ambient_init_only_schedules():
    params = {"events": [{"id": "a", "text": "A", "times": ["day"]}]}
    t = at_local(12)
    out = run("std/ambient@1", "onTimer", {"flags": {}}, {"name": "init"}, params=params, time_ms=t, random=[0.5])
    assert "events" not in out
    assert out["timers"] == [{"after_ms": 1650000, "name": "tick"}]  # 900 + 0.5 * 1500 s
    assert out["state"] == {"flags": {}, "next": t + 1650000}
    for r in (0.0, 0.999999):
        after = run("std/ambient@1", "onTimer", {"flags": {}}, {"name": "tick"}, params=params, random=[r])
        assert 900000 <= after["timers"][0]["after_ms"] <= 2400000


@pytest.mark.parametrize(
    ("hour", "bucket"),
    [(4.98, "night"), (5, "dawn"), (7.98, "dawn"), (8, "day"), (16.98, "day"), (17, "dusk"), (19.48, "dusk"),
     (19.5, "night"), (23, "night"), (0, "night")],
)  # fmt: skip
@pytest.mark.spec("W-9")
def test_ambient_time_buckets_follow_local_time(hour, bucket):
    params = {"events": [{"id": b, "text": b, "times": [b]} for b in ("dawn", "day", "dusk", "night")]}
    for offset in (HOUSE_OFFSET, -300, 0):
        out = run("std/ambient@1", "onTimer", {"flags": {}}, {"name": "tick"}, params=params,
                  time_ms=at_local(hour, offset), utc_offset=offset)  # fmt: skip
        assert out["events"] == [{"text": bucket, "effect": "none"}]


def test_ambient_messages_set_flags():
    kid = "std/ambient@1"
    state = {"flags": {}, "next": 123}
    out = run(kid, "onMessage", state, {"from": "lanterns", "msg": {"lit": True, "deep": {"x": 1}, "s": "x" * 300}})
    assert out == {"state": {"flags": {"lanterns.lit": True, "lanterns.s": "x" * 100}, "next": 123}}
    full = {"flags": {f"e.k{i}": i for i in range(64)}}
    out = run(kid, "onMessage", full, {"from": "e", "msg": {"k0": "changed", "new": 1}})
    assert out["state"]["flags"]["e.k0"] == "changed" and "e.new" not in out["state"]["flags"]


# ---- parity with the M6 ambient events -------------------------------------------------------------------------
def m6_bucket(hour: float) -> str:
    """time_bucket of the M6 studio server (src/mindform/world.py, removed in M7)."""
    if 5 <= hour < 8:
        return "dawn"
    if 8 <= hour < 17:
        return "day"
    if 17 <= hour < 19.5:
        return "dusk"
    return "night"


def m6_pick(events: list[dict], bucket: str, objects: dict, r: float) -> str | None:
    """_ambient_applies of the M6 studio server + random.choices with random() = r."""

    def applies(ev: dict) -> bool:
        if bucket not in ev.get("times", [bucket]):
            return False
        for key, want in (ev.get("requires") or {}).items():
            obj, _, prop = key.partition(".")
            if objects.get(obj, {}).get(prop) != want:
                return False
        return True

    pool = [e for e in events if applies(e)]
    if not pool:
        return None
    cum = list(itertools.accumulate(max(0.01, float(e.get("weight", 1))) for e in pool))
    return pool[min(bisect.bisect(cum, r * cum[-1]), len(pool) - 1)]["id"]


@pytest.mark.parametrize("area", ["studio", "garden"])
@pytest.mark.spec("W-9")
def test_ambient_reproduces_m6_selection(area):
    N = 120  # evenly spaced values of ctx.random()
    house = seed.load_template("house", PLOTS)
    by_id = {e["id"]: e for e in house["elements"]}
    ambient = by_id[f"ambient_{area}"]
    lantern = by_id["lanterns"]
    assert f"ambient_{area}" in lantern["params"]["notify"]
    events = ambient["params"]["events"]
    text_to_id = {e["text"]: e["id"] for e in events}
    assert any(e.get("requires") for e in events)
    for lit_state in (None, False, True):
        # the flags come from the lantern itself: its init timer tells the ambient elements whether it is lit
        flags: dict = {}
        if lit_state is not None:
            sent = run("std/stone_lantern@1", "onTimer", {"lit": lit_state}, {"name": "init"}, params=lantern["params"],
                       element="lanterns")  # fmt: skip
            msg = next(m["msg"] for m in sent["send"] if m["to"] == ambient["id"])
            flags = run("std/ambient@1", "onMessage", {"flags": {}}, {"from": "lanterns", "msg": msg})["state"]["flags"]
        objects = {} if lit_state is None else {"lanterns": {"lit": lit_state}}
        for hour in (6, 12, 18, 22):
            picked = set()
            for k in range(N):
                r = (k + 0.5) / N
                out = run("std/ambient@1", "onTimer", {"flags": flags}, {"name": "tick"}, params=ambient["params"],
                          time_ms=at_local(hour), random=[r], element=ambient["id"])  # fmt: skip
                got = text_to_id[out["events"][0]["text"]] if "events" in out else None
                assert got == m6_pick(events, m6_bucket(hour), objects, r), (area, lit_state, hour, r)
                if got:
                    picked.add(got)
                    assert out["events"][0]["effect"] == next(e for e in events if e["id"] == got)["effect"]
            possible = {m6_pick(events, m6_bucket(hour), objects, (k + 0.5) / 1000) for k in range(1000)} - {None}
            assert picked == possible  # every event M6 could pick here is reachable, and nothing else


# ---- review additions: what a handler returns must never fail the host's bounds -------------------------------
@pytest.mark.spec("X-25")
def test_computer_text_keeps_whole_characters():
    """Lengths count code points as the use's schema does: an emoji is never cut in half (a lone surrogate has no
    canonical form, so the call would fail and count towards disabling the kind)."""
    kid = "std/computer@1"
    text = "a" + "\U0001f600" * 500  # 501 code points (1001 UTF-16 units)
    out = run(kid, "onUse", KINDS[kid]["initial"], {"use": "show", "args": {"text": text}})
    assert out["state"]["text"] == text
    out = run(kid, "onUse", KINDS[kid]["initial"], {"use": "show", "args": {"title": "\U0001f600" * 61, "text": "x"}})
    assert out["state"]["title"] == "\U0001f600" * 60


@pytest.mark.spec("X-25")
def test_computer_state_stays_within_the_state_bound():
    """Terminal output full of escapes (6 bytes each in JSON) is cut to fit, never refused."""
    kid = "std/computer@1"
    for text in ("\x1b" * 800, '\x01 \\"' * 200, "字" * 800):
        out = run(kid, "onUse", KINDS[kid]["initial"], {"use": "show", "args": {"title": "\x1b" * 60, "text": text}})
        assert len(canon.canonical(out["state"])) <= STATE_BYTES
        assert text.startswith(out["state"]["text"]) and len(out["state"]["text"]) > 400


@pytest.mark.spec("X-25")
def test_ambient_messages_never_overflow_its_state():
    """Another element's messages cannot make the ambient element fail (and be blamed and disabled)."""
    kid = "std/ambient@1"
    state = {"flags": {}, "next": 5}
    for n in range(40):
        msg = {f"k{n}_{i}": "\x01" * 100 for i in range(5)}
        state = run(kid, "onMessage", state, {"from": "spam", "msg": msg})["state"]
    assert len(canon.canonical(state)) <= STATE_BYTES and state["next"] == 5
    state = run(kid, "onMessage", state, {"from": "spam", "msg": {"k" * 200: 1}})["state"]
    assert not any(k.endswith("k" * 200) for k in state["flags"])  # flag names are bounded
    out = run(kid, "onMessage", {"flags": {}}, {"from": "x", "msg": {"s": "\U0001f600" * 150}})
    assert out["state"]["flags"]["x.s"] == "\U0001f600" * 100  # whole characters


@pytest.mark.spec("W-9")
def test_ambient_requires_reads_an_unset_flag_as_null():  # as M6's state lookup
    params = {"events": [{"id": "a", "text": "A", "requires": {"lanterns.lit": None}},
                         {"id": "b", "text": "B", "requires": {"toString": None}}]}  # fmt: skip
    for r in (0.1, 0.9):
        out = run("std/ambient@1", "onTimer", {"flags": {}}, {"name": "tick"}, params=params, random=[r])
        assert out["events"][0]["text"] in ("A", "B")
    out = run("std/ambient@1", "onTimer", {"flags": {"lanterns.lit": False, "toString": 1}}, {"name": "tick"},
              params=params, random=[0.5])  # fmt: skip
    assert "events" not in out


@pytest.mark.spec("X-23")
@pytest.mark.spec("X-25")
async def test_std_scripts_hold_up_in_the_script_host():
    """The same through the real host (mindform.xirang.script), which refuses lone surrogates and oversized
    states: these calls must succeed."""
    from mindform.xirang.script import ScriptHost, Trigger, TxContext

    relay = "export function onUse(s, i) { return { state: s, send: [{ to: 'amb', msg: i.args.msg }] }; }"
    spam = {"id": "plot/spam", "label": "Spam", "params": {"type": "object"}, "state": {"type": "object"},
            "initial": {}, "bbox": [1, 1, 1], "uses": [{"id": "go", "label": "Go", "args": {"type": "object"}}],
            "script": relay}  # fmt: skip
    kinds = {**KINDS, "plot/spam": spam}
    elements = {
        "pc": {"id": "pc", "kind": "std/computer@1", "params": {}},
        "amb": {"id": "amb", "kind": "std/ambient@1", "params": {"events": []}},
        "spam": {"id": "spam", "kind": "plot/spam", "params": {}},
    }
    states = {eid: KINDS[e["kind"]]["initial"] if e["kind"] in KINDS else {} for eid, e in elements.items()}
    actor = {"key": "holder-key", "name": "Owner", "agent": False}
    host = ScriptHost({})
    await host.start()
    try:
        for text in ("a" + "\U0001f600" * 500, "\x1b" * 800):
            tx = TxContext((0, 0), "holder-key", 0, at_local(12), kinds.get, elements, states, lambda k: "holder")
            r = await host.run(tx, Trigger("pc", "onUse", {"use": "show", "args": {"text": text}}, actor))
            assert r.ok, r.error
        for n in range(12):
            tx = TxContext((0, 0), "holder-key", 0, at_local(12), kinds.get, elements, states, lambda k: "holder")
            msg = {f"k{n}_{i}": "\x01" * 100 for i in range(5)}
            r = await host.run(tx, Trigger("spam", "onUse", {"use": "go", "args": {"msg": msg}}, actor))
            assert r.ok, r.error
            states = {**states, **r.states}
    finally:
        await host.stop()
