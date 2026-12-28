#!/usr/bin/env python3
"""A stand-in for a body module in the kernel tests: a Patchbay node that keeps the body's contract.

    in  state, say, express, go         noted; `go` {"place"} moves it to a place it has, and it reports `places`;
                                        to a place it has not, it answers on `error`, as the pet does
    in  letters                         noted (or `letter`, the single letter of old, with `"legacy": true`)
    in  embodied                        noted; with `"standby": true` it is at no place while the mind is in another body
    out places (retained), read, call, text, touch, sent_off, error, badge (retained; none of a body's: any node may have it)

Its settings (`--config`): "places" (the places it offers, ["mac"] by default), "unsettled" (places it has but has
not reported yet, as the pet has a face that has just come), "here" (where it starts, the first place by default), "names" (what the places are called, in their order),
"legacy", and "crash" (it exits at once, as a body that cannot start).

What it receives is appended to `received.jsonl` in its data directory. A test makes it send something by writing
`{"output", "data"}` as a file `send-*.json` there.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from patchbay import Node, Port, jsonsig, text

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int)
parser.add_argument("--data")
parser.add_argument("--config")
args = parser.parse_args()
config = json.loads(args.config)
data = Path(args.data)
if config.get("crash"):
    sys.exit(3)

offered = config.get("places", ["mac"])
unsettled = config.get("unsettled", [])
here = config.get("here", offered[0] if offered else None)
since = time.time()


def note(port, value):
    with open(data / "received.jsonl", "a") as out:
        out.write(json.dumps({"port": port, "data": value, "time": time.time()}, ensure_ascii=False) + "\n")


def report():
    names = dict(zip(offered, config.get("names", [])))
    places = [{"place": place, "since": since, **({"name": names[place]} if place in names else {})} for place in offered]
    node.send("places", jsonsig({"here": here, "places": places}, time=time.time(), flush=True))


def on_signal(conn, input_id, signal, meta):
    global here
    note(input_id, signal.data)
    if input_id == "go" and isinstance(signal.data, dict) and signal.data.get("place") in offered + unsettled:
        here = signal.data["place"]
        if here not in offered:
            offered.append(here)
        report()
    elif input_id == "embodied" and config.get("standby"):
        if signal.data["body"] != data.name and here is not None:
            here = None
            report()
    elif input_id == "go":
        there = sorted(offered + unsettled)
        error = {"error": f"there is no place {signal.data.get('place')!r}", "request": signal.data, "places": there}
        node.send("error", jsonsig(error, time=time.time()))


inputs = [Port("state", ["application/json"]), Port("say", ["text/plain"]), Port("express", ["text/plain"], doc="happy, shy")]
inputs.append(Port("letter", ["application/json"]) if config.get("legacy") else Port("letters", ["application/json"]))
if not config.get("legacy"):
    inputs.append(Port("go", ["application/json"], doc='{"place"}'))
    inputs.append(Port("embodied", ["application/json"]))
outputs = [
    Port("places", ["application/json"], retain=True),
    Port("read", ["application/json"]),
    Port("call", ["application/json"]),
    Port("text", ["text/plain"]),
    Port("touch", ["application/json"]),
    Port("sent_off", ["application/json"]),
    Port("error", ["application/json"]),
    Port("badge", ["application/json"], retain=True),
]
node = Node(config.get("id", data.name), inputs=inputs, outputs=outputs)
node.on_hello = lambda conn: conn.patch_same_name()
node.on_signal = on_signal


async def main():
    await node.listen("127.0.0.1", args.port)
    if not config.get("legacy"):
        report()
    while True:
        for path in sorted(data.glob("send-*.json")):
            item = json.loads(path.read_text())
            path.unlink()
            signal = text(item["data"]) if isinstance(item["data"], str) else jsonsig(item["data"], time=time.time())
            node.send(item["output"], signal)
        await asyncio.sleep(0.1)


asyncio.run(main())
