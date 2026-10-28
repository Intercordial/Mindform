"""M1 acceptance: environment composition, communication environment, a partner mind.

    uv run python scripts/accept_m1.py                       # fake backend, fast clock
    bash -ic 'uv run python scripts/accept_m1.py --real'     # Claude Opus 5.5, real clock

Checks (docs/instruction.md, M1):
  1. two minds message each other without human intervention for at least 5 wakes
  2. afterwards each one's memory notes have an entry about the other
  3. composition unit tests: namespace conflicts raise; composing with the empty environment changes nothing
  4. with the communication environment unplugged, a mind still runs with only time and user (and self)

The conversation is seeded by an alarm in Sora's time state ("we agreed to write an autumn song with Yui, one line
each, eight lines"), so nobody intervenes during the run and no memory note about the partner exists beforehand.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock, ScaledClock
from mindform.config import MindConfig
from mindform.env.user import QueueFrontend
from mindform.house import House
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir

PARTNER = {"sora": ("yui", "结衣"), "yui": ("sora", "空")}
SEED = "和小铃约好的：今天一起写一首关于秋天的歌，一人一句轮流写，写满八句为止，由我起头。现在去找她开始吧。"


def fake_policy(me: str):
    other, _ = PARTNER[me]
    state = {"lines": 0, "noted": False}

    def policy(req: LLMRequest) -> FakeReply:
        if not req.first_step:
            return FakeReply()
        percs = req.latest("perceptions").content
        if "time.alarm" in percs and "秋天的歌" in percs:
            state["lines"] += 1
            return FakeReply(calls=[("social__send", {"to": other, "text": "第1句：枫叶把风染成了橙色"})])
        m = re.findall(r"第(\d)句", percs)
        if "social.message" in percs and m:
            n = int(m[-1])
            calls = []
            if n < 8:
                calls.append(("social__send", {"to": other, "text": f"第{n + 1}句：（{me}写的歌词）"}))
            if n >= 6 and not state["noted"]:
                state["noted"] = True
                calls.append(
                    (
                        "self__write",
                        {
                            "path": f"memory/notes/{other}.md",
                            "content": f"---\nname: {other}\ndescription: 伙伴\ntype: about-other\n"
                            f"---\n{other} 和我一起写了秋天的歌。\n",
                        },
                    )
                )
            return FakeReply(calls=calls)
        if "user.message" in percs:
            return FakeReply(calls=[("user__say", {"text": "我在呢！"})])
        return FakeReply()

    return policy


class Scenario:
    def __init__(self, real: bool, keep: bool) -> None:
        self.real = real
        self.keep = keep
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_m1" / stamp
            self.runs = runs_dir() / "accept_m1" / stamp
            self.ledger = Ledger()
            self.heartbeat = 120.0
            self.clock = Clock()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_m1_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
            self.heartbeat = 600.0
            self.clock = ScaledClock(30.0)
        self.homes = {n: birth(n, owner="Yingte", root=self.root / "minds") for n in ("sora", "yui")}
        self.journals = {n: Journal(n, root=self.runs) for n in self.homes}
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def backends(self, name: str):
        if not self.real:
            be = FakeBackend(fake_policy(name))
            return {"interactive": be, "background": be}
        spec = MindConfig.load(self.homes[name].config_path).route_backend("interactive", "accept")
        be = make_backend(spec)
        return {"interactive": be, "background": be}

    def seed_alarm(self) -> None:
        state = self.homes["sora"].state_dir / "time"
        state.mkdir(parents=True, exist_ok=True)
        due = self.clock.now() + (20 if self.real else 30)
        data = {
            "last_heartbeat": None,
            "heartbeats": 0,
            "alarms": [{"id": "alarm-seed", "due": due, "note": SEED, "set_at": self.clock.now() - 3600}],
        }
        (state / "time.json").write_text(json.dumps(data))

    def notes_about_other(self, name: str) -> list[str]:
        other, short = PARTNER[name]
        hits = []
        for p in self.homes[name].ontology.files("memory/notes/**/*.md"):
            text = p.read_text(encoding="utf-8")
            if other in text.lower() or short in text:
                hits.append(p.name)
        return hits

    async def run(self) -> bool:
        before = {n: self.notes_about_other(n) for n in self.homes}
        self.seed_alarm()
        house = House(
            list(self.homes.values()),
            relay_port=0,
            heartbeat_seconds=self.heartbeat,
            clock=self.clock,
            backends={n: self.backends(n) for n in self.homes},
            journals=self.journals,
            ledger=self.ledger,
        )
        await house.start()
        minds = house.minds
        t_limit = 900 if self.real else 30

        def msg_wakes() -> int:
            return sum(
                1
                for m in minds.values()
                for ep in m.history.all()
                if any(p["source"] == "social" for p in ep["perceptions"])
            )

        try:
            await until(lambda: msg_wakes() >= 5, t_limit)
            # give both a quiet moment (and, in real mode, a heartbeat) to tend memory
            if self.real:
                hb0 = {n: m.env.get("time").heartbeats for n, m in minds.items()}
                await until(
                    lambda: (
                        all(m.env.get("time").heartbeats > hb0[n] for n, m in minds.items())
                        and not any(m.busy for m in minds.values())
                    ),
                    400,
                )
            else:
                await until(lambda: all(self.notes_about_other(n) for n in self.homes), 15)
            await until(lambda: not any(m.busy for m in minds.values()), 120)
        finally:
            await house.stop()
        n_msg = msg_wakes()
        senders = {
            n: sum(1 for ep in m.history.all() for a in ep["actions"] if a["name"] == "social.send")
            for n, m in minds.items()
        }
        self.check(
            "1 unattended exchange",
            n_msg >= 5 and all(senders.values()),
            f"{n_msg} wakes triggered by partner messages; messages sent: {senders}",
        )
        after = {n: self.notes_about_other(n) for n in self.homes}
        new = {n: sorted(set(after[n]) - set(before[n])) or after[n] for n in self.homes}
        self.check(
            "2 memory of each other",
            all(after.values()) and not any(before.values()),
            f"notes mentioning the partner: {new}",
        )

        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                str(REPO_ROOT / "packages" / "kit" / "kit_tests" / "test_compose.py"),
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        last = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-200:]
        self.check("3 composition tests", r.returncode == 0, last)

        await self.unplugged()
        spent = self.ledger.total() - self.spend0
        ok = all(r[1] for r in self.results)
        self.runs.mkdir(parents=True, exist_ok=True)
        (self.runs / "report.json").write_text(
            json.dumps(
                {"real": self.real, "results": self.results, "spend_usd": round(spent, 4)}, ensure_ascii=False, indent=2
            )
        )
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · spend ${spent:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok

    async def unplugged(self) -> None:
        from mindform.house_catalog import build_mind

        fe = QueueFrontend()
        if self.real:
            be = self.backends("sora")
        else:
            fb = FakeBackend(
                lambda req: (
                    FakeReply()
                    if not req.first_step
                    else FakeReply(calls=[("user__say", {"text": "我在呢，只是现在联系不上伙伴们。"})])
                )
            )
            be = {"interactive": fb, "background": fb}
        mind = build_mind(
            self.homes["sora"],
            frontends=[fe],
            backends=be,
            clock=self.clock,
            heartbeat_seconds=0,
            journal=self.journals["sora"],
            ledger=self.ledger,
            without=["social"],
        )
        await mind.start()
        try:
            await until(lambda: fe._on_message is not None, 5)
            fe.send("小空来，你现在还好吗？")
            reply = await fe.next_reply(300 if self.real else 10)
            await until(lambda: not mind.busy, 300)
        finally:
            await mind.stop()
        modules = [m.name for m in mind.env.modules]
        last = self.journals["sora"].last_calls(1)[0]
        stubs = next((s["content"] for s in last["segments"] if s["key"] == "actions"), "")
        offered = re.findall(r"^([a-z_]+)\.[a-z_]+\(", stubs, re.M)  # the action stubs' environments
        ok = "social" not in modules and "social" not in offered and last["tools"] == ["call"] and bool(reply)
        self.check("4 unplugged communication", ok, f"modules {modules}; reply: {reply}")


async def until(cond, timeout: float) -> None:
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            raise TimeoutError(f"condition not met within {timeout:.0f} s")
        await asyncio.sleep(0.05)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    sc = Scenario(a.real, a.keep)
    try:
        return 0 if asyncio.run(sc.run()) else 1
    except TimeoutError as exc:
        print(f"[FAIL] scenario timed out: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
