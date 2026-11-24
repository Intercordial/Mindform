#!/usr/bin/env python3
"""The console: the Patchbay node through which the owner talks with a Mindform at the terminal.

    console.py [--url ws://127.0.0.1:8700] [--once TEXT] [--timeout SECONDS]

    out text    text/plain         what the owner types
    in  say     text/plain         what the mind says
    in  state   application/json   whether the mind is idle, awake or dreaming

Without --once it is a conversation: a line typed is sent; what the mind says is printed. With --once it sends
one line, prints what the mind says until the mind is idle again, and exits.
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ.get("MINDFORM_FACTORY") or Path(__file__).resolve().parent / "factory") / "lib"))

from patchbay import Node, Port, text  # noqa: E402

DIM, RESET = ("\033[2m", "\033[0m") if sys.stdout.isatty() else ("", "")
STATUS = {"idle": "空闲", "awake": "醒着", "dreaming": "在做梦", "birth": "正在诞生"}


class Console:
    def __init__(self, once):
        self.once = once
        self.node = Node(
            "console",
            inputs=[Port("say", ["text/plain"]), Port("state", ["application/json"])],
            outputs=[Port("text", ["text/plain"], doc="what the owner types at the console")],
        )
        self.node.on_hello = self.on_hello
        self.node.on_signal = self.on_signal
        self.node.on_close = lambda conn: self.gone.set()
        self.ready, self.done, self.gone = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.status, self.name = None, "mind"
        self.awaiting = None  # with --once: the statuses still to be seen before the answer is complete

    def on_hello(self, conn):
        self.name = conn.peer_id
        conn.patch_same_name()

    def on_signal(self, conn, input_id, signal, meta):
        if input_id == "say":
            print(f"\n{self.name}: {signal.data}\n", flush=True)
        elif input_id == "state":
            status = signal.data.get("status")
            if status != self.status and not self.once:
                print(f"{DIM}[{self.name} {STATUS.get(status, status)}]{RESET}", flush=True)
            self.status = status
            if self.awaiting:
                if (status == "idle") == (self.awaiting[0] == "idle"):
                    self.awaiting.pop(0)
                if not self.awaiting:
                    self.done.set()

    async def connected(self, conn_wait=15):
        """Wait until the mind has subscribed to what we type."""
        for _ in range(int(conn_wait / 0.1)):
            if any(conn.subscribers("text") for conn in self.node.conns):
                return True
            await asyncio.sleep(0.1)
        return False

    async def run(self, url, timeout):
        self.node.dial(url)
        if not await self.connected():
            print(f"console: no Mindform answers at {url}", file=sys.stderr)
            return 1
        if self.once is not None:
            # the line is answered in the next turn that starts: if the mind is busy now, that turn ends first
            self.awaiting = ["busy", "idle"] if self.status == "idle" else ["idle", "busy", "idle"]
            self.node.send("text", text(self.once))
            try:
                await asyncio.wait_for(self.done.wait(), timeout)
            except asyncio.TimeoutError:
                print("console: timed out waiting for the mind", file=sys.stderr)
                return 2
            await asyncio.sleep(0.3)
            return 0
        print(f"{DIM}你在和 {self.name} 说话。输入一行后回车发送；Ctrl-D 离开。{RESET}", flush=True)
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                return 0
            if line.strip():
                self.node.send("text", text(line.strip()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="ws://127.0.0.1:8700")
    parser.add_argument("--once")
    parser.add_argument("--timeout", type=float, default=1800)
    args = parser.parse_args()
    try:
        code = asyncio.run(Console(args.once).run(args.url, args.timeout))
    except KeyboardInterrupt:
        code = 0
    os._exit(code)
