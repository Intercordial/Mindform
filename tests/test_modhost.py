"""M11 W3: the module host (`mindform.modhost`) and its parent-side proxy (`env/remote.RemoteEnv`): the
protocol round trip, trust capping, tunables, a crashing child, the out-of-process functor, and the demo package
`packages/library` next to the builtin `library`."""

from __future__ import annotations

import asyncio
import os
import signal
import tomllib
from pathlib import Path

import pytest
import tomli_w

from mindform.assembly import BUILTINS, build_mind
from mindform.catalog import Args, Catalog
from mindform.clock import Clock, ManualClock
from mindform.config import MindConfig
from mindform.env.base import ENV, EnvContext
from mindform.env.library import LibraryEnv
from mindform.env.remote import RESTARTS, HostError, RemoteEnv, cap_trust
from mindform.env.user import QueueFrontend
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.packages import PackageError, load_package, parse_manifest
from mindform.paths import REPO_ROOT
from mindform.perception import Trust

PACKAGES = Path(__file__).resolve().parents[1] / "testdata" / "packages"
ECHO = PACKAGES / "echo"
LIBRARY = REPO_ROOT / "packages" / "library"


def ctx(tmp_path: Path, seen: list, clock: Clock | None = None, name: str = "x") -> EnvContext:
    return EnvContext(mind="testmind", emit=seen.append, clock=clock or Clock(), state_dir=tmp_path / name)


async def wait_for(cond, timeout=10.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise TimeoutError
        await asyncio.sleep(0.02)


async def died(env: RemoteEnv) -> None:
    """Kill the child and wait until the proxy noticed."""
    assert env.alive and env.pid is not None
    env._proc.kill()  # noqa: SLF001 - the test is the operator's kill -9
    await wait_for(lambda: env.stopped_reason is not None)


# ---- the protocol -------------------------------------------------------------------------------------------
@pytest.mark.spec("S-13")
async def test_host_protocol_round_trip(tmp_path):
    seen: list = []
    clock = ManualClock(1000.0)
    env = RemoteEnv(ECHO, name="echo", config={"prefix": "> "})
    await env.start(ctx(tmp_path, seen, clock))
    try:
        assert env.alive and env.pid
        # the signature comes from the child: actions, tunables and streams of the real instance
        sig = env.signature()
        assert sig.name == "echo" and sig.kind == "env" and sig.provides == (ENV,) and sig.requires == ()
        assert [a.name for a in sig.actions] == ["crash", "echo", "emit", "fail", "now"]
        assert [(t.env, t.name, t.default, t.minimum, t.maximum) for t in sig.tunables] == [("echo", "level", 1, 0, 5)]
        assert [s.name for s in sig.streams] == ["events"] and sig.streams[0].description
        assert env.instructions() == "Echo repeats what you say."
        assert env.observe() is None  # no calls yet
        # actions: success, an expected failure, an unknown action, the child's clock is the parent's `now`
        r = await env.act("echo", {"text": "hi"})
        assert (r.content, r.is_error) == ("> hi", False)
        r = await env.act("fail", {"text": "x"})
        assert r.is_error and r.content == "failed: x"
        r = await env.act("nothing", {})
        assert r.is_error and "unknown action echo.nothing" in r.content
        assert (await env.act("now", {})).content == repr(1000.0)
        await clock.advance(5)
        assert (await env.act("now", {})).content == repr(1005.0)
        # observe is refreshed after an action
        await wait_for(lambda: env.observe() == "2 call(s), level 1")
        # tune is forwarded (and observe refreshed)
        env.tune("level", 3)
        with pytest.raises(KeyError):
            env.tune("volume", 1)
        await wait_for(lambda: env.observe() == "2 call(s), level 3")
        assert (await env.act("echo", {"text": "a"})).content == "> a > a > a"
        # emits: the child's perception arrives as this environment's, trust capped at the ceiling (system)
        assert (await env.act("emit", {"text": "e1", "trust": "owner"})).content == "emitted"
        await env.act("emit", {"text": "e2", "trust": "known"})
        await wait_for(lambda: len(seen) == 2)
        assert [(p.source, p.stream, p.kind, p.payload["text"], p.trust) for p in seen] == [
            ("echo", "events", "note", "e1", Trust.SYSTEM),
            ("echo", "events", "note", "e2", Trust.KNOWN),
        ]
        assert seen[0].ts == clock.now()
    finally:
        await env.stop()
    assert not env.alive and env.pid is None


async def test_trust_ceiling_from_the_manifest(tmp_path):
    assert cap_trust(Trust.OWNER, Trust.SYSTEM) is Trust.SYSTEM
    assert cap_trust(Trust.SYSTEM, Trust.KNOWN) is Trust.KNOWN
    assert cap_trust(Trust.STRANGER, Trust.KNOWN) is Trust.STRANGER
    assert cap_trust(Trust.SUSPICIOUS, Trust.SYSTEM) is Trust.SUSPICIOUS
    with pytest.raises(ValueError):
        RemoteEnv(ECHO, trust="owner")
    seen: list = []
    env = RemoteEnv(ECHO, name="echo", trust="known")
    await env.start(ctx(tmp_path, seen))
    try:
        for trust in ("owner", "system", "known", "stranger"):
            await env.act("emit", {"text": trust, "trust": trust})
        await wait_for(lambda: len(seen) == 4)
        assert [p.trust for p in seen] == [Trust.KNOWN, Trust.KNOWN, Trust.KNOWN, Trust.STRANGER]
    finally:
        await env.stop()


@pytest.mark.spec("S-13")
async def test_a_dead_child_fails_the_action_and_is_restarted_once(tmp_path):
    seen: list = []
    env = RemoteEnv(ECHO, name="echo")
    await env.start(ctx(tmp_path, seen))
    try:
        first = env.pid
        r = await env.act("crash", {})  # the action in flight gets an error result
        assert r.is_error and "exited with status 3" in r.content
        assert not env.alive and "exited with status 3" in (env.stopped_reason or "")
        # the next wake: observe() restarts the child once, actions wait for it
        note = env.observe()
        assert note and "being restarted" in note
        r = await env.act("echo", {"text": "back"})
        assert (r.content, r.is_error) == ("back", False) and env.alive and env.pid != first
        assert env.observe() == "1 call(s), level 1" or env.observe() is None  # the new child's state
        # a second death stays dead
        await died(env)
        note = env.observe()
        assert note and "stays stopped" in note
        r = await env.act("echo", {"text": "x"})
        assert r.is_error and "exited with status -9" in r.content
        assert RESTARTS == 1
    finally:
        await env.stop()


async def test_a_crash_during_start_or_a_signature_mismatch_refuses_the_module(tmp_path):
    bad = RemoteEnv(PACKAGES / "badsig", name="badsig")
    with pytest.raises(HostError, match="signature"):
        await bad.start(ctx(tmp_path, []))
    assert not bad.alive
    with pytest.raises(HostError):
        await RemoteEnv(tmp_path / "nowhere", name="nowhere").start(ctx(tmp_path, []))


async def test_stop_kills_a_child_that_does_not_answer(tmp_path, monkeypatch):
    import mindform.env.remote as remote

    monkeypatch.setattr(remote, "STOP_TIMEOUT_S", 0.5)
    env = RemoteEnv(ECHO, name="echo")
    await env.start(ctx(tmp_path, []))
    pid = env.pid
    os.kill(pid, signal.SIGSTOP)  # frozen: it cannot answer `stop`
    await asyncio.wait_for(env.stop(), 10)
    assert not env.alive and env.pid is None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)  # killed and reaped


# ---- the functor ---------------------------------------------------------------------------------------------
def test_an_out_of_process_package_loads_without_importing_its_entry(tmp_path, monkeypatch):
    f = load_package(ECHO)
    assert issubclass(f.cls, RemoteEnv) and f.cls.__name__ == "Remote_echo" and f.cls.name == "echo"
    assert f.type() == ((), (ENV,)) and f.manifest["host"] == {"out_of_process": True, "trust": "system"}
    m = f.make(Args("echo2", MindConfig.load(_home(tmp_path).config_path), _home(tmp_path), functor="echo"))
    assert isinstance(m, RemoteEnv) and m.name == "echo2" and m.package == ECHO.resolve() and m.config == {"prefix": ""}
    assert not m.alive  # inert until start


def test_out_of_process_packages_may_not_require_and_must_be_environments(tmp_path):
    base = tomllib.loads((ECHO / "module.toml").read_text(encoding="utf-8"))
    pkg = tmp_path / "needy"
    pkg.mkdir()
    data = {**base, "id": "needy", "signature": {"provides": [{"name": "env"}], "requires": [{"name": "identity"}]}}
    (pkg / "module.toml").write_text(tomli_w.dumps(data), encoding="utf-8")
    with pytest.raises(PackageError, match="no requires in v1"):
        load_package(pkg)
    data = {**base, "id": "notenv", "kind": "codec", "signature": {"provides": [{"name": "codec"}], "requires": []}}
    (pkg / "module.toml").write_text(tomli_w.dumps(data), encoding="utf-8")
    with pytest.raises(PackageError, match="only environments"):
        load_package(pkg)
    with pytest.raises(PackageError, match="never owner"):
        parse_manifest(tomli_w.dumps({**base, "host": {"out_of_process": True, "trust": "owner"}}))
    with pytest.raises(PackageError, match="unknown keys sandbox"):
        parse_manifest(tomli_w.dumps({**base, "host": {"out_of_process": True, "sandbox": True}}))


# ---- the demo package ----------------------------------------------------------------------------------------
async def test_library_remote_gives_the_results_of_library(tmp_path):
    cat = Catalog(BUILTINS.functors())
    reports = cat.load([LIBRARY], allow=["files"])
    assert [(r.id, r.ok) for r in reports] == [("library_remote", True)]
    f = cat.get("library_remote")
    assert issubclass(f.cls, RemoteEnv) and f.type() == ((), (ENV,)) and f.manifest["capabilities"] == ["files"]
    assert cat.load([LIBRARY], allow=["files"])[0].ok is False  # the same id twice: no shadowing
    assert not Catalog(BUILTINS.functors()).load([LIBRARY])[0].ok  # `files` not allowed: refused
    home = _home(tmp_path)
    remote = cat.apply("library_remote", Args("library_remote", MindConfig.load(home.config_path), home))
    local = LibraryEnv()
    local.name = "library_remote"
    seen: list = []
    await remote.start(ctx(tmp_path, seen, name="remote"))
    await local.start(ctx(tmp_path, seen, name="local"))
    try:
        assert remote.signature().to_dict() == local.signature().to_dict()
        assert remote.instructions() == local.instructions()
        for action, args in [
            ("list", {"shelf": ""}),
            ("list", {"shelf": "唐诗三百首", "page": 2}),
            ("search", {"query": "李白", "limit": 3}),
            ("read", {"id": "tang-011", "part": 1}),
            ("read", {"id": "nope"}),
        ]:
            a, b = await remote.act(action, args), await local.act(action, args)
            assert (a.content, a.is_error, a.data) == (b.content, b.is_error, b.data), action
        await wait_for(lambda: remote.observe() == local.observe() and local.observe() is not None)
    finally:
        await remote.stop()
        await local.stop()


async def test_the_mind_keeps_running_when_the_module_host_dies(tmp_path, home, journal, ledger):
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": ["time", "user", "self", "design", "library_remote"]}
    data.setdefault("llm", {})["profile"] = "test"
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    cat = Catalog(BUILTINS.functors())
    cat.load([LIBRARY], allow=["files"])

    def policy(req):
        if req.turns:
            return FakeReply()
        return (
            FakeReply(calls=[("user__say", {"text": "ok"})])
            if "user.message" in req.segments[-1].content
            else FakeReply()
        )

    fe = QueueFrontend()
    be = FakeBackend(policy)
    mind = build_mind(home, frontends=[fe], backends={"interactive": be, "background": be}, catalog=cat,
                      journal=journal, ledger=ledger, heartbeat_seconds=0)  # fmt: skip
    await mind.start()
    try:
        env = mind.composition.get("library_remote")
        assert isinstance(env, RemoteEnv) and env.alive and "library_remote.read" in mind.env.actions()
        await died(env)  # the first death: the next action restarts it once
        r = await mind.env.act("library_remote.list", {"shelf": ""})
        assert not r.is_error and "shelves" in r.content
        await died(env)  # the second: the member is stopped, its actions are errors
        r = await mind.env.act("library_remote.list", {"shelf": ""})
        assert r.is_error and "exited" in r.content
        await wait_for(lambda: fe._on_message is not None)  # noqa: SLF001
        fe.send("still there?")
        assert await fe.next_reply(10) == "ok"  # the mind wakes and answers
        assert any("library_remote" in t and "stays stopped" in t for _, t in mind.env.observe())
    finally:
        await mind.stop()


def _home(tmp_path: Path):
    from mindform.ontology import MindHome, birth

    root = tmp_path / "var" / "minds"
    if (root / "hostmind").exists():
        return MindHome(root / "hostmind")
    return birth("hostmind", prefab="testmind", owner="Tester", root=root, prefab_root=PACKAGES.parent / "prefab")
