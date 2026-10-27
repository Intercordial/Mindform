"""Soak test: let the three minds live on their own for a while and summarize what they did.

    bash -ic 'uv run python scripts/soak.py --minutes 30 --heartbeat 120'      # demo profile (real APIs)
    uv run python scripts/soak.py --profile test --minutes 2 --heartbeat 20      # offline

The minds live in the house's local Xirang (Sora's house, plot (0, 0)); no viewer opens the owner's window. The
owner leaves one message at the start (in the terminal) and is otherwise absent. Afterwards the script prints, per
mind: wakes by cause, actions, messages exchanged, diary entries, notes written, errors and cost, so behaviour over
time (spam, loops, forgetting, cost) can be judged.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import sys
import time

from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.env.user import QueueFrontend
from mindform.house import House
from mindform.journal import Journal
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir

OPENING = "我今天要出门一整天，晚上才回来。你们三个好好相处，有什么好玩的事记下来，回来讲给我听～"


async def main(a) -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = REPO_ROOT / "var" / "soak" / stamp
    runs = runs_dir() / "soak" / stamp
    names = ("sora", "yui", "nana")
    homes = [birth(n, owner="Yingte", root=root / "minds") for n in names]
    if a.timezone:  # e.g. to see daytime behaviour while it is night here
        for h in homes:
            text = h.config_path.read_text(encoding="utf-8")
            h.config_path.write_text(
                f'timezone = "{a.timezone}"\n'
                + "\n".join(line for line in text.splitlines() if not line.startswith("timezone ="))
                + "\n",
                encoding="utf-8",
            )
    ledger = Ledger()
    spend0 = ledger.total()
    fe = QueueFrontend()
    house = House(homes, profile=a.profile, relay_port=0, heartbeat_seconds=a.heartbeat, clock=Clock(a.timezone),
                  frontends={"sora": [fe]}, journals={n: Journal(n, root=runs) for n in names}, ledger=ledger,
                  world_port=0, registry_port=0, plot_port=0)  # fmt: skip
    await house.start()
    try:
        while fe._on_message is None:
            await asyncio.sleep(0.05)
        fe.send(OPENING)
        t_end = time.monotonic() + a.minutes * 60
        while time.monotonic() < t_end:
            await asyncio.sleep(10)
            spent = ledger.total() - spend0
            print(
                f"  {int(t_end - time.monotonic())} s left · wakes "
                + ", ".join(f"{n} {m.wakes}" for n, m in house.minds.items())
                + f" · ${spent:.3f}",
                flush=True,
            )
            if spent > a.max_usd:
                print("stopping early: soak spend limit reached")
                break
    finally:
        await house.stop()

    report = {}
    for n, m in house.minds.items():
        eps = m.history.all()
        causes = collections.Counter()
        actions = collections.Counter()
        errors = []
        for ep in eps:
            for p in ep["perceptions"]:
                causes[f"{p['source']}.{p['stream']}"] += 1
            for act in ep["actions"]:
                actions[act["name"] + (" (failed)" if act["is_error"] else "")] += 1
            if ep.get("error"):
                errors.append(ep["error"][:120])
        sent = [(ep["started"], act["args"].get("to"), act["args"].get("text"))
                for ep in eps for act in ep["actions"] if act["name"] == "social.send"]  # fmt: skip
        said = [act["args"].get("text") for ep in eps for act in ep["actions"] if act["name"] == "xirang.say"]
        diary = "\n".join(p.read_text(encoding="utf-8") for p in m.home.ontology.files("memory/episodic/**/*.md"))
        notes = [p.name for p in m.home.ontology.files("memory/notes/**/*.md")]
        cost = sum(ep.get("cost_usd", 0) for ep in eps)
        report[n] = {"wakes": len(eps), "causes": dict(causes), "actions": dict(actions), "errors": errors,
                     "messages_sent": len(sent), "said_in_room": len(said), "notes": notes,
                     "diary_entries": diary.count("\n## "), "cost_usd": round(cost, 4)}  # fmt: skip
        print(f"\n=== {n}: {len(eps)} wakes, ${cost:.4f}")
        print("  causes :", dict(causes))
        print("  actions:", dict(actions))
        print("  notes  :", notes)
        print(
            f"  diary  : {diary.count(chr(10) + '## ')} entries; sent {len(sent)} messages; said {len(said)} in the room"
        )
        for _, to, text in sent[:12]:
            print(f"    → {to}: {text}")
        for text in said[:6]:
            print(f"    🗨 {text}")
        if errors:
            print("  errors :", errors[:5])
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "soak.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\ntotal soak spend ${ledger.total() - spend0:.4f}; minds at {root}; logs at {runs}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="demo")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--heartbeat", type=float, default=120)
    ap.add_argument("--max-usd", type=float, default=2.0)
    ap.add_argument("--timezone", default=None, help="IANA zone for the minds and the world (default: the system's)")
    sys.exit(asyncio.run(main(ap.parse_args())))
