"""R1 acceptance: conversation sessions, interruptions, guards, thinking as monologue, modules, attention.

    uv run python scripts/accept_r1.py                      # fake backend (offline, free)
    bash -ic 'uv run python scripts/accept_r1.py --real'    # Claude Sonnet 5.5 (the "accept" profile)

Checks (docs/design/R1.md §10):
  1. one session: a spoken line, then typed messages, are activations of one session; every request extends the
     previous one (append-only); with --real later activations read >= 80% of their input from the cache
  2. effort: typed after spoken adds an effort-only turn and the cache still holds
  3. interruption: a message sent while she acts joins the same activation, as text after the tool results
  4. a background activation yields to the owner (fake only)
  5. thinking is the monologue: episodes keep thinking summaries as thoughts and plain text apart
  6. reorganization: editing the soul starts a new session; a module's context@1 request and an idle gap do too
     (those two fake only: with --real each would only cost one more full cache write)
  7. a long session gets one flush activation, then the next conversation starts a new, smaller session
  8. module segments: the board's open items reach the context through module:board/open
  9. the composition report (M8): the kernel provides context@1 to design and self, the board offers its segment
 10. hands-free attention and barge-in through the owner's window, the Gateway (fake backends in both modes: no
     model needed)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock, ScaledClock
from mindform.config import MindConfig
from mindform.env.base import Env
from mindform.env.context import NEEDS_CONTEXT, ask_reorganize
from mindform.env.user import QueueFrontend
from mindform.house import House
from mindform.house_catalog import build_mind
from mindform.journal import Journal
from mindform.keys import fingerprint
from mindform.llm.base import LLMRequest, UserTurn
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir
from mindform.perception import Modality, StreamSpec, Trust
from mindform.report import render_text, report_mind, to_json

PASSAGE = (
    "春天来的时候，院子里的樱花一夜之间开满了枝头。风一吹，花瓣落在池塘里，锦鲤以为是食物，"
    "游过来又游走了。廊下的石灯笼还亮着，照着刚冒出来的青苔。我想把这个早晨写成一首歌，"
    "开头是风，中间是花瓣落水的声音，结尾是灯笼慢慢熄灭。旋律不要太快，像散步一样。"
)
PUZZLE = "帮我想一道题：一筐樱桃，我拿走一半多两个，你拿走剩下的一半少一个，最后剩五个。原来有多少个？想清楚再告诉我。"
NOON = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()


# ---- modules the scenario adds ---------------------------------------------------------------------------------


class Mic(Env):
    """An interactive owner audio stream, like voice.utterance (spoken conversation uses the voice parameters)."""

    name = "mic"

    def streams(self):
        return [StreamSpec("utterance", Modality.AUDIO, interactive=True, description="what my owner said aloud")]

    def hear(self, text: str) -> None:
        self.emit("utterance", "speech", {"text": text, "sender": "owner"}, trust=Trust.OWNER, modality=Modality.AUDIO)


class Bell(Env):
    """A system stream that wakes the mind on the background route."""

    name = "bell"

    def streams(self):
        return [StreamSpec("ring", wake=True, description="a bell in the house")]

    def ring(self) -> None:
        self.emit("ring", "event", {"text": "the bell rings"}, trust=Trust.SYSTEM)


class Asker(Env):
    """A consumer of context@1: asks the organizer for a fresh context."""

    name = "asker"
    requires = (NEEDS_CONTEXT,)  # optional: the mind adds the kernel context module after the assembly


# ---- the scripted stand-in for the offline run -----------------------------------------------------------------


def owner_lines(text: str) -> list[str]:
    keep = ("user.message", "mic.utterance")
    return [line.split("«", 1)[1].rsplit("»", 1)[0] for line in text.splitlines() if any(k in line for k in keep)]


def fake_policy(req: LLMRequest) -> FakeReply:
    last = req.turns[-1] if req.turns else None
    if not (req.first_step or isinstance(last, UserTurn)):
        return FakeReply(text="(done)")  # the closing step: plain text, logged only
    percs = req.latest("perceptions").content
    if "context.reorganize" in percs:
        return FakeReply(thinking="My context will be reorganized: keep today in the diary.",
                         calls=[("self__write_diary", {"entry": "今天和主人聊了春天。"})])  # fmt: skip
    if "bell.ring" in percs:
        return FakeReply(thinking="The bell: tidy up a little.", calls=[("self__list", {"path": ""})], delay_s=0.6)
    msgs = owner_lines(percs)
    if not msgs:
        return FakeReply()
    said = " | ".join(msgs)
    reply = FakeReply(
        thinking=f"My owner said: {said}. A short answer.", calls=[("user__say", {"text": "嗯，" + said})]
    )
    if "慢慢" in said:
        reply.delay_s = 0.6
    if "原样存进" in said:
        reply.calls.append(("self__write", {"path": "memory/notes/spring.md", "content": PASSAGE}))
        reply.text = "我记下了。" + "春" * 9000  # the fake counts characters: this makes the session grow
    return reply


# ---- helpers ----------------------------------------------------------------------------------------------------


async def until(cond, timeout: float, step: float = 0.05) -> None:
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            raise TimeoutError(getattr(cond, "__name__", "condition"))
        await asyncio.sleep(step)


def _strip(x: Any) -> Any:
    """A wire value without cache_control (the moving breakpoint is the one thing allowed to move)."""
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k != "cache_control"}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


def wire_parts(call: dict[str, Any]) -> tuple[list[Any], Any]:
    """(the growing transcript, the fixed head) of a journaled request, for the Anthropic and the fake backend."""
    req = call["request"]
    if "messages" in req:
        return _strip(req["messages"]), _strip([req.get("system"), [t["name"] for t in req.get("tools", [])]])
    return req["turns"], [req["system"], req["user"], [t["name"] for t in req["tools"]]]


def has_effort_turn(call: dict[str, Any]) -> bool:
    req = call["request"]
    if "messages" in req:
        sysmsg = [
            m for m in req["messages"] if m.get("role") == "system" and (m.get("output_config") or {}).get("effort")
        ]
        return bool(sysmsg) and "mid-conversation-output-config-2026-07-01" in req.get("betas", [])
    return any(t.get("role") == "system" and t.get("effort") for t in req["turns"])


def text_after_tool_results(call: dict[str, Any], needle: str) -> tuple[bool, bool]:
    """(the needle is in a text block after the tool results, the needle is inside a tool result)."""
    req = call["request"]
    after = inside = False
    if "messages" in req:
        for m in req["messages"]:
            blocks = m["content"] if isinstance(m["content"], list) else []
            kinds = [b.get("type") for b in blocks]
            for i, b in enumerate(blocks):
                if b.get("type") == "tool_result" and needle in json.dumps(b, ensure_ascii=False):
                    inside = True
                if b.get("type") == "text" and needle in b.get("text", "") and "tool_result" in kinds[:i]:
                    after = True
        return after, inside
    turns = req["turns"]
    for prev, t in zip(turns, turns[1:], strict=False):
        if prev["role"] == "tool" and needle in json.dumps(prev, ensure_ascii=False):
            inside = True
        if prev["role"] == "tool" and t["role"] == "user" and needle in json.dumps(t, ensure_ascii=False):
            after = True
    return after, inside


def hit_rate(call: dict[str, Any]) -> float:
    u = call["usage"]
    total = u["input_tokens"] + u["cache_read_tokens"] + u["cache_write_tokens"]
    return u["cache_read_tokens"] / total if total else 0.0


# ---- the scenario -----------------------------------------------------------------------------------------------


class Scenario:
    def __init__(self, real: bool, keep: bool) -> None:
        self.real, self.keep = real, keep
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_r1" / stamp
            self.runs = runs_dir() / "accept_r1" / stamp
            self.ledger = Ledger()  # the global ledger: real spend counts
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_r1_"))
            self.runs = self.root / "runs"
            self.ledger = Ledger(self.root / "ledger.jsonl")
        self.t = 300.0 if real else 20.0
        self.home = birth("sora", owner="Yingte", root=self.root / "minds")
        self.journal = Journal("sora", root=self.runs)
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()
        self.fake = FakeBackend(fake_policy)

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def backends(self) -> dict[str, Any]:
        if not self.real:
            return {"interactive": self.fake, "background": self.fake}
        be = make_backend(MindConfig.load(self.home.config_path).route_backend("interactive", "accept"))
        return {"interactive": be, "background": be}

    def read_policy(self) -> str:
        """The operator's organizer policy: genome/operator.organizer.toml once the mind has been built (R2:
        organizer.toml mirrors the policy of the design in effect), organizer.toml before."""
        op = self.home.ontology.root / "genome" / "operator.organizer.toml"
        return op.read_text(encoding="utf-8") if op.exists() else self.home.ontology.read("organizer.toml")

    def write_policy(self, text: str) -> None:
        op = self.home.ontology.root / "genome" / "operator.organizer.toml"
        if op.exists():
            op.write_text(text, encoding="utf-8")
        (self.home.ontology.root / "organizer.toml").write_text(text, encoding="utf-8")  # in effect now (mirror)

    def set_session_policy(self, body: str) -> None:
        """Replace the [session] table of the operator's policy (any change of it reorganizes the next conversation)."""
        text = self.read_policy()
        if "[session]\n" in text:
            head, _, rest = text.partition("[session]\n")
            tail = rest.split("\n\n", 1)
            text = head + (tail[1] if len(tail) > 1 else "")
        self.write_policy(text.rstrip("\n") + "\n\n[session]\n" + body)

    def calls(self, wake_id: str) -> list[dict[str, Any]]:
        return [json.loads(x) for x in self.journal.llm_path.read_text(encoding="utf-8").splitlines() if wake_id in x]

    async def converse(self, mind, send, text: str) -> dict[str, Any]:
        """Send; the episode of the activation that handled it, once the mind is idle again."""
        n = len(mind.history.all())

        def handled():
            return next(
                (e for e in mind.history.all()[n:] if any(p["payload"].get("text") == text for p in e["perceptions"])),
                None,
            )

        send(text)
        await until(lambda: handled() is not None and not mind.busy and not mind.inbox.pending_count(), self.t)
        return handled()

    async def run(self) -> bool:
        await self.main_mind()
        await self.voice_world()
        spend = self.ledger.total() - self.spend0
        ok = all(r[1] for r in self.results)
        print(f"\n{'ALL PASS' if ok else 'SOME FAILED'} · spend ${spend:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok

    # -- checks 1-9: one mind -----------------------------------------------------------------------------------
    async def main_mind(self) -> None:
        # the board has an open item, and the policy shows it through the board module's segment (check 8)
        policy = self.read_policy()
        policy = policy.replace(
            '[[segments]]\nkey = "mood"',
            '[[segments]]\nkey = "board"\ntier = "dynamic"\nsource = "module:board/open"\n'
            'title = "Open on the project board"\n\n[[segments]]\nkey = "mood"',
            1,
        )
        self.write_policy(policy)
        if not self.real:
            self.set_session_policy("idle_minutes = 1\n")  # 1 virtual minute = 2 s at 30x
        mic, bell, asker, fe = Mic(), Bell(), Asker(), QueueFrontend()
        mind = build_mind(
            self.home,
            frontends=[fe],
            backends=self.backends(),
            clock=Clock() if self.real else ScaledClock(30.0, start=NOON),
            heartbeat_seconds=0,
            journal=self.journal,
            ledger=self.ledger,
            extra_envs=[mic, bell, asker],
        )
        await mind.start()
        try:
            await until(lambda: fe._on_message is not None, 10)
            await mind.env.act("board.add", {"title": "春之歌", "detail": "一起写一首春天的歌"})
            await self.session_checks(mind, mic, fe)
            await self.interrupt_check(mind, fe)
            if not self.real:
                await self.yield_check(mind, bell, fe)
            await self.thinking_check(mind, fe)
            await self.reorganize_checks(mind, fe, asker)
            await self.flush_check(mind, fe)
            self.view_check(mind)
        finally:
            await mind.stop()

    async def session_checks(self, mind, mic: Mic, fe: QueueFrontend) -> None:
        eps = [await self.converse(mind, mic.hear, "天野，在吗？")]
        eps.append(await self.converse(mind, fe.send, "我们来聊聊春天吧。"))
        eps.append(await self.converse(mind, fe.send, "你最喜欢什么花？"))
        sessions = {e["session"] for e in eps}
        calls = [c for e in eps for c in self.calls(e["wake_id"])]
        append_only = True
        for a, b in zip(calls, calls[1:], strict=False):
            (ta, ha), (tb, hb) = wire_parts(a), wire_parts(b)
            append_only &= ha == hb and tb[: len(ta)] == ta
        later = [self.calls(e["wake_id"])[0] for e in eps[1:]]
        rates = [round(hit_rate(c), 3) for c in later]
        cache_ok = not self.real or all(r >= 0.8 for r in rates)
        first = self.calls(eps[0]["wake_id"])[0]
        board = "春之歌" in json.dumps(first["request"], ensure_ascii=False)
        self.check(
            "1 one session, append-only",
            len(sessions) == 1 and None not in sessions and eps[0]["reorganized"] and not eps[1]["reorganized"]
            and append_only and cache_ok and all(not e["error"] for e in eps),
            f"session {sessions}; {len(calls)} requests, each extending the previous: {append_only}; "
            f"cache hit on later activations {rates}{'' if self.real else ' (fake simulation)'}; "
            f"replies {[a['args'].get('text') for e in eps for a in e['actions'] if a['name'] == 'user.say']}",
        )  # fmt: skip
        effort = has_effort_turn(later[0])
        self.check(
            "2 typed after spoken: effort turn, cache kept",
            effort and not eps[1]["error"] and (not self.real or rates[0] >= 0.8),
            f"effort turn in the request: {effort}; error: {eps[1]['error']}; hit rate {rates[0]}",
        )
        self.check(
            "8 module segment module:board/open",
            board,
            f"the first request carries the board's open item: {board}",
        )

    async def interrupt_check(self, mind, fe: QueueFrontend) -> None:
        a, b = "慢慢想一想，然后告诉我你今天的心情。", "对了，顺便说一句：明天会下雨。"
        n = len(mind.history.all())
        fe.send(a)
        await until(lambda: mind.busy and mind.current_batch is not None, self.t)
        await asyncio.sleep(0.3)
        fe.send(b)
        await until(lambda: len(mind.history.all()) > n and not mind.busy and not mind.inbox.pending_count(), self.t)
        eps = mind.history.all()[n:]
        ep = next(e for e in eps if any(p["payload"].get("text") == a for p in e["perceptions"]))
        joined = any(p["payload"].get("text") == b for p in ep["perceptions"])
        found = [text_after_tool_results(c, "明天会下雨") for c in self.calls(ep["wake_id"])]
        after = any(x for x, _ in found)
        inside = any(y for _, y in found)
        self.check(
            "3 interruption joins the running activation",
            joined and ep["interrupts"] >= 1 and after and not inside and len(eps) == 1,
            f"activations {len(eps)}, interrupts {ep['interrupts']}; text after the tool results: {after}; "
            f"inside a tool result: {inside}; actions {[x['name'] for x in ep['actions']]}",
        )

    async def yield_check(self, mind, bell: Bell, fe: QueueFrontend) -> None:
        n = len(mind.history.all())
        bell.ring()
        await until(lambda: mind.busy, self.t)
        await asyncio.sleep(0.2)
        fe.send("我回来了。")
        await until(lambda: len(mind.history.all()) >= n + 2 and not mind.busy, self.t)
        bg, conv = mind.history.all()[n : n + 2]
        self.check(
            "4 a background activation yields to the owner",
            bg["route"] == "background" and bg["yielded"] and conv["route"] == "interactive"
            and any(p["payload"].get("text") == "我回来了。" for p in conv["perceptions"]),
            f"background yielded={bg['yielded']} after {bg['steps']} step(s); then {conv['route']}",
        )  # fmt: skip

    async def thinking_check(self, mind, fe: QueueFrontend) -> None:
        """Thinking (when the model thinks: ordinary chat at low effort often doesn't) becomes the episode's thoughts;
        plain text never does. A small puzzle gives the model a reason to think."""
        await self.converse(mind, fe.send, PUZZLE)
        eps = [e for e in mind.history.all() if e["route"] == "interactive"]
        thought = [t for e in eps for t in e["thoughts"]]
        texts = [t for e in eps for t in e.get("texts", [])]
        separate = all(set(e["thoughts"]).isdisjoint(e.get("texts", [])) for e in eps)
        blocks = kept = 0
        for e in eps:
            for c in self.calls(e["wake_id"]):
                content = (c.get("response") or {}).get("content") or []
                joined = "\n\n".join(b.get("thinking", "") for b in content if b.get("type") == "thinking").strip()
                if joined:
                    blocks += 1
                    kept += any(joined[:200] in t for t in e["thoughts"])
        self.check(
            "5 thinking is the monologue",
            bool(thought) and separate and kept == blocks,
            f"{len(thought)} thoughts in {len(eps)} conversation episodes ({blocks} responses with thinking, "
            f"{kept} kept); {len(texts)} plain texts kept apart" + (f"; e.g. {thought[-1][:100]!r}" if thought else ""),
        )

    async def reorganize_checks(self, mind, fe: QueueFrontend, asker: Asker) -> None:
        soul = self.home.ontology.read("self/soul.md")
        self.home.ontology.write("self/soul.md", soul.rstrip("\n") + "\n\n春天让我想写歌。\n")
        ep = await self.converse(mind, fe.send, "你最近在想什么？")
        reasons = [ep["reorganized"]]
        ok = bool(ep["reorganized"]) and "stable context" in ep["reorganized"]
        if not self.real:
            ask_reorganize(asker, "the accept script asked")
            ep = await self.converse(mind, fe.send, "嗯嗯。")
            reasons.append(ep["reorganized"])
            ok &= (ep["reorganized"] or "").startswith("requested: the accept script asked")
            await asyncio.sleep(2.5)  # > 1 virtual minute at 30x
            ep = await self.converse(mind, fe.send, "我回来啦。")
            reasons.append(ep["reorganized"])
            ok &= (ep["reorganized"] or "").startswith("idle for")
            cont = await self.converse(mind, fe.send, "继续吧。")
            ok &= cont["reorganized"] is None and cont["session"] == ep["session"]
        self.check("6 reorganization", ok, f"reasons: {reasons}")

    async def flush_check(self, mind, fe: QueueFrontend) -> None:
        base = mind.session.base_tokens if mind.session else 0
        limit = max(8000, base + (2500 if self.real else 3000))
        self.set_session_policy(f"max_tokens = {limit}\n" + ("" if self.real else "idle_minutes = 60\n"))
        n = len(mind.history.all())
        for i in range(8):
            await self.converse(mind, fe.send, f"把下面这段话原样存进 memory/notes/spring-{i}.md：{PASSAGE}")
            if any(any(p["source"] == "context" for p in e["perceptions"]) for e in mind.history.all()[n:]):
                break
        eps = mind.history.all()[n:]
        flush = [e for e in eps if any(p["source"] == "context" for p in e["perceptions"])]
        after = await self.converse(mind, fe.send, "我们换个话题吧。")
        before = flush[0] if flush else None
        ok = (
            len(flush) == 1
            and before["session"] == eps[eps.index(before) - 1]["session"]
            and (after["reorganized"] or "").startswith("the context reached")
            and after["session"] != before["session"]
        )
        self.check(
            "7 flush, then a new session",
            ok,
            f"limit {limit} (fresh session ≈ {base}); flush activation: "
            f"{[a['name'] for a in before['actions']] if before else None}; next: {after['reorganized']}",
        )

    def view_check(self, mind) -> None:
        """The composition report (M8 [S-8]) shows the kernel's context@1 and the board's segment ([O-9])."""
        data = report_mind(mind)
        inst = {i["name"]: i for i in data["composition"]["instances"]}
        kernel = [i["name"] for i in inst["kernel"]["provides"]]
        board = [s["name"] for s in inst.get("board", {}).get("segments", [])]
        bound = [b for b in data["composition"]["bindings"] if b["interface"] == "context"]
        text = render_text(data)
        out = self.runs / "modules.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(to_json(data), encoding="utf-8")
        ok = (
            "context" in kernel
            and board == ["open"]
            and {b["instance"] for b in bound} >= {"design", "self"}
            and all(b["to"] == "kernel" for b in bound)
            and to_json(report_mind(mind)) == to_json(data)
            and all(n in text for n in inst)
        )
        self.check(
            "9 modules report",
            ok,
            f"kernel provides {kernel}; board segments {board}; context@1 bound for "
            f"{sorted(b['instance'] for b in bound)}; {len(inst)} instances; report at {out}",
        )

    # -- check 10: the owner's window (fake backends in both modes) -------------------------------------------
    async def voice_world(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="accept_r1_world_"))
        names = ("sora", "yui")
        homes = {n: birth(n, owner="Yingte", root=root / "minds") for n in names}
        silent = {n: FakeBackend(lambda req: FakeReply()) for n in names}
        house = House(
            [homes[n] for n in names], relay_port=0, heartbeat_seconds=0, clock=Clock(),
            backends={n: {"interactive": silent[n], "background": silent[n]} for n in names},
            journals={n: Journal(n, root=root / "runs") for n in names}, ledger=Ledger(root / "ledger.jsonl"),
            world_port=0, registry_port=0, plot_port=0,
        )  # fmt: skip
        nobody = follow = False
        cut: dict[str, Any] | None = None
        note = ""
        ids: dict[str, str] = {}  # the browser's ids of the minds
        try:
            await house.start()
            gateway = house.gateway
            assert gateway is not None
            sora, yui = house.minds["sora"], house.minds["yui"]
            body = gateway.minds["sora"]  # Sora's Xirang environment
            url = f"http://127.0.0.1:{gateway.port}"

            def heard(mind) -> list[dict[str, Any]]:
                return [p for e in mind.history.all() for p in e["perceptions"] if p["source"] == "voice"]

            async def speak(ws, text, mode):
                await ws.send_json({"type": "voice", "text": text, "final": True, "mode": mode})
                await asyncio.sleep(1.6)  # the ear joins segments said in one go (0.7 s), then the mind coalesces
                await until(lambda: not sora.busy and not yui.busy, 10)

            async with aiohttp.ClientSession() as s, s.ws_connect(url + "/ws", origin=url) as ws:  # as a browser
                await ws.receive_json()
                keys = {env.key for env in gateway.minds.values()}

                def in_the_house() -> bool:
                    v = gateway._views.get((0, 0))
                    return gateway._present is not None and v is not None and keys <= set(v.presences)

                await until(in_the_house, 10)
                await speak(ws, "今天好累啊", "handsfree")
                nobody = heard(sora) == [] and heard(yui) == []
                await speak(ws, "小铃，你在干嘛", "handsfree")
                await speak(ws, "我也想去", "handsfree")
                yui_heard = [p["payload"]["text"] for p in heard(yui)]
                follow = yui_heard == ["小铃，你在干嘛", "我也想去"] and heard(sora) == []
                say = asyncio.create_task(body.act("say", {"text": "我给你讲一个很长很长的故事，从前有一座山……"}))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:  # her line reaches the viewer, then the owner talks over it
                    msg = await asyncio.wait_for(ws.receive_json(), 5)
                    if msg.get("type") == "say":
                        break
                await asyncio.sleep(0.3)
                await ws.send_json({"type": "barge_in"})
                deadline = time.monotonic() + 3
                while cut is None and time.monotonic() < deadline:
                    msg = await asyncio.wait_for(ws.receive_json(), 3)
                    if msg.get("type") == "speech_cut":
                        cut = msg
                await say
                await speak(ws, "未来，等一下", "ptt")
                note = next((p["payload"].get("note_for_mind", "") for p in reversed(heard(sora))), "")
                ids = {fingerprint(env.key): n for n, env in gateway.minds.items() if env.key}
        finally:
            await house.stop()
            shutil.rmtree(root, ignore_errors=True)
        who = ids.get(cut.get("agent")) if cut is not None else None
        self.check(
            "10 hands-free attention and barge-in",
            nobody and follow and who == "sora" and "interrupted" in note,
            f"unaddressed: nobody woke {nobody}; named then follow-up reached yui only {follow}; "
            f"speech_cut {cut} ({who}); note to sora: {note!r}",
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="use Claude Sonnet 5.5 (real spend)")
    ap.add_argument("--keep", action="store_true", help="keep the temp dirs of the offline run")
    a = ap.parse_args()
    try:
        ok = asyncio.run(Scenario(a.real, a.keep).run())
    except TimeoutError as exc:
        print(f"[FAIL] scenario timed out: {exc}")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
