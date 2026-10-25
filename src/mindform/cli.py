"""`mindform` command line."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import secrets
import signal
import sys
import textwrap

from mindform.budget import Ledger
from mindform.journal import Journal
from mindform.ontology import MindHome, birth
from mindform.paths import runs_dir


def _setup_logging(mind: str | None, verbose: bool) -> None:
    handlers: list[logging.Handler] = []
    if mind:
        d = runs_dir() / mind
        d.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(d / "mind.log")
        fh.setLevel(logging.INFO)
        handlers.append(fh)
    sh = logging.StreamHandler(sys.stderr)
    sh.setLevel(logging.INFO if verbose else logging.WARNING)
    handlers.append(sh)
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def run_graceful(coro_factory) -> None:
    """Run until done, Ctrl-C or SIGTERM; cancellation lets minds stop cleanly (and persist their inbox)."""

    async def main() -> None:
        task = asyncio.create_task(coro_factory())
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, task.cancel)
        with contextlib.suppress(asyncio.CancelledError):
            await task

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())


def cmd_birth(a: argparse.Namespace) -> int:
    home = birth(a.name, prefab=a.prefab, owner=a.owner, force=a.force)
    print(f"born: {a.name} at {home.path}")
    return 0


def cmd_run(a: argparse.Namespace) -> int:
    from mindform.assembly import build_mind
    from mindform.env.user import StdioFrontend

    _setup_logging(a.name, a.verbose)
    home = MindHome.named(a.name)
    if not home.exists():
        print(f"no mind named {a.name!r}; run `mindform birth {a.name}` first", file=sys.stderr)
        return 1
    frontends = [StdioFrontend()] if a.chat else []
    mind = build_mind(home, profile=a.profile, frontends=frontends, heartbeat_seconds=a.heartbeat)
    print(
        f"{mind.config.display_name} is awake (profile {a.profile or mind.config.profile}; "
        f"interactive={mind.router.pick('interactive').name}, background={mind.router.pick('background').name}). "
        "Type to talk; Ctrl-C to stop.",
        flush=True,
    )
    run_graceful(mind.run_forever)
    return 0


def cmd_up(a: argparse.Namespace) -> int:
    from mindform.env.user import StdioFrontend
    from mindform.house import House

    _setup_logging("house", a.verbose)
    homes = []
    for name in a.names:
        home = MindHome.named(name)
        if not home.exists():
            print(f"no mind named {name!r}; run `mindform birth {name}` first", file=sys.stderr)
            return 1
        homes.append(home)
    fronts = {a.chat: [StdioFrontend()]} if a.chat else {}
    house = House(
        homes,
        profile=a.profile,
        relay_port=a.relay_port,
        heartbeat_seconds=a.heartbeat,
        frontends=fronts,
        world_port=None if a.no_world else a.world_port,
        world_host=a.host,
        world_token=None if a.host in ("127.0.0.1", "::1", "localhost") else secrets.token_urlsafe(18),
    )
    print(
        f"starting {', '.join(a.names)} with a relay on port {a.relay_port}"
        + ("" if a.no_world else f"; the studio is at http://{a.host}:{a.world_port}/")
        + (f"?token={house.world_token}" if house.world_token and not a.no_world else "")
        + (f"; you are chatting with {a.chat} here" if a.chat else "")
        + ". Ctrl-C to stop.",
        flush=True,
    )
    run_graceful(house.run_forever)
    return 0


def cmd_prompt_dump(a: argparse.Namespace) -> int:
    calls = Journal(a.name).last_calls(a.back)
    if not calls:
        print("no LLM calls logged yet")
        return 1
    call = calls[0]
    if a.raw:
        print(json.dumps(call.get("request"), ensure_ascii=False, indent=2))
        return 0
    print(
        f"wake {call.get('wake_id')} step {call.get('step')} · {call.get('backend')} · "
        f"usage {call.get('usage')} · hit {call.get('cache_hit_rate')} · ${call.get('cost_usd', 0):.5f}"
    )
    print("=" * 100)
    for s in call.get("segments", []):
        mark = f"   ‖ cache breakpoint ({s['cache_ttl']})" if s.get("cache_ttl") else ""
        print(f"--- [{s['tier']}] {s['key']} ({len(s['content'])} chars){mark}")
        print(s["content"] if a.full else textwrap.shorten(s["content"].replace("\n", " ⏎ "), 400))
    print("=" * 100)
    req = call.get("request") or {}
    tools = req.get("tools") or []
    print(f"tools ({len(tools)}):")
    for t in tools:
        print(f"  - {t.get('name')}: {textwrap.shorten(t.get('description', ''), 100)}")
    if not tools:
        print("  " + ", ".join(call.get("tools", [])))
    return 0


def cmd_cost(a: argparse.Namespace) -> int:
    led = Ledger()
    total = led.total()
    print(f"total real spend: ${total:.4f} of ${led.cap:.2f} cap")
    summary = led.summary()
    summary["by_tag"] = {k: v for k, v in summary["by_tag"].items() if not k.startswith("w-")}  # skip wake ids
    for k, v in summary.items():
        if v:
            print(f"{k}:")
            for name, c in sorted(v.items(), key=lambda kv: -kv[1]):
                print(f"  {name:40s} ${c:.4f}")
    return 0


def cmd_episodes(a: argparse.Namespace) -> int:
    from mindform.clock import Clock
    from mindform.history import History
    from mindform.organizer import render_episode

    home = MindHome.named(a.name)
    clock = Clock()
    for ep in History(home.history_dir).recent(a.n):
        print(render_episode(ep, clock))
        print(f"    [{ep['route']} · {ep['model']} · steps {ep['steps']} · ${ep['cost_usd']:.5f}]")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="mindform")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("birth", help="create a mind from a prefab")
    b.add_argument("name")
    b.add_argument("--prefab")
    b.add_argument("--owner", default="Yingte")
    b.add_argument("--force", action="store_true")
    b.set_defaults(fn=cmd_birth)

    r = sub.add_parser("run", help="run a mind")
    r.add_argument("name")
    r.add_argument("--profile", help="llm profile from mind.toml (test, dev, demo, accept)")
    r.add_argument("--no-chat", dest="chat", action="store_false", help="no terminal chat frontend")
    r.add_argument("--heartbeat", type=float, help="override heartbeat seconds")
    r.add_argument("-v", "--verbose", action="store_true")
    r.set_defaults(fn=cmd_run)

    u = sub.add_parser("up", help="run up to 3 minds and the local relay in one process")
    u.add_argument("names", nargs="+")
    u.add_argument("--chat", help="attach the terminal chat to this mind")
    u.add_argument("--profile", help="llm profile (test, dev, demo, accept)")
    u.add_argument("--relay-port", type=int, default=8771)
    u.add_argument("--heartbeat", type=float, help="override heartbeat seconds")
    u.add_argument("--world-port", type=int, default=8770, help="port of the 3D studio web view")
    u.add_argument("--host", default="127.0.0.1", help="bind address of the web view (default: localhost only)")
    u.add_argument("--no-world", action="store_true", help="run without the shared 3D studio")
    u.add_argument("-v", "--verbose", action="store_true")
    u.set_defaults(fn=cmd_up)

    d = sub.add_parser("prompt-dump", help="show the full context of a recent LLM call")
    d.add_argument("name")
    d.add_argument("--back", type=int, default=1, help="1 = last call, 2 = the one before, ...")
    d.add_argument("--full", action="store_true", help="print segments in full")
    d.add_argument("--raw", action="store_true", help="print the exact wire request JSON")
    d.set_defaults(fn=cmd_prompt_dump)

    c = sub.add_parser("cost", help="show real API spend")
    c.set_defaults(fn=cmd_cost)

    e = sub.add_parser("episodes", help="show recent wakes of a mind")
    e.add_argument("name")
    e.add_argument("-n", type=int, default=10)
    e.set_defaults(fn=cmd_episodes)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
