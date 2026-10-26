"""The WebXR mode end to end (docs/design/XR.md §8): the built page in headless Chromium with IWER as a
Vision-Pro-like headset, against an in-process World whose three minds have world, voice and presence modules.

web/e2e/xr.mjs drives the page (enter VR through the button, teleport by a floor pinch, face Sora and speak,
pinch-to-talk to Sora and then quickly to Yui, go to the garden, try a teleport under the hanging blossom, point at
the lanterns and speak, leave through the panel, enter again) and prints what it saw; this test asserts on that, on
what the world server accepted and on what the minds perceived. Screenshots go to runs/xr/shots (MINDFORM_XR_SHOTS).

Opt-in (tests/conftest.py): `MINDFORM_BROWSER=1 uv run pytest -q tests/test_xr_browser.py` or `-m browser`. Then
it is skipped unless node, the web build, playwright-core with its cached Chromium, IWER and a VRM model are all
there (`cd web && npm install && npm run build`; the browser comes from `npx playwright-core install chromium` or
an existing cache), and it fails when web/dist is older than its sources (the same check as scripts/up.sh). Slow
(about two and a half minutes): SwiftShader renders two or three frames per second.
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
# what the build is made from: scripts/up.sh rebuilds when any of these is newer than web/dist/index.html
SOURCES = ("src", "motions", "index.html", "pet.html", "package.json", "vite.config.ts")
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


def _stale() -> list[str]:
    """Sources newer than the build (as scripts/up.sh decides; directories count, for added or removed files)."""
    built = INDEX.stat().st_mtime
    out = []
    for name in SOURCES:
        top = WEB / name
        paths = [top, *top.rglob("*")] if top.is_dir() else [top]
        out += [str(p.relative_to(WEB)) for p in paths if p.exists() and p.stat().st_mtime > built]
    return out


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
    stale = _stale()
    assert not stale, f"web/dist is stale (cd web && npm run build): newer sources {stale[:5]}"
    world = xr_world
    got = {a: await _mind(world, tmp_path, a) for a in MINDS}
    # what the server's XR hub received and what it made of it (in order): (kind, message, body exists after it,
    # point held after it); the page's disconnect as ("gone", None, body existed before it, None)
    received: list[tuple[str, dict | None, bool, str | None]] = []
    hub_message, hub_gone = world.xr.message, world.xr.gone

    def point() -> str | None:
        return world.xr._point[0] if world.xr._point else None

    async def record(ws, kind, msg):
        await hub_message(ws, kind, msg)
        received.append((kind, msg, world.xr.body is not None, point()))

    def gone(ws):
        received.append(("gone", None, world.xr.body is not None, None))
        hub_gone(ws)

    world.xr.message = record  # type: ignore[method-assign]
    world.xr.gone = gone  # type: ignore[method-assign]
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

    def heard(agent: str, text: str) -> list:
        """The owner's words as `agent`'s voice module perceived them (addressed to it)."""
        return [p for p in got[agent] if p.source == "voice" and p.stream == "utterance" and p.text == text]

    def note(p) -> str:
        return p.payload.get("note_for_mind", "")

    # (a) the button starts the session (voice on: the first click opens the microphone, the second enters);
    # frames come through setAnimationLoop; the eyes are 1.6 m above the floor
    session = steps["session"]
    assert session["presenting"] and session["clicks"] == 2 and "xr-presenting" in session["bodyClass"], session
    assert session["seen"][0] == {"label": "准备好了，再点一次进入", "gum": 1} and session["warmed"], session
    assert r["frames"] > 0 and session["frames"] > 0  # counted in the setAnimationLoop callback, from XRFrames
    assert session["pose"]["eye"] == pytest.approx(1.6, abs=0.05)
    assert session["headAboveFloor"] == pytest.approx(1.6, abs=0.06)
    assert session["pose"]["area"] == "studio" and all(session["labels"].values())
    for name, eyes in r["eyes"].items():  # both eyes drawn (stereo), none blank
        assert eyes["left"]["spread"] > 8 and eyes["right"]["spread"] > 8, (name, eyes)

    # (b) a floor pinch teleports the head onto the target, a walkable cell; the ring shows while held; the
    # notebook is placed again at once: 0.6 m ahead (0.75 m away), 0.45 m below the eyes, 28 degrees left
    tp = steps["teleport"]
    assert tp["target"] is not None and tp["offset"] < 0.1, tp
    assert tp["here"]["free"] and tp["markerWhileHeld"] >= 1
    assert tp["pointer"]["mode"] == "transient-pointer" and tp["pointer"]["startHit"]["kind"] == "floor"
    panel = tp["panel"]
    assert panel["dist"] == pytest.approx(0.75, abs=0.05) and panel["below"] == pytest.approx(0.45, abs=0.05), panel
    assert panel["leftDeg"] == pytest.approx(28, abs=6) and panel["size"] == pytest.approx([0.4, 0.257], abs=0.01)
    # in the garden too, and there the floor is not at 0: the rig keeps the eyes 1.6 m above the ground
    garden = steps["garden"]
    assert garden["target"] is not None and garden["offset"] < 0.1 and garden["here"]["area"] == "garden", garden
    assert garden["floor"] < -0.2 and garden["headAboveFloor"] == pytest.approx(1.6, abs=0.06), garden
    assert garden["spawnAboveFloor"] == pytest.approx(1.6, abs=0.06), garden
    # a floor pinch under the cherry's hanging blossom (at least 1.2 m away) shows a red ring and does not teleport
    # (turning the head to look there moves the eyes a few centimetres)
    canopy = steps["canopy"]
    assert canopy["target"] is not None and canopy["aimed"] == "floor:", canopy
    assert canopy["colours"] == ["red"] and canopy["moved"] < 0.2, canopy

    # (c) a pinch on the lanterns points at them: the server took the point, and the next line carries it
    assert {"type": "point", "target": "lanterns"} in r["sent"], steps["point"]
    assert [pt for k, m, _, pt in received if k == "point"] == ["lanterns"]
    pointed = [p for a in MINDS for p in heard(a, steps["point"]["text"])]
    assert len(pointed) == 1, [p.payload for a in MINDS for p in got[a] if p.source == "voice"]
    assert "pointed at the stone lanterns (lanterns)" in note(pointed[0]), pointed[0].payload

    # (d) facing Sora, a hands-free line is for her alone, with the reason; she also noticed the attention
    facing = steps["facing"]
    text = facing["voiceText"]
    assert facing["addressee"] == {"to": "sora", "by": "facing"} and facing["bubble"]
    voice = [m for m in r["sent"] if m["type"] == "voice" and m["text"] == text]
    assert voice and voice[-1]["to"] == "sora" and voice[-1]["by"] == "facing"
    assert len(heard("sora", text)) == 1 and "facing you" in note(heard("sora", text)[0]), got["sora"]
    for other in ("yui", "nana"):
        assert not heard(other, text)
        assert [p.stream for p in got[other] if p.source == "world" and p.text == text] == ["overheard"]
    assert [p for p in got["sora"] if p.source == "presence" and p.stream == "attention"]
    assert not [p for p in got["nana"] if p.source == "presence" and p.stream == "attention"]  # never looked at
    assert world.transcript and any(t.get("type") == "heard" and t.get("to") == ["sora"] for t in world.transcript)

    # (h) pinch-and-hold on Sora: a line recognised during the hold is for her, by pinch, with that reason
    talk = steps["talk"]
    assert talk["aimed"] == "agent:sora" and talk["during"]["talkingTo"] == "sora", talk
    assert talk["sent"] == {"text": talk["text"], "to": "sora", "by": "pinch"}, talk
    assert len(heard("sora", talk["text"])) == 1, got["sora"]
    assert note(heard("sora", talk["text"])[0]).startswith("Yingte looked at you and pinched"), got["sora"]
    assert not heard("yui", talk["text"]) and not heard("nana", talk["text"])
    # (i) a second pinch-to-talk while the first one's recogniser still stops: it waits for it (one recogniser
    # at a time), then records; Sora's last words stay hers, Yui's line is Yui's
    quick = steps["quick"]
    assert quick["aimRin"] == "agent:yui" and quick["whileStopping"]["pending"], quick
    assert quick["whileStopping"]["mic"] == "stopping" and quick["recognisers"] == 2, quick
    assert quick["sent"] == [
        {"text": quick["soraText"], "to": "sora", "by": "pinch"},
        {"text": quick["rinText"], "to": "yui", "by": "pinch"},
    ], quick
    assert len(heard("sora", quick["soraText"])) == 1 and not heard("yui", quick["soraText"])
    assert len(heard("yui", quick["rinText"])) == 1 and not heard("sora", quick["rinText"])
    assert note(heard("yui", quick["rinText"])[0]).startswith("Yingte looked at you and pinched")

    # (e) presence samples arrived and the body existed; leaving through the panel sends xr:false and the server
    # ends the body then (not only when the page disconnects); entering again warms the microphone again
    samples = [m for k, m, _, _ in received if k == "presence" and m.get("xr") is True]
    assert len(samples) >= 3 and any(m.get("facing") == "sora" for m in samples)
    assert any(b is not None for b in bodies) and world.xr.body is None
    leaving = [(i, has) for i, (k, m, has, _) in enumerate(received) if k == "presence" and m.get("xr") is False]
    assert len(leaving) == 2 and not any(has for _, has in leaving), leaving  # the panel's exit, then the second
    assert steps["exit"]["exitedBy"] == "panel" and not steps["exit"]["presenting"]
    assert steps["exit"]["label"] == "进入 VR" and not steps["exit"]["warmed"], steps["exit"]
    first_after_exit = next(m for k, m, _, _ in received[leaving[0][0] :] if k == "presence" and m.get("xr"))
    assert first_after_exit["area"] in ("studio", "garden")  # the second session made a new body
    assert [has for k, _, has, _ in received if k == "gone"] == [False], received[-3:]
    again = steps["reenter"]
    assert again["clicks"] == 2 and again["seen"][0] == {"label": "准备好了，再点一次进入", "gum": 2}, again
    assert again["warmed"] and not again["presenting"], again
    arrived = [p for p in got["sora"] if p.source == "presence" and p.stream == "near" and "in person" in p.text]
    assert len([p for p in arrived if "stepped into the world" in p.text]) == 2, [p.text for p in arrived]

    # (f) telemetry went to runs/xr under MINDFORM_RUNS, without the access token
    files = list((Path(os.environ["MINDFORM_RUNS"]) / "xr").glob("*.jsonl"))
    assert files, "no telemetry written"
    raw = "".join(f.read_text(encoding="utf-8") for f in files)
    events = {json.loads(line)["event"] for line in raw.splitlines()}
    assert {"hello", "session", "frames", "session_end"} <= events, events
    assert TOKEN not in raw and TOKEN not in json.dumps(r["sent"])

    # (g) no page errors, console errors or WebGL warnings (the expected noise is listed in the result)
    assert r["errors"] == [], r["errors"]
    assert all(Path(s).exists() for s in r["shots"])
