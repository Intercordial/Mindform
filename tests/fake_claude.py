#!/usr/bin/env python3
"""A stand-in for the Claude Code CLI in the kernel tests. It takes the same arguments and prints the same
stream-json events, and keeps the rules of sessions: `--session-id` must be new, `--resume` must exist.

What it does is told by the prompt:

    [诞生]            writes creed/identity/core.md
    [做梦]            writes the entry named in the prompt
    RUN: <command>    runs the shell command, and says its output
    SAY: <text>       says the text
    a file `.mindform/fail-once`   the turn fails, once

Every call is appended to `.mindform/fake-calls.jsonl`.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

home = Path(os.environ["MINDFORM_HOME"])
runtime = home / ".mindform"
argv = sys.argv[1:]
prompt = sys.stdin.read()


def option(name):
    return argv[argv.index(name) + 1] if name in argv else None


def emit(event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def say(text, context=1000):
    emit(
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "text", "text": text}],
                "usage": {"input_tokens": 10, "cache_read_input_tokens": context, "cache_creation_input_tokens": 0},
            },
        }
    )


def finish(error=None):
    emit({"type": "result", "subtype": "success" if not error else "error", "is_error": bool(error), "result": error or "", "total_cost_usd": 0.01})
    sys.exit(1 if error else 0)


sessions = runtime / "fake-sessions"
sessions.mkdir(parents=True, exist_ok=True)
resume, new = option("--resume"), option("--session-id")
system = Path(option("--append-system-prompt-file")).read_text()
with open(runtime / "fake-calls.jsonl", "a") as out:
    out.write(json.dumps({"argv": argv, "prompt": prompt, "system": system, "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"), "config_dir": os.environ.get("CLAUDE_CONFIG_DIR")}, ensure_ascii=False) + "\n")

if resume and not (sessions / resume).exists():
    print(f"No conversation found with session ID: {resume}", file=sys.stderr)
    sys.exit(1)
if new and (sessions / new).exists():
    print(f"Session ID {new} is already in use", file=sys.stderr)
    sys.exit(1)
session = sessions / (resume or new)
with open(session, "a") as out:
    out.write(prompt + "\n")
emit({"type": "system", "subtype": "init", "session_id": session.name})

if (runtime / "fail-once").exists():
    (runtime / "fail-once").unlink()
    finish("overloaded")

context = len(session.read_text())
if "[诞生]" in prompt:
    (home / "creed" / "identity" / "core.md").write_text("# 我是谁\n\n我是测试里出生的。\n")
    say("我出生了。", context)
elif "[做梦]" in prompt:
    entry = home / re.search(r"`(creed/episodic/[^`]+)`", prompt).group(1)
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(f"# 一页\n\n这个 session 有 {context} 个字符。\n\n梦见了测试。\n")
    say("（梦话）", context)
else:
    for command in re.findall(r"RUN: (.+)", prompt):
        result = subprocess.run(command, shell=True, cwd=home, capture_output=True, text=True)
        say((result.stdout + result.stderr).strip() or "(no output)", context)
    for text in re.findall(r"SAY: (.+)", prompt):
        say(text, context)
    if "RUN: " not in prompt and "SAY: " not in prompt:
        say("嗯。", context)
finish()
