"""XR acceptance: the owner in person (WebXR) among the minds (docs/design/XR.md, spec/presence.md).

    uv run python scripts/accept_xr.py                        # fake backend (offline, free)
    uv run python scripts/accept_xr.py --no-browser           # without the browser end-to-end run (step 6)
    bash -ic 'uv run python scripts/accept_xr.py --real'      # real models (paid: the operator decides)

An in-process House (world, relay, minds sora, yui and nana born into a temporary MINDFORM_HOME) and the owner's
headset played over a real WebSocket, as the page sends it (presence samples with keep-alives, point, gesture,
voice with addressing hints; no browser). Checks:
  1. the owner enters in person in the garden: every mind gets the arrival
  2. facing Yui, pointing at the lanterns, the owner says "把这盏点亮吧": only Yui is addressed, her perception
     carries the facing and pointing notes, and she lights the lanterns (the object's state is lit)
  3. a pinch-to-talk to Nana saying "小空，你听到了吗": Nana and Sora are both addressed (R-3: pinch ∪ names)
  4. facing Sora for 3 s gives her an attention perception that does not wake her ...
  5. ... a wave while facing her wakes her, that wake's context (the journal: what prompt-dump shows) carries the
     attention, and she answers
  6. the browser end-to-end test (MINDFORM_BROWSER=1 uv run pytest -q tests/test_xr_browser.py)
Logs go to runs/accept_xr/<time>/ (journals, report.json).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.house import House
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir
from mindform.speech import AzureSpeech

LIGHT = "把这盏点亮吧"
HEAR = "小空，你听到了吗"
# only what the scenario needs: no sandbox container, contractor, relay contacts or board
ENVS = ["time", "self", "world", "voice", "presence"]
# where the minds stand in the garden (zones of world/studio.json); where the owner's head is (x, y, z): first on
# the bridge, where the page puts the owner entering the garden (more than 1.8 m from everyone: presence.near is a
# `latest` stream, so arriving right next to a mind would leave her only the newer "came up close"), then by Yui
PLACES = {"yui": "cherry", "sora": "pond", "nana": "engawa"}
BRIDGE = (-1.63, 1.15, -9.1)
OWNER_AT = (-0.9, 1.15, -5.0)
HEARTBEAT_S = 3600


def fake(name: str):
    def policy(req: LLMRequest) -> FakeReply:
        if req.turns:
            return FakeReply()
        p = req.segments[-1].content
        if name == "yui" and LIGHT in p:
            return FakeReply(calls=[
                ("world__use", {"object": "lanterns", "use": "light"}),
                ("world__say", {"text": "好，这就点亮！", "tone": "cheerful"}),
            ])  # fmt: skip
        if name == "nana" and HEAR in p:
            return FakeReply(calls=[("world__say", {"text": "我在这儿呢。", "tone": "gentle"})])
        if name == "sora" and HEAR in p:
            return FakeReply(calls=[("world__say", {"text": "听到啦！", "tone": "cheerful"})])
        if name == "sora" and "waved at you" in p:
            return FakeReply(calls=[
                ("world__emote", {"expression": "happy", "gesture": "wave"}),
                ("world__say", {"text": "嗨～我看到你啦！", "tone": "cheerful"}),
            ])  # fmt: skip
        return FakeReply()

    return policy


class Owner:
    """The owner's headset as the page drives it: presence samples on change and a keep-alive every 2 s (the
    server ends a body that is silent for 15 s), and the deixis messages."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self.ws = ws
        self.sample: dict | None = None
        self._task: asyncio.Task | None = None

    async def at(self, area: str, pos: tuple[float, float, float], facing: str | None, toward=None) -> None:
        tx, tz = toward if toward is not None else (pos[0], pos[2] - 1)
        yaw = math.atan2(tx - pos[0], tz - pos[2])
        self.sample = {"type": "presence", "xr": True, "area": area, "pos": list(pos), "yaw": round(yaw, 4),
                       "facing": facing}  # fmt: skip
        await self.ws.send_json(self.sample)
        if self._task is None:
            self._task = asyncio.create_task(self._keepalive())

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            if self.sample is not None:
                await self.ws.send_json(self.sample)

    async def point(self, target: str) -> None:
        await self.ws.send_json({"type": "point", "target": target})

    async def wave(self) -> None:
        await self.ws.send_json({"type": "gesture", "kind": "wave", "to": None})

    async def say(self, text: str, to: str | None = None, by: str | None = None) -> None:
        """One recognised segment, as the page sends it (with the addressee it chose, if any)."""
        msg = {"type": "voice", "text": text, "final": True, "lang": "zh-CN", "offset_ms": 0}
        if to is not None:
            msg |= {"to": to, "by": by}
        await self.ws.send_json(msg)

    async def leave(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self.sample = None
        await self.ws.send_json({"type": "presence", "xr": False})


class Scenario:
    def __init__(self, real: bool, keep: bool, browser: bool) -> None:
        self.real, self.keep, self.browser = real, keep, browser
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.runs = runs_dir() / "accept_xr" / stamp
        if real:
            self.root = REPO_ROOT / "var" / "accept_xr" / stamp
            self.ledger = Ledger()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_xr_"))
            self.ledger = Ledger(self.root / "ledger.jsonl")
        os.environ["MINDFORM_HOME"] = str(self.root)  # nothing of the real var/ is touched
        self.names = ("sora", "yui", "nana")
        self.homes = {n: birth(n, owner="Yingte", root=self.root / "minds") for n in self.names}
        for home in self.homes.values():
            cfg = home.config_path
            text = re.sub(r"(?ms)^enabled = \[.*?\]", "enabled = " + json.dumps(ENVS), cfg.read_text(encoding="utf-8"),
                          count=1)  # fmt: skip
            cfg.write_text(text, encoding="utf-8")
        self.journals = {n: Journal(n, root=self.runs) for n in self.homes}
        self.results: list[tuple[str, bool, str]] = []
        self.spend0 = self.ledger.total()

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def backends(self, name: str):
        if not self.real:
            be = FakeBackend(fake(name))
            return {"interactive": be, "background": be}
        be = make_backend(MindConfig.load(self.homes[name].config_path).route_backend("interactive", "accept"))
        return {"interactive": be, "background": be}

    async def run(self) -> bool:
        house = House([self.homes[n] for n in self.names], relay_port=0, heartbeat_seconds=HEARTBEAT_S, clock=Clock(),
                      backends={n: self.backends(n) for n in self.names}, journals=self.journals,
                      ledger=self.ledger, world_port=0)  # fmt: skip
        await house.start()
        t = 600 if self.real else 30
        world = house.world
        assert world is not None
        if not self.real:
            world.speech = AzureSpeech("MINDFORM_ACCEPT_NO_SPEECH_KEY", "MINDFORM_ACCEPT_NO_SPEECH_REGION")
        minds = house.minds
        sora, yui, nana = (minds[n] for n in self.names)
        try:
            async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{world.port}/ws") as ws:
                await ws.receive_json()  # the snapshot
                await settle(house, t)  # Sora may greet the first viewer
                for agent, zone in PLACES.items():
                    await world.move(agent, zone)
                await settle(house, t)
                owner = Owner(ws)
                pos = {a: world.xr.places.zone_pos(z) for a, z in PLACES.items()}

                # 1. the owner steps into the garden in person
                await owner.at("garden", BRIDGE, None, toward=(pos["yui"][0], pos["yui"][2]))
                await asyncio.sleep(0.5)
                arrived = {n: [x for x in perceived(minds[n], "presence", "near") if "stepped into the world" in x]
                           for n in self.names}  # fmt: skip
                self.check(
                    "1 arrival in person reaches every mind",
                    world.xr.body is not None and all(v and "spring garden" in v[0] for v in arrived.values()),
                    f"body {world.xr.body}; {', '.join(f'{n}: {v[:1]}' for n, v in arrived.items())}",
                )

                # 2. facing Yui, pointing at the lanterns: "light this one"
                lit0 = world.objects.get("lanterns", {}).get("lit")
                await owner.at("garden", OWNER_AT, "yui", toward=(pos["yui"][0], pos["yui"][2]))
                await owner.point("lanterns")
                r0 = yui.wakes
                await owner.say(LIGHT, to="yui", by="facing")
                await asyncio.sleep(1.5)  # the server joins segments said in one go (0.7 s), then the mind wakes
                await settle(house, t)
                heard = last_heard(world, LIGHT)
                notes = [p["payload"].get("note_for_mind", "") for e in yui.history.all()[r0:] for p in e["perceptions"]
                         if p["source"] == "voice" and p["payload"].get("text") == LIGHT]  # fmt: skip
                others = {n: bool(utterances(minds[n], LIGHT)) for n in ("sora", "nana")}
                lit = world.objects.get("lanterns", {}).get("lit")
                self.check(
                    "2 facing Yui and pointing: only she is addressed, with both notes, and she lights the lanterns",
                    heard == ["yui"]
                    and not any(others.values())
                    and len(notes) == 1
                    and "facing you" in notes[0]
                    and "pointed at the stone lanterns (lanterns)" in notes[0]
                    and lit0 is not True
                    and lit is True,
                    f"addressed {heard}; Yui's note {notes}; addressed elsewhere {others}; lanterns lit {lit0} -> {lit}; "
                    f"Yui did {[a['name'] for a in actions(yui, r0)]}",
                )

                # 3. pinch-and-hold on Nana while naming Sora: both are addressed
                await owner.at("garden", OWNER_AT, "nana", toward=(pos["nana"][0], pos["nana"][2]))
                l0, m0 = nana.wakes, sora.wakes
                await owner.say(HEAR, to="nana", by="pinch")
                await asyncio.sleep(1.5)
                await settle(house, t)
                heard = last_heard(world, HEAR)
                nana_note = utterances(nana, HEAR)
                self.check(
                    "3 pinch-to-talk to Nana naming Sora addresses both (pinch ∪ names)",
                    heard == ["nana", "sora"]
                    and bool(nana_note)
                    and nana_note[0].startswith("Yingte looked at you")
                    and bool(utterances(sora, HEAR))
                    and not utterances(yui, HEAR),
                    f"addressed {heard}; Nana's note {nana_note}; Sora heard it {bool(utterances(sora, HEAR))}; "
                    f"Nana did {[a['name'] for a in actions(nana, l0)]}, Sora did {[a['name'] for a in actions(sora, m0)]}",
                )

                # 4. facing Sora for 3 s: attention, without a wake
                m0 = sora.wakes
                await owner.at("garden", OWNER_AT, "sora", toward=(pos["sora"][0], pos["sora"][2]))
                await asyncio.sleep(3.0)
                waiting = [p.text for _, p in sora.inbox.buffers.get("presence.attention", [])]
                self.check(
                    "4 three seconds of facing Sora: a non-waking attention perception",
                    bool(waiting) and "looking at you" in waiting[0] and sora.wakes == m0 and not sora.busy,
                    f"waiting in her inbox {waiting}; wakes {m0} -> {sora.wakes}",
                )

                # 5. a wave while facing her wakes her; the attention is in that wake's context
                n_calls = len(self.journals["sora"].last_calls(10_000))
                await owner.wave()
                await asyncio.sleep(1.0)
                await settle(house, t)
                calls = self.journals["sora"].last_calls(10_000)[n_calls:]
                context = "\n".join(s["content"] for c in calls for s in c.get("segments", []))
                eps = sora.history.all()[m0:]
                streams = sorted({f"{p['source']}.{p['stream']}" for e in eps for p in e["perceptions"]})
                answered = [a["name"] for a in actions(sora, m0) if a["name"] in ("world.say", "world.emote")]
                self.check(
                    "5 a wave wakes Sora; the attention is in that wake's context; she answers",
                    sora.wakes == m0 + 1
                    and "has been looking at you" in context
                    and "waved at you" in context
                    and bool(answered),
                    f"wakes {m0} -> {sora.wakes}; perceptions {streams}; context has the attention "
                    f"{'has been looking at you' in context}, the wave {'waved at you' in context}; answered {answered}",
                )
                await owner.leave()
                await asyncio.sleep(0.3)
                self.check("  the body ends when the owner leaves", world.xr.body is None, f"body {world.xr.body}")
        finally:
            await house.stop()

        # 6. the browser end to end
        if self.browser:
            ok, detail = browser_e2e()
            self.check("6 browser end to end (tests/test_xr_browser.py)", ok, detail)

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


def perceived(mind, source: str, stream: str) -> list[str]:
    """Texts of a stream's perceptions: those already seen in a wake, then those still waiting in the inbox."""
    seen = [p["payload"].get("text", "") for e in mind.history.all() for p in e["perceptions"]
            if p["source"] == source and p["stream"] == stream]  # fmt: skip
    return seen + [p.text for _, p in mind.inbox.buffers.get(f"{source}.{stream}", [])]


def utterances(mind, text: str) -> list[str]:
    """The notes of the owner's utterance `text` as this mind's voice module perceived it (addressed to it)."""
    out = [p["payload"].get("note_for_mind", "") for e in mind.history.all() for p in e["perceptions"]
           if p["source"] == "voice" and p["stream"] == "utterance" and p["payload"].get("text") == text]  # fmt: skip
    return out + [p.payload.get("note_for_mind", "") for _, p in mind.inbox.buffers.get("voice.utterance", [])
                  if p.text == text]  # fmt: skip


def last_heard(world, text: str) -> list[str] | None:
    """Whom the world addressed `text` to (its transcript's `heard` entry)."""
    for t in reversed(world.transcript):
        if t.get("type") == "heard" and t.get("text") == text:
            return t.get("to")
    return None


def actions(mind, since: int) -> list[dict]:
    return [a for e in mind.history.all()[since:] for a in e["actions"]]


def browser_e2e() -> tuple[bool, str]:
    env = {**os.environ, "MINDFORM_BROWSER": "1"}
    env.pop("MINDFORM_HOME", None)
    cmd = [sys.executable, "-m", "pytest", "-q", "tests/test_xr_browser.py"]
    try:
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return False, "timed out after 900 s"
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    summary = lines[-1] if lines else proc.stderr[-300:]
    # a skip (prerequisites missing) is not a pass
    return proc.returncode == 0 and " passed" in summary and "skipped" not in summary, summary


async def settle(house: House, timeout: float) -> None:
    t0 = time.monotonic()
    quiet = 0
    while quiet < 4:
        busy = any(m.busy or m.inbox.wake_event.is_set() for m in house.minds.values())
        quiet = 0 if busy else quiet + 1
        if time.monotonic() - t0 > timeout:
            raise TimeoutError("minds did not settle")
        await asyncio.sleep(0.5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--real", action="store_true", help="real models (paid)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary minds of a fake run")
    ap.add_argument("--no-browser", action="store_true", help="skip the browser end-to-end run")
    a = ap.parse_args()
    try:
        return 0 if asyncio.run(Scenario(a.real, a.keep, not a.no_browser).run()) else 1
    except TimeoutError as exc:
        print(f"[FAIL] scenario timed out: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
