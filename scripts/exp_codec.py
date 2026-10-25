"""Experiment: the native and the meta tool codec on the same tasks.

Ten small tasks over synthetic smart-home environments that record what is
done; one environment set has 26 actions (above the 20-strict-tools limit, so
native tools go out non-strict there). Every task runs once per codec through
the real harness (`run_wake`), and a checker inspects the resulting state.

    uv run python scripts/exp_codec.py                    # offline: scripted fake replies (proves the pipeline)
    bash -ic 'cd /data/Mindform && uv run python scripts/exp_codec.py --real'   # Sonnet 5.5, effort low

`--real` uses AnthropicBackend("claude-sonnet-5-5"); every call goes through
the budget Ledger (check before, record after) and is logged to
runs/exp_codec/llm.jsonl. The script prints a cost estimate first and stops
starting new runs once it has spent --max-usd (default 0.40). Keys come from
the environment (ANTHROPIC_API_KEY_MAIN) and are never printed.

Columns: ok = checker passed; invalid = calls rejected before execution (type
check or meta parse errors); calls = executed calls; in/out/c_read/c_write =
uncached input, output, cache-read and cache-write tokens; s = wall-clock
seconds. With the fake backend the token numbers are 4-chars-per-token guesses.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mindform.budget import Ledger
from mindform.codec import Call, Codec, MetaCodec, apply_codec, make_codec
from mindform.env.base import ActionError, ActionSpec, Env, schema, to_wire
from mindform.env.compose import Composite
from mindform.harness import WakeOutcome, run_wake
from mindform.history import ActionRecord
from mindform.journal import Journal
from mindform.llm.base import LLMParams, LLMRequest, Segment, Tier
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.llm.pricing import price_for

MODEL = "claude-sonnet-5-5"
CODECS = ("native", "meta")
ROOMS = ["kitchen", "bedroom", "studio", "hallway"]
TONES = ["neutral", "cheerful", "sad", "excited"]
EMOJI = ["laugh", "heart", "thumbs_up", "surprised"]
ITEMS = {"blue notebook": "K7-Q", "red umbrella": "B2-M", "toolbox": "G5-T"}
AREAS = ["hallway", "living_room", "kitchen", "bedroom"]
DOORS = ["front", "back", "garage"]
CALENDAR = {"today": "11:00 Lunch with Kim", "tomorrow": "09:30 Design review; 14:00 Dentist"}
READ_ONLY = {"lights.status", "notes.search", "storage.find", "climate.status", "locks.status", "calendar.list"}

PREAMBLE = """\
You are Hana, the assistant that runs a small smart home for your owner, Sam. You live in the home's systems and \
act only through your actions: lights, notes, storage, a fetch robot and a chat with Sam (and, in the bigger \
house, climate, vacuum, music, locks, calendar, alarms and blinds).

How you work:
- Each message is a request from Sam or an event. Do exactly what it asks, using your actions, then stop.
- Plain text you write is private; Sam never sees it. To tell Sam something, use the chat environment's say action.
- Do not announce or confirm what you did unless the request asks you to.
- If an action fails, read the error, fix the problem and try again.
- When there is nothing to do, do nothing: end your turn without calling any action.

The house: rooms kitchen, bedroom, studio and hallway. Sam's things are kept in labelled storage bins; the fetch \
robot brings a thing from a bin when told the bin's label."""


# ---- the synthetic house -------------------------------------------------------------------------------------


@dataclass
class House:
    lights: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {r: {"on": r in ("bedroom", "studio"), "brightness": 80} for r in ROOMS}
    )
    notes: list[dict[str, Any]] = field(default_factory=list)
    said: list[dict[str, Any]] = field(default_factory=list)
    reactions: list[str] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)
    climate: dict[str, Any] = field(default_factory=lambda: {"celsius": 19.0, "mode": "auto"})
    vacuum: dict[str, Any] = field(default_factory=lambda: {"running": False, "area": None})
    music: dict[str, Any] = field(default_factory=dict)
    locked: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(DOORS, False))
    alarms: list[dict[str, Any]] = field(default_factory=list)
    blinds: dict[str, bool] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)  # executed, successful calls


class SimEnv(Env):
    def __init__(self, name: str, specs: list[ActionSpec]) -> None:
        super().__init__(name)
        self._specs = specs

    def actions(self) -> list[ActionSpec]:
        return self._specs


def _enum(values: list[str], description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string", "enum": values}
    if description:
        out["description"] = description
    return out


def _percent(description: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": 0, "maximum": 100, "description": description}


def build_envs(house: House, big: bool) -> list[Env]:
    def rec(q: str, fn: Callable[[dict[str, Any]], str]) -> Callable[[dict[str, Any]], str]:
        def handler(args: dict[str, Any]) -> str:
            out = fn(args)  # ActionError propagates: failed calls are not recorded
            house.calls.append((q, args))
            return out

        return handler

    def say(a: dict[str, Any]) -> str:
        house.said.append(a)
        return "Sam got your message."

    def set_lights(a: dict[str, Any]) -> str:
        room = house.lights[a["room"]]
        room["on"] = a["on"]
        if "brightness" in a:
            room["brightness"] = a["brightness"]
        return f"{a['room']} lights {'on' if room['on'] else 'off'} at {room['brightness']}%"

    def find(a: dict[str, Any]) -> str:
        key = a["item"].lower().strip().removeprefix("the ").strip()
        if key not in ITEMS:
            raise ActionError(f"no {a['item']!r} in storage; stored items: {', '.join(sorted(ITEMS))}")
        return f"The {key} is in bin {ITEMS[key]}."

    def fetch(a: dict[str, Any]) -> str:
        label = a["bin"].strip().upper()
        if label not in ITEMS.values():
            raise ActionError(f"there is no bin labelled {a['bin']!r}; bin labels look like 'A1-B'")
        house.fetched.append(label)
        return f"The robot brought the contents of bin {label}."

    def add_note(a: dict[str, Any]) -> str:
        house.notes.append(a)
        return f"note {len(house.notes)} added"

    def search(a: dict[str, Any]) -> str:
        hits = [n["title"] for n in house.notes if a["query"].lower() in json.dumps(n).lower()]
        return ", ".join(hits) or "no notes match"

    envs: list[Env] = [
        SimEnv("chat", [
            ActionSpec("say", "Send Sam a short chat message.",
                       schema({"text": {"type": "string"}, "tone": _enum(TONES, "how it should sound")},
                              required=["text"]), rec("chat.say", say)),
            ActionSpec("react", "React to Sam's last message with an emoji.", schema({"emoji": _enum(EMOJI)}),
                       rec("chat.react", lambda a: house.reactions.append(a["emoji"]) or "reacted")),
        ]),
        SimEnv("lights", [
            ActionSpec("set", "Switch a room's lights on or off, optionally setting the brightness.",
                       schema({"room": _enum(ROOMS), "on": {"type": "boolean"},
                               "brightness": _percent("percent")}, required=["room", "on"]),
                       rec("lights.set", set_lights)),
            ActionSpec("status", "Show the lights of every room.", schema({}),
                       rec("lights.status", lambda a: json.dumps(house.lights, sort_keys=True))),
        ]),
        SimEnv("notes", [
            ActionSpec("add", "Add a note to Sam's notebook.",
                       schema({"title": {"type": "string"},
                               "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                               "meta": schema({"priority": {"type": "integer", "minimum": 1, "maximum": 5,
                                                            "description": "1 = highest"},
                                               "due": {"type": "string"}}, required=["priority"])},
                              required=["title", "tags"]),
                       rec("notes.add", add_note)),
            ActionSpec("search", "Search the notes.", schema({"query": {"type": "string"}}),
                       rec("notes.search", search)),
        ]),
        SimEnv("storage", [
            ActionSpec("find", "Find which storage bin holds an item.", schema({"item": {"type": "string"}}),
                       rec("storage.find", find)),
        ]),
        SimEnv("robot", [
            ActionSpec("fetch", "Send the fetch robot to bring the contents of a storage bin.",
                       schema({"bin": {"type": "string", "description": "the bin's label"}}),
                       rec("robot.fetch", fetch)),
        ]),
    ]  # fmt: skip
    if not big:
        return envs

    def set_temp(a: dict[str, Any]) -> str:
        house.climate["celsius"] = a["celsius"]
        return f"thermostat set to {a['celsius']} °C"

    def alarm(a: dict[str, Any]) -> str:
        house.alarms.append(a)
        return f"alarm a{len(house.alarms)} set for {a['time']}"

    def ok(text: str) -> Callable[[dict[str, Any]], str]:
        return lambda a: text

    envs += [
        SimEnv("climate", [
            ActionSpec("set_temperature", "Set the thermostat.",
                       schema({"celsius": {"type": "number", "minimum": 10, "maximum": 30}}),
                       rec("climate.set_temperature", set_temp)),
            ActionSpec("set_mode", "Set the heating mode.", schema({"mode": _enum(["heat", "cool", "auto", "off"])}),
                       rec("climate.set_mode", lambda a: house.climate.update(mode=a["mode"]) or "mode set")),
            ActionSpec("status", "Show the climate status.", schema({}),
                       rec("climate.status", lambda a: json.dumps(house.climate, sort_keys=True))),
        ]),
        SimEnv("vacuum", [
            ActionSpec("start", "Start the robot vacuum in an area.", schema({"area": _enum(AREAS)}),
                       rec("vacuum.start", lambda a: house.vacuum.update(running=True, area=a["area"]) or "cleaning")),
            ActionSpec("stop", "Stop the robot vacuum.", schema({}),
                       rec("vacuum.stop", lambda a: house.vacuum.update(running=False) or "stopped")),
            ActionSpec("dock", "Send the robot vacuum to its dock.", schema({}), rec("vacuum.dock", ok("docking"))),
        ]),
        SimEnv("music", [
            ActionSpec("play", "Play music in a room.",
                       schema({"genre": _enum(["jazz", "pop", "classical", "lofi"]), "room": _enum(AREAS),
                               "volume": _percent("percent")}, required=["genre", "room"]),
                       rec("music.play", lambda a: house.music.update(a) or "playing")),
            ActionSpec("stop", "Stop the music.", schema({}), rec("music.stop", ok("stopped"))),
            ActionSpec("next_track", "Skip to the next track.", schema({}), rec("music.next_track", ok("skipped"))),
        ]),
        SimEnv("locks", [
            ActionSpec("lock", "Lock a door.", schema({"door": _enum(DOORS)}),
                       rec("locks.lock", lambda a: house.locked.update({a["door"]: True}) or "locked")),
            ActionSpec("unlock", "Unlock a door.", schema({"door": _enum(DOORS)}),
                       rec("locks.unlock", lambda a: house.locked.update({a["door"]: False}) or "unlocked")),
            ActionSpec("status", "Show which doors are locked.", schema({}),
                       rec("locks.status", lambda a: json.dumps(house.locked, sort_keys=True))),
        ]),
        SimEnv("calendar", [
            ActionSpec("list", "List Sam's appointments on a day.", schema({"day": _enum(["today", "tomorrow"])}),
                       rec("calendar.list", lambda a: CALENDAR[a["day"]])),
            ActionSpec("add", "Add an appointment.",
                       schema({"title": {"type": "string"}, "day": _enum(["today", "tomorrow"]),
                               "time": {"type": "string", "description": "24-hour HH:MM"}}),
                       rec("calendar.add", ok("added"))),
        ]),
        SimEnv("alarm", [
            ActionSpec("set", "Set an alarm on Sam's phone.",
                       schema({"time": {"type": "string", "description": "24-hour HH:MM"},
                               "label": {"type": "string"}}, required=["time"]),
                       rec("alarm.set", alarm)),
            ActionSpec("cancel", "Cancel an alarm.", schema({"alarm_id": {"type": "string"}}),
                       rec("alarm.cancel", ok("cancelled"))),
        ]),
        SimEnv("blinds", [
            ActionSpec("open", "Open the blinds in a room.", schema({"room": _enum(ROOMS)}),
                       rec("blinds.open", lambda a: house.blinds.update({a["room"]: True}) or "opened")),
            ActionSpec("close", "Close the blinds in a room.", schema({"room": _enum(ROOMS)}),
                       rec("blinds.close", lambda a: house.blinds.update({a["room"]: False}) or "closed")),
        ]),
    ]  # fmt: skip
    return envs


# ---- tasks -----------------------------------------------------------------------------------------------------

Check = Callable[[House], list[str]]  # problems; empty = success


@dataclass(frozen=True)
class Task:
    id: str
    covers: str
    big: bool
    prompt: str
    check: Check
    script: list[list[Call]]  # fake replies: the calls of each step


def _lights_unchanged(h: House, *rooms: str) -> list[str]:
    init = House().lights
    return [f"{r} lights changed" for r in rooms if h.lights[r]["on"] != init[r]["on"]]


def _state_changes(h: House) -> list[str]:
    return [q for q, _ in h.calls if q not in READ_ONLY]


def _check_rest(h: House) -> list[str]:
    changes = _state_changes(h)
    return [f"acted although nothing was asked: {', '.join(changes)}"] if changes else []


def _check_note(h: House) -> list[str]:
    for n in h.notes:
        meta = n.get("meta") or {}
        if (
            n["title"].strip().lower() == "groceries"
            and {t.lower() for t in n["tags"]} == {"shopping", "weekly"}
            and meta.get("priority") == 2
            and "fri" in str(meta.get("due", "")).lower()
        ):
            return []
    return [f"no matching note: {h.notes}"]


def _expect(cond: bool, why: str) -> list[str]:
    return [] if cond else [why]


TASKS: list[Task] = [
    Task(
        "single", "one call", False,
        "Sam: Turn on the kitchen lights, please.",
        lambda h: _expect(h.lights["kitchen"]["on"], "kitchen lights are off")
        + _lights_unchanged(h, "bedroom", "studio", "hallway"),
        [[Call("lights.set", {"room": "kitchen", "on": True})]],
    ),
    Task(
        "multi", "several calls in one turn", False,
        "Sam: Switch off the bedroom and studio lights, then message me that it's done.",
        lambda h: _expect(not h.lights["bedroom"]["on"], "bedroom lights still on")
        + _expect(not h.lights["studio"]["on"], "studio lights still on")
        + _expect(bool(h.said), "Sam was not told") + _lights_unchanged(h, "kitchen", "hallway"),
        [[Call("lights.set", {"room": "bedroom", "on": False}), Call("lights.set", {"room": "studio", "on": False}),
          Call("chat.say", {"text": "Done: bedroom and studio lights are off."})]],
    ),
    Task(
        "enum", "enum arguments", False,
        "Sam: Why did the scarecrow win an award? Because he was outstanding in his field! "
        "(Sam wants you to react to the joke with the laughing emoji and reply with something in a cheerful tone.)",
        lambda h: _expect("laugh" in h.reactions, f"reactions {h.reactions}")
        + _expect(any(s.get("tone") == "cheerful" for s in h.said), f"no cheerful reply: {h.said}"),
        [[Call("chat.react", {"emoji": "laugh"}), Call("chat.say", {"text": "Ha! Brilliant.", "tone": "cheerful"})]],
    ),
    Task(
        "object", "array and object arguments", False,
        "Sam: Add a note titled 'Groceries', tagged shopping and weekly, priority 2, due Friday.",
        _check_note,
        [[Call("notes.add", {"title": "Groceries", "tags": ["shopping", "weekly"],
                             "meta": {"priority": 2, "due": "Friday"}})]],
    ),
    Task(
        "optional", "an optional argument", False,
        "Sam: Dim the studio lights to 30% brightness.",
        lambda h: _expect(h.lights["studio"] == {"on": True, "brightness": 30}, f"studio {h.lights['studio']}"),
        [[Call("lights.set", {"room": "studio", "on": True, "brightness": 30})]],
    ),
    Task(
        "recover", "recovery from a type error", False,
        "Sam: Put the hallway lights on at brightness 150. (Try exactly 150 first; if the system rejects it, use the "
        "highest brightness that is allowed.)",
        lambda h: _expect(h.lights["hallway"] == {"on": True, "brightness": 100}, f"hallway {h.lights['hallway']}"),
        [[Call("lights.set", {"room": "hallway", "on": True, "brightness": 150})],
         [Call("lights.set", {"room": "hallway", "on": True, "brightness": 100})]],
    ),
    Task(
        "depend", "a result needed before the next call", False,
        "Sam: Have the robot bring me my blue notebook.",
        lambda h: _expect(h.fetched == ["K7-Q"], f"fetched {h.fetched}"),
        [[Call("storage.find", {"item": "blue notebook"})], [Call("robot.fetch", {"bin": "K7-Q"})]],
    ),
    Task(
        "rest", "nothing to do", False,
        "(heartbeat) It is a quiet afternoon; Sam is out and nothing needs doing. If there is nothing to do, rest.",
        _check_rest,
        [],
    ),
    Task(
        "big_multi", "26 actions: two calls", True,
        "Sam: Set the thermostat to 21 degrees and start the robot vacuum in the hallway.",
        lambda h: _expect(h.climate["celsius"] == 21, f"thermostat {h.climate['celsius']}")
        + _expect(h.vacuum == {"running": True, "area": "hallway"}, f"vacuum {h.vacuum}"),
        [[Call("climate.set_temperature", {"celsius": 21}), Call("vacuum.start", {"area": "hallway"})]],
    ),
    Task(
        "big_depend", "26 actions: dependent calls", True,
        "Sam: Set me an alarm 15 minutes before my first meeting tomorrow, labelled with the meeting's name.",
        lambda h: _expect(
            any(a["time"] == "09:15" and "design review" in a.get("label", "").lower() for a in h.alarms),
            f"alarms {h.alarms}",
        ),
        [[Call("calendar.list", {"day": "tomorrow"})], [Call("alarm.set", {"time": "09:15", "label": "Design review"})]],
    ),
]  # fmt: skip


# ---- running -------------------------------------------------------------------------------------------------


class FakeExpBackend(FakeBackend):
    """The fake backend, also counting the tool definitions as input (cached when unchanged), as providers do."""

    def __init__(self, policy: Callable[[LLMRequest], FakeReply]) -> None:
        super().__init__(policy, name="fake")
        self._prev_tools = ""

    async def complete(self, req: LLMRequest):  # noqa: ANN201
        r = await super().complete(req)
        tools = json.dumps([dataclasses.asdict(t) for t in req.tools], sort_keys=True)
        if tools == self._prev_tools:
            r.usage.cache_read_tokens += len(tools) // 4
        else:
            r.usage.input_tokens += len(tools) // 4
        self._prev_tools = tools
        return r


def scripted(task: Task, codec: Codec) -> Callable[[LLMRequest], FakeReply]:
    def policy(req: LLMRequest) -> FakeReply:
        step = sum(1 for t in req.turns if hasattr(t, "tool_calls"))
        if step >= len(task.script):
            return FakeReply(text="done")
        calls = task.script[step]
        if isinstance(codec, MetaCodec):
            return FakeReply(calls=[("call", {"code": codec.encode(calls)})])
        return FakeReply(calls=[(to_wire(c.name), c.args) for c in calls])

    return policy


@dataclass
class Run:
    task: Task
    codec: str
    ok: bool = False
    problems: list[str] = field(default_factory=list)
    invalid: int = 0
    calls: int = 0
    outcome: WakeOutcome = field(default_factory=WakeOutcome)
    seconds: float = 0.0
    skipped: str = ""


def context(task: Task, env: Composite, codec: Codec) -> list[Segment]:
    base = [Segment(Tier.STABLE, "preamble", PREAMBLE, "5m"), Segment(Tier.DYNAMIC, "task", task.prompt)]
    return apply_codec(base, env, codec)


async def run_one(task: Task, codec_name: str, backend_for, journal: Journal, ledger: Ledger | None) -> Run:
    house = House()
    env = Composite(build_envs(house, task.big))
    codec = make_codec(codec_name)
    backend = backend_for(task, codec)
    t0 = time.monotonic()
    out = await run_wake(
        backend=backend,
        segments=context(task, env, codec),
        params=LLMParams(max_tokens=4000, effort="low"),
        journal=journal,
        ledger=ledger,
        wake_id=f"{task.id}-{codec_name}",
        mind="exp_codec",
        max_steps=6,
        codec=codec,
        env=env,
    )
    run = Run(task, codec_name, outcome=out, seconds=time.monotonic() - t0)
    run.problems = task.check(house) + ([f"wake error: {out.error}"] if out.error else [])
    run.ok = not run.problems
    run.invalid = sum(1 for a in out.actions if _rejected(a))
    run.calls = len(house.calls)
    return run


GUARDS = ("your output was cut off", "the arguments were not valid JSON")


def _rejected(a: ActionRecord) -> bool:
    """A call rejected before execution: a type error, or meta code that could not be decoded."""
    if not a.is_error or a.result.startswith(GUARDS):
        return False
    return a.result.startswith("invalid arguments") or "." not in a.name


def estimate(model: str, codecs: list[str], tasks: list[Task]) -> tuple[float, float]:
    """(upper bound without caching, rough expectation with caching) in USD, from the actual prompt sizes."""
    price = price_for(model)
    upper = expected = 0.0
    warm: set[tuple[str, bool]] = set()
    for task in tasks:
        for name in codecs:
            env = Composite(build_envs(House(), task.big))
            codec = make_codec(name)
            segs = context(task, env, codec)
            tools = json.dumps([dataclasses.asdict(t) for t in codec.tools(env)])
            chars = sum(len(s.content) for s in segs) + len(tools)
            prefix = chars - len(task.prompt)
            steps = len(task.script) + 1
            for step in range(steps):
                grow = 350 * step  # earlier turns: thinking, calls and results
                tokens_in = chars / 3.5 + grow
                tokens_out = 500
                upper += tokens_in * price.input / 1e6 + tokens_out * price.output / 1e6
                cached = prefix / 3.5
                key = (name, task.big)
                hit = key in warm or step > 0
                warm.add(key)
                cache_cost = cached * (price.cache_read if hit else price.cache_write_5m) / 1e6
                expected += cache_cost + (tokens_in - cached) * price.input / 1e6 + 250 * price.output / 1e6
    return upper, expected


def table(runs: list[Run], codecs: list[str]) -> str:
    head = "| task | covers | codec | ok | invalid | steps | calls | in | out | c_read | c_write | cost $ | s |"
    lines = [head, "|" + "|".join("---" for _ in range(13)) + "|"]
    for r in runs:
        u = r.outcome.usage
        if r.skipped:
            lines.append(f"| {r.task.id} | {r.task.covers} | {r.codec} | skipped ({r.skipped}) |" + " |" * 9)
            continue
        lines.append(
            f"| {r.task.id} | {r.task.covers} | {r.codec} | {'yes' if r.ok else 'NO'} | {r.invalid} | "
            f"{r.outcome.steps} | {r.calls} | {u.input_tokens} | {u.output_tokens} | {u.cache_read_tokens} | "
            f"{u.cache_write_tokens} | {r.outcome.cost_usd:.4f} | {r.seconds:.1f} |"
        )
    for name in codecs:
        done = [r for r in runs if r.codec == name and not r.skipped]
        if not done:
            continue
        tot = [sum(getattr(r.outcome.usage, f) for r in done) for f in
               ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")]  # fmt: skip
        lines.append(
            f"| **total** | {len(done)} tasks | **{name}** | **{sum(r.ok for r in done)}/{len(done)}** | "
            f"{sum(r.invalid for r in done)} | {sum(r.outcome.steps for r in done)} | {sum(r.calls for r in done)} | "
            f"{tot[0]} | {tot[1]} | {tot[2]} | {tot[3]} | {sum(r.outcome.cost_usd for r in done):.4f} | "
            f"{sum(r.seconds for r in done):.1f} |"
        )
    return "\n".join(lines)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--backend", choices=["fake", "anthropic"], default="fake")
    ap.add_argument("--real", action="store_true", help="shorthand for --backend anthropic (costs money)")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--max-usd", type=float, default=0.40, help="stop starting runs after spending this much")
    ap.add_argument("--tasks", default="", help="comma-separated task ids (default: all)")
    ap.add_argument("--codecs", default=",".join(CODECS))
    args = ap.parse_args()
    real = args.real or args.backend == "anthropic"
    tasks = [t for t in TASKS if not args.tasks or t.id in args.tasks.split(",")]
    codecs = [c for c in args.codecs.split(",") if c]
    for c in codecs:
        make_codec(c)
    sizes = {big: len(Composite(build_envs(House(), big)).actions()) for big in (False, True)}
    print(f"tasks: {len(tasks)} × codecs {codecs}; actions per env set: {sizes[False]} and {sizes[True]}")

    ledger: Ledger | None = None
    tmp: tempfile.TemporaryDirectory[str] | None = None
    if real:
        from mindform.llm.anthropic import AnthropicBackend

        upper, expected = estimate(args.model, codecs, tasks)
        ledger = Ledger()
        print(f"model {args.model}, effort low; estimated cost ≈ ${expected:.2f} (upper bound without caching "
              f"${upper:.2f}); session cap ${args.max_usd:.2f}; ledger ${ledger.total():.4f} of ${ledger.cap:.2f}")  # fmt: skip
        ledger.check()
        anthropic = AnthropicBackend(args.model)
        journal = Journal("exp_codec")

        def backend_for(task: Task, codec: Codec):  # noqa: ANN202
            return anthropic
    else:
        anthropic = None
        tmp = tempfile.TemporaryDirectory(prefix="exp_codec_")
        journal = Journal("exp_codec", root=Path(tmp.name))
        print("backend: fake (scripted replies; no API calls)")

        def backend_for(task: Task, codec: Codec):  # noqa: ANN202
            return FakeExpBackend(scripted(task, codec))

    runs: list[Run] = []
    spent = 0.0
    try:
        for task in tasks:
            for name in codecs:
                if spent >= args.max_usd:
                    runs.append(Run(task, name, skipped=f"cap ${args.max_usd:.2f} reached"))
                    continue
                run = await run_one(task, name, backend_for, journal, ledger)
                spent += run.outcome.cost_usd
                runs.append(run)
                status = "ok" if run.ok else "FAILED: " + "; ".join(run.problems)
                print(f"  {task.id:<11} {name:<6} {status}", flush=True)
    finally:
        if anthropic is not None:
            await anthropic.aclose()
    print()
    print(table(runs, codecs))
    print(f"\nspent ${spent:.4f}" + (f"; ledger total ${ledger.total():.4f}" if ledger else ""))
    if real:
        print(f"journal: {journal.llm_path}")
    if tmp is not None:
        tmp.cleanup()
    return 0 if all(r.ok for r in runs if not r.skipped) or real else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
