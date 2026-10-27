"""M5 acceptance: voice and the desktop pet — through the owner's window (the Gateway) on Xirang since M7.

    uv run python scripts/accept_m5.py                       # fake backend, no Azure calls
    bash -ic 'uv run python scripts/accept_m5.py --real'     # Claude Opus 5.5 + Azure Speech

Checks (docs/instruction.md, M5; D7):
  1. a spoken question gets a spoken answer within the agreed latency (3-6 s target): an Azure-synthesized Chinese
     question stands in for the microphone, is recognized by Azure STT, sent like the browser sends recognized
     speech, merged by the voice module, answered by Sora, and synthesized with her voice; lip sync is driven by
     the audio in the client (the browser part is smoke-tested by the web build with a fake microphone)
  2. the desktop pet and the web studio are two presentations of the same mind: both viewers receive the same
     events for Sora, and the pet page renders (headless Chrome screenshot into the run directory)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
import httpx

from mindform.assembly import make_backend
from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.house import House
from mindform.identity import fingerprint
from mindform.journal import Journal
from mindform.llm.base import LLMRequest
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.ontology import birth
from mindform.paths import REPO_ROOT, runs_dir

QUESTIONS = ["你好呀，你现在在做什么呢？", "那你最喜欢唱什么样的歌？"]


def fake(name: str):
    def policy(req: LLMRequest) -> FakeReply:
        if not req.first_step:
            return FakeReply()
        percs = req.latest("perceptions").content
        if name == "sora" and "voice.utterance" in percs:
            return FakeReply(calls=[("xirang__say", {"text": "我在电脑前写歌呢，你要听听吗？"})])
        return FakeReply()

    return policy


async def azure_tts_wav(text: str) -> bytes:
    region, key = os.environ["AZURE_SPEECH_REGION"], os.environ["AZURE_SPEECH_KEY"]
    ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-CN">'
            f'<voice name="zh-CN-YunxiNeural">{text}</voice></speak>')  # fmt: skip
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
            content=ssml.encode(),
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "riff-16khz-16bit-mono-pcm",
                "User-Agent": "mindform",
            },
        )
        r.raise_for_status()
        return r.content


async def azure_stt(wav: bytes) -> str:
    region, key = os.environ["AZURE_SPEECH_REGION"], os.environ["AZURE_SPEECH_KEY"]
    url = f"https://{region}.stt.speech.microsoft.com/speech/recognition/conversation/cognitiveservices/v1"
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(
            url,
            params={"language": "zh-CN"},
            content=wav,
            headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "audio/wav; codecs=audio/pcm; samplerate=16000"},
        )
        r.raise_for_status()
        return r.json().get("DisplayText", "")


class Scenario:
    def __init__(self, real: bool, keep: bool) -> None:
        self.real, self.keep = real, keep
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if real:
            self.root = REPO_ROOT / "var" / "accept_m5" / stamp
            self.runs = runs_dir() / "accept_m5" / stamp
            self.ledger = Ledger()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="accept_m5_"))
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
        cfg = MindConfig.load(self.homes[name].config_path)
        return {r: make_backend(cfg.route_backend(r, "demo")) for r in ("interactive", "background")}

    async def run(self) -> bool:
        house = House([self.homes[n] for n in self.names], relay_port=0, heartbeat_seconds=0, clock=Clock(),
                      backends={n: self.backends(n) for n in self.names}, journals=self.journals,
                      ledger=self.ledger, world_port=0, registry_port=0, plot_port=0)  # fmt: skip
        await house.start()
        gateway = house.gateway
        assert gateway is not None
        if not self.real:  # no Azure offline: a stand-in synthesizer of the right shape

            async def fake_synth(text, voice, style=None, lang="zh-CN", **kw):
                return b"\x00" * 6000 * max(1, len(text) // 7)

            gateway.speech._key, gateway.speech.region = "offline", "offline"
            gateway.speech.synthesize = fake_synth  # type: ignore[method-assign]
        url = f"http://127.0.0.1:{gateway.port}"
        me = fingerprint(gateway.minds["sora"].key)  # Sora as the browsers know her
        studio_seen: list[dict] = []
        pet_seen: list[dict] = []
        try:
            async with aiohttp.ClientSession() as s, s.ws_connect(url + "/ws", origin=url) as studio, \
                    s.ws_connect(url + "/ws", origin=url) as pet:  # fmt: skip
                await studio.receive_json()
                await pet.receive_json()
                await studio.send_json({"type": "audio_on", "enabled": True})
                await pet.send_json({"type": "audio_on", "enabled": True})

                async def pump(ws, into):
                    async for raw in ws:
                        if raw.type == aiohttp.WSMsgType.TEXT:
                            into.append(json.loads(raw.data))

                tasks = [asyncio.create_task(pump(studio, studio_seen)), asyncio.create_task(pump(pet, pet_seen))]
                # 1. voice round trip, twice: the first wake is cold (cache written), the second is the steady state
                timings = []
                for q in QUESTIONS:
                    stt_s = 0.0
                    if self.real:
                        wav = await azure_tts_wav(q)
                        t_stt = time.monotonic()
                        heard_text = await azure_stt(wav)
                        stt_s = time.monotonic() - t_stt
                    else:
                        heard_text = q
                    n_say = sum(1 for m in studio_seen if m["type"] == "say" and m.get("agent") == me)
                    t0 = time.monotonic()
                    await pet.send_json({"type": "voice", "text": heard_text, "final": True, "lang": "zh-CN"})
                    await until(
                        lambda n=n_say: (
                            sum(
                                1 for m in studio_seen if m["type"] == "say" and m.get("agent") == me and m.get("audio")
                            )
                            > n
                        ),
                        600 if self.real else 20,
                    )
                    t1 = time.monotonic()
                    say = [m for m in studio_seen if m["type"] == "say" and m.get("agent") == me][-1]
                    timings.append((heard_text, stt_s, t1 - t0, say))
                    await settle(house, 120)
                audio = await s.get(url + say["audio"])
                audio_ok = audio.status == 200 and len(await audio.read()) > 1000
                await asyncio.sleep(1)
                for t in tasks:
                    t.cancel()
            heard = [m["text"] for m in studio_seen if m["type"] == "heard"]
            ep = next(
                (e for e in house.minds["sora"].history.all() if any(p["source"] == "voice" for p in e["perceptions"])),
                None,
            )
            # browser recognition finalizes ~0.5-1 s after the speaker stops; REST recognition of the whole clip is
            # an upper bound for that, so it is added to the measured server-side time
            rows = [
                f"{h!r} -> {sy['text']!r} ({sy['duration_ms']} ms audio): {st:.2f} + {pl:.2f} = {st + pl:.2f} s"
                for h, st, pl, sy in timings
            ]
            warm = timings[-1][1] + timings[-1][2]
            within = warm <= 6.0 if self.real else True
            self.check(
                "1 spoken question -> spoken answer",
                bool(heard) and ep is not None and audio_ok and within,
                "recognition + merge/wake/think/synthesis per exchange (first = cold cache): "
                + "; ".join(rows)
                + f"; steady-state latency {warm:.2f} s (target 3-6 s)",
            )

            def mine(seen):
                return [(m["type"], m.get("text"), m.get("status"), m.get("audio")) for m in seen if agent_of(m) == me]

            same = mine(studio_seen) == mine(pet_seen) and bool(mine(studio_seen))
            shot = await self.screenshot(url + "/pet.html?agent=sora", "pet.png", "360,520")
            self.check(
                "2 pet and studio show the same mind",
                same,
                f"{len(mine(studio_seen))} Sora events on both viewers, identical: {same}; "
                f"pet screenshot: {shot or 'not taken'}",
            )
        finally:
            await house.stop()

        spent = self.ledger.total() - self.spend0
        ok = all(r[1] for r in self.results)
        self.runs.mkdir(parents=True, exist_ok=True)
        (self.runs / "report.json").write_text(json.dumps({"real": self.real, "results": self.results,
                                                           "spend_usd": round(spent, 4),
                                                           "tts_chars": gateway.speech.chars_synthesized},
                                                          ensure_ascii=False, indent=2))  # fmt: skip
        print(f"\n{'ALL PASS' if ok else 'SOME CHECKS FAILED'} · LLM spend ${spent:.4f} · logs {self.runs}")
        if not self.real and not self.keep and ok:
            shutil.rmtree(self.root, ignore_errors=True)
        return ok

    async def screenshot(self, page: str, name: str, size: str) -> str | None:
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if not chrome:
            return None
        self.runs.mkdir(parents=True, exist_ok=True)
        out = self.runs / name
        proc = await asyncio.create_subprocess_exec(
            chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader", f"--window-size={size}", "--virtual-time-budget=12000",
            "--default-background-color=00000000", f"--screenshot={out}", page,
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
        await asyncio.sleep(0.02)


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
