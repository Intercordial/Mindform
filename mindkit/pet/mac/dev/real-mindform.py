#!/usr/bin/env python3
"""Runs the real pet module (body/modules/pet/node.py) with the real skin, and stands in for the Mindform's node.

    uv run --with websockets dev/real-mindform.py [--face-port 8716] [--key dev] [--name Aki]

Lines on standard input are sent to the module as the Mindform would: `state awake`, `say 你好`, `express happy`,
`letter {"title": …, "body": …}`. What the module passes on from a face is printed: `text …`, `touch {…}`,
`read {…}`, `error {…}`. For dev/test-real.mjs, and
for trying the page against the real module by hand:

    http://127.0.0.1:8715/?url=ws://127.0.0.1:8716/&key=dev     (with `npm run dev -- --pet-port 0` serving the page)
"""

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "body" / "lib"))

from patchbay import Node, Port, jsonsig, text  # noqa: E402


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--face-port", type=int, default=8716)
    parser.add_argument("--port", type=int, default=18790)
    parser.add_argument("--key", default="dev")
    parser.add_argument("--name", default="Aki")
    args = parser.parse_args()

    config = {"face_listen": f"127.0.0.1:{args.face_port}", "skin": "modules/pet/skin", "poll_seconds": 0.5}
    env = dict(os.environ, PYTHONPATH=str(REPO / "body" / "lib"), PET_KEY=args.key, MINDFORM_HOME=str(REPO / "body"))
    module = subprocess.Popen(
        [sys.executable, str(REPO / "body" / "modules" / "pet" / "node.py"), "--port", str(args.port), "--data", tempfile.mkdtemp(prefix="pet-real-"), "--config", json.dumps(config)],
        env=env,
    )  # fmt: skip
    signal.signal(signal.SIGTERM, lambda *_: (module.terminate(), os._exit(0)))

    mind = Node(args.name, inputs=[Port("sense", ["*/*"])])

    def on_hello(conn):  # as the mind does: an output for each input of the module, and listen to all it sends
        mirror = [Port(p.id, p.types) for p in conn.peer_inputs.values()]
        if set(conn.outputs) != {p.id for p in mirror}:
            conn.describe(outputs=mirror)
        conn.patch_all("sense")

    mind.on_hello = on_hello
    mind.on_signal = lambda conn, input_id, signal, meta: print(meta["output"], json.dumps(signal.data, ensure_ascii=False), flush=True)
    mind.dial(f"ws://127.0.0.1:{args.port}")
    while not any(conn.subscribers("state") for conn in mind.conns):  # the module hears what the Mindform sends
        await asyncio.sleep(0.05)
    print("ready", flush=True)

    loop = asyncio.get_running_loop()
    try:
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            verb, _, rest = line.strip().partition(" ")
            if verb == "state":
                mind.send("state", jsonsig({"status": rest or "idle", "since": 0, "heard": 0, "pending": 0}))
            elif verb in ("say", "express"):
                mind.send(verb, text(rest.replace("\\n", "\n")))
            elif verb == "letter":
                mind.send("letter", jsonsig(json.loads(rest)))
            elif verb == "leave":  # the Mindform's node goes away: the module tells its faces `offline`
                await mind.close()
    finally:
        module.terminate()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    os._exit(0)
