"""M0 acceptance: the core loop (text only).

    uv run python scripts/accept_m0.py            # fake backend, fast clock, temp dirs
    bash -ic 'uv run python scripts/accept_m0.py --real'   # Claude Opus 5.5, real clock, logs in runs/accept_m0/

Checks (docs/instruction.md, M0):
  1. tell the mind "my cat is called 团子", stop the process
  2. restart, wait for a heartbeat: the mind writes a diary entry
  3. ask "what is my cat called": the answer is correct
  4. the mind sets an alarm two minutes ahead with time.set_alarm and is woken by it
  5. between two consecutive heartbeats the stable segments are byte-identical;
     with --real the second wake's cache hit rate is > 80% (from API usage)
  6. five messages arriving while the mind is thinking are delivered together, in order, none lost
     (since R1 they join the running conversation between two steps instead of waiting for the next wake)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock, ScaledClock
from mindform.config import MindConfig
from mindform.env.base import Tier
from mindform.env.user import QueueFrontend
from mindform.house_catalog import build_mind
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import MindHome, birth
from mindform.paths import REPO_ROOT, runs_dir

CAT_RE = re.compile(r"猫叫(?!什么)([^\s，。！？,.!?：:]{1,6})")


# ---- a scripted stand-in mind for the offline run -----------------------------------------------------------


def fake_policy(req: LLMRequest) -> FakeReply:
    if not req.first_step:
        return FakeReply()
    percs = req.latest("perceptions").content
    context = "\n".join(s.content for s in req.segments if s.key != "perceptions")
    msgs = [line.split("«", 1)[1].rsplit("»", 1)[0] for line in percs.splitlines() if "user.message" in line]
    if msgs:
        joined = " | ".join(msgs)
        if m := CAT_RE.search(joined):
            return FakeReply(
                calls=[
                    ("user__say", {"text": f"记住啦，你的猫叫{m.group(1)}！"}),
                    (
                        "self__write",
                        {
                            "path": "memory/notes/owner-cat.md",
                            "content": f"---\nname: owner-cat\ndescription: 主人的猫\ntype: about-other\n---\n主人的猫叫{m.group(1)}。\n",
                        },
                    ),
                    (
                        "self__append",
                        {"path": "memory/MEMORY.md", "content": "- [owner-cat](notes/owner-cat.md) 主人的猫的名字\n"},
                    ),
                ]
            )
        if "猫叫什么" in joined:
            m = CAT_RE.search(context)
            return FakeReply(calls=[("user__say", {"text": f"你的猫叫{m.group(1)}呀。" if m else "我不记得了……"})])
        if "闹钟" in joined:
            return FakeReply(
                calls=[
                    ("time__set_alarm", {"delay_seconds": 120, "at": "", "note": "去看看窗外"}),
                    ("user__say", {"text": "好的，两分钟后我会被闹钟叫醒～"}),
                ]
            )
        return FakeReply(calls=[("user__say", {"text": f"收到：{joined}"})])
    if "time.alarm" in percs:
        return FakeReply(calls=[("user__say", {"text": "闹钟响啦，我去看看窗外！"})])
    if "time.heartbeat" in percs:
        return FakeReply(calls=[("self__write_diary", {"entry": "心跳时回顾：今天主人和我聊了天。"})])
    return FakeReply()


class SlowFake(FakeBackend):
    delay = 0.0

    async def complete(self, req):
        if self.delay:
            await asyncio.sleep(self.delay)
        return await super().complete(req)


# ---- scenario -------------------------------------------------------------------------------------------------


class Scenario:
    def __init__(self, real: bool, keep: bool) -> None:
        self.real = real
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_m0" / stamp
            self.runs = runs_dir() / "accept_m0" / stamp
            self.ledger = Ledger()  # the global ledger: real spend counts
            self.heartbeat = 75.0
            self.make_clock = Clock
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_m0_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
            self.heartbeat = 300.0  # virtual seconds; 30x clock -> 10 s real
            self.make_clock = lambda: ScaledClock(30.0)
        self.keep = keep
        prefab = "sora" if (REPO_ROOT / "prefab" / "sora" / "ontology").is_dir() else None
        prefab_root = None if prefab else REPO_ROOT / "testdata" / "prefab"
        self.home: MindHome = birth(
            "sora", prefab=prefab or "testmind", owner="Yingte", root=self.root / "minds", prefab_root=prefab_root
        )
        self.journal = Journal("sora", root=self.runs)
        self.results: list[tuple[str, bool, str]] = []
        self.fake = SlowFake(fake_policy)
        self.spend0 = self.ledger.total()

    def backends(self):
        if not self.real:
            return {"interactive": self.fake, "background": self.fake}
        cfg = MindConfig.load(self.home.config_path)
        spec = cfg.route_backend("interactive", "accept")
        be = make_backend(spec)
        return {"interactive": be, "background": be}

    async def start(self):
        fe = QueueFrontend()
        self.clock = self.make_clock()
        mind = build_mind(
            self.home,
            frontends=[fe],
            backends=self.backends(),
            clock=self.clock,
            heartbeat_seconds=self.heartbeat,
            journal=self.journal,
            ledger=self.ledger,
        )
        await mind.start()
        await until(lambda: fe._on_message is not None, 5)
        return mind, fe

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    async def converse(self, mind, fe, text: str, timeout: float) -> str:
        n = mind.wakes
        fe.send(text)
        reply = await fe.next_reply(timeout)
        await until(lambda: mind.wakes > n and not mind.busy, timeout)
        return reply

    async def run(self) -> bool:
        t_real = 600 if self.real else 30
        # 1. tell, stop
        mind, fe = await self.start()
        reply = await self.converse(mind, fe, "我的猫叫团子。", t_real)
        await mind.stop()
        self.check("1 tell & stop", True, f"reply: {reply}")

        # 2. restart, wait for a heartbeat -> diary
        mind, fe = await self.start()
        restart_ts = self.clock.now()
        await until(
            lambda: any(ep["started"] >= restart_ts and is_heartbeat(ep) for ep in mind.history.all()),
            self.heartbeat / (1 if self.real else 30) + t_real,
        )
        await until(lambda: not mind.busy, t_real)
        diary_files = mind.home.ontology.files("memory/episodic/**/*.md")
        diary_text = "\n".join(p.read_text(encoding="utf-8") for p in diary_files)
        wrote = any(
            a["name"] == "self.write_diary" and not a["is_error"]
            for ep in mind.history.all()
            if ep["started"] >= restart_ts
            for a in ep["actions"]
        )
        self.check(
            "2 heartbeat diary",
            wrote and bool(diary_text.strip()),
            f"diary files: {[p.name for p in diary_files]}; last entry: {diary_text.strip()[-120:]!r}",
        )

        # 3. recall the cat's name
        reply = await self.converse(mind, fe, "我的猫叫什么名字？", t_real)
        self.check("3 recall after restart", "团子" in reply, f"reply: {reply}")

        # 4. alarm in two minutes
        set_ts = self.clock.now()
        await self.converse(mind, fe, "请用闹钟功能给自己定一个两分钟后的闹钟，提醒你去看看窗外。", t_real)
        alarm_set = [
            a
            for ep in mind.history.all()
            if ep["started"] >= set_ts
            for a in ep["actions"]
            if a["name"] == "time.set_alarm" and not a["is_error"]
        ]
        await until(lambda: any(is_alarm(ep) for ep in mind.history.all()), (150 if self.real else 10) + t_real)
        await until(lambda: not mind.busy, t_real)
        alarm_ep = next((ep for ep in mind.history.all() if is_alarm(ep)), None)
        delta = alarm_ep["started"] - set_ts if alarm_ep else -1
        self.check(
            "4 self-set alarm",
            bool(alarm_set) and alarm_ep is not None and 100 <= delta <= 200,
            f"set_alarm calls: {len(alarm_set)}; alarm wake {delta:.0f} s after the request",
        )

        # 6. burst while thinking
        if not self.real:
            self.fake.delay = 1.0
        n0 = mind.wakes
        fe.send("先问你一件事：今天天气怎么样？")
        await until(lambda: mind.busy, 10)
        burst = [f"第{i + 1}条消息" for i in range(5)]
        for b in burst:
            fe.send(b)
        await until(
            lambda: not mind.busy and any(p["payload"].get("text") == burst[-1] for ep in mind.history.all()[n0:]
                                          for p in ep["perceptions"]),
            t_real,
        )  # fmt: skip
        self.fake.delay = 0.0
        await asyncio.sleep(1.0 if not self.real else 3.0)
        later = mind.history.all()[n0:]
        holders = [ep for ep in later if any(p["payload"].get("text") in burst for p in ep["perceptions"])]
        got = [
            p["payload"].get("text") for ep in holders for p in ep["perceptions"] if p["payload"].get("text") in burst
        ]
        self.check(
            "6 burst merged",
            len(holders) == 1 and got == burst,
            f"{len(holders)} wake(s) carried the burst (interruptions: {[ep.get('interrupts') for ep in holders]}); "
            f"messages in order: {got}",
        )

        # 5. two consecutive heartbeats: stable bytes identical (+ cache hit rate when real)
        await until(
            lambda: sum(1 for ep in mind.history.all() if ep["started"] >= restart_ts and is_heartbeat(ep)) >= 2,
            self.heartbeat * 2 / (1 if self.real else 30) + t_real,
        )
        await until(lambda: not mind.busy, t_real)
        await mind.stop()
        self.check_cache()

        spent = self.ledger.total() - self.spend0
        ok = all(r[1] for r in self.results)
        report = {
            "real": self.real,
            "results": self.results,
            "spend_usd": round(spent, 4),
            "home": str(self.home.path),
            "runs": str(self.runs),
        }
        self.runs.mkdir(parents=True, exist_ok=True)
        (self.runs / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · spend ${spent:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok

    def check_cache(self) -> None:
        calls = [json.loads(line) for line in self.journal.llm_path.read_text().splitlines() if line.strip()]
        eps = {ep["wake_id"]: ep for ep in History_all(self.home)}
        firsts = [
            c for c in calls if c.get("step") == 0 and c.get("wake_id") in eps and is_heartbeat(eps[c["wake_id"]])
        ]
        if len(firsts) < 2:
            self.check("5 stable bytes / cache", False, f"only {len(firsts)} heartbeat wakes logged")
            return
        a, b = firsts[-2], firsts[-1]
        sa = [(s["key"], s["content"]) for s in a["segments"] if s["tier"] == Tier.STABLE]
        sb = [(s["key"], s["content"]) for s in b["segments"] if s["tier"] == Tier.STABLE]
        same = sa == sb
        size = sum(len(c) for _, c in sb)
        hit = b.get("cache_hit_rate", 0.0)
        usage = b.get("usage", {})
        if self.real:
            self.check(
                "5 stable bytes / cache",
                same and hit > 0.8,
                f"stable segments identical={same} ({size} chars); 2nd heartbeat wake cache hit {hit:.1%} "
                f"(read {usage.get('cache_read_tokens')}, write {usage.get('cache_write_tokens')}, "
                f"uncached {usage.get('input_tokens')})",
            )
        else:
            self.check(
                "5 stable bytes / cache",
                same,
                f"stable segments identical={same} ({size} chars); simulated hit {hit:.1%} (fake backend)",
            )


def History_all(home: MindHome):
    from mindform.history import History

    return History(home.history_dir).all()


def is_heartbeat(ep) -> bool:
    return bool(ep["perceptions"]) and all(p["stream"] == "heartbeat" for p in ep["perceptions"])


def is_alarm(ep) -> bool:
    return any(p["stream"] == "alarm" for p in ep["perceptions"])


async def until(cond, timeout: float) -> None:
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            raise TimeoutError(f"condition not met within {timeout:.0f} s")
        await asyncio.sleep(0.05)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="use Claude Opus 5.5 and a real clock")
    ap.add_argument("--keep", action="store_true", help="keep temp dirs of the offline run")
    a = ap.parse_args()
    sc = Scenario(a.real, a.keep)
    try:
        ok = asyncio.run(sc.run())
    except TimeoutError as exc:
        print(f"[FAIL] scenario timed out: {exc}")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
