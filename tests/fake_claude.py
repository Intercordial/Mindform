#!/usr/bin/env python3
"""A stand-in for the Claude Code CLI in the kernel tests. It takes the same arguments, reads messages from its
input for as long as the input is open, and prints the same stream-json events. It keeps the rules of sessions:
`--session-id` must be new, `--resume` must exist.

What it does with a message is told by the message, line by line:

    [诞生]              writes creed/identity/core.md
    [做梦]              writes a page of the timeline
    RUN: <command>      a tool call: runs the shell command (reported as a Bash tool_use and its tool_result), and
                        writes its output
    WAIT: <seconds>     a slow tool call
    WRITE: <seconds>    a long answer: nothing is read until the turn ends
    SAY: <text>         writes the text (the agent's own thinking: nobody hears it)
    SPEAK: <text>       says the text: a tool call, `pb say <text>`; it writes nothing
    HELPER: <seconds> <text>   leaves a helper in the background; when it is done and the agent is idle, the agent
                        begins a turn by itself, nobody having written, and writes the text
    a file `.mindform/fail-once`   the turn fails, once
    a file `.mindform/slow-once`   <seconds>: the next message is read that long, as a long answer, whatever it says
    a file `.mindform/fail-times`   {"times": n, "error": "...", "rate_limit"?: {...}}: the next n turns fail with that
                        error; with `rate_limit`, after reporting it as the limits (as Claude Code does when a
                        limit refuses it: {"status": "rejected", "resetsAt": epoch, ...})
    a file `.mindform/fake-limits.json`   what it reports of the subscription's limits, whenever that changes

As Claude Code does, it reads a message that arrived during a tool call when that call returns, within the same
turn, and a message that arrived during an answer as a turn of its own. Every message it reads is appended to
`.mindform/fake-calls.jsonl`.
"""

import json
import os
import queue
import re
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

home = Path(os.environ["MINDFORM_HOME"])
runtime = home / ".mindform"
argv = sys.argv[1:]


def option(name):
    return argv[argv.index(name) + 1] if name in argv else None


def emit(event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


sessions = runtime / "fake-sessions"
sessions.mkdir(parents=True, exist_ok=True)
resume, new = option("--resume"), option("--session-id")
system = Path(option("--append-system-prompt-file")).read_text()
if resume and not (sessions / resume).exists():
    sys.exit(f"No conversation found with session ID: {resume}")
if new and (sessions / new).exists():
    sys.exit(f"Error: Session ID {new} is already in use.")
session = sessions / (resume or new)
session.touch()
emit({"type": "system", "subtype": "init", "session_id": session.name})

arrived = queue.Queue()


def listen():
    for line in sys.stdin:
        arrived.put(json.loads(line))
    arrived.put(None)


threading.Thread(target=listen, daemon=True).start()
turn = 0
limits_told = None


def tell_limits():
    """Report the limits of the subscription when they have changed, as Claude Code does."""
    global limits_told
    path = runtime / "fake-limits.json"
    limits = json.loads(path.read_text()) if path.exists() else {"status": "allowed", "seven_day": 0.1}
    if limits != limits_told:
        limits_told = limits
        windows = {name: {"utilization": value, "resetsAt": int(time.time()) + 86400, "status": "allowed"} for name, value in limits.items() if name != "status"}
        emit({"type": "rate_limit_event", "rate_limit_info": {"status": limits["status"], "rateLimitType": "seven_day", "unifiedWindows": windows}})


def say(text):
    usage = {"input_tokens": 10, "cache_read_input_tokens": len(session.read_text()), "cache_creation_input_tokens": 0}
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": text}], "usage": usage}})


def take(message, injected):
    """Take a message in: say so, and note it."""
    prompt = message["message"]["content"]
    emit({"type": "user", "isReplay": True, "uuid": message["uuid"], "message": message["message"]})
    with open(session, "a") as out:
        out.write(prompt + "\n")
    record = {"argv": argv, "prompt": prompt, "system": system, "pid": os.getpid(), "turn": turn, "injected": injected,
              "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"), "api_key": os.environ.get("ANTHROPIC_API_KEY"), "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
              "telemetry": {k: v for k, v in os.environ.items() if k.startswith(("OTEL_", "CLAUDE_CODE_ENABLE_TELEMETRY", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA", "CLAUDE_CODE_OTEL_"))}}  # fmt: skip
    with open(runtime / "fake-calls.jsonl", "a") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
    return prompt


def read(message, injected):
    """Take a message in, and do what it says."""
    prompt = take(message, injected)
    slow = runtime / "slow-once"
    if slow.exists():  # this turn is slow, whatever it is given
        seconds = float(slow.read_text())
        slow.unlink()
        time.sleep(seconds)
    if "[诞生]" in prompt:
        (home / "creed" / "identity" / "core.md").write_text("# 我是谁\n\n我是测试里出生的。\n")
        return say("我出生了。")
    if "[做梦]" in prompt:
        folder = home / "creed" / "episodic"
        (folder / f"page-{len(list(folder.glob('page-*.md'))) + 1:04d}.md").write_text("# 一页\n\n梦见了测试。\n")
        return say("（梦话）")
    steps = re.findall(r"^(RUN|WAIT|WRITE|SAY|SPEAK|HELPER): (.+)$", prompt, re.M)
    for step, argument in steps:
        if step == "HELPER":
            seconds, _, words = argument.partition(" ")
            threading.Timer(float(seconds), arrived.put, [{"helper": words}]).start()
        elif step == "SAY":
            say(argument)
        elif step == "WRITE":
            time.sleep(float(argument))
        else:
            if step in ("RUN", "SPEAK"):  # as Claude Code shows a tool call: the call, its result, then what the agent writes
                command = argument if step == "RUN" else f"pb say {shlex.quote(argument)}"
                call = f"toolu_{os.getpid()}_{time.time_ns()}"
                emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}]}, "parent_tool_use_id": None})
                result = subprocess.run(command, shell=True, cwd=home, capture_output=True, text=True)
                output = (result.stdout + result.stderr).strip() or "(no output)"
                block = {"type": "tool_result", "tool_use_id": call, "content": output, "is_error": result.returncode != 0}
                emit({"type": "user", "message": {"role": "user", "content": [block]}, "parent_tool_use_id": None})
                if step == "RUN":
                    say(output)
            else:
                time.sleep(float(argument))
            while not arrived.empty():  # the tool call has returned: what arrived meanwhile is read now
                late = arrived.get()
                if late is None:
                    arrived.put(None)
                    break
                read(late, True)
    if not steps:
        say("嗯。")


while True:
    message = arrived.get()
    if message is None:
        sys.exit(0)
    turn += 1
    if "helper" in message:  # as Claude Code does with a background task's notification
        say(message["helper"])
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "", "total_cost_usd": round(0.01 * turn, 2)})
        continue
    failing = runtime / "fail-times"
    if failing.exists():
        fail = json.loads(failing.read_text())
        if fail["times"] <= 1:
            failing.unlink()
        else:
            failing.write_text(json.dumps({**fail, "times": fail["times"] - 1}))
        take(message, False)
        if fail.get("rate_limit"):
            emit({"type": "rate_limit_event", "rate_limit_info": fail["rate_limit"]})
            limits_told = None  # what is allowed again is told at the next turn
        emit({"type": "result", "subtype": "error", "is_error": True, "result": fail["error"], "total_cost_usd": 0.0})
        continue
    if (runtime / "fail-once").exists():
        (runtime / "fail-once").unlink()
        take(message, False)
        emit({"type": "result", "subtype": "error", "is_error": True, "result": "overloaded", "total_cost_usd": 0.0})
        continue
    tell_limits()
    read(message, False)
    usage = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 100}
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "", "total_cost_usd": round(0.01 * turn, 2),
          "usage": usage, "modelUsage": {"fake-model": {}}})  # fmt: skip
