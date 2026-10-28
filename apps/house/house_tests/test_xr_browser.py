"""The WebXR mode end to end (docs/design/XR.md §8): the built page in headless Chromium with IWER as a
Vision-Pro-like headset, against the owner's window (a Gateway serving web/dist and assets/models) over an
in-process Xirang deployment (registry node, plot server, tests/xirang/fixtures.py) whose three minds have real
Xirang, voice and presence modules.

web/e2e/xr.mjs drives the page (enter VR through the button, teleport by a floor pinch, ask for another plot, face
Sora and speak, pinch-to-talk to Sora and then quickly to Yui, go to the garden, try a teleport under the hanging
blossom, point at the lanterns and speak, leave through the panel, enter again) and prints what it saw; this test
asserts on that, on what the Gateway's XR hub accepted and on what the minds perceived. Then it runs the script's
short offline flow on the same page (`--offline --quick`: the plot templates, no server; enter, whom hands-free
lines are for around a pinch, leave through the panel, enter in the meadow east of the house and teleport there).
Screenshots go to runs/xr/shots
(MINDFORM_XR_SHOTS; the offline flow's to its `offline` subdirectory).

The deployment runs on the real clock: the page lives in real time, and the hub's dwell (attention after 2 s of
facing), keep-alive staleness and rate limits, the window's joining of speech segments and the conversation window
count on the Gateway's clock. The minds are modules without a mind behind them: nothing wakes, so they stay where
they came in (Sora at the desk, Yui on the sofa, Nana at the bookshelf) and say nothing; the Gateway has no speech
key, so no line is ever played (the in-XR echo guard would drop a hands-free line spoken within 0.8 s of one).

Opt-in (tests/conftest.py): `MINDFORM_BROWSER=1 uv run pytest -q tests/test_xr_browser.py` or `-m browser`. Then
it is skipped unless node 20+, the web build, playwright-core with its cached Chromium, IWER and a VRM model are all
there (`cd web && npm install && npm run build`; the browser comes from `npx playwright-core install chromium` or
an existing cache), and it fails when web/dist is older than its sources (the same check as scripts/up.sh). Slow
(a little over three minutes): SwiftShader renders two or three frames per second.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from house_tests.bodies import Body, bodies
from house_tests.test_gateway import started
from mindform.clock import Clock
from mindform.env.presence import PresenceEnv
from mindform.env.voice import VoiceEnv
from mindform.gateway import Gateway
from mindform.keys import fingerprint
from mindform.paths import REPO_ROOT
from mindform.perception import Perception, Trust
from mindform.speech import AzureSpeech
from xirang_tests.fixtures import HOUSE, xirang_world

ROOT = REPO_ROOT
WEB = ROOT / "web"
SCRIPT = WEB / "e2e" / "xr.mjs"
INDEX = WEB / "dist" / "index.html"
# what the build is made from: scripts/up.sh rebuilds when any of these is newer than web/dist/index.html
SOURCES = ("src", "motions", "index.html", "pet.html", "package.json", "vite.config.ts")
IWER = WEB / "node_modules" / "iwer" / "build" / "iwer.min.js"
PLAYWRIGHT = WEB / "node_modules" / "playwright-core"
MODELS = ROOT / "assets" / "models"  # gitignored: the VRM files (or the placeholder: npm run fetch-placeholder)
TOKEN = "xr-e2e-access-token_test_only"
OWNER = "Yingte"
CAST = (  # name, display, aliases, zone (as their prefabs come in): all three in the studio
    ("sora", "天野空", ("天野", "空", "Sora", "小空"), "desk"),
    ("yui", "白石结衣", ("结衣", "小衣", "Yui"), "sofa"),
    ("nana", "水濑奈奈", ("奈奈", "Nana"), "bookshelf"),
)
# the run is slow (SwiftShader): the conversation with the one pinched last (Yui) lasts it out, so the hands-free
# line after pointing at the lanterns, which faces nobody, is hers (with the default 75 s it would be nobody's)
CONVERSATION_S = 1800.0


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


@dataclass
class Mind:
    """A mind's body (a started XirangEnv: its plot perceptions) and what its voice and presence modules got."""

    body: Body
    voice: list[Perception]
    presence: list[Perception]

    @property
    def fp(self) -> str:
        return fingerprint(self.body.key)

    def heard(self, text: str) -> list[Perception]:
        """The owner's words as this mind's voice module perceived them (addressed to it)."""
        return [p for p in self.voice if p.stream == "utterance" and p.text == text]

    def through_plot(self, text: str) -> list[str]:
        """How the owner's say of `text` came through the plot: 'speech' (addressed) or 'overheard'."""
        return [p.stream for p in self.body.on(trust=Trust.OWNER) if p.kind == "speech" and p.text == text]

    def on(self, stream: str) -> list[Perception]:
        return [p for p in self.presence if p.stream == stream]


@dataclass
class Record:
    """What the Gateway's XR hub got from viewers and made of it, in order: (kind, message, the body after it,
    the point held after it); a viewer's disconnect as ("gone", None, the body before it, None). Focus requests
    as the hub judged them (plot, why refused)."""

    received: list[tuple[str, Any, Any, Any]] = field(default_factory=list)
    focus: list[tuple[Any, str | None]] = field(default_factory=list)
    bodies: list[Any] = field(default_factory=list)  # the body, sampled every 0.2 s


@contextlib.asynccontextmanager
async def house(tmp_path: Path) -> AsyncIterator[tuple[Gateway, dict[str, Mind], Record]]:
    """The owner's window on port 0 over a local deployment on the real clock, the three minds in it."""
    names = tuple(c[0] for c in CAST)
    async with xirang_world(tmp_path, clock=Clock(), minds=names) as w:
        gw = Gateway(owner=w.owner.scoped("action", "session"), owner_key=w.owner.key, owner_name=OWNER,
                     registry_url=w.node.url, world=w.world, clock=w.clock, port=0, static_dir=WEB / "dist",
                     models_dir=MODELS, access_token=TOKEN, attention_window_s=CONVERSATION_S,
                     speech=AzureSpeech("MINDFORM_TEST_NO_SPEECH_KEY", "MINDFORM_TEST_NO_SPEECH_REGION"))  # fmt: skip
        gw.order = list(names)
        await gw.start()
        rec = Record()
        hub = gw.xr
        message, gone, refuse_focus = hub.message, hub.gone, hub.refuse_focus

        def point() -> str | None:
            return hub._point[0] if hub._point else None

        def on_message(viewer, kind, msg):
            message(viewer, kind, msg)
            rec.received.append((kind, msg, hub.body, point()))

        def on_gone(viewer):
            rec.received.append(("gone", None, hub.body, None))
            gone(viewer)

        def on_focus(plot):
            why = refuse_focus(plot)
            rec.focus.append((plot, why))
            return why

        hub.message, hub.gone, hub.refuse_focus = on_message, on_gone, on_focus  # type: ignore[method-assign]

        async def sample() -> None:
            while True:
                rec.bodies.append(hub.body)
                await asyncio.sleep(0.2)

        sampler = asyncio.create_task(sample())
        try:
            async with bodies(w, tmp_path / "minds", gw) as body:
                minds: dict[str, Mind] = {}
                for name, display, aliases, zone in CAST:
                    b = await body(name, display, aliases=aliases, zone=zone)
                    minds[name] = Mind(b, await started(VoiceEnv(gw, name), tmp_path, name),
                                       await started(PresenceEnv(gw, name), tmp_path, name))  # fmt: skip
                yield gw, minds, rec
        finally:
            sampler.cancel()
            await gw.stop()


def _shots_dir() -> Path:
    """Screenshots for people to look at: runs/xr/shots of the checkout (gitignored), or MINDFORM_XR_SHOTS."""
    return Path(os.environ.get("MINDFORM_XR_SHOTS") or ROOT / "runs" / "xr" / "shots")


async def _browse(port: int, *, offline: bool = False) -> dict[str, Any]:
    """Run web/e2e/xr.mjs against the window; its result (asserted ok). `offline`: its short offline flow (the page
    alone on the plot templates: enter, leave, then the meadow), screenshots in an `offline` subdirectory."""
    shots, extra = (_shots_dir() / "offline", ["--offline", "--quick"]) if offline else (_shots_dir(), [])
    proc = await asyncio.create_subprocess_exec(
        "node", str(SCRIPT), "--base", f"http://127.0.0.1:{port}/?token={TOKEN}", "--out", str(shots), *extra,
        cwd=WEB, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=600)
    except TimeoutError:
        proc.kill()
        raise
    lines = [ln for ln in stdout.decode().splitlines() if ln.startswith("{")]
    assert lines, f"no result from the browser run:\n{stderr.decode()[-3000:]}"
    r = json.loads(lines[-1])
    assert r["ok"], f"{r.get('error')}\n{stderr.decode()[-3000:]}"
    return r


def _restored(exit_: dict[str, Any]) -> bool:
    """After leaving VR the 2D window is as it was before entering: the same view, clip planes and camera place."""
    before, after = exit_["cameraBefore"], exit_["camera"]
    return exit_["restored"] and after["position"] == pytest.approx(before["position"], abs=0.01)


async def test_immersive_session_end_to_end(tmp_path):
    stale = _stale()
    assert not stale, f"web/dist is stale (cd web && npm run build): newer sources {stale[:5]}"
    async with house(tmp_path) as (gw, minds, rec):
        sora, yui, nana = minds["sora"], minds["yui"], minds["nana"]
        r = await _browse(gw.port)
        async with asyncio.timeout(10):  # the page's socket closing reaches the hub
            while not any(k == "gone" for k, *_ in rec.received):
                await asyncio.sleep(0.05)
        focus_after = gw.focus
        transcript = list(gw.transcript)
        here = gw._views[HOUSE].presences
        zones = {n: here[m.body.key].get("zone") for n, m in minds.items() if m.body.key in here}
        n_received = len(rec.received)
        # the same page offline (the Gateway only serves it): enter, leave through the panel, the meadow
        q = await _browse(gw.port, offline=True)
        assert len(rec.received) == n_received  # offline the page talks to no server
    steps, received = r["steps"], rec.received

    def note(p: Perception) -> str:
        return p.payload.get("note_for_mind", "")

    # the page found the cast by avatar, under the browser's ids (fingerprints); nobody moved
    assert r["ids"] == {n: m.fp for n, m in minds.items()}, r["ids"]
    assert zones == {name: zone for name, _, _, zone in CAST}, zones

    # (a) the button starts the session (voice on: the first click opens the microphone, the second enters);
    # frames come through setAnimationLoop; the eyes are 1.6 m above the floor; both eyes drawn; three name tags
    session = steps["session"]
    assert session["presenting"] and session["clicks"] == 2 and "xr-presenting" in session["bodyClass"], session
    assert session["seen"][0] == {"label": "准备好了，再点一次进入", "gum": 1} and session["voice"]["warmed"], session
    assert r["frames"] > 0 and session["frames"] > 0  # counted in the setAnimationLoop callback, from XRFrames
    assert session["pose"]["eye"] == pytest.approx(1.6, abs=0.05)
    assert session["headAboveFloor"] == pytest.approx(1.6, abs=0.06)
    assert session["pose"]["area"] == "studio" and session["labels"] == {"sora": True, "yui": True, "nana": True}
    for name, eyes in r["eyes"].items():  # both eyes drawn (stereo), none blank
        assert eyes["left"]["spread"] > 8 and eyes["right"]["spread"] > 8, (name, eyes)

    # (b) a floor pinch teleports the head onto the target, a walkable spot; the ring shows while held; the
    # notebook is placed again at once: 0.75 m away, 0.45 m below the eyes, 28 degrees left
    tp = steps["teleport"]
    assert tp["target"] is not None and tp["offset"] < 0.1, tp
    assert tp["here"]["free"] and tp["here"]["walkable"] and tp["markerWhileHeld"] >= 1, tp
    assert tp["pointer"]["mode"] == "transient-pointer" and tp["pointer"]["startHit"]["kind"] == "floor", tp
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
    assert canopy["target"] is not None and canopy["aimed"]["kind"] == "floor", canopy
    assert canopy["colours"] == ["red"] and canopy["moved"] < 0.2, canopy

    # (c) a pinch on the lanterns points at them: the hub took the point, and the next line carries it
    assert {"type": "point", "plot": [0, 0], "target": "lanterns"} in r["sent"], steps["point"]
    points = [(m, pt) for k, m, _, pt in received if k == "point"]
    assert len(points) == 1 and points[0][1] == "the stone lantern (lanterns)", points
    text = steps["point"]["text"]
    pointed = [p for m in minds.values() for p in m.heard(text)]
    assert len(pointed) == 1, {n: [p.payload for p in m.voice] for n, m in minds.items()}
    assert "Yingte pointed at the stone lantern (lanterns)" in note(pointed[0]), pointed[0].payload
    assert yui.heard(text) and steps["point"]["addressee"] is None  # facing nobody: the conversation, with Yui

    # (d) facing Sora, a hands-free line is for her alone, with the reason; she also noticed the attention
    facing = steps["facing"]
    text = facing["voiceText"]
    assert facing["addressee"] == {"to": sora.fp, "by": "facing"} and facing["bubble"], facing
    voice = [m for m in r["sent"] if m["type"] == "voice" and m["text"] == text]
    assert voice and voice[-1]["to"] == sora.fp and voice[-1]["by"] == "facing" and voice[-1]["mode"] == "handsfree"
    heard = sora.heard(text)
    assert len(heard) == 1 and note(heard[0]) == "Yingte was facing you while saying this (no name was heard).", heard
    assert not sora.through_plot(text)  # the say was marked as voice: she does not hear it twice
    for other in (yui, nana):
        assert not other.heard(text) and other.through_plot(text) == ["overheard"], other.body.got
    attention = [p.text for p in sora.on("attention")]  # once per dwell (looking at her from the spawn may count)
    assert attention and set(attention) == {"Yingte has been looking at you for a few seconds."}, sora.presence
    assert not nana.on("attention")  # never looked at
    assert [t["to"] for t in transcript if t["type"] == "heard" and t["text"] == text] == [[sora.fp]]

    # (e) pinch-and-hold on Sora: a line recognised during the hold is for her, by pinch, with that reason
    talk = steps["talk"]
    assert talk["aimed"]["kind"] == "agent" and talk["aimed"]["id"] == sora.fp, talk
    assert talk["during"]["talkingTo"] == sora.fp, talk
    assert talk["sent"] == {"text": talk["text"], "to": sora.fp, "by": "pinch", "mode": "ptt"}, talk
    assert len(sora.heard(talk["text"])) == 1, sora.voice
    pinched = "Yingte looked at you and pinched while saying this, so it is meant for you."
    assert note(sora.heard(talk["text"])[0]) == pinched
    assert not yui.heard(talk["text"]) and not nana.heard(talk["text"])
    # a second pinch-to-talk while the first one's recogniser still stops: it waits for it (one recogniser at a
    # time), then records; Sora's last words stay hers, Yui's line is Yui's
    quick = steps["quick"]
    assert quick["aimRin"]["kind"] == "agent" and quick["aimRin"]["id"] == yui.fp, quick
    assert quick["whileStopping"]["pending"] and quick["whileStopping"]["mic"] == "stopping", quick
    assert quick["recognisers"] == 2, quick
    assert quick["sent"] == [
        {"text": quick["soraText"], "to": sora.fp, "by": "pinch", "mode": "ptt"},
        {"text": quick["rinText"], "to": yui.fp, "by": "pinch", "mode": "ptt"},
    ], quick
    assert len(sora.heard(quick["soraText"])) == 1 and not yui.heard(quick["soraText"])
    assert len(yui.heard(quick["rinText"])) == 1 and not sora.heard(quick["rinText"])
    assert note(yui.heard(quick["rinText"])[0]) == pinched

    # (f) poses arrive in plot-local metres and make a body in the focus plot (with an area) while immersed
    poses = [(m, b) for k, m, b, _ in received if k == "xr_pose" and m.get("xr") is True]
    assert len(poses) >= 10 and all(m["plot"] == [0, 0] and b is not None for m, b in poses), poses[:3]
    assert all(b.plot == HOUSE and b.area is not None and b.where.startswith("in the ") for _, b in poses)
    assert all(0 <= x <= 128 for m, _ in poses for x in (m["pos"][0], m["pos"][2]))
    assert {b.area for _, b in poses} >= {"studio", "garden"} and any(m["facing"] == sora.fp for m, _ in poses)
    page = steps["poses"]["page"]  # the head as the page has it: render = plot-local - 64 at home
    assert page["plot"] == [0, 0] and page["local"][0] - 64 == pytest.approx(page["position"][0], abs=0.01)
    assert steps["poses"]["last"]["pos"] == pytest.approx(page["local"], abs=0.3), steps["poses"]
    # asking for another plot while immersed is refused (the page is told) and the window stays
    refused = steps["focus"]
    assert rec.focus and all(why is not None and "in person" in why for _, why in rec.focus), rec.focus
    assert refused["error"] is not None and "in person" in refused["error"], refused
    assert refused["focus"] == "0,0" and focus_after == HOUSE, refused
    # leaving through the panel sends xr:false and the hub ends the body then, not only when the page disconnects
    assert steps["exit"]["exitedBy"] == "panel" and not steps["exit"]["presenting"], steps["exit"]
    assert steps["exit"]["label"] == "进入 VR" and not steps["exit"]["voice"]["warmed"], steps["exit"]
    assert _restored(steps["exit"]), steps["exit"]
    assert steps["exit"]["lastPose"] == {"type": "xr_pose", "xr": False}, steps["exit"]
    leaving = [i for i, (k, m, b, _) in enumerate(received) if k == "xr_pose" and m.get("xr") is False]
    assert len(leaving) == 2 and all(received[i][2] is None for i in leaving), leaving  # the panel's, the second's
    assert any(k == "xr_pose" and m.get("xr") for k, m, _, _ in received[leaving[0] :])  # the second session's body
    assert [b for k, _, b, _ in received if k == "gone"] == [None], received[-3:]  # ended before the page went
    assert any(b is not None for b in rec.bodies) and rec.bodies[-1] is None
    # entering again warms the microphone again; the minds heard of both arrivals
    again = steps["reenter"]
    assert again["clicks"] == 2 and again["seen"][0] == {"label": "准备好了，再点一次进入", "gum": 2}, again
    assert again["warmed"] and not again["presenting"], again
    for m in (sora, yui, nana):
        arrived = [p.text for p in m.on("near") if "stepped into the world in person" in p.text]
        assert len(arrived) == 2 and all("in the studio" in t for t in arrived), m.presence
        assert len([p for p in m.on("near") if "took off the headset" in p.text]) == 2, m.presence

    # (g) telemetry went to runs/xr under MINDFORM_RUNS, without the access token
    files = list((Path(os.environ["MINDFORM_RUNS"]) / "xr").glob("*.jsonl"))
    assert files, "no telemetry written"
    raw = "".join(f.read_text(encoding="utf-8") for f in files)
    events = {json.loads(line)["event"] for line in raw.splitlines()}
    assert {"hello", "session", "frames", "session_end"} <= events, events
    assert TOKEN not in raw and TOKEN not in json.dumps(r["sent"]) and TOKEN not in json.dumps(r["xrSent"])

    # (h) no page errors, console errors or WebGL warnings (the expected noise is listed in the result)
    assert r["errors"] == [], r["errors"]
    assert all(Path(s).exists() for s in r["shots"])

    # (i) offline (the plot templates, no server, no voice: one click): in and out through the panel, the 2D view
    # restored; then the window moves to the meadow east of the house, and immersed there the owner spawns in it,
    # teleports over its floor and the pose names that plot
    assert q["offline"] and q["quick"] and q["sent"] == [] and q["errors"] == [], (q["sent"], q["errors"])
    session, exit_, meadow = q["steps"]["session"], q["steps"]["exit"], q["steps"]["meadow"]
    assert session["presenting"] and session["clicks"] == 1 and session["pose"]["plot"] == [0, 0], session
    # hands-free around a pinch on Sora: the phrase said during the hold is hers by pinch; the one begun after the
    # release is not the pinch's (the faced one's, if anyone's)
    hf = q["steps"]["handsfree"]
    assert hf["during"] == {"to": q["ids"]["sora"], "by": "pinch"} and hf["talkingTo"] is None, hf
    assert hf["after"] is not None and hf["after"]["by"] != "pinch", hf
    assert exit_["exitedBy"] == "panel" and not exit_["presenting"] and exit_["label"] == "进入 VR", exit_
    assert _restored(exit_), exit_
    assert meadow["clicks"] == 1 and meadow["spawn"]["plot"] == [1, 0] and meadow["spawn"]["area"] == "meadow", meadow
    assert meadow["target"] is not None and meadow["offset"] < 0.1, meadow
    assert meadow["pointer"]["startHit"]["kind"] == "floor", meadow
    assert meadow["sent"] and meadow["sent"]["xr"] and meadow["sent"]["plot"] == [1, 0], meadow
    assert meadow["camera"]["view"] == "meadow" and {"type": "xr_pose", "xr": False} in q["xrSent"], meadow
