"""`mindform` command line."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import secrets
import signal
import sys
import textwrap
import time
from pathlib import Path

from mindform.budget import Ledger
from mindform.journal import Journal
from mindform.ontology import MindHome, birth
from mindform.paths import runs_dir, var_dir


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
    from mindform.env.user import StdioFrontend
    from mindform.house_catalog import build_mind

    _setup_logging(a.name, a.verbose)
    home = MindHome.named(a.name)
    if not home.exists():
        print(f"no mind named {a.name!r}; run `mindform birth {a.name}` first", file=sys.stderr)
        return 1
    frontends = [StdioFrontend()] if a.chat else []
    mind = build_mind(home, profile=a.profile, frontends=frontends, heartbeat_seconds=a.heartbeat)
    print(
        f"{mind.config.display_name} is awake (profile {a.profile or mind.config.profile}; "
        f"interactive={mind.router.pick('interactive').label}, background={mind.router.pick('background').label}). "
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
    allowed = [h.strip().lower().rstrip(".") for h in (a.allow_host or []) if h.strip()]
    if a.tailscale:
        name = tailnet_name()
        if name is None:
            print("--tailscale: could not read this machine's tailnet name (`tailscale status`)", file=sys.stderr)
            return 1
        allowed.append(name)
    local = a.host in ("127.0.0.1", "::1", "localhost")
    token = None if local and not allowed else world_token()
    house = House(
        homes,
        profile=a.profile,
        relay_port=a.relay_port,
        heartbeat_seconds=a.heartbeat,
        frontends=fronts,
        world_port=None if a.no_world else a.world_port,
        world_host=a.host,
        world_token=token,
        world_allowed_hosts=tuple(allowed),
        registry_port=a.registry_port,
        plot_port=a.plot_port,
        xirang_public=a.xirang_public,
    )
    where = ""
    if not a.no_world:
        where = f"; the owner's window is at http://{a.host}:{a.world_port}/" + ("" if local else f"?token={token}")
        for name in allowed:
            where += f"; via your proxy: https://{name}/?token={token}"
        bind = a.host if a.xirang_public else "127.0.0.1"
        bind = f"[{bind}]" if ":" in bind else bind
        where += (f"; Xirang: registry ws://{bind}:{a.registry_port}/registry, "
                  f"plots ws://{bind}:{a.plot_port}/xirang")  # fmt: skip
    print(
        f"starting {', '.join(a.names)} with a relay on port {a.relay_port}{where}"
        + (f"; you are chatting with {a.chat} here" if a.chat else "")
        + ". Ctrl-C to stop.",
        flush=True,
    )
    run_graceful(house.run_forever)
    return 0


def world_token() -> str:
    """The web view's access token, kept in var/ so links saved on a phone keep working across restarts."""
    path = var_dir() / "world_token"
    try:
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= 16:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(18)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token


def tailnet_name() -> str | None:
    """This machine's MagicDNS name on the tailnet (e.g. 'host.tailnet.ts.net'), or None."""
    import subprocess

    try:
        out = subprocess.run(["tailscale", "status", "--self", "--json"], capture_output=True, text=True, timeout=10)
        name = json.loads(out.stdout).get("Self", {}).get("DNSName", "")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return name.rstrip(".").lower() or None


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


def _read_log(path) -> list[dict]:
    """The registry log's entries (an incomplete last line, a crash in the middle of a write, is left out)."""
    entries = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for n, line in enumerate(lines, 1):
        try:
            entries.append(json.loads(line))
        except ValueError:
            if n < len(lines):
                raise SystemExit(f"{path}:{n}: the log is damaged") from None
    return entries


def _key_names(genesis) -> dict[str, str]:
    """Names of the keys a local house knows: the owner (steward), the prober, the minds."""
    from mindform.identity import directory_from_minds
    from mindform.paths import minds_dir

    names = {key: name for name, key in directory_from_minds(minds_dir()).items()}
    names[genesis.steward] = "owner (steward)"
    names[genesis.prober] = "prober"
    return names


def cmd_xirang(a: argparse.Namespace) -> int:
    """Read-only views of the local Xirang deployment (var/xirang): the plots, or the registry log."""
    from datetime import datetime

    from mindform.keys import fingerprint
    from xirang.geometry import plot_key
    from xirang.registry import Genesis, RegistryState

    root = var_dir() / "xirang"
    try:
        genesis = Genesis.parse(json.loads((root / "genesis.json").read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        print(f"no Xirang deployment in {root} ({e}); `mindform up` creates one", file=sys.stderr)
        return 1
    entries = _read_log(root / "registry" / "log.jsonl")
    names = _key_names(genesis)

    def who(key) -> str:
        return names.get(key) or fingerprint(key)[:8] if isinstance(key, str) else "-"

    def when(t: int) -> str:
        return datetime.fromtimestamp(t).isoformat(sep=" ", timespec="seconds")

    if a.xcmd == "log":
        for e in entries[-a.n :] if a.n > 0 else []:
            r = e["record"]
            what = []
            for f in ("plot", "endpoint", "to", "agent", "doc", "version", "target", "reason", "snapshot"):
                if f in r and r[f] is not None:
                    v = r[f]
                    v = plot_key(v) if f == "plot" else who(v) if f in ("to", "agent") else v
                    what.append(f"{f}={json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v}")
            print(f"{e['height']:>6}  {when(e['time'])}  {r['type']:<9}  {who(r['signer']):<16}  {' '.join(what)}")
        print(f"world {genesis.world} · height {len(entries)}")
        return 0
    try:
        state = RegistryState.replay(genesis, entries)
    except ValueError as e:
        print(f"the registry log does not replay: {e}", file=sys.stderr)
        return 1
    now = int(time.time())
    print(f"world {genesis.world} · height {state.height} · genesis {when(genesis.time)}")
    print(f"{'plot':<10}  {'status':<11}  {'holder':<16}  endpoint / notes")
    for plot in sorted(state.plots, key=lambda p: (p[1], p[0])):
        view = state.view(plot, now) or {}
        notes = [view.get("endpoint") or ""]
        if view.get("offer"):
            notes.append(f"offered to {who(view['offer']['to'])} until {when(view['offer']['until'])}")
        if view.get("grace_until"):
            notes.append(f"grace until {when(view['grace_until'])}")
        if view.get("suspended"):
            notes.append(f"suspended ({view['suspended']})")
        print(f"{plot_key(plot):<10}  {view.get('status', '?'):<11}  {who(view.get('holder')):<16}  "
              f"{'  '.join(n for n in notes if n)}")  # fmt: skip
    return 0


def cmd_design(a: argparse.Namespace) -> int:
    """A mind's definition (R2): the stored version in effect or `--version N`, the operator's design, the history.
    Read-only: the mind changes its design through its design environment."""
    from mindform.definition.store import DefinitionStore

    home = MindHome.named(a.name)
    if not home.exists():
        print(f"no mind named {a.name!r}; run `mindform birth {a.name}` first", file=sys.stderr)
        return 1
    from mindform.catalog import functor_of
    from mindform.config import MindConfig

    config = MindConfig.load(home.config_path)
    store = DefinitionStore(home.ontology.root, functor_of=lambda n: functor_of(config, n)[0], read_only=True)
    n = a.version if a.version is not None else store.current()
    try:
        source = store.source(n)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    meta = store.meta(n)
    print(f"# {a.name}: design v{n}" + (f" — {meta.get('reason')}" if meta.get("reason") else ""))
    print(source)
    versions = store.versions()
    if versions:
        print("\n# history")
        for v in versions:
            mark = " (current)" if v == store.current() else ""
            print(f"v{v}{mark}: {store.meta(v).get('reason', '')}")
    return 0


def cmd_modules(a: argparse.Namespace) -> int:
    """The composition report (schema 2, [S-8][S-14]) of minds that are not running: built from their configs and
    stored designs over the house's catalog (builtins + `var/modules`). No names: every mind under var/minds."""
    from mindform.paths import minds_dir
    from mindform.report import plan_minds, render_text, to_json, xirang_standin

    names = a.names or (
        sorted(p.name for p in minds_dir().iterdir() if MindHome(p).exists()) if minds_dir().is_dir() else []
    )
    if not names:
        print("no minds under var/minds; run `mindform birth <name>` first", file=sys.stderr)
        return 1
    homes = []
    for name in names:
        home = MindHome.named(name)
        if not home.exists():
            print(f"no mind named {name!r}; run `mindform birth {name}` first", file=sys.stderr)
            return 1
        homes.append(home)
    logs = [logging.getLogger(n) for n in ("mindform", "xirang")]
    levels = [log.level for log in logs]
    for log in logs:
        log.setLevel(logging.ERROR)  # the plan's notes (no Xirang deployment) are not output
    try:
        xirang = None if a.no_world else xirang_standin()  # nothing connects: the Xirang environments compose
        data = plan_minds(homes, profile=a.profile, xirang=xirang)
    finally:
        for log, level in zip(logs, levels, strict=True):
            log.setLevel(level)
    if a.open:  # the site on a free loopback port, in the browser (`modules serve --open`)
        from mindform.modsite import HomeSource, Site, run
        from mindform.paths import modules_dir

        source = HomeSource(minds_dir(), modules_dir(), names=a.names, profile=a.profile, world=not a.no_world)
        run_graceful(lambda: run(Site(source), "127.0.0.1", 0, open_browser=True))
        return 0
    sys.stdout.write(to_json(data) if a.json else render_text(data))
    return 0


def modules_site_parser(sub: str) -> argparse.ArgumentParser:
    """The parser of `mindform modules serve` / `mindform modules export` (dispatched before the main parser,
    which keeps `mindform modules [<mind>...]` as it is)."""
    p = argparse.ArgumentParser(
        prog=f"mindform modules {sub}",
        description="the module site: the composition report of the minds under var/minds, live"
        if sub == "serve"
        else "a static site of the composition report: index.html, m/<mind>.html, report.json",
    )
    p.add_argument("names", nargs="*", help="minds (default: every mind under the minds directory)")
    p.add_argument("--minds", metavar="DIR", help="the minds directory (default: var/minds)")
    p.add_argument("--modules", metavar="DIR", help="the packages directory (default: var/modules, MINDFORM_MODULES)")
    p.add_argument("--no-world", action="store_true", help="the composition of `mindform run` (no Xirang)")
    p.add_argument("--profile", help="llm profile (test, dev, demo, accept): picks the backend members")
    if sub == "serve":
        p.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1: no token)")
        p.add_argument("--port", type=int, default=8780, help="port (default 8780; 0: a free one)")
        p.add_argument(
            "--house", metavar="URL", help="a running house (http://127.0.0.1:8770[?token=...]): its minds live"
        )
        p.add_argument(
            "--allow-host", action="append", metavar="NAME", help="a proxy host name the site is reached through"
        )
        p.add_argument("--tailscale", action="store_true", help="allow this machine's tailnet name (`tailscale serve`)")
        p.add_argument("--open", action="store_true", help="open the browser")
    else:
        p.add_argument("--out", required=True, metavar="DIR", help="the directory to write")
    return p


def cmd_modules_site(sub: str, argv: list[str]) -> int:
    from mindform.guard import LOOPBACK, Guard
    from mindform.modsite import HomeSource, HouseSource, Site, export, run
    from mindform.paths import minds_dir, modules_dir

    a = modules_site_parser(sub).parse_args(argv)
    source = HomeSource(
        Path(a.minds) if a.minds else minds_dir(),
        Path(a.modules) if a.modules else modules_dir(),
        names=a.names,
        profile=a.profile,
        world=not a.no_world,
    )
    for name in a.names:
        if not MindHome(source.minds / name).exists():
            print(f"no mind named {name!r} under {source.minds}; run `mindform birth {name}` first", file=sys.stderr)
            return 1
    if sub == "export":
        if not source.names():
            print(f"no minds under {source.minds}; run `mindform birth <name>` first", file=sys.stderr)
            return 1
        source.refresh()
        if source.error:
            print(f"error: {source.error}", file=sys.stderr)
            return 1
        try:
            written = export(Site(source).report(), Path(a.out), a.names)
        except (FileNotFoundError, KeyError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"wrote {len(written)} files under {a.out}: {', '.join(p.name for p in written)}")
        return 0
    _setup_logging(None, False)
    allowed = [h.strip().lower().rstrip(".") for h in (a.allow_host or []) if h.strip()]
    if a.tailscale:
        name = tailnet_name()
        if name is None:
            print("--tailscale: could not read this machine's tailnet name (`tailscale status`)", file=sys.stderr)
            return 1
        allowed.append(name)
    token = None if a.host in LOOPBACK and not allowed else secrets.token_urlsafe(18)
    guard = Guard(a.host, tuple(allowed), token, where="the module site", printed_by="`mindform modules serve`")
    site = Site(source, HouseSource(a.house) if a.house else None)
    run_graceful(lambda: run(site, a.host, a.port, guard=guard, open_browser=a.open))
    return 0


def cmd_module(a: argparse.Namespace) -> int:
    """The module management commands: list the catalog with origins and load status, check a package level by
    level, write a manifest from a registered functor."""
    from pathlib import Path

    from mindform.house_catalog import catalog
    from mindform.packages import manifest_of

    if a.mcmd in ("publish", "install"):
        return _cmd_module_distribution(a)
    cat = catalog(Path(a.modules) if a.modules else None)
    if a.mcmd == "list":
        from mindform.modpkg import signer_of

        def signer(origin: str) -> str | None:
            return signer_of(Path(origin)) if origin != "builtin" and not origin.startswith("entry_point:") else None

        rows = []
        for f in cat.functors():
            m = f.manifest or {}
            rows.append({
                "id": f.id, "version": m.get("version"), "kind": f.kind, "origin": f.origin, "signer": signer(f.origin),
                "capabilities": list(m.get("capabilities", [])), "allowed": list(m.get("allowed", [])),
                "host": "out of process" if m.get("host", {}).get("out_of_process") else None,
                "status": "loaded" if f.manifest is not None else "builtin", "reason": None,
            })  # fmt: skip
        for r in cat.reports:
            if not r.ok:
                m = r.manifest or {}
                rows.append({
                    "id": r.id, "version": m.get("version"), "kind": m.get("kind"), "origin": r.origin,
                    "signer": signer(r.origin),
                    "capabilities": list(m.get("capabilities", [])), "allowed": list(m.get("allowed", [])),
                    "host": "out of process" if m.get("host", {}).get("out_of_process") else None,
                    "status": "refused", "reason": r.reason,
                })  # fmt: skip
        if a.json:
            print(json.dumps(rows, sort_keys=True, indent=2, ensure_ascii=False))
            return 0
        print(f"{'id':<14} {'version':<8} {'kind':<10} {'origin':<40} {'signer':<12} {'capabilities':<24} status")
        for r in rows:
            caps = ", ".join(r["capabilities"]) or "-"
            if r["capabilities"]:
                caps += f" / allowed: {', '.join(r['allowed']) or 'none'}"
            status = r["status"] + (f": {r['reason']}" if r["reason"] else "")
            status += f" ({r['host']})" if r["host"] else ""
            print(f"{r['id'] or '?':<14} {r['version'] or '-':<8} {r['kind'] or '-':<10} {_short(r['origin'], 40):<40} "
                  f"{r['signer'] or '-':<12} {caps:<24} {status}")  # fmt: skip
        return 0
    if a.mcmd == "manifest":
        if a.id not in cat:
            print(f"unknown functor {a.id!r} (see `mindform module list`)", file=sys.stderr)
            return 1
        sys.stdout.write(manifest_of(cat.get(a.id)).to_toml())
        return 0
    from mindform.modcheck import check_package, render_check

    result = check_package(a.target, catalog=cat, tests=a.tests, allow=tuple(a.allow or []))
    sys.stdout.write(
        json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n" if a.json else render_check(result)
    )
    return 0 if result.ok else 1


def _cmd_module_distribution(a: argparse.Namespace) -> int:
    """`module publish <dir> --out <index dir>` and `module install <id>[@version] --index <url|path>`: the
    signing / trusted key is the house owner's (`var/owner/keystore`) unless `--key` names another keystore. A
    keystore that does not exist yet is created, and said so; `trusted.toml` is seeded from it only when it
    existed before this command or `--trust-new-key` is given (a key made this moment trusts nobody in
    particular)."""
    import asyncio
    from pathlib import Path

    from mindform.keys import KEY_FILE, Signer
    from mindform.modpkg import TRUSTED, DistributionError, install, publish, trusted_keys
    from mindform.paths import modules_dir, var_dir
    from xirang import seed

    keystore = Path(a.key) if a.key else var_dir() / "owner" / "keystore"
    existed = (keystore / KEY_FILE).exists()

    def key() -> Signer:
        signer = seed.load_key(keystore)
        if not existed:
            print(f"note: generated a new signing key in {keystore} (public key {signer.public_key})", file=sys.stderr)
        return signer

    try:
        if a.mcmd == "publish":
            signer = seed.owner_signers(key()).modules
            entry = asyncio.run(publish(Path(a.package), Path(a.out), signer))
            print(f"published {entry['id']} {entry['version']} as {entry['url']} ({entry['size']} bytes) "
                  f"in {Path(a.out) / 'index.json'}; signed by {signer.public_key}")  # fmt: skip
            return 0
        modules = Path(a.modules) if a.modules else modules_dir()
        if not (modules / TRUSTED).exists() and not existed and not a.trust_new_key:
            print(f"error: {modules / TRUSTED} is absent and {keystore} holds no key yet: seeding the trusted "
                  "publishers from a key made this moment trusts nobody in particular. Write trusted.toml "
                  "(`trusted = [<publisher public key>]`), name an existing keystore with --key, or pass "
                  "--trust-new-key to create the key and trust it.", file=sys.stderr)  # fmt: skip
            return 1
        trusted = trusted_keys(modules, lambda: key().public_key)
        done = asyncio.run(install(a.ref, a.index, modules=modules, trusted=trusted, allow=tuple(a.allow or [])))
        print(f"installed {done.id} {done.version} into {done.path} (author {done.author}; "
              f"allowed: {', '.join(done.allowed) or 'none'}); check levels 1-4 passed")  # fmt: skip
        return 0
    except (DistributionError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _short(s: str, n: int) -> str:
    return s if len(s) <= n else "…" + s[-(n - 1) :]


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
    args = sys.argv[1:] if argv is None else list(argv)
    if args[:1] == ["modules"] and args[1:2] and args[1] in ("serve", "export"):
        return cmd_modules_site(args[1], args[2:])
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
    u.add_argument("--world-port", type=int, default=8770, help="port of the owner's window (the 3D web view)")
    u.add_argument("--host", default="127.0.0.1", help="bind address of the web view (default: localhost only)")
    u.add_argument("--no-world", action="store_true", help="run without Xirang and the owner's window")
    u.add_argument("--registry-port", type=int, default=8772, help="port of the local Xirang registry node")
    u.add_argument("--plot-port", type=int, default=8773, help="port of the house's plot server")
    u.add_argument(
        "--xirang-public",
        action="store_true",
        help="bind the registry node and the plot server to --host too (default: 127.0.0.1 only)",
    )
    u.add_argument(
        "--allow-host",
        action="append",
        metavar="NAME",
        help="a host name a local HTTPS proxy forwards to the web view (needs the access token)",
    )
    u.add_argument(
        "--tailscale",
        action="store_true",
        help="allow this machine's tailnet name, for `tailscale serve` (phone access over HTTPS)",
    )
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

    d = sub.add_parser("design", help="show a mind's definition (the program it is the fixed point of) and history")
    d.add_argument("name")
    d.add_argument("--version", type=int, help="a stored version (default: the current one; 0: the initial)")
    d.set_defaults(fn=cmd_design)

    m = sub.add_parser(
        "modules",
        help="the composition report of minds: instances, bindings, functors, definitions",
        epilog="also: `mindform modules serve [--host] [--port] [--house URL] [--open]` (the module site, live) and "
        "`mindform modules export --out DIR [<mind>...]` (a static site); `--help` on each",
    )
    m.add_argument("names", nargs="*", help="minds (default: every mind under var/minds)")
    m.add_argument(
        "--json", action="store_true", help="the deterministic JSON report (schema 2, also at /modules.json)"
    )
    m.add_argument("--open", action="store_true", help="serve the module site on a free loopback port and open it")
    m.add_argument("--no-world", action="store_true", help="the composition of `mindform run` (no Xirang)")
    m.add_argument("--profile", help="llm profile (test, dev, demo, accept): picks the backend members")
    m.set_defaults(fn=cmd_modules)

    mo = sub.add_parser("module", help="module packages: list, check, manifest, publish, install")
    mo.add_argument("--modules", metavar="DIR", help="the packages directory (default: var/modules, MINDFORM_MODULES)")
    ms = mo.add_subparsers(dest="mcmd", required=True)
    ml = ms.add_parser("list", help="every functor: id, version, kind, origin, signer, capabilities, load status")
    ml.add_argument("--json", action="store_true")
    mc = ms.add_parser("check", help="check a package directory or a registered functor, level by level")
    mc.add_argument("target", help="a package directory (with module.toml) or a functor id")
    mc.add_argument("--tests", action="store_true", help="also run the package's own tests/ (pytest, subprocess)")
    mc.add_argument("--allow", action="append", metavar="CAP", help="grant a capability for this check")
    mc.add_argument("--json", action="store_true")
    mm = ms.add_parser("manifest", help="write a module.toml for a registered functor (the start of a package)")
    mm.add_argument("id")
    mp = ms.add_parser("publish", help="archive a package into a signed index directory")
    mp.add_argument("package", help="the package directory (with module.toml)")
    mp.add_argument("--out", required=True, metavar="DIR", help="the index directory (index.json + <hash>.tar)")
    mp.add_argument("--key", metavar="KEYSTORE", help="the signing key's keystore (default: var/owner/keystore)")
    mi = ms.add_parser("install", help="install <id>[@version] from a signed index into the packages directory")
    mi.add_argument("ref", metavar="ID[@VERSION]")
    mi.add_argument("--index", required=True, metavar="URL|PATH", help="the index.json (a path or http(s) URL)")
    mi.add_argument("--allow", action="append", metavar="CAP", help="a capability to allow (writes allowed.toml)")
    mi.add_argument("--key", metavar="KEYSTORE", help="the owner keystore that seeds trusted.toml when it is absent")
    mi.add_argument(
        "--trust-new-key",
        action="store_true",
        help="seed trusted.toml from a keystore created by this very command (default: refuse)",
    )
    mo.set_defaults(fn=cmd_module)

    x = sub.add_parser("xirang", help="read-only views of the local Xirang deployment (var/xirang)")
    xs = x.add_subparsers(dest="xcmd", required=True)
    xs.add_parser("plots", help="the plots in the registry: status, holder, endpoint")
    xl = xs.add_parser("log", help="the last entries of the registry log")
    xl.add_argument("-n", type=int, default=20, help="how many entries (default 20)")
    x.set_defaults(fn=cmd_xirang)

    e = sub.add_parser("episodes", help="show recent wakes of a mind")
    e.add_argument("name")
    e.add_argument("-n", type=int, default=10)
    e.set_defaults(fn=cmd_episodes)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
