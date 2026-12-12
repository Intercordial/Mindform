#!/usr/bin/env python3
"""A stand-in for `codex app-server` in the kernel tests: the part of its JSON-RPC protocol the kernel uses (one
line a message, on its input and output), as codex-cli 0.177.3 speaks it. It keeps the rules of threads:
`thread/resume` must name a thread that exists.

    initialize, initialized                 the handshake
    account/login/start {"type": "apiKey"}  the API key, kept in memory
    account/rateLimits/read                 the limits of the subscription; an error without a login (auth.json)
    thread/start, thread/resume             the thread of a session
    turn/start                              a turn; its message comes back as a `userMessage` item, with `clientId`
    turn/steer                              a message into the turn in progress: its item comes back at once, and
                                            the agent does what it says after the step it is at; an error when no
                                            turn is in progress, or when `expectedTurnId` is not that turn

What it does with a message is told by the message, line by line, as tests/fake_claude.py does:

    [诞生]              writes creed/identity/core.md
    [做梦]              writes a page of the timeline
    RUN: <command>      a tool call: runs the shell command (a `commandExecution` item), and writes its output
    WAIT: <seconds>     a slow step
    SAY: <text>         writes the text (an `agentMessage` item)
    SPEAK: <text>       says the text: a tool call, `pb say <text>`; it writes nothing
    a file `.mindform/fail-once`   the turn fails, once
    a file `.mindform/fail-times`   {"times": n, "error": "...", "info"?: "usageLimitExceeded", "rate_limit"?: {...}}:
                        the next n turns fail with that error (and that `codexErrorInfo`); with `rate_limit`, a
                        `RateLimitSnapshot`, after reporting it (`account/rateLimits/updated`)
    a file `.mindform/fake-limits.json`   {"five_hour": 0.2, "seven_day": 0.1}: what it reports of the subscription's
                        limits, whenever that changes
    a file `.mindform/fake-no-steer`      `turn/steer` is refused, as by a turn that takes nothing in

Every message it reads is appended to `.mindform/fake-calls.jsonl`.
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
import uuid
from pathlib import Path

home = Path(os.environ["MINDFORM_HOME"])
runtime = home / ".mindform"
codex_home = Path(os.environ["CODEX_HOME"])
argv = sys.argv[1:]
if argv[:1] != ["app-server"]:
    sys.exit(f"fake_codex: only `app-server` is played, not {argv}")
threads = runtime / "fake-threads"
threads.mkdir(parents=True, exist_ok=True)
MINUTES = {"five_hour": 300, "seven_day": 10080}
LOGINS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN")
out = threading.RLock()  # what is written, and whether a turn is in progress


def emit(message):
    with out:
        print(json.dumps(message, ensure_ascii=False), flush=True)


def tell(method, **params):
    emit({"method": method, "params": params})


state = {"thread": None, "opened": {}, "resumed": False, "api_key": None, "turn": None, "turns": 0, "limits": None}
state["usage"] = dict.fromkeys(("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens"), 0)
steered = queue.Queue()


def logged_in():
    return (codex_home / "auth.json").is_file() and "ephemeral" not in " ".join(argv)


def snapshot(limits):
    """{"five_hour": 0.2, "seven_day": 0.1} as Codex reports it."""
    windows = [{"usedPercent": round(value * 100), "windowDurationMins": MINUTES[name], "resetsAt": int(time.time()) + 86400} for name, value in limits.items()]
    return {"limitId": "codex", "limitName": None, "primary": windows[0] if windows else None, "secondary": windows[1] if len(windows) > 1 else None,
            "credits": None, "planType": "plus", "rateLimitReachedType": None}  # fmt: skip


def limits_now():
    path = runtime / "fake-limits.json"
    return json.loads(path.read_text()) if path.exists() else {"seven_day": 0.1}


def tell_limits():
    """Report the limits of the subscription when they have changed."""
    if logged_in() and limits_now() != state["limits"]:
        state["limits"] = limits_now()
        tell("account/rateLimits/updated", rateLimits=snapshot(state["limits"]))


def item(turn, body, done=True):
    ident = body.setdefault("id", str(uuid.uuid4()))
    if not done or body["type"] == "userMessage":
        tell("item/started", item=body, threadId=state["thread"], turnId=turn, startedAtMs=int(time.time() * 1000))
    if done:
        tell("item/completed", item=body, threadId=state["thread"], turnId=turn, completedAtMs=int(time.time() * 1000))
    return ident


def say(turn, text):
    item(turn, {"type": "agentMessage", "text": text, "phase": None})
    session = (threads / state["thread"]).read_text()
    last = {"inputTokens": 1010 + len(session), "cachedInputTokens": 1000 + len(session), "outputTokens": 5, "reasoningOutputTokens": 0, "totalTokens": 1015 + len(session)}
    state["usage"] = {key: state["usage"][key] + last[key] for key in last}
    tell("thread/tokenUsage/updated", threadId=state["thread"], turnId=turn, tokenUsage={"total": state["usage"], "last": last, "modelContextWindow": 400000})


def take(turn, message, injected):
    """Take a message in: say so, and note it."""
    prompt = "".join(part.get("text", "") for part in message["input"])
    item(turn, {"type": "userMessage", "clientId": message.get("clientUserMessageId"), "content": message["input"]})
    with open(threads / state["thread"], "a") as file:
        file.write(prompt + "\n")
    record = {"argv": argv, "prompt": prompt, "system": state["opened"].get("developerInstructions"), "pid": os.getpid(), "turn": state["turns"],
              "injected": injected, "thread": state["thread"], "resumed": state["resumed"], "opened": {k: v for k, v in state["opened"].items() if k != "developerInstructions"},
              "effort": message.get("effort"), "api_key": state["api_key"], "codex_home": str(codex_home), "home": os.environ.get("HOME"),
              "logins": sorted(name for name in LOGINS if name in os.environ)}  # fmt: skip
    with open(runtime / "fake-calls.jsonl", "a") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")
    return prompt


def read(turn, prompt):
    """Do what a message says."""
    if "[诞生]" in prompt:
        (home / "creed" / "identity" / "core.md").write_text("# 我是谁\n\n我是测试里出生的。\n")
        return say(turn, "我出生了。")
    if "[做梦]" in prompt:
        folder = home / "creed" / "episodic"
        (folder / f"page-{len(list(folder.glob('page-*.md'))) + 1:04d}.md").write_text("# 一页\n\n梦见了测试。\n")
        return say(turn, "（梦话）")
    steps = re.findall(r"^(RUN|WAIT|SAY|SPEAK): (.+)$", prompt, re.M)
    for step, argument in steps:
        if step == "SAY":
            say(turn, argument)
        elif step == "WAIT":
            time.sleep(float(argument))
        else:
            command = argument if step == "RUN" else f"pb say {shlex.quote(argument)}"
            call = {"type": "commandExecution", "command": command, "commandActions": [], "cwd": str(home), "status": "inProgress", "aggregatedOutput": None, "exitCode": None}
            item(turn, call, done=False)
            result = subprocess.run(command, shell=True, cwd=home, capture_output=True, text=True)
            output = (result.stdout + result.stderr).strip() or "(no output)"
            item(turn, {**call, "status": "completed" if result.returncode == 0 else "failed", "aggregatedOutput": output, "exitCode": result.returncode})
            if step == "RUN":
                say(turn, output)
        while not steered.empty():  # the step is over: what was put into the turn meanwhile is done now
            read(turn, steered.get())
    if not steps:
        say(turn, "嗯。")


def end(turn, error=None, info=None):
    body = {"id": turn, "items": [], "status": "failed" if error else "completed", "error": None}
    if error:
        body["error"] = {"message": error, "codexErrorInfo": info, "additionalDetails": None}
        tell("error", error=body["error"], willRetry=False, threadId=state["thread"], turnId=turn)
    while True:
        with out:  # no message is put into a turn that has ended
            if error or steered.empty():
                state["turn"] = None
                return tell("turn/completed", threadId=state["thread"], turn=body)
        read(turn, steered.get())  # what was put into the turn at its very end is still done in it


def run(turn, message):
    failing, once = runtime / "fail-times", runtime / "fail-once"
    if failing.exists():
        fail = json.loads(failing.read_text())
        if fail["times"] <= 1:
            failing.unlink()
        else:
            failing.write_text(json.dumps({**fail, "times": fail["times"] - 1}))
        take(turn, message, False)
        if fail.get("rate_limit"):
            tell("account/rateLimits/updated", rateLimits=fail["rate_limit"])
            state["limits"] = None  # what is allowed again is told at the next turn
        return end(turn, fail["error"], fail.get("info"))
    if once.exists():
        once.unlink()
        take(turn, message, False)
        return end(turn, "overloaded", "serverOverloaded")
    tell_limits()
    read(turn, take(turn, message, False))
    end(turn)


def answer(request):
    method, params, ident = request.get("method"), request.get("params") or {}, request.get("id")

    def reply(result=None, error=None):
        emit({"id": ident, "error": {"code": -32600, "message": error}} if error else {"id": ident, "result": result})

    if method == "initialize":
        reply({"userAgent": "fake_codex/0.177.3", "codexHome": str(codex_home), "platformFamily": "unix", "platformOs": "linux"})
    elif method == "account/login/start":
        state["api_key"] = params.get("apiKey")
        reply({"type": params.get("type")})
        tell("account/login/completed", loginId=None, success=True, error=None)
    elif method == "account/rateLimits/read":
        if logged_in():
            state["limits"] = limits_now()
            reply({"rateLimits": snapshot(state["limits"]), "rateLimitsByLimitId": None})
        else:
            reply(error="codex account authentication required to read rate limits")
    elif method in ("thread/start", "thread/resume"):
        thread = params.get("threadId") if method == "thread/resume" else str(uuid.uuid4())
        if method == "thread/resume" and not (threads / str(thread)).exists():
            return reply(error=f"no rollout found for thread id {thread}")
        (threads / thread).touch()
        state.update(thread=thread, opened=params, resumed=method == "thread/resume")
        body = {"id": thread, "turns": [], "status": {"type": "idle"}}
        reply({"thread": body, "model": params.get("model") or "fake-model", "modelProvider": "openai", "cwd": params.get("cwd"),
               "approvalPolicy": params.get("approvalPolicy"), "sandbox": {"type": "dangerFullAccess"}, "reasoningEffort": None})  # fmt: skip
        tell("thread/started", thread=body)
    elif method == "turn/start":
        if state["turn"]:
            return reply(error="a turn is in progress")
        state["turns"] += 1
        turn = state["turn"] = str(uuid.uuid4())
        body = {"id": turn, "items": [], "status": "inProgress", "error": None}
        reply({"turn": body})
        tell("turn/started", threadId=state["thread"], turn=body)
        threading.Thread(target=run, args=(turn, params), daemon=True).start()
    elif method == "turn/steer":
        with out:
            turn = state["turn"]
            if not turn:
                return reply(error="no active turn to steer")
            if params.get("expectedTurnId") != turn:
                return reply(error=f"expected active turn id `{params.get('expectedTurnId')}` but found `{turn}`")
            if (runtime / "fake-no-steer").exists():
                return reply(error="the active turn cannot be steered")
            reply({"turnId": turn})
            steered.put(take(turn, params, True))
    elif ident is not None:
        reply(error=f"fake_codex does not know {method}")


for line in sys.stdin:
    answer(json.loads(line))
