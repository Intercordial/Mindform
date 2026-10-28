"""M11 acceptance: the module tool and the module management environment (packages/kit/spec/module.md [S-9..15],
docs/design/M11.md §8).

    uv run python scripts/accept_m11.py                       # fake backend (offline, free)
    uv run python scripts/accept_m11.py --real                # the same: M11 has no LLM-dependent feature

One mind is born from prefab/sora into a temporary root, planned over a temporary modules directory
(MINDFORM_MODULES) that the checks fill: a manifest written from a builtin, a package that wants the network, the
first signed and installed package (`library_remote`, out of process). Logs go to runs/accept_m11/<stamp>/.

Checks:
  1. `mindform module manifest board` yields a valid manifest; written as a package with id `board` it is refused
     at load (it would shadow the builtin); renamed `board2` (the entry stays the builtin class) it loads, and
     `module check board2` passes levels 1-4 (level 5 is not run: the package has no tests)
  2. a package declaring capabilities ["network"] with no allowed.toml is refused at load and appears in the
     report v2 `packages` with ok=false and the reason; after allowed.toml grants network it loads
  3. publish -> install with an ephemeral Signer as author and publisher (trusted.toml written for it):
     `library_remote` installs with check levels 1-4 and `module list --json` shows it signed and out of process;
     one byte of the archive tampered -> a fresh install fails and leaves no directory; an index signed by an
     untrusted key -> refused
  4. out of process: a running mind with `library_remote` (from the modules directory) next to the builtin
     `library`: the same `list` and `read` actions give identical results on both; the child killed with an
     action in flight -> the action returns an error result, the mind goes on and a fake wake works; the wake's
     observe restarts the child once, the following action succeeds; a second death leaves it stopped
  5. report v2: `mindform modules <mind> --json` twice byte-identical; schema 2, the loaded packages,
     `definitions` with version 0 and, after a design change (R2: `design.propose(add=["board"])` + commit),
     version 1 with a plan
  6. web: `npm test` (the golden set included) and `npm run build:modules` -> web/dist/modules.html with no
     http(s) URL but the XML namespaces (skipped with a note when web/node_modules is missing)
  7. the full test suite passes and ruff is clean on the packages, tests and scripts (subprocesses; counts reported)
  8. the module site (§10, [S-15]): `mindform modules serve` on loopback (a free port, no token) serves
     /modules.json (schema 2, the mind with source "home", seq, sources) and /api/check (a golden case: the same
     result as Python's check_plan); a mind.toml edit is pushed on /events as a `report` event and the new report
     shows it; `mindform modules export` writes index.html, m/<mind>.html and report.json with the report
     embedded and no http(s) URL but the XML namespaces (the page part is skipped with a note when
     web/dist/modules.html is not built); `serve --host 127.0.0.2` (not loopback to the guard) refuses a request
     without the token with 403 and serves it with the token
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

import aiohttp
import tomli_w
from nacl.signing import SigningKey

from mindform.budget import Ledger
from mindform.canon import ScopedSigner
from mindform.catalog import Catalog
from mindform.codec import META_TOOL
from mindform.env.remote import RemoteEnv
from mindform.house_catalog import BUILTINS, build_mind, catalog
from mindform.journal import Journal
from mindform.keys import Signer, fingerprint
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.modpkg import TRUSTED, DistributionError, install, publish, signer_of, trusted_keys
from mindform.ontology import MindHome, birth
from mindform.packages import parse_manifest, write_allowed
from mindform.paths import REPO_ROOT, runs_dir
from mindform.perception import Perception, Trust

MIND = "sora"
ENABLED = ["time", "user", "self", "design", "library"]  # + library_remote once check 3 has installed it
LIBRARY_PACKAGE = REPO_ROOT / "packages" / "mind" / "modules" / "library"
GREEDY_PACKAGE = REPO_ROOT / "testdata" / "packages" / "greedy"
SAME_ACTIONS: list[tuple[str, dict[str, Any]]] = [
    ("list", {"shelf": ""}),
    ("list", {"shelf": "唐诗三百首", "page": 2}),
    ("read", {"id": "tang-011", "part": 1}),
]
ASK_HELLO = "小空，用一句话跟我打个招呼就好。"
URL_RE = re.compile(r"https?://[^\s\"'<>`()]+")
XML_NAMESPACES = ("http://www.w3.org/", "https://www.w3.org/")


def fake_policy(req: LLMRequest) -> FakeReply:
    """Answer the owner once per wake, through whichever codec is on the wire."""
    if req.turns:
        return FakeReply()
    tools = [t.name for t in req.tools]
    if tools == [META_TOOL]:
        return FakeReply(calls=[(META_TOOL, {"code": 'user.say(text="你好呀！")'})])
    return FakeReply(calls=[("user__say", {"text": "你好呀！"})])


def ephemeral_signer(caller: str) -> ScopedSigner:
    """A key that lives in this process only, able to sign packages and indexes."""
    return ScopedSigner(Signer(SigningKey.generate(), {"*": "auto"}).handle(caller), {"module_package", "module_index"})


def edit_config(home: MindHome, fn) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    fn(data)
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


def leftovers(modules: Path) -> list[str]:
    return sorted(p.name for p in modules.iterdir() if p.name != TRUSTED)


def result_tuple(r: Any) -> tuple[str, bool, Any]:
    return (r.content, r.is_error, r.data)


async def wait_for(cond, timeout: float = 15.0) -> None:
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    while not cond():
        if loop.time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.02)


class Scenario:
    def __init__(self, real: bool, keep: bool, suite: bool, web: bool) -> None:
        self.real, self.keep, self.suite, self.web = real, keep, suite, web
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.root = Path(tempfile.mkdtemp(prefix="accept_m11_"))
        self.runs = runs_dir() / "accept_m11" / stamp
        self.runs.mkdir(parents=True, exist_ok=True)
        self.modules = self.root / "modules"
        self.modules.mkdir()
        self.ledger = Ledger(self.root / "ledger.jsonl")
        self.results: list[tuple[str, bool, str]] = []
        self.home = birth(MIND, prefab="sora", owner="Yingte", root=self.root / "minds")
        edit_config(self.home, self._configure)
        self.env = {
            **os.environ,
            "MINDFORM_HOME": str(self.root),
            "MINDFORM_RUNS": str(self.runs),
            "MINDFORM_MODULES": str(self.modules),
        }
        self.cli_log = (self.runs / "cli.log").open("a", encoding="utf-8")

    @staticmethod
    def _configure(d: dict) -> None:
        d["envs"] = {"enabled": ENABLED, "available": ["board"]}  # board: for the design change of check 5
        llm = d.setdefault("llm", {})
        llm["max_steps"] = 2
        llm["profile"] = "test"

    @staticmethod
    def _enable_remote(d: dict) -> None:
        d["envs"]["enabled"] = [*ENABLED, "library_remote"]

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        """`mindform <args>` as a subprocess over the temporary home, runs and modules directory."""
        r = subprocess.run(
            [sys.executable, "-m", "mindform.cli", *args], cwd=REPO_ROOT, env=self.env, capture_output=True, text=True
        )
        self.cli_log.write(f"$ mindform {' '.join(args)}  (exit {r.returncode})\n{r.stdout}{r.stderr}\n")
        self.cli_log.flush()
        return r

    def cli_json(self, *args: str) -> Any:
        r = self.cli(*args)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return None

    def report_for(self, origin: Path, cat: Catalog):
        return next((r for r in cat.reports if r.origin == str(origin)), None)

    # ---- 1. a manifest from a builtin; shadowing refused; renamed it loads and checks -------------------------
    def check_manifest_and_shadowing(self) -> None:
        out = self.cli("module", "manifest", "board")
        text = out.stdout
        try:
            manifest = parse_manifest(text)
            valid = (
                manifest.id == "board" and manifest.entry == "mindform.env.board:BoardEnv" and manifest.kind == "env"
            )
        except Exception as exc:  # noqa: BLE001 - the reason goes into the detail
            manifest, valid = None, False
            text = f"(not a manifest: {exc})"
        shadow = self.modules / "board"
        shadow.mkdir()
        (shadow / "module.toml").write_text(text, encoding="utf-8")
        cat = catalog(self.modules)
        rep = self.report_for(shadow, cat)
        refused = (
            rep is not None
            and not rep.ok
            and "no shadowing" in (rep.reason or "")
            and "board" in cat
            and cat.get("board").origin == "builtin"
        )
        shutil.rmtree(shadow)
        renamed = self.modules / "board2"
        renamed.mkdir()
        (renamed / "module.toml").write_text(text.replace('id = "board"', 'id = "board2"', 1), encoding="utf-8")
        cat2 = catalog(self.modules)
        rep2 = self.report_for(renamed, cat2)
        loaded = (
            rep2 is not None
            and rep2.ok
            and "board2" in cat2
            and cat2.get("board2").cls is BUILTINS.get("board").cls
            and cat2.get("board2").origin == str(renamed)
        )
        data = self.cli_json("module", "check", "board2", "--json") or {}
        levels = {lv["level"]: lv["ok"] for lv in data.get("levels", [])}
        checked = data.get("ok") is True and all(levels.get(n) is True for n in (1, 2, 3, 4)) and levels.get(5) is None
        self.check(
            "1 manifest of a builtin; shadowing refused; renamed it loads and checks",
            valid and refused and loaded and checked,
            f"manifest valid: {valid} (entry {getattr(manifest, 'entry', '?')}); board refused: "
            f"{rep.reason if rep else 'no report'!r}; board2 loaded from {renamed.name}: {loaded}; check levels "
            f"{levels} (5 not run: no tests in the package)",
        )

    # ---- 2. the capability policy, in the report ------------------------------------------------------------
    def check_capabilities(self) -> None:
        greedy = self.modules / "greedy"
        shutil.copytree(GREEDY_PACKAGE, greedy, ignore=shutil.ignore_patterns("__pycache__"))
        cat = catalog(self.modules)
        rep = self.report_for(greedy, cat)
        refused = rep is not None and not rep.ok and "network" in (rep.reason or "") and "greedy" not in cat
        data = self.cli_json("modules", MIND, "--json", "--profile", "test") or {}
        pk = {p["id"]: p for p in data.get("packages", [])}
        g = pk.get("greedy", {})
        reported = (
            g.get("ok") is False
            and "network" in (g.get("reason") or "")
            and g.get("capabilities") == ["network"]
            and g.get("allowed") == []
        )
        write_allowed(greedy, ["network"])
        cat2 = catalog(self.modules)
        rep2 = self.report_for(greedy, cat2)
        allowed = (
            rep2 is not None and rep2.ok and "greedy" in cat2 and cat2.get("greedy").manifest["allowed"] == ["network"]
        )
        self.check(
            "2 a package needing `network` is refused until allowed.toml grants it; the report shows it",
            refused and reported and allowed,
            f"refused: {rep.reason if rep else 'no report'!r}; in the report v2 packages: ok={g.get('ok')}, "
            f"capabilities {g.get('capabilities')}, allowed {g.get('allowed')}; after allowed.toml: loaded {allowed}",
        )

    # ---- 3. signed distribution ------------------------------------------------------------------------------
    async def check_distribution(self) -> None:
        author = ephemeral_signer("modules")
        index = self.root / "index"
        entry = await publish(LIBRARY_PACKAGE, index, author)  # the author publishes the index too
        trusted = trusted_keys(self.modules, lambda: author.public_key)  # writes trusted.toml
        done = await install("library_remote", str(index), modules=self.modules, trusted=trusted, allow=["files"])
        short = fingerprint(author.public_key)[:12]
        edit_config(self.home, self._enable_remote)
        installed = (
            done.path == self.modules / "library_remote"
            and done.check.ok
            and done.allowed == ("files",)
            and signer_of(done.path) == short
            and (self.modules / TRUSTED).exists()
        )
        rows = {r["id"]: r for r in self.cli_json("module", "list", "--json") or []}
        row = rows.get("library_remote", {})
        listed = (
            row.get("status") == "loaded"
            and row.get("signer") == short
            and row.get("host") == "out of process"
            and row.get("allowed") == ["files"]
            and rows.get("library", {}).get("signer") is None
        )
        # one byte of the archive (a comment in module.toml: the size is kept, the sha256 is not)
        fresh = self.root / "modules_fresh"
        fresh.mkdir()
        trusted_keys(fresh, lambda: author.public_key)
        archive = index / entry["url"]
        data = bytearray(archive.read_bytes())
        at = data.find(b"# The first module package")
        data[at + 2] ^= 0x01
        archive.write_bytes(bytes(data))
        tampered: str | None = None
        try:
            await install("library_remote", str(index), modules=fresh, trusted=trusted, allow=["files"])
        except DistributionError as exc:
            tampered = str(exc)
        clean_after_tamper = leftovers(fresh) == []
        # an index signed by a key the operator does not trust
        other = ephemeral_signer("other")
        await publish(LIBRARY_PACKAGE, self.root / "index_other", other)
        untrusted: str | None = None
        try:
            await install("library_remote", str(self.root / "index_other"), modules=fresh, trusted=trusted)
        except DistributionError as exc:
            untrusted = str(exc)
        clean_after_untrusted = leftovers(fresh) == []
        self.check(
            "3 publish -> install (ephemeral signer); tampered archive and untrusted index refused, nothing left",
            installed
            and listed
            and at > 0
            and tampered is not None
            and "sha256" in tampered
            and clean_after_tamper
            and untrusted is not None
            and "trusted publisher" in untrusted
            and clean_after_untrusted,
            f"installed {done.id} {done.version} as {entry['url'][:12]}… signed by {short}; module list: status "
            f"{row.get('status')}, signer {row.get('signer')}, host {row.get('host')}; tampered: {tampered!r} "
            f"(left: {leftovers(fresh)}); untrusted: {untrusted!r} (left: {leftovers(fresh)})",
        )

    # ---- 4 + 5a. the out-of-process member in a running mind -----------------------------------------------
    async def check_remote_mind(self) -> None:
        be = FakeBackend(fake_policy)
        mind = build_mind(
            self.home,
            backends={"interactive": be, "background": be},
            heartbeat_seconds=0,
            journal=Journal(MIND, root=self.runs),
            ledger=self.ledger,
            catalog=catalog(self.modules),
        )
        await mind.start()
        try:
            env = mind.composition.get("library_remote")
            assert isinstance(env, RemoteEnv) and env.alive and env.pid is not None, "library_remote is not running"
            await self._check_same_results(mind)
            await self._check_death_and_restart(mind, env)
            await self._commit_design(mind)
        finally:
            await mind.stop()

    async def _check_same_results(self, mind) -> None:
        same: list[tuple[str, bool]] = []
        for action, args in SAME_ACTIONS:
            a = await mind.env.act(f"library.{action}", args)
            b = await mind.env.act(f"library_remote.{action}", args)
            same.append((action, result_tuple(a) == result_tuple(b) and not a.is_error))
        env = mind.composition.get("library_remote")
        await wait_for(lambda: env.observe() == mind.composition.get("library").observe())
        self.check(
            "4a library_remote and library give identical results",
            all(ok for _, ok in same),
            f"actions {[a for a, _ in SAME_ACTIONS]}: identical {[ok for _, ok in same]}; observe identical: "
            f"{env.observe()!r}; child pid {env.pid}",
        )

    async def _check_death_and_restart(self, mind, env: RemoteEnv) -> None:
        first = env.pid
        os.kill(first, signal.SIGSTOP)  # frozen: the action below stays in flight
        task = asyncio.ensure_future(mind.env.act("library_remote.list", {"shelf": ""}))
        await asyncio.sleep(0.3)
        os.kill(first, signal.SIGKILL)
        r = await asyncio.wait_for(task, 30)
        await wait_for(lambda: env.stopped_reason is not None)
        died = r.is_error and "exited" in r.content and not env.alive
        local = await mind.env.act("library.list", {"shelf": ""})
        mind.inbox.put(Perception("user", "message", "message", {"text": ASK_HELLO}, Trust.OWNER), wake=True)
        ep = await mind.wake(mind.inbox.drain("w-accept-m11"))
        woke = ep.error is None and ep.steps >= 1 and len(ep.actions) >= 1
        self.check(
            "4b the child killed: the action in flight is an error result, the mind goes on and wakes",
            died and not local.is_error and woke,
            f"action result: error={r.is_error} {r.content[:70]!r}; library still answers: {not local.is_error}; "
            f"wake: steps {ep.steps}, actions {[a.name for a in ep.actions]}, error {ep.error}",
        )
        # the wake's observe started the one restart; the next action waits for it and succeeds
        note = env.observe()
        r2 = await mind.env.act("library_remote.list", {"shelf": ""})
        restarted = not r2.is_error and env.alive and env.pid not in (None, first)
        second = env.pid
        os.kill(second, signal.SIGKILL)
        await wait_for(lambda: env.stopped_reason is not None and not env.alive)
        note2 = env.observe()
        r3 = await mind.env.act("library_remote.list", {"shelf": ""})
        stays = r3.is_error and note2 is not None and "stays stopped" in note2 and not env.alive
        self.check(
            "4c restarted once by the following observe/action; a second death leaves it stopped",
            restarted and stays,
            f"after the wake: observe {note!r}; action ok {not r2.is_error}; pid {first} -> {second}; second death: "
            f"observe {note2!r}; action error {r3.is_error}",
        )

    async def _commit_design(self, mind) -> None:
        design = mind.env.get("design")
        proposed = await design.act("propose", {"add": ["board"], "reason": "a board to plan on"})
        pid = re.search(r"proposal (p\d+)", proposed.content)
        committed = await design.act("commit", {"proposal": pid.group(1) if pid else "?"})
        notes = await mind.replan()
        defn = mind.definition
        self.check(
            "5a a design change (add board) committed: definition v1 in effect at the next boundary",
            not proposed.is_error
            and not committed.is_error
            and defn.version == 1
            and "extend(operator(me), add=[board()])" in defn.source
            and mind.env.get("board") is not None,
            f"propose: {proposed.content.splitlines()[0][:80]!r}; commit error {committed.is_error}; design "
            f"v{defn.version} {defn.source.splitlines()[-1].strip()!r}; board {mind.env.get('board') is not None}; "
            f"replan notes {notes}",
        )

    # ---- 5b. the report v2 from the command line -----------------------------------------------------------
    def check_report(self) -> None:
        cmd = ("modules", MIND, "--json", "--profile", "test")
        runs = [self.cli(*cmd) for _ in range(2)]
        outs = [r.stdout for r in runs]
        identical = outs[0] == outs[1] and all(r.returncode == 0 for r in runs) and bool(outs[0])
        data = json.loads(outs[0] or "{}")
        pk = {p["id"]: p for p in data.get("packages", [])}
        loaded = {pid: p.get("ok") for pid, p in pk.items()}
        m = data.get("minds", {}).get(MIND, {})
        versions = {g["version"]: g for g in m.get("definitions", [])}
        v1 = versions.get(1, {})
        history = (
            0 in versions
            and versions[0].get("plan") is not None
            and "board" not in versions[0]["plan"]["instances"]
            and v1.get("plan") is not None
            and v1.get("error") is None
            and v1["plan"]["instances"].get("board") == "board"
            and v1["plan"]["instances"].get("codec") == "meta"
            and v1["plan"]["instances"].get("library_remote") == "library_remote"
            and m.get("definition", {}).get("version") == 1
        )
        shape = (
            data.get("schema") == 2
            and set(data) == {"schema", "catalog", "packages", "services", "minds"}
            and set(m) == {"composition", "plan", "definition", "definitions"}
            and loaded == {"board2": True, "greedy": True, "library_remote": True}
            and any(f["id"] == "library_remote" and f.get("package") == "library_remote" for f in data["catalog"])
        )
        (self.runs / "modules.json").write_text(outs[0], encoding="utf-8")
        self.check(
            "5b `mindform modules --json` byte-identical: schema 2, packages, design history v0 and v1",
            identical and shape and history,
            f"{len(outs[0])} bytes x2 identical: {identical}; schema {data.get('schema')}; packages {loaded}; "
            f"definitions {sorted(versions)} (v1 plan {len((v1.get('plan') or {}).get('instances', {}))} instances, "
            f"in effect v{m.get('definition', {}).get('version')}); stderr {runs[0].stderr[-160:]!r}",
        )

    # ---- 6. the web tool ------------------------------------------------------------------------------------
    def check_web(self) -> None:
        web = REPO_ROOT / "web"
        if not self.web:
            self.check("6 web: npm test + build:modules", True, "skipped (--no-web)")
            return
        if not (web / "node_modules").is_dir() or shutil.which("npm") is None:
            self.check(
                "6 web: npm test + build:modules",
                True,
                "skipped: web/node_modules or npm missing (cd web && npm install)",
            )
            return
        test = subprocess.run(["npm", "test"], cwd=web, capture_output=True, text=True, timeout=600)
        build = subprocess.run(["npm", "run", "build:modules"], cwd=web, capture_output=True, text=True, timeout=900)
        (self.runs / "npm.log").write_text(test.stdout + test.stderr + build.stdout + build.stderr, encoding="utf-8")
        out = test.stdout + test.stderr
        # node's spec reporter prints "ℹ pass N" / "ℹ fail N"; the TAP reporter "# pass N" / "# fail N"
        passed = int(m.group(1)) if (m := re.search(r"^(?:ℹ|#) pass (\d+)", out, re.M)) else 0
        failed = int(m.group(1)) if (m := re.search(r"^(?:ℹ|#) fail (\d+)", out, re.M)) else -1
        golden = bool(re.search(r"^(?:✔|ok \d+ -) golden set", out, re.M))
        page = web / "dist" / "modules.html"
        html = page.read_text(encoding="utf-8") if page.exists() else ""
        external = sorted({u for u in URL_RE.findall(html) if not u.startswith(XML_NAMESPACES)})
        self.check(
            "6 web: npm test (golden set) and build:modules without external URLs",
            test.returncode == 0
            and failed == 0
            and passed > 0
            and golden
            and build.returncode == 0
            and bool(html)
            and not external,
            f"node tests pass {passed} fail {failed} (golden set run: {golden}); build exit {build.returncode}; "
            f"{page.name} {len(html)} bytes; non-namespace URLs: {external or 'none'}",
        )

    # ---- 8. the module site ---------------------------------------------------------------------------------
    async def serve(self, *args: str) -> tuple[subprocess.Popen[str], str]:
        """`mindform modules serve --port 0 <args>` as a subprocess; (the process, the URL it printed)."""
        proc = subprocess.Popen(
            [sys.executable, "-m", "mindform.cli", "modules", "serve", "--port", "0", "--profile", "test", *args],
            cwd=REPO_ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )  # fmt: skip
        assert proc.stdout is not None
        line = ""
        async with asyncio.timeout(60):
            while "http://" not in line:
                line = await asyncio.to_thread(proc.stdout.readline)
                if not line:
                    raise RuntimeError("the site stopped before it printed its URL")
        m = URL_RE.search(line)
        assert m
        base, _, query = m.group(0).partition("?")  # http://host:port/?token=... beyond loopback
        return proc, base.rstrip("/") + "/" + (f"?{query}" if query else "")

    @staticmethod
    def stop(proc: subprocess.Popen[str]) -> None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)
        if proc.stdout is not None:
            proc.stdout.close()

    async def check_site(self) -> None:
        golden = next(
            c
            for c in json.loads((REPO_ROOT / "testdata" / "modules_golden.json").read_text())
            if c["name"] == "kernel_only"
        )
        log: list[str] = []
        proc, url = await self.serve("--host", "127.0.0.1")
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                async with s.get(url + "modules.json") as r:
                    data = await r.json()
                m = data.get("minds", {}).get(MIND, {})
                shape = (
                    r.status == 200
                    and data.get("schema") == 2
                    and m.get("source") == "home"
                    and isinstance(data.get("seq"), int)
                    and data.get("sources", {}).get("home", {}).get("ok") is True
                    and data["sources"].get("house") is None
                )
                log.append(f"/modules.json {r.status}: minds {sorted(data.get('minds', {}))}, seq {data.get('seq')}")
                async with s.post(url + "api/check", json={"plan": golden["plan"]}) as r:
                    checked = await r.json()
                agrees = r.status == 200 and checked == golden["expected"]
                async with s.post(url + "api/check", json={"plan": m.get("plan", {})}) as r:
                    own = await r.json()
                agrees = agrees and own.get("ok") is True and "library_remote" in own.get("order", [])
                log.append(f"/api/check golden {golden['name']} agrees: {agrees}; the mind's plan ok: {own.get('ok')}")
                async with s.get(url + "events") as stream:
                    sse_ok = stream.status == 200 and stream.headers.get("Content-Type", "").startswith(
                        "text/event-stream"
                    )
                    await stream.content.readline()  # retry:
                    edit_config(self.home, lambda d: d["envs"]["enabled"].append("board"))
                    pushed = None
                    try:
                        async with asyncio.timeout(20):
                            while pushed is None:
                                line = (await stream.content.readline()).decode().strip()
                                if line == "event: report":  # (the first one is the hello: the seq so far)
                                    event = json.loads((await stream.content.readline()).decode()[6:])
                                    pushed = event if event.get("seq", 0) > data["seq"] else None
                    except TimeoutError:
                        pass
                    edit_config(self.home, lambda d: d["envs"]["enabled"].remove("board"))
                async with s.get(url + "modules.json", params={"mind": MIND}) as r:
                    after = await r.json()
                plan_after = after["minds"][MIND].get("plan", {}).get("instances", {})
                pushed_ok = (
                    sse_ok
                    and pushed is not None
                    and pushed.get("seq") == data["seq"] + 1
                    and plan_after.get("board") == "board"
                )
                log.append(f"/events after a mind.toml edit: {pushed} (board in the plan: {plan_after.get('board')})")
        finally:
            self.stop(proc)
        # the export
        page = REPO_ROOT / "web" / "dist" / "modules.html"
        out = self.runs / "site"
        if page.exists():
            r = self.cli("modules", "export", "--out", str(out), MIND, "--profile", "test")
            files = [out / "index.html", out / "m" / f"{MIND}.html", out / "report.json"]
            external: set[str] = set()
            embedded = None
            if all(f.exists() for f in files):
                for f in files:
                    external |= {
                        u for u in URL_RE.findall(f.read_text(encoding="utf-8")) if not u.startswith(XML_NAMESPACES)
                    }
                html = (out / "index.html").read_text(encoding="utf-8")
                mm = re.search(r'<script id="report" type="application/json">(.*?)</script>', html, re.S)
                try:
                    embedded = json.loads(mm.group(1)) if mm else None
                except ValueError:
                    embedded = None
            exported = (
                r.returncode == 0
                and all(f.exists() for f in files)
                and not external
                and embedded is not None
                and embedded.get("minds", {}).get(MIND, {}).get("source") == "home"
            )
            log.append(f"export exit {r.returncode}: {[f.name for f in files if f.exists()]}, external URLs {external or 'none'}, "
                       f"embedded report {'parses' if embedded else 'missing'}")  # fmt: skip
        else:
            exported = True
            log.append("export skipped: web/dist/modules.html is not built (cd web && npm run build:modules)")
        # the guard beyond loopback: 127.0.0.2 is not one of the loopback names, so the site wants its token
        proc, url = await self.serve("--host", "127.0.0.2")
        try:
            token = url.split("?token=", 1)[1] if "?token=" in url else ""
            base = url.split("?", 1)[0]
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                async with s.get(base + "health") as r:
                    without = r.status
                async with s.get(base + "health", params={"token": token}) as r:
                    with_token = r.status
                async with s.get(
                    base + "health", params={"token": token}, headers={"Origin": "https://evil.example"}
                ) as r:
                    cross = r.status
            guarded = bool(token) and without == 403 and with_token == 200 and cross == 403
            log.append(
                f"127.0.0.2: token printed {bool(token)}; without {without}, with {with_token}, cross-origin {cross}"
            )
        finally:
            self.stop(proc)
        self.check(
            "8 the module site: serve (report, check, events on a mind.toml edit), export, the guard beyond loopback",
            shape and agrees and pushed_ok and exported and guarded,
            "; ".join(log),
        )

    # ---- 7. the suite and ruff ------------------------------------------------------------------------------
    def check_suite(self) -> None:
        if not self.suite:
            self.check("7 pytest + ruff", True, "skipped (--no-suite)")
            return
        py = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=3600
        )
        tail = next((ln for ln in reversed(py.stdout.splitlines()) if "passed" in ln or "failed" in ln), "")
        counts = {
            k: int(m.group(1))
            for k in ("passed", "failed", "skipped", "error")
            if (m := re.search(rf"(\d+) {k}", tail))
        }
        lint = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "packages", "apps", "tests", "scripts", "conftest.py"],
            cwd=REPO_ROOT, capture_output=True, text=True,
        )  # fmt: skip
        fmt = subprocess.run(
            [sys.executable, "-m", "ruff", "format", "--check", "packages", "apps", "tests", "scripts", "conftest.py"],
            cwd=REPO_ROOT, capture_output=True, text=True,
        )  # fmt: skip
        (self.runs / "pytest.log").write_text(py.stdout + py.stderr, encoding="utf-8")
        self.check(
            "7 pytest + ruff",
            py.returncode == 0 and lint.returncode == 0 and fmt.returncode == 0 and counts.get("passed", 0) > 0,
            f"pytest {counts or tail.strip()!r} (exit {py.returncode}); ruff check exit {lint.returncode} "
            f"({lint.stdout.strip().splitlines()[-1] if lint.stdout.strip() else lint.stderr.strip()[-120:]}); "
            f"ruff format --check exit {fmt.returncode}",
        )

    async def run(self) -> bool:
        if self.real:
            print(
                "[note] --real: M11 has no LLM-dependent feature; nothing paid is exercised (fake backend throughout)"
            )
        self.check_manifest_and_shadowing()
        self.check_capabilities()
        await self.check_distribution()
        await self.check_remote_mind()
        self.check_report()
        self.check_web()
        await self.check_site()
        self.check_suite()
        spent = self.ledger.total()
        ok = all(r[1] for r in self.results)
        (self.runs / "report.json").write_text(
            json.dumps(
                {"real": self.real, "results": self.results, "spend_usd": round(spent, 4), "root": str(self.root)},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self.cli_log.close()
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · LLM spend ${spent:.4f} · logs {self.runs}")
        if not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        else:
            print(f"temporary mind and modules kept at {self.root}")
        return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="accepted for the pattern: M11 exercises nothing paid")
    ap.add_argument("--keep", action="store_true", help="keep the temporary mind and modules after a passing run")
    ap.add_argument("--no-suite", action="store_true", help="skip check 7 (pytest + ruff)")
    ap.add_argument("--no-web", action="store_true", help="skip check 6 (npm test, build:modules)")
    a = ap.parse_args()
    return 0 if asyncio.run(Scenario(a.real, a.keep, not a.no_suite, not a.no_web).run()) else 1


if __name__ == "__main__":
    sys.exit(main())
