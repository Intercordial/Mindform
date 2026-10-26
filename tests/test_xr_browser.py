"""The WebXR mode end to end (docs/design/XR.md §8): the built page in headless Chromium with IWER as a
Vision-Pro-like headset, against an in-process World whose three minds have world, voice and presence modules.

web/e2e/xr.mjs drives the page (enter VR through the button, teleport by a floor pinch, face Sora and speak, go
to the garden, point at the lanterns, leave through the panel) and prints what it saw; this test asserts on that,
on what the world server received and on what the minds perceived. Screenshots go to runs/xr/shots
(MINDFORM_XR_SHOTS). Skipped unless node, the web build, playwright-core with its cached Chromium, IWER and a VRM
model are all there (`cd web && npm install && npm run build`; the browser comes from `npx playwright-core install
chromium` or an existing cache). Slow (about two minutes): SwiftShader renders two or three frames per second.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from mindform.clock import Clock
from mindform.env.base import EnvContext
from mindform.env.presence import PresenceEnv
from mindform.env.voice import VoiceEnv
from mindform.env.world import WorldEnv
from mindform.speech import AzureSpeech
from mindform.world import World

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
SCRIPT = WEB / "e2e" / "xr.mjs"
INDEX = WEB / "dist" / "index.html"
IWER = WEB / "node_modules" / "iwer" / "build" / "iwer.min.js"
PLAYWRIGHT = WEB / "node_modules" / "playwright-core"
MODELS = ROOT / "assets" / "models"  # gitignored: the VRM files (or the placeholder: npm run fetch-placeholder)
TOKEN = "xr-e2e-access-token_test_only"
MINDS = {
    "sora": ("天野空", ("天野", "空", "Sora")),
    "yui": ("白石结衣", ("小衣", "Yui")),
    "nana": ("水濑奈奈", ("奈奈", "Nana")),
}


def _chromium() -> Path | None:
    """The Chromium build this playwright-core expects, if it is installed (never downloaded here)."""
    try:
        browsers = json.loads((PLAYWRIGHT / "browsers.json").read_text(encoding="utf-8"))["browsers"]
        rev = next(b["revision"] for b in browsers if b["name"] == "chromium")
    except (OSError, ValueError, KeyError, StopIteration):
        return None
    cache = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path.home() / ".cache" / "ms-playwright")
    path = cache / f"chromium-{rev}"
    return path if (path / "INSTALLATION_COMPLETE").exists() else None


def _node_major() -> int:
    """Major version of `node` on PATH (0 when there is none); playwright-core needs 20 or later."""
    node = shutil.which("node")
    if node is None:
        return 0
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout
        return int(out.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def _missing() -> str | None:
    if _node_major() < 20:
        return "node 20 or later is not on PATH"
    if not INDEX.exists():
        return "web/dist is not built (cd web && npm run build)"
    if not (PLAYWRIGHT / "package.json").exists() or not IWER.exists():
        return "web devDependencies are not installed (cd web && npm install)"
    if _chromium() is None:
        return "playwright's Chromium is not in the cache (cd web && npx playwright-core install chromium)"
    if not any(MODELS.glob("*.vrm")):
        return "no character model in assets/models (cd web && npm run fetch-placeholder)"
    return None


MISSING = _missing()
pytestmark = [pytest.mark.browser, pytest.mark.skipif(MISSING is not None, reason=str(MISSING))]


async def _mind(world: World, tmp_path: Path, agent_id: str) -> list:
    got: list = []
    name, aliases = MINDS[agent_id]
    for env in (WorldEnv(world, agent_id, name, aliases), VoiceEnv(world, agent_id), PresenceEnv(world, agent_id)):
        d = tmp_path / f"{agent_id}-{env.name}"
        d.mkdir()
        await env.start(EnvContext(mind=agent_id, emit=got.append, clock=Clock(), state_dir=d))
    return got


@pytest.fixture
async def xr_world(tmp_path):
    world = World.load(
        ROOT / "world" / "studio.json", ambient=tmp_path / "no-ambient.json", clock=Clock(), port=0, owner="Yingte",
        static_dir=WEB / "dist", models_dir=MODELS,
        speech=AzureSpeech("MINDFORM_TEST_NO_SPEECH_KEY", "MINDFORM_TEST_NO_SPEECH_REGION"),
    )  # fmt: skip
    world.access_token = TOKEN  # not required on loopback; the page gets it in its URL, telemetry must not leak it
    await world.start()
    yield world
    await world.stop()


def _shots_dir() -> Path:
    """Screenshots for people to look at: runs/xr/shots of the checkout (gitignored), or MINDFORM_XR_SHOTS."""
    return Path(os.environ.get("MINDFORM_XR_SHOTS") or ROOT / "runs" / "xr" / "shots")


async def test_immersive_session_end_to_end(xr_world, tmp_path):
    world = xr_world
    got = {a: await _mind(world, tmp_path, a) for a in MINDS}
    # what the server's XR hub receives, and whether the owner's body exists while the page runs
    received: list[tuple[str, dict]] = []
    hub_message = world.xr.message

    async def record(ws, kind, msg):
        received.append((kind, msg))
        await hub_message(ws, kind, msg)

    world.xr.message = record  # type: ignore[method-assign]
    bodies: list = []

    async def sample_body():
        while True:
            bodies.append(world.xr.body)
            await asyncio.sleep(0.2)

    sampler = asyncio.create_task(sample_body())
    shots = _shots_dir()
    proc = await asyncio.create_subprocess_exec(
        "node", str(SCRIPT), "--base", f"http://127.0.0.1:{world.port}/?token={TOKEN}", "--out", str(shots),
        cwd=WEB, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=420)
    except TimeoutError:
        proc.kill()
        raise
    finally:
        sampler.cancel()
    lines = [ln for ln in stdout.decode().splitlines() if ln.startswith("{")]
    assert lines, f"no result from the browser run:\n{stderr.decode()[-3000:]}"
    r = json.loads(lines[-1])
    assert r["ok"], f"{r.get('error')}\n{stderr.decode()[-3000:]}"
    steps = r["steps"]

    # (a) the button starts the session; frames come through setAnimationLoop; the eyes are 1.6 m above the floor
    session = steps["session"]
    assert session["presenting"] and session["clicks"] in (1, 2) and "xr-presenting" in session["bodyClass"]
    assert r["frames"] > 0 and session["frames"] > 0  # counted in the setAnimationLoop callback, from XRFrames
    assert session["pose"]["eye"] == pytest.approx(1.6, abs=0.05)
    assert session["headAboveFloor"] == pytest.approx(1.6, abs=0.06)
    assert session["pose"]["area"] == "studio" and all(session["labels"].values())
    for name, eyes in r["eyes"].items():  # both eyes drawn (stereo), none blank
        assert eyes["left"]["spread"] > 8 and eyes["right"]["spread"] > 8, (name, eyes)

    # (b) a floor pinch teleports the head onto the target, a walkable cell; the ring shows while held
    tp = steps["teleport"]
    assert tp["target"] is not None and tp["offset"] < 0.1, tp
    assert tp["here"]["free"] and tp["markerWhileHeld"] >= 1
    assert tp["pointer"]["mode"] == "transient-pointer" and tp["pointer"]["startHit"]["kind"] == "floor"
    garden = steps["garden"]
    assert garden["target"] is not None and garden["offset"] < 0.1 and garden["here"]["area"] == "garden", garden

    # (c) a pinch on the lanterns points at them (client message, accepted by the server)
    assert {"type": "point", "target": "lanterns"} in r["sent"], steps["point"]
    assert ("point", {"type": "point", "target": "lanterns"}) in received

    # (d) facing Sora, a hands-free line is for her alone, with the reason; she also noticed the attention
    facing = steps["facing"]
    text = facing["voiceText"]
    assert facing["addressee"] == {"to": "sora", "by": "facing"} and facing["bubble"]
    voice = [m for m in r["sent"] if m["type"] == "voice"]
    assert voice and voice[-1]["to"] == "sora" and voice[-1]["by"] == "facing"
    heard = [p for p in got["sora"] if p.source == "voice" and p.stream == "utterance" and p.text == text]
    assert len(heard) == 1 and "facing you" in heard[0].payload["note_for_mind"], [p.payload for p in got["sora"]]
    for other in ("yui", "nana"):
        assert not [p for p in got[other] if p.source == "voice"]
        assert [p.stream for p in got[other] if p.source == "world" and p.text == text] == ["overheard"]
    assert [p for p in got["sora"] if p.source == "presence" and p.stream == "attention"]
    assert not [p for p in got["yui"] + got["nana"] if p.source == "presence" and p.stream == "attention"]
    assert world.transcript and any(t.get("type") == "heard" and t.get("to") == ["sora"] for t in world.transcript)

    # (e) presence samples arrived and the body existed; leaving sends xr:false and ends it
    samples = [m for k, m in received if k == "presence" and m.get("xr") is True]
    assert len(samples) >= 3 and any(m.get("facing") == "sora" for m in samples)
    assert any(b is not None for b in bodies) and world.xr.body is None
    assert ("presence", {"type": "presence", "xr": False}) in received
    assert steps["exit"]["exitedBy"] == "panel" and not steps["exit"]["presenting"]
    arrived = [p for p in got["sora"] if p.source == "presence" and p.stream == "near"]
    assert arrived and "in person" in arrived[0].text

    # (f) telemetry went to runs/xr under MINDFORM_RUNS, without the access token
    files = list((Path(os.environ["MINDFORM_RUNS"]) / "xr").glob("*.jsonl"))
    assert files, "no telemetry written"
    raw = "".join(f.read_text(encoding="utf-8") for f in files)
    events = {json.loads(line)["event"] for line in raw.splitlines()}
    assert {"hello", "session", "frames", "session_end"} <= events, events
    assert TOKEN not in raw and TOKEN not in json.dumps(r["sent"])

    # (g) no page errors or unexpected console errors (the expected noise is listed in the result)
    assert r["errors"] == [], r["errors"]
    assert all(Path(s).exists() for s in r["shots"])
