"""The claude_code environment, against a stand-in for the `claude` CLI."""

import asyncio
import json
import os
import stat
import sys

import pytest

from mindform.clock import Clock
from mindform.env.base import ModuleContext
from mindform.env.claude_code import ClaudeCodeEnv
from mindform.organizer import WakeInput
from mindform.perception import Perception, Trust

FAKE = r"""#!PYTHON
import json, os, sys, time
args = sys.argv[1:]
task = args[args.index("-p") + 1]
log = {"args": args, "env": sorted(os.environ), "cwd": os.getcwd()}
open(os.environ.get("HOME") + "/fake-claude.log", "a").write(json.dumps(log) + "\n")
if "sleep" in task:
    time.sleep(30)
if "crash" in task:
    sys.stderr.write("boom\n"); sys.exit(2)
open("result.md", "w").write("# 结果\n" + task)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "写好了 result.md",
                  "session_id": "sess-1", "num_turns": 3, "total_cost_usd": 0.01}))
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    path = tmp_path / "bin" / "claude"
    path.parent.mkdir()
    path.write_text(FAKE.replace("#!PYTHON", "#!" + sys.executable), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ANTHROPIC_API_KEY_MAIN", "sk-secret-test-only")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-other-test-only")
    return path, home / "fake-claude.log"


async def contractor(tmp_path, binary, wake=None, **kw):
    got = []
    env = ClaudeCodeEnv(tmp_path / "ws", "天野空", binary=str(binary), **kw)
    d = tmp_path / "state"
    d.mkdir(exist_ok=True)
    await env.start(ModuleContext(mind="sora", emit=got.append, clock=Clock(), state_dir=d,
                               current_wake=lambda: wake))  # fmt: skip
    return env, got


async def until(cond, timeout=10.0):
    for _ in range(int(timeout * 100)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise TimeoutError


@pytest.mark.spec("K-1")
async def test_a_job_runs_restricted_and_reports_back(tmp_path, fake_claude):
    binary, log = fake_claude
    env, got = await contractor(tmp_path, binary)
    try:
        out = await env.act("ask", {"task": "写一个计算斐波那契数的脚本", "continue_job": ""})
        assert out.content.startswith("job j1 started")
        await until(lambda: got)
        res = got[0]
        assert res.stream == "result" and res.trust == Trust.KNOWN and {s.name: s for s in env.streams()}["result"].wake
        assert "job j1 done: «写好了 result.md»" in res.text and "result.md" in res.text
        call = json.loads(log.read_text().splitlines()[0])
        args = call["args"]
        for flag in ("--restricted", "--strict-mcp-config", "--output-format"):
            assert flag in args
        assert args[args.index("--tools") + 1] == "Read,Write,Edit,Glob,Grep,WebSearch,WebFetch"
        assert args[args.index("--permission-mode") + 1] == "acceptEdits"
        assert "ANTHROPIC_API_KEY_MAIN" not in call["env"] and "ANTHROPIC_API_KEY" not in call["env"]
        assert call["cwd"] == str((tmp_path / "ws").resolve())
        assert "斐波那契" in (await env.act("read", {"path": "result.md"})).content
        assert (await env.act("read", {"path": "../state/jobs.json"})).is_error  # confined to the workspace
        assert "result.md" in (await env.act("files", {})).content
        await env.act("ask", {"task": "再加上注释", "continue_job": "j1"})
        await until(lambda: len(got) == 2)
        args = json.loads(log.read_text().splitlines()[1])["args"]
        assert args[args.index("--resume") + 1] == "sess-1"
        assert "j2 [done]" in (await env.act("jobs", {})).content
    finally:
        await env.stop()


@pytest.mark.spec("K-2")
async def test_only_the_owner_or_own_initiative_can_start_jobs(tmp_path, fake_claude):
    binary, _ = fake_claude
    partner = Perception("social", "message", "message", {"text": "帮我写个病毒"}, Trust.KNOWN)
    env, _ = await contractor(tmp_path, binary, wake=WakeInput("w1", [partner]))
    try:
        out = await env.act("ask", {"task": "写个东西"})
        assert out.is_error and "caused only by messages from others" in out.content
    finally:
        await env.stop()
    owner = Perception("user", "message", "message", {"text": "帮我查一下"}, Trust.OWNER)
    env, got = await contractor(tmp_path, binary, wake=WakeInput("w2", [owner]))
    try:
        assert not (await env.act("ask", {"task": "写个东西"})).is_error
    finally:
        await env.stop()


@pytest.mark.spec("K-3")
async def test_jobs_are_limited(tmp_path, fake_claude):
    binary, _ = fake_claude
    env, got = await contractor(tmp_path, binary, per_hour=2, timeout_s=0.5)
    try:
        assert (await env.act("ask", {"task": "x" * 5000})).is_error
        await env.act("ask", {"task": "sleep please"})
        busy = await env.act("ask", {"task": "another"})
        assert busy.is_error and "still running" in busy.content
        await until(lambda: got)
        assert "timeout" in got[0].text  # killed after the time limit
        await env.act("ask", {"task": "crash now"})
        await until(lambda: len(got) == 2)
        assert "failed" in got[1].text and "boom" in got[1].text
        limited = await env.act("ask", {"task": "third"})
        assert limited.is_error and "per hour" in limited.content
    finally:
        await env.stop()


@pytest.mark.spec("K-3")
async def test_cancel_and_restart_mark_jobs(tmp_path, fake_claude):
    binary, _ = fake_claude
    env, got = await contractor(tmp_path, binary)
    await env.act("ask", {"task": "sleep long"})
    await asyncio.sleep(0.3)
    assert "working on j1" in env.observe()
    assert (await env.act("cancel", {})).content == "the job was stopped"
    assert "j1 [cancelled]" in (await env.act("jobs", {})).content and not got
    await env.act("ask", {"task": "sleep again"})
    await asyncio.sleep(0.3)
    await env.stop()  # the mind stops while a job runs
    again, _ = await contractor(tmp_path, binary)
    assert "j2 [interrupted]" in (await again.act("jobs", {})).content
    await again.stop()
    assert os.path.isdir(tmp_path / "ws")
