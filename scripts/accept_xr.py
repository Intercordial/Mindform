"""XR acceptance: the owner in person (WebXR) among the minds, through the owner's window (apps/house/spec/presence.md).

    uv run python scripts/accept_xr.py                        # fake backend (offline, free)
    uv run python scripts/accept_xr.py --no-browser           # without the browser end-to-end run (check 7)
    bash -ic 'uv run python scripts/accept_xr.py --real'      # real models (paid: the operator decides)

An in-process House (minds sora, yui and nana born from their prefabs into a root of the script's own, with the
registry node, the plot server and the Gateway deployed there, never in the owner's var/xirang) and the owner's
headset played over a real WebSocket to the Gateway, as the page sends it (viewer protocol v2: `xr_pose` samples
with keep-alives, `point`, `gesture`, `voice` with addressing hints; no browser). The minds stand in the spring
garden of Sora's house (plot 0,0): Yui under the weeping cherry, Sora by the koi pond, Nana on the engawa. Checks:
  1. the owner enters the garden in person: every house mind in the focus plot gets the arrival
  2. facing Yui, pointing at the lanterns, the owner says "把这盏点亮吧": only Yui is addressed (`heard.to`), her
     perception carries the facing and the pointing notes, and she lights the lanterns (the element's state)
  3. a pinch-to-talk on Nana saying "小空，你听到了吗": Nana and Sora are both addressed (R-3: pinch ∪ names)
  4. facing Sora for 3 s gives her an attention perception that does not wake her ...
  5. ... a wave while facing her wakes her, that wake's context carries the attention, and she answers
  6. the body ends when the owner leaves immersion
  7. the browser end-to-end test (MINDFORM_BROWSER=1 uv run pytest -q apps/house/house_tests/test_xr_browser.py); SKIP with
     --no-browser, FAIL when it is missing or skipped
Logs go to runs/accept_xr/<time>/ (journals, report.json).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

import aiohttp
import tomli_w

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.house import House
from mindform.journal import Journal
from mindform.keys import fingerprint
from mindform.llm.base import AssistantTurn, LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import MindHome, birth
from mindform.paths import REPO_ROOT, runs_dir
from mindform.speech import AzureSpeech

LIGHT = "把这盏点亮吧"
HEAR = "小空，你听到了吗"
NAMES = ("sora", "yui", "nana")
# only what the scenario needs: no sandbox container, contractor, relay contacts or board
ENVS = ["time", "self", "identity", "xirang", "voice", "presence"]
HOUSE = (0, 0)
PLACES = {"yui": "cherry", "sora": "pond", "nana": "engawa"}  # zones of the spring garden (world/plots/house.json)
# the owner's head (plot-local x, y, z; the garden floor is at -0.45): first on the arched bridge, more than 1.8 m from
# everyone (presence.near is a `latest` stream: arriving right next to a mind would leave her only "came up close"),
# then near Yui
BRIDGE = (62.28, 1.15, 54.9)
OWNER_AT = (63.9, 1.15, 59.3)
HEARTBEAT_S = 3600
TIMEOUT_S = 30


class Fake:
    """Scripted minds: Yui lights the lanterns when asked, Nana and Sora answer the pinch, Sora waves back. What
    each mind was shown when a wake started (the newest perceptions) is kept, as prompt-dump would show it."""

    def __init__(self) -> None:
        self.seen: dict[str, list[str]] = {n: [] for n in NAMES}

    def policy(self, name: str):
        def reply(req: LLMRequest) -> FakeReply:
            seg = req.latest("perceptions") or (req.segments[-1] if req.segments else None)
            text = seg.content if seg is not None else ""
            if any(isinstance(t, AssistantTurn) for t in req.current_turns):
                return FakeReply()  # one step per wake
            self.seen[name].append(text)
            if name == "yui" and LIGHT in text:
                return FakeReply(calls=[("xirang__use", {"element": "lanterns", "use": "light"}),
                                        ("xirang__say", {"text": "好，这就点亮！", "tone": "cheerful"})])  # fmt: skip
            if name == "nana" and HEAR in text:
                return FakeReply(calls=[("xirang__say", {"text": "我在这儿呢。", "tone": "gentle"})])
            if name == "sora" and HEAR in text:
                return FakeReply(calls=[("xirang__say", {"text": "听到啦！", "tone": "cheerful"})])
            if name == "sora" and "waved at you" in text:
                return FakeReply(calls=[("xirang__emote", {"expression": "happy", "gesture": "wave"}),
                                        ("xirang__say", {"text": "嗨～我看到你啦！", "tone": "cheerful"})])  # fmt: skip
            return FakeReply()

        return reply


class Owner:
    """The owner's headset as the page drives it: `xr_pose` samples on change and a keep-alive every 2 s (the
    Gateway ends a body that is silent for 15 s), and the deixis messages; characters named by their browser ids."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse, ids: dict[str, str]) -> None:
        self.ws = ws
        self.ids = ids  # mind -> browser id (fingerprint)
        self.sample: dict[str, Any] | None = None
        self._task: asyncio.Task | None = None

    async def at(self, pos: tuple[float, float, float], facing: str | None, toward: tuple[float, float]) -> None:
        yaw = math.atan2(toward[0] - pos[0], toward[1] - pos[2])
        self.sample = {"type": "xr_pose", "plot": list(HOUSE), "xr": True, "pos": list(pos), "yaw": round(yaw, 4),
                       "facing": self.ids.get(facing) if facing else None}  # fmt: skip
        await self.ws.send_json(self.sample)
        if self._task is None:
            self._task = asyncio.create_task(self._keepalive())

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            if self.sample is not None:
                await self.ws.send_json(self.sample)

    async def point(self, target: str) -> None:
        await self.ws.send_json({"type": "point", "plot": list(HOUSE), "target": target})

    async def wave(self) -> None:
        await self.ws.send_json({"type": "gesture", "kind": "wave", "to": None})

    async def say(self, text: str, to: str | None = None, by: str | None = None) -> None:
        """One recognised segment, as the page sends it (with the addressee it chose, if any)."""
        msg: dict[str, Any] = {"type": "voice", "text": text, "final": True, "lang": "zh-CN", "offset_ms": 0}
        if to is not None:
            msg |= {"to": self.ids[to], "by": by}
        await self.ws.send_json(msg)

    async def leave(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self.sample = None
        await self.ws.send_json({"type": "xr_pose", "xr": False})


def edit_config(home: MindHome, envs: list[str]) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": envs, "available": []}
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


class Scenario:
    def __init__(self, real: bool, keep: bool, browser: bool) -> None:
        self.real, self.keep, self.browser = real, keep, browser
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.runs = runs_dir() / "accept_xr" / stamp
        if real:
            self.root = REPO_ROOT / "var" / "accept_xr" / stamp
            self.ledger = Ledger()  # the global ledger: the budget cap holds
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_xr_"))
            self.ledger = Ledger(self.root / "ledger.jsonl")
        self.root.mkdir(parents=True, exist_ok=True)
        self.homes = {n: birth(n, prefab=n, owner="Yingte", root=self.root / "minds") for n in NAMES}
        for home in self.homes.values():
            edit_config(home, ENVS)
        self.journals = {n: Journal(n, root=self.runs) for n in NAMES}
        self.fake = Fake()
        self.results: list[tuple[str, str, str]] = []  # (name, PASS | FAIL | SKIP, detail)
        self.seen: list[dict[str, Any]] = []  # what the owner's browser received
        self.spend0 = self.ledger.total()

    def check(self, name: str, ok: bool | None, detail: str) -> None:
        status = "SKIP" if ok is None else "PASS" if ok else "FAIL"
        self.results.append((name, status, detail))
        print(f"[{status}] {name}: {detail}", flush=True)

    def backends(self, name: str) -> dict[str, Any]:
        if not self.real:
            be = FakeBackend(self.fake.policy(name))
            return {"interactive": be, "background": be}
        be = make_backend(MindConfig.load(self.homes[name].config_path).route_backend("interactive", "accept"))
        return {"interactive": be, "background": be}

    async def run(self) -> bool:
        house = House([self.homes[n] for n in NAMES], relay_port=0, heartbeat_seconds=HEARTBEAT_S, clock=Clock(),
                      backends={n: self.backends(n) for n in NAMES}, journals=self.journals, ledger=self.ledger,
                      world_port=0, registry_port=0, plot_port=0)  # fmt: skip
        t = 600 if self.real else TIMEOUT_S
        try:
            await house.start()
            await self.scene(house, t)
        except Exception as e:  # noqa: BLE001 - reported as a failure of the scenario
            self.check("scenario", False, f"{type(e).__name__}: {e}")
        finally:
            await house.stop()
        if self.browser:
            ok, detail = browser_e2e()
            self.check("7 browser end to end (house_tests/test_xr_browser.py)", ok, detail)
        else:
            self.check("7 browser end to end (house_tests/test_xr_browser.py)", None, "--no-browser")
        spent = self.ledger.total() - self.spend0
        ok = all(r[1] != "FAIL" for r in self.results)
        self.runs.mkdir(parents=True, exist_ok=True)
        (self.runs / "report.json").write_text(
            json.dumps({"real": self.real, "results": self.results, "spend_usd": round(spent, 4)},
                       ensure_ascii=False, indent=2), encoding="utf-8")  # fmt: skip
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · LLM spend ${spent:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok

    async def scene(self, house: House, t: float) -> None:
        gw = house.gateway
        assert gw is not None
        if not self.real:
            gw.speech = AzureSpeech("MINDFORM_ACCEPT_NO_SPEECH_KEY", "MINDFORM_ACCEPT_NO_SPEECH_REGION")
        minds = house.minds
        sora, yui, nana = (minds[n] for n in NAMES)
        bodies = {n: gw.minds[n] for n in NAMES}  # the minds' Xirang environments
        ids = {n: fingerprint(env.key) for n, env in bodies.items()}
        url = f"http://127.0.0.1:{gw.port}"
        async with aiohttp.ClientSession() as s, s.ws_connect(url + "/ws", origin=url) as ws:
            pump = asyncio.create_task(self.pump(ws))
            try:
                await until(lambda: in_the_house(gw, bodies), 20)
                await settle(house, t)  # Sora may greet the first viewer
                for n, zone in PLACES.items():
                    r = await bodies[n].act("move_to", {"zone": zone})
                    assert not r.is_error, r.content
                await until(lambda: all(zone_of(gw, bodies[n]) == z for n, z in PLACES.items()), 20)
                await settle(house, t)
                owner = Owner(ws, ids)
                pos = {n: gw.xr.spots()[n].pos for n in NAMES}

                # 1. the owner steps into the garden in person
                await owner.at(BRIDGE, None, toward=(pos["yui"][0], pos["yui"][2]))
                await asyncio.sleep(0.5)
                arrived = {n: [x for x in perceived(minds[n], "presence", "near") if "stepped into the world" in x]
                           for n in NAMES}  # fmt: skip
                self.check(
                    "1 arrival in person reaches every house mind in the focus plot",
                    gw.xr.body is not None and all(v and "spring garden" in v[0] for v in arrived.values()),
                    f"body {gw.xr.body}; " + "; ".join(f"{n}: {v[:1]}" for n, v in arrived.items()),
                )

                # 2. facing Yui, pointing at the lanterns: "light this one"
                lit0 = lantern_lit(gw)
                await owner.at(OWNER_AT, "yui", toward=(pos["yui"][0], pos["yui"][2]))
                await owner.point("lanterns")
                r0 = yui.wakes
                await owner.say(LIGHT, to="yui", by="facing")
                await asyncio.sleep(1.5)  # the window joins segments said in one go (0.7 s), then the mind wakes
                await settle(house, t)
                await until(lambda: lantern_lit(gw) is True or not yui.busy, 10)
                heard = self.heard_to(LIGHT, ids)
                notes = utterances(yui, LIGHT)
                others = {n: bool(utterances(minds[n], LIGHT)) for n in ("sora", "nana")}
                lit = lantern_lit(gw)
                self.check(
                    "2 facing Yui and pointing: only she is addressed, with both notes, and she lights the lanterns",
                    heard == ["yui"]
                    and not any(others.values())
                    and len(notes) == 1
                    and "facing you" in notes[0]
                    and "pointed at the stone lantern (lanterns)" in notes[0]
                    and lit0 is not True
                    and lit is True,
                    f"heard.to {heard}; Yui's note {notes}; addressed elsewhere {others}; lanterns lit {lit0} -> {lit}; "
                    f"Yui did {[a['name'] for a in actions(yui, r0)]}",
                )

                # 3. pinch-and-hold on Nana while naming Sora: both are addressed
                await owner.at(OWNER_AT, "nana", toward=(pos["nana"][0], pos["nana"][2]))
                l0, m0 = nana.wakes, sora.wakes
                await owner.say(HEAR, to="nana", by="pinch")
                await asyncio.sleep(1.5)
                await settle(house, t)
                heard = self.heard_to(HEAR, ids)
                nana_note = utterances(nana, HEAR)
                self.check(
                    "3 pinch-to-talk on Nana naming Sora addresses both (pinch ∪ names)",
                    heard == ["nana", "sora"]
                    and bool(nana_note)
                    and nana_note[0].startswith("Yingte looked at you")
                    and bool(utterances(sora, HEAR))
                    and not utterances(yui, HEAR),
                    f"heard.to {heard}; Nana's note {nana_note}; Sora heard it {bool(utterances(sora, HEAR))}; "
                    f"Nana did {[a['name'] for a in actions(nana, l0)]}, Sora did {[a['name'] for a in actions(sora, m0)]}",
                )

                # 4. facing Sora for 3 s: attention, without a wake
                m0 = sora.wakes
                await owner.at(OWNER_AT, "sora", toward=(pos["sora"][0], pos["sora"][2]))
                await asyncio.sleep(3.0)
                waiting = [p.text for _, p in sora.inbox.buffers.get("presence.attention", [])]
                self.check(
                    "4 three seconds of facing Sora: a non-waking attention perception",
                    bool(waiting) and "looking at you" in waiting[0] and sora.wakes == m0 and not sora.busy,
                    f"waiting in her inbox {waiting}; wakes {m0} -> {sora.wakes}",
                )

                # 5. a wave while facing her wakes her; the attention is in that wake's context
                n_calls = len(self.journals["sora"].last_calls(100_000))
                n_seen = len(self.fake.seen["sora"])
                await owner.wave()
                await asyncio.sleep(1.0)
                await settle(house, t)
                calls = self.journals["sora"].last_calls(100_000)[n_calls:]
                context = "\n".join(s["content"] for c in calls for s in c.get("segments", []))
                context += "\n".join(json.dumps(c.get("request"), ensure_ascii=False) for c in calls)
                context += "\n".join(self.fake.seen["sora"][n_seen:])
                eps = sora.history.all()[m0:]
                streams = sorted({f"{p['source']}.{p['stream']}" for e in eps for p in e["perceptions"]})
                answered = [a["name"] for a in actions(sora, m0) if a["name"] in ("xirang.say", "xirang.emote")]
                self.check(
                    "5 a wave wakes Sora; the attention is in that wake's context; she answers",
                    sora.wakes == m0 + 1
                    and "has been looking at you" in context
                    and "waved at you" in context
                    and bool(answered),
                    f"wakes {m0} -> {sora.wakes}; perceptions {streams}; context has the attention "
                    f"{'has been looking at you' in context}, the wave {'waved at you' in context}; answered {answered}",
                )

                # 6. leaving immersion ends the body
                await owner.leave()
                await asyncio.sleep(0.3)
                left = all(any("took off the headset" in x for x in perceived(minds[n], "presence", "near"))
                           for n in NAMES)  # fmt: skip
                self.check("6 the body ends when the owner leaves", gw.xr.body is None and left,
                           f"body {gw.xr.body}; every mind told {left}")  # fmt: skip
            finally:
                pump.cancel()

    async def pump(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        async for raw in ws:
            if raw.type == aiohttp.WSMsgType.TEXT:
                self.seen.append(json.loads(raw.data))

    def heard_to(self, text: str, ids: dict[str, str]) -> list[str] | None:
        """Whom the window said `text` was for: the `heard` message the browser got (`to`: browser ids -> names)."""
        names = {fp: n for n, fp in ids.items()}
        for m in reversed(self.seen):
            if m.get("type") == "heard" and m.get("text") == text:
                return [names.get(x, x) for x in m.get("to", [])]
        return None


def in_the_house(gw: Any, bodies: dict[str, Any]) -> bool:
    v = gw._views.get(HOUSE)
    return gw._present is not None and v is not None and {b.key for b in bodies.values()} <= set(v.presences)


def zone_of(gw: Any, body: Any) -> str | None:
    v = gw._views.get(HOUSE)
    p = v.presences.get(body.key) if v is not None else None
    return p.get("zone") if isinstance(p, dict) else None


def lantern_lit(gw: Any) -> bool | None:
    v = gw._views.get(HOUSE)
    state = v.states.get("lanterns") if v is not None else None
    return state.get("lit") if isinstance(state, dict) else None


def perceived(mind: Any, source: str, stream: str) -> list[str]:
    """Texts of a stream's perceptions: those already seen in a wake, then those still waiting in the inbox."""
    seen = [p["payload"].get("text", "") for e in mind.history.all() for p in e["perceptions"]
            if p["source"] == source and p["stream"] == stream]  # fmt: skip
    return seen + [p.text for _, p in mind.inbox.buffers.get(f"{source}.{stream}", [])]


def utterances(mind: Any, text: str) -> list[str]:
    """The notes of the owner's utterance `text` as this mind's voice module perceived it (addressed to it)."""
    out = [p["payload"].get("note_for_mind", "") for e in mind.history.all() for p in e["perceptions"]
           if p["source"] == "voice" and p["stream"] == "utterance" and p["payload"].get("text") == text]  # fmt: skip
    return out + [p.payload.get("note_for_mind", "") for _, p in mind.inbox.buffers.get("voice.utterance", [])
                  if p.text == text]  # fmt: skip


def actions(mind: Any, since: int) -> list[dict[str, Any]]:
    return [a for e in mind.history.all()[since:] for a in e["actions"]]


def browser_e2e() -> tuple[bool, str]:
    """The browser end-to-end test; a missing test or a skip (prerequisites missing) is not a pass."""
    test = REPO_ROOT / "apps" / "house" / "house_tests" / "test_xr_browser.py"
    if not test.exists():
        return False, "apps/house/house_tests/test_xr_browser.py is missing"
    env = {**os.environ, "MINDFORM_BROWSER": "1"}
    cmd = [sys.executable, "-m", "pytest", "-q", "apps/house/house_tests/test_xr_browser.py"]
    try:
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return False, "timed out after 900 s"
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    summary = lines[-1] if lines else proc.stderr[-300:]
    return proc.returncode == 0 and " passed" in summary and "skipped" not in summary, summary


async def until(cond: Any, timeout: float = 10.0) -> Any:
    """Wait (real time) until cond() is truthy; returns its value (TimeoutError otherwise)."""
    async with asyncio.timeout(timeout):
        while not (value := cond()):
            await asyncio.sleep(0.05)
    return value


async def settle(house: House, timeout: float) -> None:
    """Wait until no mind is busy or about to wake (2 s of quiet)."""
    t0 = time.monotonic()
    quiet = 0
    while quiet < 4:
        busy = any(m.busy or m.inbox.wake_event.is_set() for m in house.minds.values())
        quiet = 0 if busy else quiet + 1
        if time.monotonic() - t0 > timeout:
            raise TimeoutError("the minds did not settle")
        await asyncio.sleep(0.5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--real", action="store_true", help="real models (paid)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary root of a fake run")
    ap.add_argument("--no-browser", action="store_true", help="skip the browser end-to-end run")
    a = ap.parse_args()
    return 0 if asyncio.run(Scenario(a.real, a.keep, not a.no_browser).run()) else 1


if __name__ == "__main__":
    sys.exit(main())
