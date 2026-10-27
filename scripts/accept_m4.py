"""M4 acceptance: the web world view (three.js) with Sora and her partners — on Xirang since M7 (the house runs a
local registry, a plot server with Sora's house and the owner's window, the Gateway).

    uv run python scripts/accept_m4.py                       # fake backend
    bash -ic 'uv run python scripts/accept_m4.py --real'     # Claude Opus 5.5

Checks (docs/instruction.md, M4):
  1. one command starts everything; a browser sees Sora and her partners in the room, moving, speaking and
     changing expressions according to the minds' actions (a WebSocket viewer checks the messages; headless
     Chrome renders a screenshot into the run directory)
  2. what the user types on the web page enters the mind as a perception and the reply appears in the world
  3. the world is an environment module (`xirang`): without it the mind still runs under the CLI
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.user import QueueFrontend
from mindform.house import House
from mindform.identity import fingerprint
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir

SAY = "小空，到窗边来看看外面的天色吧，顺便跟奈奈打个招呼～"


def fake(name: str):
    def policy(req: LLMRequest) -> FakeReply:
        if not req.first_step:
            return FakeReply()
        percs = req.latest("perceptions").content
        if name == "sora" and "xirang.speech" in percs and "窗边" in percs:
            return FakeReply(calls=[
                ("xirang__move_to", {"zone": "window"}),
                ("xirang__look", {"target": "viewer"}),
                ("xirang__emote", {"expression": "happy", "gesture": "wave"}),
                ("xirang__say", {"text": "外面是傍晚的颜色呢！奈奈姐，下午好～"}),
            ])  # fmt: skip
        if name == "nana" and "xirang.speech" in percs:
            return FakeReply(calls=[("xirang__emote", {"expression": "relaxed", "gesture": "nod"}),
                                    ("xirang__say", {"text": "下午好，你今天也很有精神。"})])  # fmt: skip
        if "user.message" in percs:
            return FakeReply(calls=[("user__say", {"text": "我在呢，现在是在终端里和你说话。"})])
        return FakeReply()

    return policy


class Scenario:
    def __init__(self, real: bool, keep: bool) -> None:
        self.real, self.keep = real, keep
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_m4" / stamp
            self.runs = runs_dir() / "accept_m4" / stamp
            self.ledger = Ledger()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_m4_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
        self.names = ("sora", "yui", "nana")
        self.homes = {n: birth(n, owner="Yingte", root=self.root / "minds") for n in self.names}
        self.journals = {n: Journal(n, root=self.runs) for n in self.homes}
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()

    def check(self, name, ok, detail):
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def backends(self, name):
        if not self.real:
            be = FakeBackend(fake(name))
            return {"interactive": be, "background": be}
        be = make_backend(MindConfig.load(self.homes[name].config_path).route_backend("interactive", "accept"))
        return {"interactive": be, "background": be}

    async def run(self) -> bool:
        house = House([self.homes[n] for n in self.names], relay_port=0, heartbeat_seconds=0, clock=Clock(),
                      backends={n: self.backends(n) for n in self.names}, journals=self.journals,
                      ledger=self.ledger, world_port=0, registry_port=0, plot_port=0)  # fmt: skip
        await house.start()
        t = 600 if self.real else 20
        seen: list[dict] = []
        try:
            gateway = house.gateway
            assert gateway is not None
            url = f"http://127.0.0.1:{gateway.port}"
            ids = {fingerprint(env.key): n for n, env in gateway.minds.items()}  # the browser's ids of the minds
            async with aiohttp.ClientSession() as s, s.ws_connect(url + "/ws", origin=url) as ws:  # as the page does
                hello = await ws.receive_json()
                plots = {tuple(m["plot"]): m for m in [await ws.receive_json() for _ in range(9)]}
                house_plot = plots[tuple(hello["home"])]
                agents = {ids[a["id"]]: a["zone"] for a in house_plot.get("presences", []) if a["id"] in ids}
                index = await (await s.get(url + "/")).text()
                sora = house.minds["sora"]
                n0 = sora.wakes
                await ws.send_json({"type": "user_say", "text": SAY})

                async def pump():
                    async for raw in ws:
                        if raw.type == aiohttp.WSMsgType.TEXT:
                            seen.append(json.loads(raw.data))

                task = asyncio.create_task(pump())
                await until(lambda: sora.wakes > n0, t)
                await settle(house, t)
                await asyncio.sleep(1)
                task.cancel()
            me = next(i for i, n in ids.items() if n == "sora")
            mine = [m for m in seen if agent_of(m) == me]
            kinds = sorted({m["type"] for m in mine})
            others = sorted({f"{ids.get(a, 'someone')}:{m['type']}" for m in seen
                             if (a := agent_of(m)) not in (None, me)})  # fmt: skip
            shot = await self.screenshot(url)
            self.check(
                "1 studio shows the minds acting",
                set(agents) == set(self.names)
                and "<script" in index
                and "say" in kinds
                and bool({"move", "emote", "look"} & set(kinds)),
                f"snapshot agents {agents}; Sora's world events: {kinds}; others: {others}; "
                f"screenshot: {shot or 'not taken (no Chrome)'}",
            )

            ep = next(
                (
                    e
                    for e in sora.history.all()[n0:]
                    if any(p["source"] == "xirang" and p["trust"] == "owner" for p in e["perceptions"])
                ),
                None,
            )
            said_after = [m["text"] for m in seen if m["type"] == "say" and agent_of(m) == me]
            echoed = any(m["type"] == "user_said" and m["text"] == SAY for m in seen)
            self.check(
                "2 web message -> perception -> reply in the world",
                ep is not None and echoed and bool(said_after),
                f"perception: {[p['source'] + '.' + p['stream'] for p in ep['perceptions'] if p['trust'] == 'owner'] if ep else None} "
                f"from the owner; "
                f"Sora said in the room: {said_after}",
            )
        finally:
            await house.stop()

        # 3. without Xirang (no window port), the mind still runs under the CLI
        fe = QueueFrontend()
        solo = House([self.homes["sora"]], relay_port=0, heartbeat_seconds=0, clock=Clock(),
                     frontends={"sora": [fe]}, backends={"sora": self.backends("sora")},
                     journals=self.journals, ledger=self.ledger)  # fmt: skip
        await solo.start()
        try:
            await until(lambda: fe._on_message is not None, 10)
            fe.send("现在没有网页了，你还在吗？")
            reply = await fe.next_reply(t)
            modules = [m.name for m in solo.minds["sora"].env.modules]
        finally:
            await solo.stop()
        self.check(
            "3 world unplugged, CLI still works",
            "xirang" not in modules and bool(reply),
            f"modules {modules}; reply: {reply}",
        )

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

    async def screenshot(self, url: str) -> str | None:
        """Render the studio in headless Chrome (async: the Gateway runs on this same event loop)."""
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if not chrome:
            return None
        self.runs.mkdir(parents=True, exist_ok=True)
        out = self.runs / "studio.png"
        proc = await asyncio.create_subprocess_exec(
            chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader", "--window-size=1440,900", "--virtual-time-budget=15000",
            f"--screenshot={out}", url + "/",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        try:
            await asyncio.wait_for(proc.wait(), 120)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        return str(out) if out.exists() else None


def agent_of(msg: dict) -> str | None:
    """The browser id of who a viewer message is about (`joined` carries the whole presence)."""
    a = msg.get("agent")
    return a.get("id") if isinstance(a, dict) else a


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
        await asyncio.sleep(0.05)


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
