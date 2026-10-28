"""Recursive self-modification: the mind edits its own context organizer, and the next wake is assembled differently.

    bash -ic 'uv run python scripts/demo_selfmod.py'          # Claude Opus 5.5
    uv run python scripts/demo_selfmod.py --fake              # scripted stand-in

The owner asks Sora to keep a song list and to make it part of her standing context by changing her organizer
policy. Since R2 the policy is part of her definition: she proposes the new policy through the design
environment (design.propose(organizer=...)) and commits it; it takes effect at the next wake boundary. The script
checks that the policy changed, that it is valid, and that the following wake's context contains the list in a
cached (stable or semi) segment.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.user import QueueFrontend
from mindform.house_catalog import build_mind
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir

ASK = ("我想让你每次醒来都能直接看到你的歌单。先建一个 self/songs.md，写上两首你喜欢的歌；然后通过 design 改一下你的"
       "上下文组织器策略（organizer），把这个文件放进你常驻的上下文里，提交就好。弄好了告诉我。")  # fmt: skip
CHECK = "你现在还记得歌单里第一首是什么吗？不用读文件，直接说。"


def fake(req: LLMRequest) -> FakeReply:
    if not req.first_step:
        return FakeReply()
    text = req.latest("perceptions").content
    if "organizer" in text:
        return FakeReply(calls=[
            ("self__write", {"path": "self/songs.md", "content": "# 我的歌单\n\n1. 小星星\n2. 世界第一的公主殿下\n"}),
            ("user__say", {"text": "歌单建好啦，组织器也改好了。"}),
        ])  # fmt: skip
    return FakeReply(calls=[("user__say", {"text": "第一首是小星星！"})])


async def main(a) -> int:
    root = (
        Path(tempfile.mkdtemp(prefix="selfmod_"))
        if a.fake
        else REPO_ROOT / "var" / "selfmod" / time.strftime("%Y%m%d-%H%M%S")
    )
    runs = root / "runs" if a.fake else runs_dir() / "selfmod" / root.name
    home = birth("sora", owner="Yingte", root=root / "minds")
    ledger = Ledger(root / "ledger.jsonl") if a.fake else Ledger()
    spend0 = ledger.total()
    fe = QueueFrontend()
    if a.fake:
        be = FakeBackend(fake)
        backends = {"interactive": be, "background": be}
    else:
        spec = MindConfig.load(home.config_path).route_backend("interactive", "accept")
        be = make_backend(spec)
        backends = {"interactive": be, "background": be}
    journal = Journal("sora", root=runs)
    mind = build_mind(
        home,
        frontends=[fe],
        backends=backends,
        clock=Clock(),
        heartbeat_seconds=0,
        journal=journal,
        ledger=ledger,
        without=["social", "identity", "computer", "xirang", "voice", "glance", "watch"],
    )
    before = home.ontology.read("organizer.toml")
    await mind.start()
    try:
        while fe._on_message is None:
            await asyncio.sleep(0.05)
        fe.send(ASK)
        print("Sora:", await fe.next_reply(600))
        while mind.busy or mind.inbox.wake_event.is_set():
            await asyncio.sleep(0.2)
        if a.fake:  # the stand-in proposes and commits the policy, the way the real mind does through design
            new = (
                before
                + '\n[[segments]]\nkey = "songs"\ntier = "semi"\nsource = "file:self/songs.md"\ntitle = "My song list"\n'
            )
            print(await mind.env.act("design.propose", {"organizer": new, "reason": "my song list, always"}))
            print(await mind.env.act("design.commit", {"proposal": "p1"}))
        n = len(journal.last_calls(1000))
        fe.send(CHECK)
        print("Sora:", await fe.next_reply(600))
        while mind.busy:
            await asyncio.sleep(0.2)
    finally:
        await mind.stop()
    after = home.ontology.read("organizer.toml")
    pol = tomllib.loads(after)
    songs = [s for s in pol.get("segments", []) if "songs" in str(s.get("source", ""))]
    call = journal.last_calls(1000)[n]
    listed = home.ontology.read_or("self/songs.md").strip()
    seg = [s for s in call["segments"] if s["tier"] in ("stable", "semi") and not s["key"].startswith("recent/")
           and listed and listed in s["content"]]  # fmt: skip
    ok = after != before and bool(songs) and bool(seg)
    print(f"\norganizer.toml changed: {after != before}; songs segment in policy: {songs}")
    print(f"next wake's context has it: {[(s['key'], s['tier']) for s in seg]}")
    print(f"{'PASS' if ok else 'FAIL'} · spend ${ledger.total() - spend0:.4f} · logs {runs}")
    if a.fake and ok:
        shutil.rmtree(root, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true")
    sys.exit(asyncio.run(main(ap.parse_args())))
