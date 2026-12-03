#!/usr/bin/env python3
"""The console: the Patchbay node through which the owner talks with a Mindform at the terminal.

    console.py [--url ws://127.0.0.1:8700] [--once TEXT] [--timeout SECONDS]

    out text    text/plain         what the owner types
    in  say     text/plain         what the mind says
    in  state   application/json   whether the mind is idle, awake or dreaming

Without --once it is a conversation: a line typed is sent; what the mind says is printed. With --once it sends
one line, prints what the mind says until the mind is idle again, and exits. The mind says what it says with
`pb say`: a turn may say nothing, or several things.
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ.get("MINDFORM_FACTORY") or Path(__file__).resolve().parent / "factory") / "lib"))

from patchbay import Node, Port, text  # noqa: E402

DIM, RESET = ("\033[2m", "\033[0m") if sys.stdout.isatty() else ("", "")
STATUS = {"idle": "空闲", "awake": "醒着", "dreaming": "在做梦", "birth": "正在诞生", "unwell": "想不了事情"}
TROUBLE = {"auth": "登录不了", "limit": "用量到了上限", "network": "连不上网络", "other": "出了错"}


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
        self.heard = None  # how many signals the mind had heard, by its last state
        self.sent_after = None  # with --once: that count when the line was sent
        self.said = 0  # how many things the mind has said

    def on_hello(self, conn):
        self.name = conn.peer_id
        conn.patch_same_name()

    def on_signal(self, conn, input_id, signal, meta):
        if input_id == "say":
            self.said += 1
            print(f"\n{self.name}: {signal.data}\n", flush=True)
        elif input_id == "state":
            status = signal.data.get("status")
            if status != self.status and not self.once:
                trouble = signal.data.get("trouble") if status == "unwell" else None
                why = f"：{TROUBLE.get(trouble.get('kind'), trouble.get('kind'))}" if isinstance(trouble, dict) else ""
                if isinstance(trouble, dict) and isinstance(trouble.get("resting_until"), str):
                    why += f"，歇到 {trouble['resting_until'][11:16]}"  # the owner's time, as the kernel wrote it
                print(f"{DIM}[{self.name} {STATUS.get(status, status)}{why}]{RESET}", flush=True)
            self.status, self.heard = status, signal.data.get("heard", 0)
            # with --once: the mind has heard the line, nothing waits, and it is idle again
            if self.sent_after is not None and status in ("idle", "unwell") and self.heard > self.sent_after and not signal.data.get("pending"):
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
            for _ in range(100):  # the mind's state is retained: it arrives right after the subscription
                if self.heard is not None:
                    break
                await asyncio.sleep(0.05)
            self.sent_after = self.heard or 0
            self.node.send("text", text(self.once))
            try:
                await asyncio.wait_for(self.done.wait(), timeout)
            except asyncio.TimeoutError:
                print("console: timed out waiting for the mind", file=sys.stderr)
                return 2
            await asyncio.sleep(0.3)
            if not self.said:
                print(f"{DIM}[{self.name} 没有说话]{RESET}", flush=True)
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
