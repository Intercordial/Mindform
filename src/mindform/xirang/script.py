"""Script host: atomic transactions of behaviour-script calls over a QuickJS worker process ([X-23]..[X-25]).

Every behaviour, standard kinds included, runs here; there is no second path ([X-23]). A trigger (a use, a timer,
a presence change) calls one element's handler; the messages it sends call other elements' `onMessage`, breadth
first, on a private copy of the states. The transaction is all or nothing: if any call throws, overruns a bound
or returns a malformed result, nothing of it happens and `blamed` names the kind whose call failed ([X-25]).

Calls run in a dedicated worker process (`scriptworker.py`), one at a time, each in a fresh QuickJS context with a
memory limit and a CPU-time limit; the host adds a wall-clock bound (script_ms + 100 ms) and kills and restarts the
worker when it overruns, which is what stops regular-expression backtracking. Handlers see only their arguments
and a frozen `ctx` with a seeded `random()`, so the same state, input and context give the same result ([X-24]).

The host keeps no plot state: the caller (the plot server) passes the current states and pending timers in, and
applies the result. It also keeps the per-(plot, kind) failure counts that disable a kind (`DISABLE_AFTER`).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import sys
from collections import Counter, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mindform import schema_check
from mindform.xirang import canon
from mindform.xirang.geometry import Plot
from mindform.xirang.registry import DEFAULT_PARAMS as GENESIS_PARAMS
from mindform.xirang.vocab import script_hash  # (one definition: what the denylist's `scripts` lists)

log = logging.getLogger(__name__)

HANDLERS = ("onUse", "onMessage", "onTimer", "onPresence")
ERROR_KINDS = ("throw", "limit", "memory", "invalid", "timeout", "disabled")
SCRIPT_PARAMS = ("script_ms", "script_bytes", "script_events", "script_messages", "script_depth", "state_bytes",
                 "states_bytes")  # fmt: skip
DEFAULT_PARAMS: dict[str, int] = {k: GENESIS_PARAMS[k] for k in SCRIPT_PARAMS}  # the genesis values (design §3.2)
MAX_CALLS = 32  # handler calls in one transaction
MAX_TIMERS_PER_CALL = 4
MAX_TIMERS_PER_ELEMENT = 8  # pending, after the transaction
MAX_TIMERS_PER_PLOT = 1024
TIMER_MIN_MS, TIMER_MAX_MS = 1000, 604_800_000
DEFAULT_TIMER = ""  # the name of a timer scheduled without one
MAX_EVENT_TEXT, MAX_EFFECT, MAX_TIMER_NAME = 500, 32, 32
DISABLE_AFTER = 5  # consecutive failures of a kind in a plot before the plot server disables it
WALL_MARGIN_MS = 100
START_TIMEOUT_S = 10.0
RECYCLE_CPU_S = 30.0  # restart the worker before its RLIMIT_CPU (60 s) could end a call
LINE_LIMIT = 8 << 20
MAX_ERROR = 300
SRC_ROOT = Path(__file__).resolve().parents[2]  # the directory that holds the `mindform` package


def _never_disabled(kind: str) -> bool:
    return False


@dataclass
class TxContext:
    """What a transaction reads. The host never mutates any of it."""

    plot: Plot
    holder: str
    utc_offset: int  # minutes
    time_ms: int
    kinds: Callable[[str], dict | None]  # kind id -> KindDef (§4.3)
    elements: dict[str, dict]  # element id -> Element; leave out elements that must not run (denylisted)
    states: dict[str, dict]  # current states; an element without one starts from its kind's `initial`
    role: Callable[[str | None], str]  # key -> "holder" | "agent" | "grantee" | "visitor"
    timers: Mapping[tuple[str, str], int] = field(default_factory=dict)  # pending (element, name) -> at_ms,
    # without the timer being fired; used for the per-element and per-plot bounds
    disabled: Callable[[str], bool] = _never_disabled  # kind id -> disabled in this plot
    states_size: int | None = None  # len(canon.canonical(states)) if the caller keeps it: the plot-wide bound then
    # costs only the changed states (without it the host encodes every state of a large plot on each transaction)


@dataclass
class Trigger:
    element: str
    handler: str  # one of HANDLERS
    input: dict  # onUse {use, args}; onMessage {from, msg}; onTimer {name}; onPresence {event, who}
    actor: dict | None = None  # {key, name, agent}; the host adds `role`


@dataclass
class TxResult:
    """The outcome of a transaction. On failure nothing of it applies. The plot server counts a failure against
    `blamed` (None: no kind is at fault) unless error_kind is "disabled", and resets the count on success."""

    ok: bool
    error: str | None = None
    error_kind: str | None = None  # one of ERROR_KINDS
    states: dict[str, dict] = field(default_factory=dict)  # new states of the elements that changed
    events: list[tuple[str, dict]] = field(default_factory=list)  # (element id, {text, effect?}), in order
    timers: list[tuple[str, int, str]] = field(default_factory=list)  # (element id, at_ms, name), one per name
    chain: list[str] = field(default_factory=list)  # elements whose handlers ran, in order (content trust)
    blamed: str | None = None  # kind id whose call failed; None when no kind is at fault
    states_size: int | None = None  # with tx.states_size: the canonical size of the states once `states` applies


class _Bad(Exception):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class _Unavailable(RuntimeError):
    """The worker could not be started or the host is stopped (not a script's fault; start() raises it)."""


@dataclass
class _Call:
    element: str
    handler: str
    input: dict
    depth: int  # message hops from the trigger
    sender: str | None  # kind id of the element that sent the message (None for the trigger)


@dataclass
class _Out:
    state: dict
    events: list[dict]
    send: list[dict]
    timers: list[tuple[int, str]]


class _Worker:
    """One worker process speaking the line protocol of scriptworker.py."""

    def __init__(self, proc: asyncio.subprocess.Process) -> None:
        self.proc = proc
        self.next_id = 0

    @classmethod
    async def spawn(cls) -> _Worker:
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "mindform.xirang.scriptworker",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=SRC_ROOT,  # `-m` puts the cwd first on sys.path: our own source, nothing else
                env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"},  # no secrets for the sandbox
                limit=LINE_LIMIT,
            )
        except OSError as e:
            raise _Unavailable(f"cannot start the script worker: {e}") from e
        worker = cls(proc)
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), START_TIMEOUT_S)
            ready = json.loads(line).get("ready") if line else False
        except (TimeoutError, ValueError, AttributeError):
            ready = False
        except BaseException:  # cancelled while starting: do not leave the process behind
            proc.kill()
            with contextlib.suppress(BaseException):  # reap it (else it and its pipes outlive the loop)
                await asyncio.shield(proc.wait())
            raise
        if not ready:
            await worker.kill()
            raise _Unavailable("the script worker did not start")
        return worker

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None

    async def call(self, req: dict[str, Any], timeout: float) -> dict[str, Any]:
        """Raises TimeoutError (worker killed) or ConnectionError (worker gone or speaking nonsense)."""
        self.next_id += 1
        req = {**req, "id": self.next_id}
        try:
            async with asyncio.timeout(timeout):
                self.proc.stdin.write(json.dumps(req).encode() + b"\n")
                await self.proc.stdin.drain()
                line = await self.proc.stdout.readline()
        except TimeoutError:
            await self.kill()
            raise
        except asyncio.CancelledError:
            self.proc.kill()  # its answer would be read by the next call
            raise
        except (OSError, ValueError, asyncio.IncompleteReadError) as e:  # broken pipe, line over the limit
            await self.kill()
            raise ConnectionError(str(e)) from e
        try:
            resp = json.loads(line) if line else None
        except (ValueError, RecursionError):  # the worker keeps results shallow; never raise out of run()
            resp = None
        if not isinstance(resp, dict) or resp.get("id") != self.next_id:
            await self.kill()
            raise ConnectionError("the script worker died" if not line else "garbled worker response")
        return resp

    async def kill(self) -> None:
        if self.alive:
            try:
                self.proc.kill()
            except ProcessLookupError:
                pass
        await self.proc.wait()

    async def close(self) -> None:
        """Ask the worker to exit (EOF on stdin); kill it if it does not."""
        if self.alive and self.proc.stdin is not None:
            try:
                self.proc.stdin.close()
                await asyncio.wait_for(self.proc.wait(), 1.0)
            except (TimeoutError, OSError):
                pass
        await self.kill()


class ScriptHost:
    """Runs transactions serially over one worker process (one host per plot server)."""

    def __init__(self, params: dict) -> None:
        self.params = {**DEFAULT_PARAMS, **{k: v for k, v in params.items() if k in DEFAULT_PARAMS}}
        self.wall_s = (self.params["script_ms"] + WALL_MARGIN_MS) / 1000
        self._lock = asyncio.Lock()
        self._worker: _Worker | None = None
        self._stopped = False
        self._handlers: dict[str, frozenset[str]] = {}  # script hash -> handlers it defines
        self.restarts = 0  # workers started after the first (timeouts, crashes, recycling)

    @property
    def pid(self) -> int | None:
        """The current worker's process id (for tests and diagnostics)."""
        return self._worker.proc.pid if self._worker and self._worker.alive else None

    async def start(self) -> None:
        self._stopped = False
        async with self._lock:
            await self._ensure()

    async def stop(self) -> None:
        self._stopped = True
        worker, self._worker = self._worker, None
        if worker is not None:
            await worker.close()

    async def handlers(self, script: str) -> frozenset[str]:
        """Which of HANDLERS a script defines (cached by script hash); empty if its top level fails.

        The plot server uses it to call `onTimer` "init" and `onPresence` only on elements that define them."""
        key = script_hash(script)
        if key in self._handlers:
            return self._handlers[key]
        async with self._lock:
            try:
                resp = await self._invoke(self._request(script, None, {}, {}, {}, 0))
            except _Unavailable:
                return frozenset()
        # only successful loads are remembered: run() must meet a failing top level itself, cached or not
        return self._remember(key, resp) if resp.get("ok") else frozenset()

    async def run(self, tx: TxContext, trigger: Trigger) -> TxResult:
        """Run one transaction (serially with all others on this host)."""
        async with self._lock:
            try:
                return await self._transaction(tx, trigger)
            except _Unavailable as e:
                return TxResult(ok=False, error=str(e), error_kind="limit")

    # -- transactions ---------------------------------------------------------------------------------------------

    async def _transaction(self, tx: TxContext, trigger: Trigger) -> TxResult:
        p = self.params
        if trigger.handler not in HANDLERS:
            return _failed("invalid", f"unknown handler {trigger.handler!r}", None, [])
        try:
            actor = self._actor(tx, trigger.actor)
            first_input = canon.normalize(trigger.input)
        except (canon.CanonError, KeyError, TypeError) as e:
            return _failed("invalid", f"bad trigger: {e}", None, [])
        work: dict[str, dict] = {}  # element id -> new state (canonical form)
        events: list[tuple[str, dict]] = []
        timers: dict[tuple[str, str], int] = {}
        chain: list[str] = []
        per_element = Counter(e for e, _ in tx.timers)
        pending = len(tx.timers)
        calls = 0
        queue = deque([_Call(trigger.element, trigger.handler, first_input, 0, None)])
        while queue:
            c = queue.popleft()
            first = c.sender is None
            element = tx.elements.get(c.element)
            kind_id = element.get("kind") if isinstance(element, dict) else None
            kind = tx.kinds(kind_id) if isinstance(kind_id, str) else None
            if kind is None:  # messages to removed or unknown elements are dropped
                if first:
                    return _failed("invalid", f"unknown element or kind {c.element!r}", None, chain)
                continue
            if tx.disabled(kind_id):
                if first:
                    return _failed("disabled", f"{kind_id} is disabled in this plot", kind_id, chain)
                continue
            script = kind.get("script")
            if not isinstance(script, str) or not script.strip():
                if first and c.handler == "onUse":
                    return _failed("invalid", f"{kind_id} has no script", kind_id, chain)
                continue  # nothing to run: no effect
            if calls == MAX_CALLS:
                return _failed("limit", f"more than {MAX_CALLS} calls in one transaction", c.sender, chain)
            calls += 1
            key = script_hash(script)
            known = self._handlers.get(key)
            if known is not None and c.handler not in known:
                if first and c.handler == "onUse":
                    return _failed("invalid", f"{kind_id}: the script defines no onUse", kind_id, chain)
                continue
            try:
                state = work[c.element] if c.element in work else self._current(tx, c.element, kind)
                ctx = {
                    "element": {"id": c.element, "kind": kind_id, "params": element.get("params") or {}},
                    "actor": actor,
                    "time": tx.time_ms,
                    "utc_offset": tx.utc_offset,
                    "plot": {"plot": list(tx.plot), "holder": tx.holder},
                }
                req = self._request(script, c.handler, state, c.input, canon.normalize(ctx), _seed(tx, c))
            except (canon.CanonError, TypeError, ValueError) as e:  # bad stored data: not the script's fault
                return _failed("invalid", f"{kind_id}: cannot encode the call: {e}", None, chain)
            resp = await self._invoke(req)
            if not resp.get("ok"):
                kind_name = resp.get("kind") if resp.get("kind") in ERROR_KINDS else "throw"
                return _failed(kind_name, f"{kind_id}: {resp.get('error') or 'failed'}", kind_id, chain)
            self._remember(key, resp)
            if resp.get("missing"):
                if first and c.handler == "onUse":
                    return _failed("invalid", f"{kind_id}: the script defines no onUse", kind_id, chain)
                continue
            try:
                out = self._check(resp.get("result"), kind)
            except _Bad as e:
                return _failed(e.kind, f"{kind_id}: {e}", kind_id, chain)
            if out.send and c.depth >= p["script_depth"]:
                return _failed("limit", f"{kind_id}: message chain deeper than {p['script_depth']}", kind_id, chain)
            for after_ms, name in out.timers:
                slot = (c.element, name)
                if slot not in timers and slot not in tx.timers:
                    per_element[c.element] += 1
                    pending += 1
                    if per_element[c.element] > MAX_TIMERS_PER_ELEMENT:
                        msg = f"{kind_id}: more than {MAX_TIMERS_PER_ELEMENT} pending timers on {c.element}"
                        return _failed("limit", msg, kind_id, chain)
                    if pending > MAX_TIMERS_PER_PLOT:
                        return _failed("limit", f"more than {MAX_TIMERS_PER_PLOT} pending timers", kind_id, chain)
                timers.pop(slot, None)
                timers[slot] = tx.time_ms + after_ms
            work[c.element] = out.state
            events.extend((c.element, ev) for ev in out.events)
            if c.element not in chain:
                chain.append(c.element)
            for m in out.send:
                queue.append(_Call(m["to"], "onMessage", {"from": c.element, "msg": m["msg"]}, c.depth + 1, kind_id))
        changed = {}
        for eid, state in work.items():
            before = tx.states.get(eid)
            if before is None:
                before = _kind_initial(tx, eid)
            if canon.canonical(state) != _canonical_or_none(before):
                changed[eid] = state
        try:
            size, too_big = self._states_size(tx, changed)
        except (canon.CanonError, UnicodeEncodeError, ValueError) as e:  # bad stored data: not the script's fault
            return _failed("invalid", f"the plot's states have no canonical form: {e}", None, chain)
        if too_big is not None:
            blamed = _kind_of(tx, too_big)
            return _failed("limit", f"the plot's states exceed {p['states_bytes']} bytes", blamed, chain)
        return TxResult(
            ok=True,
            states=changed,
            events=events,
            timers=[(e, at, n) for (e, n), at in timers.items()],
            chain=chain,
            states_size=size if tx.states_size is not None else None,
        )

    @staticmethod
    def _actor(tx: TxContext, actor: dict | None) -> dict | None:
        if actor is None:
            return None
        key = actor["key"]
        return canon.normalize(
            {"key": key, "name": actor.get("name"), "agent": bool(actor.get("agent")), "role": tx.role(key)}
        )

    @staticmethod
    def _current(tx: TxContext, eid: str, kind: dict) -> Any:
        state = tx.states.get(eid)
        if state is None:
            state = kind.get("initial")
        return canon.normalize(state if state is not None else {})

    def _request(self, script: str, handler: str | None, state: Any, inp: Any, ctx: Any, seed: int) -> dict:
        return {
            "script": script,
            "handler": handler,
            "state": state,
            "input": inp,
            "ctx": ctx,
            "seed": seed,
            "limits": {"ms": self.params["script_ms"], "bytes": self.params["script_bytes"]},
        }

    def _remember(self, key: str, resp: dict) -> frozenset[str]:
        names = frozenset(n for n in resp.get("handlers") or () if n in HANDLERS)
        if key not in self._handlers:
            if len(self._handlers) >= 4096:
                self._handlers.clear()
            self._handlers[key] = names
        return names

    def _check(self, result: Any, kind: dict) -> _Out:
        """Validate one handler's result against the shape (§5.2), the kind's state schema and the bounds."""
        p = self.params
        if not isinstance(result, dict):
            raise _Bad("invalid", "the handler must return {state, events?, send?, timers?}")
        extra = set(result) - {"state", "events", "send", "timers"}
        if extra:
            raise _Bad("invalid", f"unexpected result keys {sorted(extra)}")
        if not isinstance(result.get("state"), dict):
            raise _Bad("invalid", "the result needs a `state` object")
        state = _normalized(result["state"], "state")
        errors = schema_check.validate(kind.get("state") or {}, state)
        if errors:
            raise _Bad("invalid", "the state does not fit the kind's state schema: " + "; ".join(errors[:3]))
        size = len(canon.canonical(state))
        if size > p["state_bytes"]:
            raise _Bad("limit", f"the state is {size} bytes, more than {p['state_bytes']}")
        events = [self._event(ev) for ev in _items(result, "events", p["script_events"])]
        send = [self._message(m) for m in _items(result, "send", p["script_messages"])]
        timers = [self._timer(t) for t in _items(result, "timers", MAX_TIMERS_PER_CALL)]
        return _Out(state, events, send, timers)

    @staticmethod
    def _event(ev: Any) -> dict:
        if not isinstance(ev, dict) or set(ev) - {"text", "effect"} or not isinstance(ev.get("text"), str):
            raise _Bad("invalid", "an event is {text, effect?}")
        if len(ev["text"]) > MAX_EVENT_TEXT:
            raise _Bad("invalid", f"an event's text is longer than {MAX_EVENT_TEXT} characters")
        out = {"text": ev["text"]}
        effect = ev.get("effect")
        if effect is not None:
            if not isinstance(effect, str) or len(effect) > MAX_EFFECT:
                raise _Bad("invalid", f"an event's effect is a string of at most {MAX_EFFECT} characters")
            out["effect"] = effect
        return _normalized(out, "event")

    def _message(self, m: Any) -> dict:
        if not isinstance(m, dict) or set(m) != {"to", "msg"} or not isinstance(m["to"], str):
            raise _Bad("invalid", "a message is {to: element id, msg: object}")
        if not isinstance(m["msg"], dict):
            raise _Bad("invalid", "a message's msg is an object")
        msg = _normalized(m["msg"], "message")
        if len(canon.canonical(msg)) > self.params["state_bytes"]:
            raise _Bad("limit", f"a message is larger than {self.params['state_bytes']} bytes")
        return {"to": m["to"], "msg": msg}

    @staticmethod
    def _timer(t: Any) -> tuple[int, str]:
        if not isinstance(t, dict) or set(t) - {"after_ms", "name"}:
            raise _Bad("invalid", "a timer is {after_ms, name?}")
        after = t.get("after_ms")
        if not isinstance(after, int) or isinstance(after, bool) or not TIMER_MIN_MS <= after <= TIMER_MAX_MS:
            raise _Bad("invalid", f"a timer's after_ms is an integer in {TIMER_MIN_MS}..{TIMER_MAX_MS}")
        name = t.get("name", DEFAULT_TIMER)
        if name is None:
            name = DEFAULT_TIMER
        if not isinstance(name, str) or len(name) > MAX_TIMER_NAME:
            raise _Bad("invalid", f"a timer's name is a string of at most {MAX_TIMER_NAME} characters")
        _normalized(name, "timer name")  # lone surrogates have no canonical form
        return after, name

    def _states_size(self, tx: TxContext, changed: dict[str, dict]) -> tuple[int | None, str | None]:
        """The canonical size of the plot's states once `changed` applies (None when not needed) and, if it exceeds
        states_bytes, the changed element that grew the most ([X-25]).

        With tx.states_size only the changed states are encoded. Without it the whole map is encoded, unless the
        plot has too few states to get near the bound (stored states are at most state_bytes each)."""
        cap = self.params["states_bytes"]
        if tx.states_size is not None:
            total, n = tx.states_size, len(tx.states)
            for eid, state in changed.items():
                if eid in tx.states:
                    total += len(canon.canonical(state)) - len(canon.canonical(tx.states[eid]))
                else:  # a new entry: key, colon, value and a comma unless the map was empty
                    total += len(canon.canonical(eid)) + 1 + len(canon.canonical(state)) + (1 if n else 0)
                    n += 1
        else:
            if not changed:
                return None, None
            ids = set(tx.states) | set(changed)  # an encoded id is at most 6 bytes a character plus its quotes
            if 2 + sum(6 * len(eid) + 4 + self.params["state_bytes"] for eid in ids) <= cap:
                return None, None
            total = len(canon.canonical({**tx.states, **changed}))
        if total <= cap or not changed:
            return total, None

        def growth(eid: str) -> int:
            before = tx.states.get(eid)
            return len(canon.canonical(changed[eid])) - (len(canon.canonical(before)) if before is not None else 0)

        return total, max(changed, key=growth)

    # -- the worker -----------------------------------------------------------------------------------------------

    async def _ensure(self) -> _Worker:
        if self._stopped:
            raise _Unavailable("the script host is stopped")
        if self._worker is None or not self._worker.alive:
            if self._worker is not None:
                await self._worker.kill()
                self.restarts += 1
            self._worker = None
            worker = await _Worker.spawn()
            if self._stopped:  # stop() ran while it was starting
                await worker.close()
                raise _Unavailable("the script host is stopped")
            self._worker = worker
        return self._worker

    async def _invoke(self, req: dict) -> dict:
        """One call with the wall-clock bound. A worker that dies is replaced and the call retried once, so a
        worker killed from outside costs no innocent call; a call that kills it twice is blamed."""
        for attempt in (1, 2):
            worker = await self._ensure()
            try:
                resp = await worker.call(req, self.wall_s)
            except TimeoutError:
                log.info("script call exceeded %.0f ms; worker restarted", self.wall_s * 1000)
                return {"ok": False, "kind": "timeout", "error": f"took longer than {self.wall_s * 1000:.0f} ms"}
            except ConnectionError as e:
                log.warning("script worker failed (%s), attempt %d", e, attempt)
                continue
            if isinstance(resp.get("cpu"), int | float) and resp["cpu"] > RECYCLE_CPU_S:
                await worker.close()  # replaced by the next call
            return resp
        return {"ok": False, "kind": "limit", "error": "the script worker died"}


def _failed(kind: str, error: str, blamed: str | None, chain: list[str]) -> TxResult:
    """A transaction without effect; `chain` lists the calls that ran before the failure (for logs only)."""
    return TxResult(ok=False, error=error[:MAX_ERROR], error_kind=kind, chain=list(chain), blamed=blamed)


def _items(result: dict, name: str, limit: int) -> list:
    value = result.get(name)
    if value is None:
        return []
    if not isinstance(value, list):
        raise _Bad("invalid", f"`{name}` must be a list")
    if len(value) > limit:
        raise _Bad("limit", f"more than {limit} {name} in one call")
    return value


def _normalized(value: Any, what: str) -> Any:
    try:
        out = canon.normalize(value)
        canon.canonical(out)  # also rejects strings with lone surrogates
    except (canon.CanonError, UnicodeEncodeError, ValueError) as e:
        raise _Bad("invalid", f"the {what} has no canonical form: {e}") from e
    return out


def _canonical_or_none(value: Any) -> bytes | None:
    try:
        return canon.canonical(value)
    except (canon.CanonError, UnicodeEncodeError, ValueError):
        return None


def _kind_of(tx: TxContext, eid: str | None) -> str | None:
    element = tx.elements.get(eid) if eid is not None else None
    return element.get("kind") if isinstance(element, dict) else None


def _kind_initial(tx: TxContext, eid: str) -> Any:
    kind_id = _kind_of(tx, eid)
    kind = tx.kinds(kind_id) if kind_id else None
    initial = kind.get("initial") if kind else None
    return initial if initial is not None else {}


def _seed(tx: TxContext, c: _Call) -> int:
    """mulberry32 seed of `ctx.random`: sha256 of the plot, element, time, handler and input."""
    material = {"plot": list(tx.plot), "element": c.element, "time": tx.time_ms, "handler": c.handler}
    material["input"] = c.input
    return int.from_bytes(hashlib.sha256(canon.canonical(material)).digest()[:4], "big")
