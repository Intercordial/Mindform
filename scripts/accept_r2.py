"""R2 acceptance: a mind is the fixed point of its definition (docs/design/R2.md §11; spec/definition.md, design.md).

    uv run python scripts/accept_r2.py                       # fake backend (offline, free)
    bash -ic 'uv run python scripts/accept_r2.py --real'     # check 9 with the real backend of the accept profile

Minds are born from prefab/sora into a temporary root (var/accept_r2/<stamp> with --real), trimmed to
time, user, self and design (library and board available, the library allowed twice).

Checks:
  1. the wire is one `call` tool and the catalog has no native codec; `[llm] tools = "native"` is ignored with a
     warning
  2. the definition language: errors name their line and column (a string for an identity, a later def, a loop);
     a higher-order definition (a def taking a functor) type-checks
  3. the fixed point: version 0 is `return operator(me)` and composes the operator's design; `design` is bound to
     the kernel's `mind` interface, which refuses every call until the mind has started
  4. a redesign end to end (scripted mind): show, propose a whole definition with a higher-order def, trial (nothing
     executed), commit; pending within the wake, in effect at the next boundary (two library instances); rollback
  5. the operator's bounds hold at propose time: a functor not available, a model off the white list, a raised
     activation cap, removing design, design bound to another mind
  6. the operator's later change reaches a definition written on `operator(me)`: board enabled -> board added,
     the mind's own library kept
  7. an M6 genome (with codec = "native") is read as a definition: extend(operator(me), add=[library()])
  8. the organizer policy belongs to the design: self.write of organizer.toml is refused; design.propose(organizer=)
     and commit put it in effect (organizer.toml mirrors it) at the next wake boundary
  9. with --real: the owner asks Sora to add the library and to be a bit more active by day, trying first; she uses
     the design environment herself (show / propose / trial / commit) and the next stage has the library
 10. the full test suite passes and ruff is clean
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

import tomli_w

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock, ScaledClock
from mindform.codec import META_TOOL
from mindform.config import MindConfig
from mindform.definition.syntax import DefinitionError
from mindform.env.user import QueueFrontend
from mindform.house_catalog import BUILTINS, build_mind
from mindform.journal import Journal
from mindform.llm.base import AssistantTurn, LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import ORGANIZER_PATH, MindHome, birth
from mindform.paths import REPO_ROOT, runs_dir

ENABLED = ["time", "user", "self", "design"]
AVAILABLE = ["library", "board"]
ASK_REDESIGN = "R2 验收：请按脚本改造自己。"
ASK_REAL = (
    "小空，给你自己加上书架（library 环境），白天也稍微主动一点（把 time.active_every 调成 2）。"
    "先用 design 试运行看看效果，觉得可以再提交。弄好了用一句话告诉我。"
)
HIGHER_ORDER = '''
def shelves(f: Fn[[], Env]) -> list[Env]:
    """Two instances of one functor: generative application."""
    return [f(name="shelf_a"), f(name="shelf_b")]

def mind(me: Self) -> Mind:
    return extend(operator(me), add=shelves(library))
'''


def scripted(req: LLMRequest) -> FakeReply:
    """The scripted stand-in of check 4: one design action per step, then a word to the owner."""
    seg = req.latest("perceptions")
    if seg is None or ASK_REDESIGN not in seg.content:
        return FakeReply(text="(rest)") if req.first_step else FakeReply()
    step = sum(isinstance(t, AssistantTurn) for t in req.current_turns)
    plan = [
        [("design.show", {})],
        [("design.propose", {"definition": HIGHER_ORDER, "reason": "two shelves of books"})],
        [("design.trial", {"proposal": "p1"})],
        [("design.commit", {"proposal": "p1"})],
        [("user.say", {"text": "改好了，下次醒来就有两个书架。"})],
    ]
    return FakeReply(calls=plan[step]) if step < len(plan) else FakeReply()


def edit_config(home: MindHome, fn) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    fn(data)
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


def trim(home: MindHome, enabled=ENABLED, available=AVAILABLE, **extra) -> None:
    def fn(d: dict) -> None:
        d["envs"] = {"enabled": list(enabled), "available": list(available)}
        d["definition"] = {"instances": {"library": 2}}
        d.update(extra)

    edit_config(home, fn)


class Scenario:
    def __init__(self, real: bool, keep: bool, suite: bool) -> None:
        self.real, self.keep, self.suite = real, keep, suite
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_r2" / stamp
            self.runs = runs_dir() / "accept_r2" / stamp
            self.ledger = Ledger()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_r2_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
        self.runs.mkdir(parents=True, exist_ok=True)
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()
        self.n = 0

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    def home(self, enabled=ENABLED, available=AVAILABLE, **extra) -> MindHome:
        self.n += 1
        h = birth(f"sora-{self.n}", prefab="sora", owner="Yingte", root=self.root / "minds")
        trim(h, enabled, available, **extra)
        return h

    def mind(self, home: MindHome, policy=scripted, *, frontends=None):
        be = FakeBackend(policy)
        return build_mind(
            home, backends={"interactive": be, "background": be}, clock=ScaledClock(60.0), heartbeat_seconds=0,
            journal=Journal(home.path.name, root=self.runs), ledger=self.ledger, frontends=frontends,
        ), be  # fmt: skip

    # ---- 1 ---------------------------------------------------------------------------------------------
    async def check_wire(self) -> None:
        h = self.home()
        edit_config(h, lambda d: d["llm"].__setitem__("tools", "native"))
        records: list[str] = []
        handler = logging.Handler()
        handler.emit = lambda r: records.append(r.getMessage())  # type: ignore[method-assign]
        logging.getLogger("mindform.mind").addHandler(handler)
        try:
            mind, be = self.mind(h, lambda r: FakeReply(calls=[("user.say", {"text": "hi"})]) if r.first_step
                                 else FakeReply())  # fmt: skip
        finally:
            logging.getLogger("mindform.mind").removeHandler(handler)
        await mind.start()
        try:
            from mindform.perception import Perception, Trust

            mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
            await mind.wake(mind.inbox.drain("w-wire"))
        finally:
            await mind.stop()
        tools = [t.name for t in be.requests[0].tools]
        warned = any("tools = 'native' is ignored" in r for r in records)
        self.check(
            "1 one call tool, no native codec",
            BUILTINS.ids("codec") == ["meta"] and tools == [META_TOOL] and warned,
            f"codecs {BUILTINS.ids('codec')}; wire tools {tools}; warning for tools = native: {warned}",
        )

    # ---- 2 + 3 -------------------------------------------------------------------------------------------
    async def check_language_and_knot(self) -> None:
        h = self.home()
        mind, _ = self.mind(h)
        design = mind.env.get("design")
        before = None
        try:
            _ = mind.kernel.definition
        except DefinitionError as exc:
            before = str(exc)
        await mind.start()
        try:
            d = mind.designer
            bad = {
                "a string for an identity": "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[social('x')])",
                "a later def": "def mind(me: Self) -> Mind:\n    return later(me)",
                "a loop": "def mind(me: Self) -> Mind:\n    for x in []:\n        pass\n    return operator(me)",
            }  # fmt: skip
            said = {}
            for what, src in bad.items():
                try:
                    d.check(src)
                    said[what] = "accepted"
                except (DefinitionError, ValueError) as exc:
                    said[what] = str(exc)
            positioned = all(s.startswith("line ") for s in said.values())
            ho = None
            try:
                d.check(HIGHER_ORDER)
            except (DefinitionError, ValueError) as exc:
                ho = str(exc)
            self.check(
                "2 the language: positioned errors; a higher-order def type-checks",
                positioned and ho is None,
                "; ".join(f"{k}: {v.splitlines()[0][:90]!r}" for k, v in said.items())
                + f"; higher-order: {ho or 'ok'}",
            )
            defn = mind.definition
            self.check(
                "3 the fixed point: v0 = operator(me), design bound to the kernel, me refused before start",
                defn.version == 0
                and "return operator(me)" in defn.source
                and design.bound.get("mind") is mind.kernel
                and before is not None
                and "not started" in before
                and sorted(mind.planned_envs()) == sorted(ENABLED),
                f"v{defn.version}: {defn.source.splitlines()[-1].strip()!r}; design.mind -> "
                f"{getattr(design.bound.get('mind'), 'name', None)}; before start: {before!r}; envs {mind.planned_envs()}",
            )
        finally:
            await mind.stop()

    # ---- 4 + 5 + 6 ---------------------------------------------------------------------------------------
    async def check_redesign(self) -> None:
        h = self.home()
        fe = QueueFrontend()
        mind, be = self.mind(h, frontends=[fe])
        await mind.start()
        try:
            while fe._on_message is None:
                await asyncio.sleep(0.02)
            fe.send(ASK_REDESIGN)
            reply = await fe.next_reply(30)
            while mind.busy:
                await asyncio.sleep(0.05)
            ep = mind.history.all()[-1]
            acts = [a["name"] for a in ep["actions"]]
            results = {a["name"]: a["result"] for a in ep["actions"]}
            pending = mind.designer.pending
            within = mind.env.get("shelf_a") is None and pending is not None and mind.definition.version == 0
            await mind.replan()
            two = mind.env.get("shelf_a") is not None and mind.env.get("shelf_b") is not None
            trial_ok = "nothing was said or done" in results.get("design.trial", "")
            design = mind.env.get("design")
            back = await design.act("rollback", {"version": 0, "reason": "acceptance: back to the operator's"})
            await mind.replan()
            gone = mind.env.get("shelf_a") is None
            self.check(
                "4 redesign end to end: show, propose (higher-order), trial, commit, next stage, rollback",
                acts == ["design.show", "design.propose", "design.trial", "design.commit", "user.say"]
                and trial_ok
                and within
                and two
                and not back.is_error
                and gone
                and bool(reply),
                f"actions {acts}; pending within the wake: {within}; two shelves after the boundary: {two}; "
                f"trial: {results.get('design.trial', '')[:80]!r}; rollback: {back.content!r}; gone again: {gone}",
            )
            # 5. bounds at propose time
            base = "def mind(me: Self) -> Mind:\n    return extend(operator(me), {})"
            cases = {
                "not available": base.format("add=[computer()]"),
                "model off the white list": base.format('llm={"background": anthropic(model="claude-opus-5-5")}'),
                "raised activation cap": base.format("harness=harness(budget_interactive=5.0)"),
                "removing design": base.format('remove=["design"]'),
                "design bound to another mind": base.format("add=[design(operator(me), name='d2')]"),
            }
            refused = {}
            for what, src in cases.items():
                out = await design.act("propose", {"definition": src, "reason": "acceptance"})
                refused[what] = (out.is_error, out.content.splitlines()[0][:100])
            self.check(
                "5 the operator's bounds hold at propose time",
                all(e for e, _ in refused.values()),
                "; ".join(f"{k}: {m!r}" for k, (_, m) in refused.items()),
            )
            # 6. the operator's later change through operator(me)
            out = await design.act("propose", {"add": ["library"], "reason": "my own library"})
            await design.act("commit", {"proposal": out.content.split()[1]})
            await mind.replan()
            trim(h, [*ENABLED, "board"], ["library"])
            notes = await mind.replan()
            followed = mind.env.get("board") is not None and mind.env.get("library") is not None
            self.check(
                "6 the operator's change reaches extend(operator(me), ...)",
                followed and "extend(operator(me), add=[library()])" in mind.definition.source,
                f"board {mind.env.get('board') is not None}, library {mind.env.get('library') is not None}; "
                f"definition {mind.definition.source.splitlines()[-1].strip()!r}; notes {notes[:2]}",
            )
        finally:
            await mind.stop()

    # ---- 7 -----------------------------------------------------------------------------------------------
    def check_migration(self) -> None:
        h = self.home()
        g = h.ontology.root / "genome"
        g.mkdir(parents=True, exist_ok=True)
        (g / "v1.toml").write_text('version = 1\ncodec = "native"\nreason = "M6: books"\n[envs]\nadded = ["library"]\n'
                                   'removed = []\n[tunables]\n', encoding="utf-8")  # fmt: skip
        (g / "current").write_text("1", encoding="utf-8")
        mind, _ = self.mind(h)
        src = mind.definition.source
        self.check(
            "7 an M6 genome is read as a definition",
            mind.definition.version == 1
            and "extend(operator(me), add=[library()])" in src
            and mind.env.get("library") is not None,
            f"v{mind.definition.version} ({mind.definition.reason!r}): {src.splitlines()[-1].strip()!r}; "
            f"library {mind.env.get('library') is not None}",
        )

    # ---- 8 -----------------------------------------------------------------------------------------------
    async def check_policy(self) -> None:
        h = self.home()
        mind, be = self.mind(h, lambda r: FakeReply())
        await mind.start()
        try:
            policy = h.ontology.read(ORGANIZER_PATH)
            refused = await mind.env.get("self").act("write", {"path": ORGANIZER_PATH, "content": policy})
            h.ontology.write("self/r2.md", "R2 acceptance marker")
            new = policy + '\n[[segments]]\nkey = "r2"\ntier = "dynamic"\nsource = "file:self/r2.md"\n'
            out = await mind.env.get("design").act("propose", {"organizer": new, "reason": "a marker segment"})
            await mind.env.get("design").act("commit", {"proposal": "p1"})
            same_now = h.ontology.read(ORGANIZER_PATH) == policy
            await mind.replan()
            mirrored = h.ontology.read(ORGANIZER_PATH) == new
            from mindform.perception import Perception, Trust

            mind.inbox.put(Perception("user", "message", "message", {"text": "hi"}, Trust.OWNER), wake=True)
            await mind.wake(mind.inbox.drain("w-policy"))
            marker = any("R2 acceptance marker" in s.content for s in be.requests[-1].segments)
            self.check(
                "8 the organizer policy belongs to the design",
                refused.is_error and not out.is_error and same_now and mirrored and marker,
                f"self.write refused: {refused.is_error}; proposal ok: {not out.is_error}; unchanged until the "
                f"boundary: {same_now}; mirrored after: {mirrored}; in the next wake's context: {marker}",
            )
        finally:
            await mind.stop()

    # ---- 9 -----------------------------------------------------------------------------------------------
    async def check_real(self) -> None:
        h = self.home()
        fe = QueueFrontend()
        spec = MindConfig.load(h.config_path).route_backend("interactive", "accept")
        be = make_backend(spec)
        mind = build_mind(  # heartbeats on (so their parameters are hers to tune), too slow to fire during the check
            h, backends={"interactive": be, "background": be}, clock=Clock(), heartbeat_seconds=3600,
            journal=Journal(h.path.name, root=self.runs), ledger=self.ledger, frontends=[fe],
        )  # fmt: skip
        spend = self.ledger.total()
        await mind.start()
        try:
            while fe._on_message is None:
                await asyncio.sleep(0.05)
            fe.send(ASK_REAL)
            reply = await fe.next_reply(600)
            while mind.busy or mind.inbox.wake_event.is_set():
                await asyncio.sleep(0.5)
            acts = [a["name"] for e in mind.history.all() for a in e["actions"]]
            await mind.replan()
            defn = mind.definition
            tuned = defn.checked.run.members["time"].args.get("active_every")
            ok = (
                "design.propose" in acts
                and "design.commit" in acts
                and defn.version >= 1
                and mind.env.get("library") is not None
                and tuned == 2
            )
            self.check(
                "9 real: Sora redesigns herself",
                ok,
                f"backend {spec}; actions {acts}; trial used: {'design.trial' in acts}; design v{defn.version} "
                f"({defn.reason!r}): {defn.source.splitlines()[-1].strip()!r}; active_every {tuned}; library "
                f"{mind.env.get('library') is not None}; reply {reply!r}; spend ${self.ledger.total() - spend:.4f}",
            )
        finally:
            await mind.stop()

    # ---- 10 ----------------------------------------------------------------------------------------------
    def check_suite(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")}
        py = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=REPO_ROOT,
                            capture_output=True, text=True, env=env)  # fmt: skip
        tail = py.stdout.strip().splitlines()[-1] if py.stdout.strip() else py.stderr[-200:]
        lint = subprocess.run([sys.executable, "-m", "ruff", "check", "src", "tests"], cwd=REPO_ROOT,
                              capture_output=True, text=True)  # fmt: skip
        self.check("10 pytest + ruff", py.returncode == 0 and lint.returncode == 0,
                   f"pytest: {tail}; ruff exit {lint.returncode}")  # fmt: skip

    async def run(self) -> bool:
        await self.check_wire()
        await self.check_language_and_knot()
        await self.check_redesign()
        self.check_migration()
        await self.check_policy()
        if self.real:
            await self.check_real()
        if self.suite:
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
    ap.add_argument("--real", action="store_true", help="check 9 with the real backend (accept profile)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary minds after a passing fake run")
    ap.add_argument("--no-suite", action="store_true", help="skip check 10 (pytest + ruff)")
    a = ap.parse_args()
    if a.real and not os.environ.get("ANTHROPIC_API_KEY_MAIN"):
        print("[FAIL] --real needs ANTHROPIC_API_KEY_MAIN in the environment (run via `bash -ic '...'`)")
        return 1
    return 0 if asyncio.run(Scenario(a.real, a.keep, not a.no_suite).run()) else 1


if __name__ == "__main__":
    sys.exit(main())
