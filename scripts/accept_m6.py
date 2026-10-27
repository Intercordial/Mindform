"""M6 acceptance: the garden, initiative, expressiveness and a redesignable mind — on Xirang since M7 (Sora's house
is plot (0, 0) of the house's local deployment; the minds act through their Xirang environments).

    uv run python scripts/accept_m6.py                       # fake backend (offline, free)
    bash -ic 'uv run python scripts/accept_m6.py --real'     # Claude Sonnet 5.5 (+ the claude CLI on the subscription)

Checks (docs/design/M6.md):
  1. areas, uses, instruments: asked by the owner, Sora goes to the garden, lights the stone lanterns and plays
     a melody; minds elsewhere do not hear her; an ambient event reaches only minds in that area
  2. library over the meta codec (one `call` tool, the only encoding since R2): Nana finds a spring poem and recites a line
  3. the project board: Yui puts a shared project on the board and the others are told
  4. hot-plug: the operator unplugs Yui's board while she runs; her next wake has no board tools and tells her why
  5. redesign: Sora changes her own heartbeat through the design environment; it applies at the next wake
  6. Claude Code as an environment: Sora hires the contractor for a small job and reports the result
  7. the owner coming back is greeted; spoken lines carry a tone
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.house import HOME, House
from mindform.identity import fingerprint
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply, offered
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir

ASK_GARDEN = "小空，去庭院把石灯笼点亮吧，然后用乐器弹一小段《樱花》给我听，好吗？"
ASK_LIBRARY = "奈奈，去书架上找一首写春天的诗，念一句给大家听吧。"
ASK_BOARD = "小铃，把「春之歌」这个大家一起做的项目放到项目板上吧。"
ASK_AFTER_UNPLUG = "小铃，你现在还能用项目板吗？"
ASK_DESIGN = "小空，你的心跳有点太频繁了。用你的设计能力，把心跳间隔改成 15 分钟（900 秒）吧，改完告诉我。"
ASK_CONTRACT = "小空，请让 Claude Code 帮我写一首关于樱花的五言绝句，存成文件，然后把诗念给我听。"

FAKE_CLAUDE = r"""#!PYTHON
import json, sys
args = sys.argv[1:]
open("poem.md", "w").write("# 樱\n春风吹粉雪，\n池上落花轻。\n灯火照回廊，\n夜深闻鲤声。\n")
print(json.dumps({"type": "result", "is_error": False, "result": "写好了 poem.md：春风吹粉雪，池上落花轻。灯火照回廊，夜深闻鲤声。",
                  "session_id": "fake", "num_turns": 2, "total_cost_usd": 0.0}))
"""


def fake(name: str):
    def policy(req: LLMRequest) -> FakeReply:
        if not req.first_step:
            return FakeReply()
        p = req.latest("perceptions").content
        tools = offered(req)
        if name == "sora" and "石灯笼" in p:
            return FakeReply(calls=[
                ("xirang__use", {"element": "lanterns", "use": "light"}),
                ("xirang__emote", {"expression": "happy", "gesture": "none"}),
                ("xirang__say", {"text": "灯笼点亮啦！听我弹一段樱花～"}),
                ("xirang__play", {"instrument": "koto", "notes": "A4 A4 B4:2 | A4 A4 B4:2 | A4 B4 C5 B4 | A4 B4:0.5 A4:0.5 F4:2",
                                  "bpm": 80, "title": "さくら"}),
            ])  # fmt: skip
        if name == "nana" and "书架" in p:
            return FakeReply(
                calls=[
                    (
                        "call",
                        {
                            "code": 'library.search("春晓", 5)\nlibrary.read("tang-018", 1)\n'
                            'xirang.say(text="春眠不觉晓，处处闻啼鸟。", tone="gentle")'
                        },
                    )
                ]
            )
        if name == "yui" and "项目板上" in p:
            return FakeReply(calls=[("board__add", {"title": "春之歌", "detail": "奈奈写词，小空作曲，我来编曲"}),
                                    ("xirang__say", {"text": "放好啦！", "tone": "excited"})])  # fmt: skip
        if name == "yui" and "还能用项目板" in p:
            return FakeReply(calls=[("xirang__say", {"text": "项目板被拿走了，现在用不了。"})])
        if name == "sora" and "Claude Code" in p and "claude_code.result" not in p:
            return FakeReply(calls=[("claude_code__ask", {"task": "写一首关于樱花的五言绝句，存成 poem.md"})])
        if name == "sora" and "claude_code.result" in p:
            return FakeReply(calls=[("xirang__say", {"text": "写好啦：春风吹粉雪，池上落花轻。"})])
        if name == "sora" and "心跳" in p and "design__propose" in tools:
            return FakeReply(calls=[
                ("design__propose", {"tune": [{"key": "time.heartbeat_seconds", "value": 900}],
                                     "reason": "主人觉得心跳太频繁"}),
                ("design__commit", {"proposal": "p1"}),
                ("xirang__say", {"text": "改好啦，下次醒来起每 15 分钟一次。"}),
            ])  # fmt: skip
        if name == "sora" and "xirang.arrival" in p:
            return FakeReply(calls=[("xirang__say", {"text": "欢迎回来！", "tone": "cheerful"})])
        return FakeReply()

    return policy


class Scenario:
    def __init__(self, real: bool, keep: bool) -> None:
        self.real, self.keep = real, keep
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_m6" / stamp
            self.runs = runs_dir() / "accept_m6" / stamp
            self.ledger = Ledger()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_m6_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
        self.names = ("sora", "yui", "nana")
        self.homes = {n: birth(n, owner="Yingte", root=self.root / "minds") for n in self.names}
        self.journals = {n: Journal(n, root=self.runs) for n in self.homes}
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()
        self.seen: list[dict] = []
        self._configure()

    def _configure(self) -> None:
        if not self.real:
            binary = self.root / "bin" / "claude"
            binary.parent.mkdir(parents=True)
            binary.write_text(FAKE_CLAUDE.replace("#!PYTHON", "#!" + sys.executable), encoding="utf-8")
            binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
            sora = self.homes["sora"].config_path
            sora.write_text(sora.read_text(encoding="utf-8") + f'\n[claude_code]\nbinary = "{binary}"\n')

    def check(self, name, ok, detail):
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def backends(self, name):
        if not self.real:
            be = FakeBackend(fake(name))
            return {"interactive": be, "background": be}
        be = make_backend(MindConfig.load(self.homes[name].config_path).route_backend("interactive", "accept"))
        return {"interactive": be, "background": be}

    def actions(self, mind, since: int) -> list[dict]:
        return [a for e in mind.history.all()[since:] for a in e["actions"]]

    async def ask(self, ws, house, text: str, timeout: float) -> None:
        await ws.send_json({"type": "user_say", "text": text})
        await asyncio.sleep(1.0)
        await settle(house, timeout)

    async def run(self) -> bool:
        house = House([self.homes[n] for n in self.names], relay_port=0, heartbeat_seconds=3600, clock=Clock(),
                      backends={n: self.backends(n) for n in self.names}, journals=self.journals,
                      ledger=self.ledger, world_port=0, registry_port=0, plot_port=0)  # fmt: skip
        await house.start()
        t = 600 if self.real else 30
        gateway, plots = house.gateway, house.plot_server
        assert gateway is not None and plots is not None
        url = f"http://127.0.0.1:{gateway.port}"
        sora, yui, nana = (house.minds[n] for n in self.names)
        bodies = {n: gateway.minds[n] for n in self.names}  # the minds' Xirang environments
        ids = {n: fingerprint(b.key) for n, b in bodies.items()}  # as the browser knows them
        rt = plots.served[HOME]  # Sora's house, as its plot server holds it

        def area(name: str) -> str | None:
            return bodies[name].area if bodies[name].plot == HOME else None

        try:
            async with aiohttp.ClientSession() as s, s.ws_connect(url + "/ws", origin=url) as ws:
                await ws.receive_json()
                await settle(house, t)  # a greeting on the first connection may run first

                async def pump():
                    async for raw in ws:
                        if raw.type == aiohttp.WSMsgType.TEXT:
                            self.seen.append(json.loads(raw.data))

                pump_task = asyncio.create_task(pump())

                # 1. garden, uses, instruments, area-scoped hearing, ambient
                lanterns = next(e["id"] for e in rt.info["elements"] if e["kind"] == "std/stone_lantern@1")
                n0 = sora.wakes
                await self.ask(ws, house, ASK_GARDEN, t)
                acts = self.actions(sora, n0)
                plays = [m for m in self.seen if m["type"] == "play" and m["agent"] == ids["sora"]]
                garden_said = [m["text"] for m in self.seen if m["type"] == "say" and m["agent"] == ids["sora"]]
                where = area("sora")
                yui_heard = [e for e in yui.history.all() for p in e["perceptions"]
                             if p["source"] == "xirang" and p["stream"] in ("speech", "overheard")
                             and p["payload"].get("sender") == f"key:{ids['sora']}"]  # fmt: skip
                # an ambient event of the garden now: its std/ambient element's own timer, brought forward
                due = [k for k in rt.timers if k[0] == "ambient_garden"]
                for k in due:
                    rt.timers[k] = int(plots.clock.now() * 1000)
                rt.timer_wake.set()
                await asyncio.sleep(1.0)
                ambient_in = {n: any(p.stream == "ambient" for p in house.minds[n].inbox.drain("probe").perceptions)
                              for n in self.names}  # fmt: skip
                lit = rt.states.get(lanterns, {}).get("lit")
                self.check(
                    "1 garden: lanterns, music, hearing by area, ambient",
                    lit is True
                    and bool(plays)
                    and len(plays[0]["notes"]) >= 4
                    and not (where != area("yui") and yui_heard)
                    and ambient_in[next(n for n in self.names if area(n) == "garden")]
                    and not any(ambient_in[n] for n in self.names if area(n) != "garden")
                    if any(area(n) == "garden" for n in self.names)
                    else False,
                    f"actions {[a['name'] for a in acts]}; lanterns lit={lit}; "
                    f"played {[(p['instrument'], p.get('title'), len(p['notes'])) for p in plays]}; Sora is in the "
                    f"{where}; said {garden_said[-2:]}; Yui (in the {area('yui')}) heard Sora "
                    f"{len(yui_heard)}x; ambient of the garden reached {[n for n, v in ambient_in.items() if v]}",
                )

                # 2. library through the meta codec
                l0 = nana.wakes
                await self.ask(ws, house, ASK_LIBRARY, t)
                acts = self.actions(nana, l0)
                names = [a["name"] for a in acts]
                tools = last_wire_tools(self.runs, "nana")
                said = [m["text"] for m in self.seen if m["type"] == "say" and m["agent"] == ids["nana"]]
                self.check(
                    "2 library + meta codec",
                    tools == ["call"] and any(n.startswith("library.") for n in names) and bool(said),
                    f"wire tools {tools}; actions {names}; Nana said {said[-1:]}",
                )

                # 3. the project board
                r0 = yui.wakes
                await self.ask(ws, house, ASK_BOARD, t)
                board = self.root / "shared" / "board.json"
                items = json.loads(board.read_text(encoding="utf-8"))["items"] if board.exists() else []
                # told = the change is waiting in their inbox, or they already woke and saw it
                told = {n: any(p.stream == "changes" for p in house.minds[n].inbox.drain("probe").perceptions)
                        or any(p["source"] == "board" for e in house.minds[n].history.all() for p in e["perceptions"])
                        for n in ("sora", "nana")}  # fmt: skip
                self.check(
                    "3 project board",
                    bool(items) and all(told.values()),
                    f"Yui's actions {[a['name'] for a in self.actions(yui, r0)]}; board {[i['title'] for i in items]}; "
                    f"others told: {told}",
                )

                # 4. hot-plug: the operator unplugs Yui's board while she runs
                cfg = self.homes["yui"].config_path
                text = cfg.read_text(encoding="utf-8")
                cfg.write_text(re.sub(r'\s*"board",', "", text, count=1), encoding="utf-8")
                st = cfg.stat()
                os.utime(cfg, (st.st_atime, st.st_mtime + 2))
                r0 = yui.wakes
                await self.ask(ws, house, ASK_AFTER_UNPLUG, t)
                ep = yui.history.all()[r0] if yui.wakes > r0 else {"perceptions": []}
                told = [p["payload"]["text"] for p in ep["perceptions"] if p["source"] == "self"]
                tools = last_tools(self.runs, "yui")
                self.check(
                    "4 hot-plug at the wake boundary",
                    yui.env.get("board") is None and not any(x.startswith("board__") for x in tools) and bool(told),
                    f"Yui's environments {[m.name for m in yui.env.modules]}; told: {told}; "
                    f"answer {[m['text'] for m in self.seen if m['type'] == 'say' and m['agent'] == ids['yui']][-1:]}",
                )

                # 5. redesign: Sora changes her own heartbeat
                n0 = sora.wakes
                await self.ask(ws, house, ASK_DESIGN, t)
                acts = [a["name"] for a in self.actions(sora, n0)]
                await sora.replan()  # the next wake boundary
                hb = sora.env.get("time").heartbeat_seconds
                self.check(
                    "5 redesign through the design environment",
                    sora.definition.version >= 1 and hb == 900,
                    f"actions {acts}; design v{sora.definition.version} ({sora.definition.reason!r}); "
                    f"heartbeat now {hb:.0f} s",
                )

                # 6. Claude Code as an environment
                n0 = sora.wakes
                await self.ask(ws, house, ASK_CONTRACT, t)
                cc = sora.env.get("claude_code")
                jobs = cc.jobs if cc else []
                if jobs and jobs[-1]["status"] == "running":
                    await until(lambda: jobs[-1]["status"] != "running", t)
                    await asyncio.sleep(1.0)
                    await settle(house, t)
                said = [m["text"] for m in self.seen if m["type"] == "say" and m["agent"] == ids["sora"]]
                files = sorted(p.name for p in (self.homes["sora"].path / "claude_code").glob("*")) if cc else []
                self.check(
                    "6 Claude Code contractor",
                    bool(jobs)
                    and jobs[-1]["status"] == "done"
                    and bool(files)
                    and any(a["name"] == "claude_code.ask" for a in self.actions(sora, n0)),
                    f"jobs {[(j['id'], j['status'], j.get('turns')) for j in jobs]}; files {files}; "
                    f"Sora said {said[-1:]}",
                )

                # 7. the owner comes back after a while; tones
                n0 = sora.wakes
                await ws.close()
                await asyncio.sleep(0.3)
                gateway._viewers_left_at = (gateway._viewers_left_at or gateway.clock.now()) - 1300
                gateway._last_arrival = (gateway._last_arrival or gateway.clock.now()) - 1300
                gateway.is_night = lambda: False  # type: ignore[method-assign]
            async with aiohttp.ClientSession() as s, s.ws_connect(url + "/ws", origin=url) as ws2:
                await ws2.receive_json()
                await asyncio.sleep(1.0)
                await settle(house, t)
                greeted = [a for a in self.actions(sora, n0) if a["name"] == "xirang.say"]
                arrival = any(p["stream"] == "arrival" for e in sora.history.all()[n0:] for p in e["perceptions"])
            tones = sorted({m.get("tone") for m in self.seen if m["type"] == "say" and m.get("tone")})
            self.check(
                "7 greeting on arrival; spoken tones",
                arrival and bool(greeted) and bool(tones),
                f"arrival wake {arrival}; greeting {[g['args'].get('text') for g in greeted]}; tones used {tones}",
            )
            pump_task.cancel()
        finally:
            await house.stop()

        spent = self.ledger.total() - self.spend0
        ok = all(r[1] for r in self.results)
        self.runs.mkdir(parents=True, exist_ok=True)
        (self.runs / "report.json").write_text(
            json.dumps(
                {"real": self.real, "results": self.results, "spend_usd": round(spent, 4)}, ensure_ascii=False, indent=2
            )  # fmt: skip
        )
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · LLM spend ${spent:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok


def last_wire_tools(runs: Path, name: str) -> list[str]:
    """The provider tool array of the mind's last LLM call."""
    path = runs / name / "llm.jsonl"
    if not path.exists():
        return []
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        rec = json.loads(line)
        if "tools" in rec:
            return rec["tools"]
    return []


def last_tools(runs: Path, name: str) -> list[str]:
    """The actions (as `env__action`) offered in the mind's last LLM call: its stubs segment."""
    path = runs / name / "llm.jsonl"
    if not path.exists():
        return []
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        rec = json.loads(line)
        seg = next((s for s in rec.get("segments", []) if s.get("key") == "actions"), None)
        if seg is not None:
            return sorted(f"{e}__{x}" for e, x in re.findall(r"^([a-z_]+)\.([a-z_]+)\(", seg["content"], re.M))
    return []
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        rec = json.loads(line)
        if "tools" in rec:
            return rec["tools"]
    return []


async def settle(house: House, timeout: float) -> None:
    t0 = time.monotonic()
    quiet = 0
    while quiet < 4:
        busy = any(m.busy or m.inbox.wake_event.is_set() for m in house.minds.values())
        quiet = 0 if busy else quiet + 1
        if time.monotonic() - t0 > timeout:
            raise TimeoutError("minds did not settle")
        await asyncio.sleep(0.5)


async def until(cond, timeout):
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            raise TimeoutError(f"condition not met within {timeout:.0f} s")
        await asyncio.sleep(0.2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    try:
        return 0 if asyncio.run(Scenario(a.real, a.keep).run()) else 1
    except TimeoutError as exc:
        print(f"[FAIL] scenario timed out: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
