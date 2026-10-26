"""The script worker: behaviour scripts in fresh QuickJS contexts, one JSON line per call (design §5.1).

`ScriptHost` starts it as `python -m mindform.xirang.scriptworker`. After its imports it confines itself
(address space, CPU seconds, no new files or processes), prints `{"ready": true}` and then answers one request
line with one response line until stdin closes:

    request   {"id", "script", "handler": "onUse"|"onMessage"|"onTimer"|"onPresence"|null,
               "state", "input", "ctx", "seed": uint32, "limits": {"ms", "bytes"}}
    response  {"id", "ok": true, "result": value|null, "handlers": [names], "missing": bool, "cpu": s}
              {"id", "ok": false, "error": str, "kind": "throw"|"limit"|"memory"|"invalid", "cpu": s}

Every call gets a new context with the memory limit and one CPU-time budget (`limits.ms`) shared by loading the
script and running the handler. QuickJS cannot interrupt regular-expression backtracking, so the host also bounds
each call by wall clock and kills this process when it overruns. `handler: null` only loads the script and
reports which handlers it defines; `missing` says the requested handler is not defined.

After the script's top level, each handler name is read exactly once, in its own evaluation and before the call's
state, input and context are compiled: the handlers reported are exactly the functions that would be called, so a
host that remembers them per script (and skips calls to undefined handlers) gets the same outcomes as one that
does not, even for a script whose handlers are accessors.
"""

from __future__ import annotations

import json
import re
import resource
import signal
import sys
import time
from typing import Any

import quickjs

HANDLERS = ("onUse", "onMessage", "onTimer", "onPresence")
AS_BYTES = 512 << 20  # address space of the whole worker
CPU_S = 60  # cumulative CPU seconds; the host recycles the worker long before this
MAX_RESULT = 256 * 1024  # characters of a handler's JSON result (valid results are far smaller)
MAX_NESTING = 40  # containers deep in a result (a valid one nests at most canon.MAX_DEPTH + 3); keeps replies shallow
MAX_ERROR = 300
EXPORT = re.compile(r"^(\s*)export\s+", re.M)

# Runs before the script in every context. It removes the clock (Date and the engine's hidden __date_clock) and
# Math.random, and captures the intrinsics `__look` and `__invoke` need, so a script that replaces JSON or Object
# methods only changes what it sees itself. globalThis is not frozen: every call has a fresh context anyway.
# `__look()` reads each handler name once (an undeclared name or a throwing accessor counts as undefined) and keeps
# what it read; `__invoke(i, S, I, C, seed)` calls the kept handler i on literal JSON and returns its result as JSON.
PRELUDE = r"""
delete globalThis.Date;
delete globalThis.__date_clock;
Math.random = function random() { throw new Error("Math.random is not available; use ctx.random()"); };
const [__look, __invoke] = (() => {
  const parse = JSON.parse, stringify = JSON.stringify, freeze = Object.freeze, define = Object.defineProperty;
  const ownNames = Object.getOwnPropertyNames, imul = Math.imul;
  const NAMES = ["onUse", "onMessage", "onTimer", "onPresence"];
  const read = [() => onUse, () => onMessage, () => onTimer, () => onPresence];
  const found = [undefined, undefined, undefined, undefined];
  const deepFreeze = (o) => {
    if (o !== null && typeof o === "object") {
      freeze(o);
      const names = ownNames(o);
      for (let i = 0; i < names.length; i++) deepFreeze(o[names[i]]);
    }
    return o;
  };
  const mulberry32 = (a) => () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = imul(a ^ (a >>> 15), 1 | a);
    t = (t + imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const look = () => {
    let h = "";
    for (let i = 0; i < 4; i++) {
      let f;
      try { f = read[i](); } catch (e) { f = undefined; }
      found[i] = typeof f === "function" ? f : undefined;
      if (found[i] !== undefined) h += (h ? "," : "") + '"' + NAMES[i] + '"';
    }
    return "[" + h + "]";
  };
  const invoke = (i, S, I, C, seed) => {
    const f = found[i], ctx = parse(C);
    define(ctx, "random", {__proto__: null, value: mulberry32(seed), enumerable: true});
    const r = stringify(f(parse(S), parse(I), deepFreeze(ctx)));
    return r === undefined ? "null" : r;
  };
  return [look, invoke];
})();
"""


def strip_exports(script: str) -> str:
    """Scripts are classic scripts; `export function onUse` and `export const onUse` lose their `export`."""
    return EXPORT.sub(r"\1", script)


def invocation(handler: str, state: Any, inp: Any, ctx: Any, seed: int) -> str:
    """The expression that calls the handler `__look()` kept on literal JSON (S and I are JSON string literals)."""

    def lit(value: Any) -> str:
        return json.dumps(json.dumps(value))

    return f"__invoke({HANDLERS.index(handler)}, {lit(state)}, {lit(inp)}, {lit(ctx)}, {seed})"


def _too_deep(value: Any, limit: int = MAX_NESTING) -> bool:
    """Whether containers nest more than `limit` deep (iterative: a deep value must not exhaust our stack)."""
    stack = [(value, 0)]
    while stack:
        v, depth = stack.pop()
        items = v.values() if isinstance(v, dict) else v if isinstance(v, list) else None
        if items is not None:
            if depth >= limit:
                return True
            stack.extend((x, depth + 1) for x in items)
    return False


class _OutOfTime(Exception):
    """The CPU budget ran out between two evaluations."""


def _fail(kind: str, error: str) -> dict[str, Any]:
    return {"ok": False, "kind": kind, "error": error[:MAX_ERROR]}


def _classify(exc: quickjs.JSException) -> dict[str, Any]:
    text = str(exc).strip()
    first = text.splitlines()[0] if text else "exception"
    if first.startswith("InternalError: interrupted"):
        return _fail("limit", "time limit exceeded")
    if first.startswith("InternalError: out of memory") or first == "null":  # OOM may leave no error object
        return _fail("memory", "memory limit exceeded")
    if first.startswith("InternalError: stack overflow"):
        return _fail("limit", "stack overflow")
    return _fail("throw", " | ".join(line.strip() for line in text.splitlines()[:3]))


def call(req: dict[str, Any]) -> dict[str, Any]:
    """Run one request in a fresh context."""
    handler = req.get("handler")
    seed = req.get("seed")
    limits = req.get("limits") or {}
    if handler is not None and handler not in HANDLERS:
        return _fail("invalid", f"unknown handler {handler!r}")
    if not isinstance(seed, int) or not 0 <= seed < 2**32 or not isinstance(req.get("script"), str):
        return _fail("invalid", "bad request")
    budget = float(limits.get("ms", 50)) / 1000
    js = quickjs.Context()
    js.set_memory_limit(int(limits.get("bytes", 16 << 20)))
    start = time.process_time()

    def remaining() -> float:  # the CPU budget left; QuickJS restarts its limit on every eval
        left = budget - (time.process_time() - start)
        if left <= 0:
            raise _OutOfTime
        return left

    try:
        js.set_time_limit(budget)
        js.eval(PRELUDE)
        js.eval(strip_exports(req["script"]))
        js.set_time_limit(remaining())
        found = js.eval("__look()")
        names = json.loads(found) if isinstance(found, str) else None
        if not isinstance(names, list):
            return _fail("invalid", "the handler lookup failed")
        names = [n for n in names if n in HANDLERS]
        if handler is None or handler not in names:
            return {"ok": True, "result": None, "handlers": names, "missing": True}
        js.set_time_limit(remaining())
        out = js.eval(invocation(handler, req.get("state"), req.get("input"), req.get("ctx"), seed))
    except _OutOfTime:
        return _fail("limit", "time limit exceeded")
    except quickjs.StackOverflow:
        return _fail("limit", "stack overflow")
    except quickjs.JSException as exc:
        return _classify(exc)
    except MemoryError:
        return _fail("memory", "memory limit exceeded")
    if not isinstance(out, str):
        return _fail("invalid", "the call produced no result")
    if len(out) > MAX_RESULT:
        return _fail("invalid", f"the result is longer than {MAX_RESULT} characters")
    try:
        result = json.loads(out)
    except RecursionError:
        return _fail("invalid", "the result is nested too deeply")
    except ValueError:
        return _fail("invalid", "the result is not JSON")
    if _too_deep(result):
        return _fail("invalid", "the result is nested too deeply")
    return {"ok": True, "result": result, "handlers": names, "missing": False}


def confine() -> None:
    """Resource limits for the rest of the worker's life (it only reads stdin and writes stdout from here on)."""
    resource.setrlimit(resource.RLIMIT_AS, (AS_BYTES, AS_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_S, CPU_S))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (0, 0))  # stdin/stdout/stderr stay open; nothing new opens
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the host stops the worker by closing stdin
    confine()
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer

    def reply(msg: dict[str, Any]) -> None:
        stdout.write(json.dumps(msg).encode() + b"\n")
        stdout.flush()

    reply({"ready": True})
    while line := stdin.readline():
        try:
            req = json.loads(line)
        except ValueError:
            req = None
        if not isinstance(req, dict):
            reply({"id": None, **_fail("invalid", "bad request"), "cpu": time.process_time()})
            continue
        try:
            resp = call(req)
        except MemoryError:
            resp = _fail("memory", "memory limit exceeded")
        except Exception as exc:  # report it; one bad request never ends the worker
            resp = _fail("invalid", f"worker error: {type(exc).__name__}: {exc}")
        reply({"id": req.get("id"), **resp, "cpu": round(time.process_time(), 3)})


if __name__ == "__main__":
    main()
