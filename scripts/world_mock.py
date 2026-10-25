"""Dev mock of the Mindform world server (docs/design/world-protocol.md).

Serves the built viewer (web/dist) and the character models (assets/models),
accepts viewers on /ws, sends a snapshot, then loops a scripted scene in the
studio: the three minds walk between zones, talk, emote and use the computer.
A viewer's `user_say` is echoed back as `user_said` and Sora answers with a
canned line.

    cd web && npm run build && cd ..
    uv run python scripts/world_mock.py            # http://127.0.0.1:8770
    uv run python scripts/world_mock.py --port 9000 --daylight 0.3 --speed 2

This is a stand-in for the real world environment (M4); nothing here is used
by the minds themselves.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import datetime as dt
import itertools
import json
import logging
import math
import random
import re
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
MODELS = ROOT / "assets" / "models"
LAYOUT = ROOT / "world" / "studio.json"

log = logging.getLogger("world_mock")

# set inside a viewer conversation so its own messages bypass the scene pause
IN_CONVERSATION: contextvars.ContextVar[bool] = contextvars.ContextVar("in_conversation", default=False)

NAMES = {"sora": "天野空", "yui": "白石结衣", "nana": "水濑奈奈"}

REPLIES = [
    "你好呀！欢迎来到我们的工作室～",
    "收到！我记下来了。",
    "嗯嗯，我在听哦。",
    "这个问题好有意思，让我想一想……",
    "要不要一起听听我们刚写的旋律？",
]


def daylight_at(t: dt.datetime) -> float:
    """Same curve as src/mindform/world.py: cosine dawn 5-8 h, dusk 16-19 h."""
    h = t.hour + t.minute / 60
    if h < 5 or h >= 19:
        return 0.0
    if h < 8:
        return round(0.5 - 0.5 * math.cos(math.pi * (h - 5) / 3), 3)
    if h < 16:
        return 1.0
    return round(0.5 + 0.5 * math.cos(math.pi * (h - 16) / 3), 3)


class World:
    def __init__(self, layout: dict[str, Any], daylight: float | None, speed: float) -> None:
        self.layout = layout
        self.daylight_override = daylight
        self.speed = speed
        self.agents: dict[str, dict[str, Any]] = {
            aid: {
                "id": aid,
                "name": NAMES.get(aid, aid),
                "model": aid,
                "zone": zone,
                "expression": "neutral",
                "status": "idle",
            }
            for aid, zone in layout["spawn"].items()
        }
        self.objects: dict[str, dict[str, Any]] = {o["id"]: dict(o.get("state") or {}) for o in layout["objects"]}
        self.viewers: dict[web.WebSocketResponse, str] = {}
        self.ids = itertools.count(1)
        # held while Sora answers a viewer; the scripted scene waits for it
        self.conversation = asyncio.Lock()

    # ---- state -------------------------------------------------------------

    def time_msg(self) -> dict[str, Any]:
        now = dt.datetime.now().astimezone()
        d = self.daylight_override if self.daylight_override is not None else daylight_at(now)
        return {"iso": now.isoformat(timespec="seconds"), "daylight": d}

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "layout": self.layout,
            "agents": list(self.agents.values()),
            "objects": [{"id": k, "state": v} for k, v in self.objects.items()],
            "time": self.time_msg(),
        }

    def apply(self, msg: dict[str, Any]) -> None:
        t = msg["type"]
        a = self.agents.get(msg.get("agent", ""))
        if t == "move" and a:
            a["zone"] = msg["to"]
        elif t == "emote" and a and msg.get("expression"):
            a["expression"] = msg["expression"]
        elif t == "status" and a:
            a["status"] = msg["status"]
        elif t == "object":
            self.objects.setdefault(msg["id"], {}).update(msg["state"])

    async def send(self, msg: dict[str, Any]) -> None:
        # the scripted scene holds still while Sora answers a viewer
        if not IN_CONVERSATION.get() and msg["type"] != "time":
            while self.conversation.locked():
                await asyncio.sleep(0.2)
        self.apply(msg)
        data = json.dumps(msg, ensure_ascii=False)
        for ws in list(self.viewers):
            try:
                await ws.send_str(data)
            except (ConnectionError, RuntimeError):
                self.viewers.pop(ws, None)

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds / self.speed)

    # ---- helpers for the script ------------------------------------------------

    async def say(self, agent: str, text: str, expression: str | None = None, gesture: str = "none") -> None:
        prev = self.agents[agent]["status"]
        if expression or gesture != "none":
            await self.send(
                {
                    "type": "emote",
                    "agent": agent,
                    "expression": expression or self.agents[agent]["expression"],
                    "gesture": gesture,
                }
            )
        await self.send({"type": "status", "agent": agent, "status": "speaking"})
        await self.send({"type": "say", "agent": agent, "text": text, "id": f"s{next(self.ids)}"})
        await self.wait(1.2 + 0.15 * len(text))
        await self.send({"type": "status", "agent": agent, "status": "idle" if prev == "speaking" else prev})

    async def emote(self, agent: str, expression: str | None = None, gesture: str = "none") -> None:
        msg: dict[str, Any] = {"type": "emote", "agent": agent, "gesture": gesture}
        if expression:
            msg["expression"] = expression
        await self.send(msg)

    async def move(self, agent: str, zone: str, settle: float = 4.0) -> None:
        await self.send({"type": "move", "agent": agent, "to": zone})
        await self.wait(settle)

    async def status(self, agent: str, status: str) -> None:
        await self.send({"type": "status", "agent": agent, "status": status})

    async def look(self, agent: str, target: str | None) -> None:
        await self.send({"type": "look", "agent": agent, "target": target})

    async def screen(self, text: str, title: str = "lyrics.txt") -> None:
        await self.send({"type": "object", "id": "computer", "state": {"on": True, "title": title, "text": text}})

    # ---- scripted scene -----------------------------------------------------------

    async def scene(self) -> None:
        """One pass of the demo loop (~2.5 minutes at speed 1)."""
        await self.status("sora", "working")
        await self.screen("今天的歌词草稿\n窗外的光一点点变暖")
        await self.wait(2)
        await self.screen("今天的歌词草稿\n窗外的光一点点变暖\n我把它写进第一句")
        await self.say("yui", "今天外面的天好好啊，要不要出去走走？", "happy", "wave")
        await self.look("nana", "yui")
        await self.say("nana", "等我把这一章乐理看完。", "relaxed", "nod")
        await self.status("sora", "idle")
        await self.look("sora", "yui")
        await self.say("sora", "铃，先帮我听听这段旋律吧！", "happy")
        await self.move("sora", "keyboard", 5)
        await self.send({"type": "object", "id": "keyboard_instrument", "state": {"playing": True}})
        await self.move("yui", "center", 4)
        await self.say("yui", "好耶！我来当第一个听众～", "happy", "cheer")
        await self.wait(3)
        await self.look("nana", "sora")
        await self.say("nana", "副歌那里可以再降半个音试试。", "neutral", "think")
        await self.send({"type": "object", "id": "keyboard_instrument", "state": {"playing": False}})
        await self.say("sora", "啊，真的！这样顺耳多了。", "surprised")
        await self.look("sora", "nana")
        await self.say("sora", "谢谢奈奈～", "happy", "bow")
        await self.look("sora", None)
        await self.move("nana", "window", 5)
        await self.say("nana", "天色变了呢。", "relaxed")
        await self.move("yui", "sofa", 6)
        await self.status("yui", "sleeping")
        await self.move("sora", "desk", 6)
        await self.status("sora", "working")
        await self.screen("副歌：降半音  ✓\n下一步：写第二段歌词\n", "notes.md")
        await self.status("nana", "thinking")
        await self.emote("nana", "neutral", "think")
        await self.wait(4)
        await self.status("nana", "idle")
        await self.look("nana", "sora")
        await self.say("nana", "第二段可以写写窗外的城市灯光。")
        await self.status("sora", "idle")
        await self.look("sora", "nana")
        await self.say("sora", "好主意！", "happy", "nod")
        await self.look("sora", None)
        await self.status("sora", "working")
        await self.screen("第二段\n城市的灯一盏一盏亮起来\n像在等谁回家", "lyrics.txt")
        await self.wait(5)
        await self.status("yui", "idle")
        await self.say("yui", "诶？我刚才睡着了吗……", "surprised")
        await self.say("nana", "才睡了一小会儿。", "relaxed", "shake_head")
        await self.emote("yui", "happy")
        await self.move("nana", "bookshelf", 6)
        await self.look("nana", None)
        await self.emote("yui", "neutral")
        await self.emote("nana", "neutral")
        await self.wait(6)

    async def run_scene_forever(self) -> None:
        await self.wait(2.5)
        while True:
            try:
                await self.scene()
            except Exception:  # keep the demo alive whatever happens
                log.exception("scene failed")
                await asyncio.sleep(2)

    async def tick_time(self) -> None:
        while True:
            await asyncio.sleep(30)
            await self.send({"type": "time", **self.time_msg()})

    async def answer(self, text: str, name: str) -> None:
        IN_CONVERSATION.set(True)
        await self.send({"type": "user_said", "text": text, "from": name})
        async with self.conversation:
            await self.wait(0.6)
            await self.look("sora", "viewer")
            prev = self.agents["sora"]["status"]
            await self.status("sora", "thinking")
            await self.wait(1.8)
            reply = REPLIES[0] if re.search(r"你好|hello|hi|嗨", text, re.I) else random.choice(REPLIES[1:])
            await self.say("sora", reply, "happy", "wave" if reply == REPLIES[0] else "nod")
            await self.status("sora", prev if prev != "thinking" else "idle")
            await self.wait(1.5)
            await self.look("sora", None)


# ---- HTTP ------------------------------------------------------------------------------


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    world: World = request.app["world"]
    ws = web.WebSocketResponse(heartbeat=25)
    await ws.prepare(request)
    name = "访客"
    world.viewers[ws] = name
    log.info("viewer connected (%d)", len(world.viewers))
    await ws.send_str(json.dumps(world.snapshot(), ensure_ascii=False))
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if data.get("type") == "hello":
                name = str(data.get("name") or name)[:40]
                world.viewers[ws] = name
            elif data.get("type") == "user_say":
                text = str(data.get("text") or "").strip()[:500]
                if text:
                    asyncio.create_task(world.answer(text, name))
    finally:
        world.viewers.pop(ws, None)
        log.info("viewer left (%d)", len(world.viewers))
    return ws


async def index(_: web.Request) -> web.StreamResponse:
    page = DIST / "index.html"
    if not page.exists():
        return web.Response(text="web/dist not found: run `npm run build` in web/ first.\n", status=503)
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


async def pet_page(_: web.Request) -> web.StreamResponse:
    page = DIST / "pet.html"
    if not page.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


async def model_index(_: web.Request) -> web.Response:
    """Which model files exist, so the viewer can fall back to the placeholder quietly."""
    models = sorted(p.name for p in MODELS.glob("*.vrm")) if MODELS.is_dir() else []
    return web.json_response({"models": models}, headers={"Cache-Control": "no-cache"})


async def model(request: web.Request) -> web.StreamResponse:
    name = request.match_info["name"]
    path = MODELS / name
    if not re.fullmatch(r"[\w.-]+\.vrm", name) or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Type": "model/gltf-binary", "Cache-Control": "no-cache"})


def make_app(world: World) -> web.Application:
    app = web.Application()
    app["world"] = world
    app.router.add_get("/", index)
    app.router.add_get("/index.html", index)
    app.router.add_get("/pet.html", pet_page)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/models/index.json", model_index)
    app.router.add_get("/models/{name}", model)
    if (DIST / "assets").is_dir():
        app.router.add_static("/assets", DIST / "assets")

    async def background(app: web.Application):
        tasks = [asyncio.create_task(world.run_scene_forever()), asyncio.create_task(world.tick_time())]
        yield
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t

    app.cleanup_ctx.append(background)
    return app


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8770, help="port (default 8770)")
    ap.add_argument("--daylight", type=float, default=None, help="fix daylight 0..1 instead of using the local clock")
    ap.add_argument("--speed", type=float, default=1.0, help="scene speed multiplier (2 = twice as fast)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    layout = json.loads(LAYOUT.read_text(encoding="utf-8"))
    world = World(layout, args.daylight, max(0.1, args.speed))
    log.info("serving %s on http://%s:%d (models from %s)", DIST, args.host, args.port, MODELS)
    web.run_app(make_app(world), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
