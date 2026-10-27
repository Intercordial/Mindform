"""The house runs Xirang beside its minds (design M7 11): start order, stop, restarts, and no Xirang without a window
port [W-4][X-43]."""

from __future__ import annotations

import asyncio
import json

import aiohttp
import pytest

from mindform.clock import ManualClock
from mindform.house import House
from mindform.llm.fake import FakeBackend
from mindform.ontology import MindHome
from mindform.paths import var_dir
from mindform.xirang import protocol, seed
from mindform.xirang.registry import Genesis
from tests.xirang.fixtures import T0, participant
from tests.xirang.test_seed import deployment


def with_envs(home: MindHome, *names: str) -> None:
    """Enable more environments in the test mind's config."""
    extra = "".join(f'"{n}", ' for n in names)
    home.config_path.write_text(home.config_path.read_text().replace('"self",', f'"self", {extra}', 1))


def house(home: MindHome, ledger, **kw) -> House:
    be = FakeBackend()
    kw.setdefault("world_port", 0)
    return House([home], relay_port=0, heartbeat_seconds=0, ledger=ledger, registry_port=0, plot_port=0,
                 backends={home.name: {"interactive": be, "background": be}}, **kw)  # fmt: skip


async def first_messages(port: int, n: int = 10) -> list[dict]:
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as s, s.ws_connect(base + "/ws", origin=base) as ws:  # as a browser
        return [await asyncio.wait_for(ws.receive_json(), 5) for _ in range(n)]


@pytest.mark.spec("X-7")
@pytest.mark.spec("W-10")
async def test_a_house_runs_xirang_and_its_minds_in_it(home, ledger):
    with_envs(home, "identity", "xirang")
    h = house(home, ledger)
    await h.start()
    try:
        assert h.node is not None and h.plot_server is not None and h.gateway is not None and h.registry is not None
        assert h.node.host == "127.0.0.1" and h.plot_server.bind_host == "127.0.0.1"  # local only
        state = h.registry.state
        owner = h.owner.key
        assert state.steward == owner and state.view((1, 0), int(h.registry.clock.now()))["holder"] == owner
        assert {"vocab", "denylist"} <= set(state.docs)
        assert sorted(h.plot_server.open_plots()) == [(0, 0), (1, 0)]
        mind = h.minds[home.name]
        names = [m.name for m in mind.env.modules]
        assert "xirang" in names
        env = h.gateway.minds.get(home.name)
        assert env is not None  # the environment attached itself to the owner's window
        cert = h.certs[home.name]
        assert cert["agent"] == env.key and cert["operator"] == owner
        for _ in range(100):  # the environment consents; the house registers the certificate
            if state.agents.get(env.key, (None,))[0] == owner:
                break
            await asyncio.sleep(0.05)
        assert state.agents[env.key][0] == owner
        for _ in range(100):  # the mind's body enters its home plot
            if env.key in h.gateway._views[(0, 0)].presences:
                break
            await asyncio.sleep(0.05)
        msgs = await first_messages(h.gateway.port)
        assert msgs[0]["type"] == "world" and msgs[0]["home"] == [0, 0]
        plots = {tuple(m["plot"]): m for m in msgs[1:]}
        assert len(plots) == 9 and plots[(0, 0)]["status"] == "live" and plots[(1, 0)]["status"] == "live"
        assert plots[(0, 0)]["info"]["title"] == "Sora's house"
        (body,) = [p for p in plots[(0, 0)]["presences"] if p["key"] == env.key]
        assert body["mine"] and body["name"] == env.display and body["agent"]["operator"] == owner  # certified [X-7]
        async with aiohttp.ClientSession() as s:  # the composition report, behind the window's guard
            r = await s.get(f"http://127.0.0.1:{h.gateway.port}/modules.json")
            assert r.status == 200 and home.name in (await r.json())["minds"]
            r = await s.get(
                f"http://127.0.0.1:{h.gateway.port}/modules.json", headers={"Origin": "https://evil.example"}
            )
            assert r.status == 403
    finally:
        await h.stop()
    assert h.gateway is None and h.node is None and h.plot_server is None and h.registry is None


@pytest.mark.spec("X-9")
async def test_a_restarted_house_is_the_same_world(home, ledger):
    h = house(home, ledger)
    await h.start()
    try:
        world = Genesis.parse(h.genesis).world
        first_endpoint, height = h.plot_server.endpoint, h.registry.state.height
        house_info = json.dumps(h.plot_server.served[(0, 0)].info, sort_keys=True)
    finally:
        await h.stop()
    h = house(home, ledger)
    await h.start()
    try:
        assert Genesis.parse(h.genesis).world == world
        state = h.registry.state
        assert state.height >= height and state.plots[(0, 0)].endpoint == h.plot_server.endpoint
        if h.plot_server.endpoint != first_endpoint:  # port 0: the land followed the new port
            updates = [e["record"]["type"] for e in h.node.entries[height:]]
            assert updates.count("update") == 2 and "claim" not in updates and "publish" not in updates
        assert json.dumps(h.plot_server.served[(0, 0)].info, sort_keys=True) == house_info
        assert (var_dir() / "xirang" / "genesis.json").exists() and (var_dir() / "owner" / "keystore").is_dir()
    finally:
        await h.stop()


@pytest.mark.spec("W-4")
@pytest.mark.spec("X-43")
async def test_without_a_window_port_minds_run_without_xirang(home, ledger):
    with_envs(home, "identity", "xirang", "voice")
    h = house(home, ledger, world_port=None)
    await h.start()
    try:
        names = [m.name for m in h.minds[home.name].env.modules]
        assert "xirang" not in names and "voice" not in names and "user" in names
        assert h.gateway is None and h.node is None and h.plot_server is None
        assert not (var_dir() / "xirang").exists()
    finally:
        await h.stop()


async def test_xirang_public_binds_the_land_to_the_given_host(home, ledger):
    h = house(home, ledger, world_host="127.0.0.2", xirang_public=True)
    await h.start()
    try:
        assert h.node.host == "127.0.0.2" and h.plot_server.endpoint.startswith("ws://127.0.0.2:")
        assert h.gateway.access_token  # beyond localhost the window needs its token [W-10]
    finally:
        await h.stop()


async def test_the_cli_reads_the_deployment(home, ledger, capsys):
    from mindform.cli import main

    assert main(["xirang", "plots"]) == 1 and "mindform up" in capsys.readouterr().err  # nothing deployed yet
    h = house(home, ledger)
    await h.start()
    owner = h.owner.key
    await h.stop()
    assert main(["xirang", "plots"]) == 0
    out = capsys.readouterr().out
    lines = [line.split() for line in out.splitlines()[2:]]
    assert [(r[0], r[1], r[2]) for r in lines] == [("0,0", "live", "owner"), ("1,0", "live", "owner")]
    assert owner not in out  # keys are shown by name (or fingerprint)
    assert main(["xirang", "log", "-n", "2"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 3 and "publish" in out[0] and "claim" in out[1] and "plot=1,0" in out[1]


@pytest.mark.spec("X-7")
async def test_minds_consenting_at_once_are_all_registered(tmp_path):
    """Minds hot-plugged at the same boundary consent together: the owner's certify records go one at a time (one
    key, one seq counter)."""
    clock = ManualClock(T0)
    async with deployment(tmp_path, clock) as d:
        h = House([], registry=d.registry, owner=d.owner)
        minds = [participant(n) for n in ("sora", "yui", "nana")]
        consents = []
        for m in minds:
            cert = h.certs[m.name] = await seed.issue_cert(d.owner.operator, m.key, clock.now())
            consents.append(await protocol.sign_consent(m.world, d.owner.key, cert["issued"], cert["expires"]))
        await asyncio.gather(*(h._certify(m.name, h.certs[m.name], c) for m, c in zip(minds, consents, strict=True)))
        assert all(d.registry.state.agents[m.key][0] == d.owner.key for m in minds)


async def test_a_house_that_cannot_start_leaves_nothing_running(home, ledger):
    import socket

    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    try:
        h = house(home, ledger)
        h.registry_port = taken.getsockname()[1]  # the registry node cannot bind
        with pytest.raises(OSError):
            await h.start()
        assert h.plot_server is None and h.node is None and h.registry is None and h.gateway is None
        assert h.relay is None and h.scripts is None
    finally:
        taken.close()


async def test_a_house_of_a_scripts_own_minds_keeps_its_world_beside_them(tmp_path, ledger):
    from mindform.ontology import birth
    from tests.conftest import TESTDATA

    solo = birth(
        "solo", prefab="testmind", owner="Tester", root=tmp_path / "run" / "minds", prefab_root=TESTDATA / "prefab"
    )
    h = house(solo, ledger)
    await h.start()
    await h.stop()
    assert (tmp_path / "run" / "xirang" / "genesis.json").exists() and (tmp_path / "run" / "owner").is_dir()
    assert not (var_dir() / "xirang").exists() and not (var_dir() / "owner").exists()  # the owner's real world
