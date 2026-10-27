"""M8 acceptance: the module system (spec/module.md [S-1..8], docs/design/M8.md §12).

    uv run python scripts/accept_m8.py                       # fake backend (offline, free)
    bash -ic 'uv run python scripts/accept_m8.py --real'     # check 8: one real wake over the meta codec

Three minds are born from prefab/sora into a temporary root (var/accept_m8/<stamp> with --real):
  sora        as born: the full composition (the Xirang environments included over a stand-in deployment, as
              under `mindform up` and as `mindform modules` reports it)
  sora-lab    a small running mind (time, user, self, board, library, design; social and identity available)
  sora-twin   identity + two social instances ([envs.instances.social2]) sharing the one identity

Checks:
  1. the catalog lists every functor with its type (requires -> provides); the ids are assembly.BUILTINS and
     include the kernel members' functors (organizer, codecs, backends, router, harness)
  2. sora's full typed plan (Mind.static_plan: the catalog's functors, the kernel, the pre-built members) passes
     the static check (Composite.check / Genome.checked) and the instantiated composition passes too; the two
     agree on the member set and on every binding (Composite.resolve_plan vs the composition's bindings)
  3. a genome that adds `social` without `identity` is refused at propose time (design__propose and
     Genome.checked), before any functor is applied
  4. hot-plug of the codec: commit `codec = "meta"`, replan(): the codec member is replaced, every other member
     keeps its identity, the harness is rebound; one wake then goes out with the single `call` tool
  5. functors are generative: the same functor applied twice gives two instances; a config with a second social
     instance composes, both socials bound to the same identity object
  6. `mindform modules <mind> --json` twice gives byte-identical output (and the in-process report); the text
     form lists every member
  7. the full test suite passes and ruff is clean (subprocesses; counts reported)
  8. with --real: check 4's wake with the real interactive backend of the `accept` profile (max 2 calls);
     spend from the ledger. Keys come from the environment (ANTHROPIC_API_KEY_MAIN) and are never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

import tomli_w

from mindform.assembly import BUILTINS, KNOWN_ENVS, build_mind, make_backend
from mindform.budget import Ledger
from mindform.catalog import Args, Catalog, Functor
from mindform.codec import META_TOOL, MetaCodec, NativeCodec
from mindform.config import MindConfig
from mindform.env.compose import Composite
from mindform.genome import Genome, GenomeError
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import MindHome, birth
from mindform.paths import REPO_ROOT, runs_dir
from mindform.perception import Perception, Trust
from mindform.report import report, report_mind, xirang_standin

KERNEL_KINDS = ("organizer", "codec", "llm", "router", "harness")
LAB_ENABLED = ["time", "user", "self", "board", "library", "design"]
LAB_AVAILABLE = ["social", "identity"]
TWIN_ENABLED = ["time", "user", "self", "identity", "social", "social2", "design"]
ASK_HELLO = "小空，用一句话跟我打个招呼就好。"


def fake_policy(req: LLMRequest) -> FakeReply:
    """Answer the owner once per wake, through whichever codec is on the wire."""
    if req.turns:
        return FakeReply()
    tools = [t.name for t in req.tools]
    if tools == [META_TOOL]:
        return FakeReply(calls=[(META_TOOL, {"code": 'user.say(text="你好呀！我现在用一个 call 工具说话。")'})])
    return FakeReply(calls=[("user__say", {"text": "你好呀！"})])


class SpyCatalog(Catalog):
    """The builtin catalog, recording every application (which instances were created)."""

    def __init__(self, base: Catalog) -> None:
        super().__init__(base.get(i) for i in base.ids())
        self.applied: list[str] = []

    def apply(self, id: str, args: Args):
        self.applied.append(args.name)
        return super().apply(id, args)


def edit_config(home: MindHome, fn) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    fn(data)
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


def ftype(f: Functor) -> str:
    requires, provides = f.type()
    req = ", ".join(f"{r.name}{'*' if r.many else '?' if r.optional else ''}" for r in requires)
    return f"({req}) -> ({', '.join(i.name for i in provides)})"


def target(provider: Any) -> str | list[str] | None:
    if provider is None:
        return None
    if isinstance(provider, list):
        return [p.name for p in provider]
    return provider.name


def last_tools(runs: Path, name: str) -> list[str]:
    path = runs / name / "llm.jsonl"
    if not path.exists():
        return []
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        rec = json.loads(line)
        if "tools" in rec:
            return rec["tools"]
    return []


class Scenario:
    def __init__(self, real: bool, keep: bool, suite: bool) -> None:
        self.real, self.keep, self.suite = real, keep, suite
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_m8" / stamp
            self.runs = runs_dir() / "accept_m8" / stamp
            self.ledger = Ledger()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_m8_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
        self.runs.mkdir(parents=True, exist_ok=True)
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()
        minds = self.root / "minds"
        self.sora = birth("sora", prefab="sora", owner="Yingte", root=minds)
        self.lab = birth("sora-lab", prefab="sora", owner="Yingte", root=minds)
        self.twin = birth("sora-twin", prefab="sora", owner="Yingte", root=minds)
        self._configure()

    def _configure(self) -> None:
        def lab(d: dict) -> None:
            d["envs"] = {"enabled": LAB_ENABLED, "available": LAB_AVAILABLE}
            d.setdefault("llm", {})["max_steps"] = 2  # one or two calls per wake, also with --real

        def twin(d: dict) -> None:
            d["envs"] = {"enabled": TWIN_ENABLED, "available": [], "instances": {"social2": {"functor": "social"}}}

        edit_config(self.lab, lab)
        edit_config(self.twin, twin)

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def journal(self, home: MindHome) -> Journal:
        return Journal(home.path.name, root=self.runs)

    def backends(self, home: MindHome) -> dict[str, Any]:
        if not self.real:
            be = FakeBackend(fake_policy)
        else:
            be = make_backend(MindConfig.load(home.config_path).route_backend("interactive", "accept"))
        return {"interactive": be, "background": be}

    # ---- 1. the catalog -------------------------------------------------------------------------------
    def check_catalog(self) -> None:
        ids = BUILTINS.ids()
        data = report(BUILTINS, Composite(), genome=Genome())["catalog"]
        listed = [f["id"] for f in data]
        by_kind = {k: BUILTINS.ids(k) for k in ("env", *KERNEL_KINDS)}
        lines = [f"  {fid:<12} {BUILTINS.get(fid).kind:<10} {ftype(BUILTINS.get(fid))}" for fid in ids]
        print("\n".join(lines))
        typed = all(
            f["requires"] == [r.to_dict() for r in BUILTINS.get(f["id"]).type()[0]]
            and f["provides"] == [i.to_dict() for i in BUILTINS.get(f["id"]).type()[1]]
            for f in data
            if f["id"] != "kernel"
        )
        kernel_members = all(by_kind[k] for k in KERNEL_KINDS)
        self.check(
            "1 catalog: every functor with its type",
            listed == sorted([*ids, "kernel"]) and typed and kernel_members and set(by_kind["env"]) == KNOWN_ENVS,
            f"{len(ids)} functors + the kernel's type; environments {len(by_kind['env'])}; "
            + "; ".join(f"{k}: {', '.join(v)}" for k, v in by_kind.items() if k != "env"),
        )

    # ---- 2. static check vs the instantiated composition ------------------------------------------------
    def check_static_vs_instances(self) -> Any:
        mind = build_mind(self.sora, journal=self.journal(self.sora), ledger=self.ledger, xirang=xirang_standin())
        plan = mind.plan()
        typed = mind.static_plan()  # the catalog's functors, the kernel and the pre-built members: one typed plan
        enabled, available = mind.config.envs, list(mind.config.get("envs.available", []))
        problems: list[str] = []
        try:
            mind.genome.checked(enabled, available, mind.tunables(), binds=mind.binds, plan=typed)
        except GenomeError as exc:
            problems.append(f"Genome.checked: {exc}")
        try:
            Composite.check(typed, mind.binds)
        except ValueError as exc:
            problems.append(f"Composite.check: {exc}")
        members = {m.name for m in mind.composition.modules}
        absent = sorted(n for n in plan if n not in members)
        realized = {n: f for n, f in typed.items() if n not in absent}
        expected = Composite.resolve_plan(realized, mind.binds)  # static bindings, from the types alone
        actual = {k: target(v) for k, v in mind.composition.bindings.items()}
        same_members = set(realized) == members
        same_bindings = expected == actual
        self.check(
            "2 static check and instantiated composition agree",
            not problems and same_members and same_bindings,
            f"plan {len(plan)} instances (absent in this run: {absent or 'none'}); members "
            f"{sorted(members)}; {len(actual)} bindings, same as the static resolution: {same_bindings}; "
            f"problems: {problems or 'none'}",
        )
        return mind

    # ---- 3 + 4 (+ 8): the running lab mind --------------------------------------------------------------
    async def check_lab(self) -> None:
        spy = SpyCatalog(BUILTINS)
        mind = build_mind(
            self.lab, backends=self.backends(self.lab), heartbeat_seconds=0, journal=self.journal(self.lab),
            ledger=self.ledger, catalog=spy,
        )  # fmt: skip
        spy.applied.clear()  # the applications of the initial build are not what check 3 is about
        await mind.start()
        try:
            await self._check_refused_at_propose(mind, spy)
            await self._check_codec_hotplug(mind)
        finally:
            await mind.stop()

    async def _check_refused_at_propose(self, mind, spy: SpyCatalog) -> None:
        design = mind.env.get("design")
        out = await design.act("propose", {"add_envs": ["social"], "reason": "to talk with Yui and Nana"})
        applied_at_refusal = list(spy.applied)
        direct: str | None = None
        try:
            Genome(envs_added=("social",)).checked(LAB_ENABLED, LAB_AVAILABLE, {}, catalog=spy)
        except GenomeError as exc:
            direct = str(exc)
        applied_direct = list(spy.applied)
        ok_both = await design.act("propose", {"add_envs": ["identity", "social"], "reason": "with identity"})
        self.check(
            "3 social without identity is refused at propose time, before any instance",
            out.is_error
            and "requires identity" in out.content
            and not applied_at_refusal
            and direct is not None
            and "requires identity" in direct
            and not applied_direct
            and not ok_both.is_error
            and set(spy.applied) == {"identity", "social"},
            f"design__propose: {out.content.splitlines()[0]!r}; Genome.checked: {direct!r}; functors applied "
            f"before the refusal: {applied_at_refusal or 'none'}; the dry run of identity+social then applied "
            f"{spy.applied}",
        )

    async def _check_codec_hotplug(self, mind) -> None:
        design = mind.env.get("design")
        before = {m.name: m for m in mind.composition.modules}
        proposed = await design.act("propose", {"codec": "meta", "reason": "one call tool is cheaper"})
        pid = re.search(r"proposal (p\d+)", proposed.content)
        committed = await design.act("commit", {"proposal": pid.group(1) if pid else "?"})
        unchanged_until_boundary = mind.composition.get("codec") is before["codec"]
        notes = await mind.replan()
        after = {m.name: m for m in mind.composition.modules}
        replaced = isinstance(before["codec"], NativeCodec) and isinstance(after["codec"], MetaCodec)
        kept = [n for n in before if n != "codec" and after.get(n) is before[n]]
        rebound = mind.harness.bound["codec"] is after["codec"] and mind.harness.codec is after["codec"]
        structure = (
            set(after) == set(before)
            and replaced
            and len(kept) == len(before) - 1
            and rebound
            and after["kernel"] is mind.kernel
            and mind.genome.codec == "meta"
            and mind.plan()["codec"] == "meta"
        )
        self.check(
            "4a codec hot-plug: one member replaced, the rest kept",
            not proposed.is_error and not committed.is_error and unchanged_until_boundary and structure,
            f"genome v{mind.genome.version}; notes {notes}; codec {type(before['codec']).__name__} -> "
            f"{type(after['codec']).__name__}; members kept by identity: {len(kept)}/{len(before) - 1}",
        )
        # one wake over the new codec
        mind.inbox.put(Perception("user", "message", "message", {"text": ASK_HELLO}, Trust.OWNER), wake=True)
        ep = await mind.wake(mind.inbox.drain("w-accept"))
        tools = last_tools(self.runs, self.lab.path.name)
        actions = [a.name for a in ep.actions]
        label = "8 real wake over the meta codec" if self.real else "4b fake wake over the meta codec"
        self.check(
            label,
            tools == [META_TOOL] and ep.error is None and ep.steps >= 1,
            f"backend {ep.model}; wire tools {tools}; steps {ep.steps}; actions {actions}; "
            f"cost ${ep.cost_usd:.4f}; error {ep.error}",
        )

    # ---- 5. generative functors, a second social instance -------------------------------------------------
    def check_generative(self) -> None:
        config = MindConfig.load(self.twin.config_path)
        a = BUILTINS.apply("social", Args("social", config, self.twin, functor="social"))
        b = BUILTINS.apply("social", Args("social_b", config, self.twin, functor="social"))
        two = a is not b and type(a) is type(b) and (a.name, b.name) == ("social", "social_b")
        mind = build_mind(self.twin, profile="test", journal=self.journal(self.twin), ledger=self.ledger)
        comp = mind.composition
        s1, s2, idn = comp.get("social"), comp.get("social2"), comp.get("identity")
        shared = (
            s1 is not None
            and s2 is not None
            and s1 is not s2
            and type(s1) is type(s2)
            and s1.bound["identity"] is idn
            and s2.bound["identity"] is idn
        )
        plan = mind.plan()
        bindings = [b for b in report_mind(mind)["composition"]["bindings"] if b["interface"] == "identity"]
        self.check(
            "5 generative functors: two instances, one shared identity",
            two and shared and plan.get("social2") == "social" and len(bindings) == 2,
            f"apply twice: distinct {a is not b}; plan social={plan.get('social')}, social2={plan.get('social2')}; "
            f"identity bindings {[(x['instance'], x['to']) for x in bindings]}",
        )

    # ---- 6. the CLI report ---------------------------------------------------------------------------------
    def check_cli(self, mind) -> None:
        env = {**os.environ, "MINDFORM_HOME": str(self.root), "MINDFORM_RUNS": str(self.runs)}
        cmd = [sys.executable, "-m", "mindform.cli", "modules", self.sora.path.name]
        runs = [subprocess.run([*cmd, "--json"], cwd=REPO_ROOT, env=env, capture_output=True) for _ in range(2)]
        text = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True)
        outs = [r.stdout for r in runs]
        identical = outs[0] == outs[1] and all(r.returncode == 0 for r in runs)
        # since M11 the command prints schema 2 (every mind, with its plan and genome history); the composition
        # of the mind is the schema 1 report's, so the in-process report is compared member for member
        data = json.loads(outs[0] or b"{}")
        entry = data.get("minds", {}).get(self.sora.path.name, {})
        in_process = report_mind(mind)
        same = entry.get("composition") == in_process["composition"] and entry.get("genome") == in_process["genome"]
        order = entry.get("composition", {}).get("order", [])
        listed = [n for n in order if re.search(rf"^{re.escape(n)}\s", text.stdout, re.M)]
        self.check(
            "6 `mindform modules --json` is byte-identical; the text form lists every member",
            identical and same and text.returncode == 0 and bool(order) and listed == order,
            f"{len(outs[0])} bytes x2 identical: {identical}; schema {data.get('schema')}; equals the in-process "
            f"report: {same}; {len(listed)}/{len(order)} members in the text form; "
            f"genome v{entry.get('genome', {}).get('version')}; stderr {runs[0].stderr.decode()[-200:]!r}",
        )

    # ---- 7. the suite and ruff -----------------------------------------------------------------------------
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
            [sys.executable, "-m", "ruff", "check", "src", "tests", "scripts"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        fmt = subprocess.run(
            [sys.executable, "-m", "ruff", "format", "--check", "src", "tests", "scripts"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        (self.runs / "pytest.log").write_text(py.stdout + py.stderr, encoding="utf-8")
        self.check(
            "7 pytest + ruff",
            py.returncode == 0 and lint.returncode == 0 and fmt.returncode == 0 and counts.get("passed", 0) > 0,
            f"pytest {counts or tail.strip()!r} (exit {py.returncode}); ruff check exit {lint.returncode} "
            f"({lint.stdout.strip().splitlines()[-1] if lint.stdout.strip() else lint.stderr.strip()[-120:]}); "
            f"ruff format --check exit {fmt.returncode}",
        )

    async def run(self) -> bool:
        self.check_catalog()
        sora = self.check_static_vs_instances()
        await self.check_lab()
        self.check_generative()
        self.check_cli(sora)
        self.check_suite()
        spent = self.ledger.total() - self.spend0
        ok = all(r[1] for r in self.results)
        (self.runs / "report.json").write_text(
            json.dumps(
                {"real": self.real, "results": self.results, "spend_usd": round(spent, 4)}, ensure_ascii=False, indent=2
            ),  # fmt: skip
            encoding="utf-8",
        )
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · LLM spend ${spent:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="check 8: one wake with the real backend (accept profile)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary minds after a passing fake run")
    ap.add_argument("--no-suite", action="store_true", help="skip check 7 (pytest + ruff)")
    a = ap.parse_args()
    if a.real and not os.environ.get("ANTHROPIC_API_KEY_MAIN"):
        print("[FAIL] --real needs ANTHROPIC_API_KEY_MAIN in the environment (run via `bash -ic '...'`)")
        return 1
    return 0 if asyncio.run(Scenario(a.real, a.keep, not a.no_suite).run()) else 1


if __name__ == "__main__":
    sys.exit(main())
