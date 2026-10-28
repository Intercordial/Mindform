"""A local Xirang deployment for tests: registry node, registry client, script host and plot server on port 0.

    async with xirang_world(tmp_path) as w:
        sora = await w.connect(w.minds["sora"])          # a PlotClient with an inbox, session open
        await sora.client.enter((0, 0), at="desk")
        await w.submit(w.owner.scoped("record"), "suspend", target={"key": ...}, reason="spam")
        await w.server.sync()

    async with xirang_world(tmp_path) as w, bodies(w, tmp_path / "minds", gateway) as body:
        sora = await body("sora", "天野空", aliases=("空",), zone="desk")   # a started XirangEnv
        await sora.act("say", text="你好")                                    # its tool calls; sora.got: perceptions

The genesis's (0, 0) endpoint is the plot server's (it listens first). The owner key is the steward, the holder of
(0, 0) and (1, 0) and the operator of the minds, as in a local house; the steward publishes the standard vocabulary
(world/vocab/std) and an empty denylist, claims (1, 0), and the plots are seeded from world/plots/house.json and
meadow.json. Every mind is certified by the owner (certificate plus a `certify` record with its consent). Keys are
deterministic (from names). The clock is a ManualClock unless one is given.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nacl.signing import SigningKey

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.clock import Clock, ManualClock
from mindform.env.base import EnvContext
from mindform.env.identity import IdentityEnv
from mindform.keys import Signer
from mindform.perception import Perception, Trust
from mindform.rx import Stream
from mindform.xirang import protocol, records, seed, vocab
from mindform.xirang.env import XirangEnv
from mindform.xirang.node import RegistryNode
from mindform.xirang.plotclient import PlotClient, make_probe
from mindform.xirang.plotserver import PlotServer
from mindform.xirang.regclient import RegistryClient
from mindform.xirang.registry import Genesis, make_genesis
from mindform.xirang.script import ScriptHost

# the world instance's plot templates (the repository's world/plots/)
PLOTS = next(p / "world" / "plots" for p in Path(__file__).resolve().parents if (p / "world" / "plots").is_dir())
T0 = 1_800_000_000
HOUSE, MEADOW = (0, 0), (1, 0)
WORLD_PURPOSES = ("action", "session", "element", "kind", "asset", "cert")  # a mind's `xirang` capability


@dataclass
class Participant:
    """A key with a name; `scoped(...)` gives capabilities for any purposes (the real ones are narrower)."""

    name: str
    signer: Signer
    cert: dict[str, Any] | None = None  # set for certified minds

    @property
    def key(self) -> str:
        return self.signer.public_key

    def scoped(self, *purposes: str) -> ScopedSigner:
        return ScopedSigner(self.signer.handle("test"), set(purposes))

    @property
    def world(self) -> ScopedSigner:
        """What a mind's `xirang` capability signs: actions, sessions, element definitions, kinds, assets, certs."""
        return self.scoped(*WORLD_PURPOSES)

    @property
    def land(self) -> ScopedSigner:
        return self.scoped("record", "grant")

    @property
    def hosting(self) -> ScopedSigner:
        return self.scoped("snapshot")

    # the owner's capabilities (a local house)
    @property
    def steward(self) -> ScopedSigner:
        return self.scoped("record", "vocab", "denylist")

    @property
    def holder(self) -> ScopedSigner:
        return self.scoped("record", "grant", "snapshot", "element", "kind", "asset")

    @property
    def operator(self) -> ScopedSigner:
        return self.scoped("cert", "record")


def participant(name: str) -> Participant:
    """A deterministic key named `name`."""
    seed_ = hashlib.sha256(f"xirang-test/{name}".encode()).digest()
    return Participant(name, Signer(SigningKey(seed_), {"xirang_land": "ask", "*": "auto"}))  # land asks [X-40]


class Inbox:
    """Collects what a PlotClient delivers; `wait_for` waits (in real time) for a matching message."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self._new = asyncio.Event()

    def __call__(self, msg: dict[str, Any]) -> None:
        self.messages.append(msg)
        self._new.set()

    def of(self, t: str, plot: Sequence[int] | None = None) -> list[dict[str, Any]]:
        return [m for m in self.messages if m.get("t") == t and (plot is None or m.get("plot") == list(plot))]

    def clear(self) -> None:
        self.messages.clear()

    async def wait_for(
        self, pred: Callable[[dict[str, Any]], bool] | str, timeout: float = 5.0, plot: Sequence[int] | None = None
    ) -> dict[str, Any]:
        """The first message (received so far or later) matching `pred` (a message type, or a predicate)."""
        test = (lambda m: m.get("t") == pred) if isinstance(pred, str) else pred
        seen = 0
        async with asyncio.timeout(timeout):
            while True:
                for m in self.messages[seen:]:
                    if test(m) and (plot is None or m.get("plot") == list(plot)):
                        return m
                seen = len(self.messages)
                self._new.clear()
                await self._new.wait()

    async def nothing(self, pred: Callable[[dict[str, Any]], bool] | str, wait: float = 0.2) -> bool:
        """True if no matching message arrives within `wait` seconds (real time)."""
        try:
            await self.wait_for(pred, wait)
        except TimeoutError:
            return True
        return False


@dataclass
class Conn:
    who: Participant
    client: PlotClient
    inbox: Inbox

    @property
    def key(self) -> str:
        return self.who.key


@dataclass
class XirangWorld:
    root: Path
    clock: Clock
    genesis: dict[str, Any]
    node: RegistryNode
    registry: RegistryClient
    scripts: ScriptHost
    server: PlotServer
    owner: Participant
    prober: ScopedSigner
    minds: dict[str, Participant]
    conns: list[Conn] = field(default_factory=list)

    @property
    def world(self) -> str:
        return Genesis.parse(self.genesis).world

    async def submit(self, signer: ScopedSigner, type: str, **fields: Any) -> dict[str, Any]:
        """Sign and submit a record, then wait until the replica has applied it (raises Rejected)."""
        record = records.make(type, world=self.world, **fields)
        record = await records.sign_record(signer, record, self.registry.next_seq(signer.public_key))
        entry = await self.registry.submit(record)
        await self.registry.until_height(entry["height"], 5)
        return entry

    async def certify(self, operator: Participant, agent: Participant, days: int = 30) -> dict[str, Any]:
        """A certificate of `agent` by `operator`, registered with the agent's consent; sets agent.cert."""
        cert = await protocol.issue_cert(operator.scoped("cert"), agent.key, self.clock.now(), days)
        consent = await protocol.sign_consent(agent.scoped("cert"), operator.key, cert["issued"], cert["expires"])
        await self.submit(operator.scoped("record"), "certify", agent=agent.key, issued=cert["issued"],
                          expires=cert["expires"], consent=consent)  # fmt: skip
        agent.cert = cert
        return cert

    async def publish_denylist(self, version: int, **lists: Iterable[Any]) -> dict[str, Any]:
        doc = await vocab.make_denylist(version, self.owner.steward, **lists)
        digest = await self.registry.put_doc(doc)
        await self.submit(self.owner.steward, "publish", doc="denylist", version=version, hash=digest)
        await self.server.sync()
        return doc

    def client(
        self,
        who: Participant,
        *,
        name: str | None = None,
        avatar: str | None = None,
        cert: Any = ...,
        endpoint: str | None = None,
        signer: ScopedSigner | None = None,
    ) -> Conn:
        """A PlotClient for `who` (not connected yet)."""
        inbox = Inbox()
        client = PlotClient(
            endpoint or self.server.endpoint,
            signer=signer or who.world,
            world=self.world,
            name=name or who.name,
            avatar=avatar,
            cert=who.cert if cert is ... else cert,
            clock=self.clock,
            on_message=inbox,
        )
        conn = Conn(who, client, inbox)
        self.conns.append(conn)
        return conn

    async def connect(self, who: Participant, **kw: Any) -> Conn:
        conn = self.client(who, **kw)
        await conn.client.connect()
        return conn

    async def settle(self, timeout: float = 5.0) -> None:
        """Wait (real time) until the server has no background work left (presence handlers, timer inits, syncs)."""
        quiet = 0
        async with asyncio.timeout(timeout):
            while quiet < 3:
                await asyncio.sleep(0.01)
                busy = bool(self.server._tasks) or any(rt.lock.locked() for rt in self.server.served.values())
                quiet = 0 if busy else quiet + 1


async def start_server(root: Path, clock: Clock, **kw: Any) -> PlotServer:
    server = PlotServer(root / "plots", clock=clock, port=0, **kw)
    await server.listen()
    return server


@contextlib.asynccontextmanager
async def xirang_world(
    tmp_path: Path,
    *,
    clock: Clock | None = None,
    minds: Sequence[str] = ("sora", "yui"),
    seeded: bool = True,
    params: dict[str, int] | None = None,
    server_kw: dict[str, Any] | None = None,
) -> AsyncIterator[XirangWorld]:
    clock = clock or ManualClock(T0)
    owner = participant("owner")
    prober = participant("prober").scoped("session", "record")
    server = await start_server(tmp_path, clock, **(server_kw or {}))
    genesis = make_genesis(owner.key, prober.public_key, server.endpoint, time=int(clock.now()), params=params)
    node = RegistryNode(tmp_path / "registry", genesis, port=0, clock=clock, prober=prober,
                        probe=make_probe(genesis, clock), probe_loop=False)  # fmt: skip
    registry = RegistryClient("", clock)
    scripts = ScriptHost(Genesis.parse(genesis).params)
    w: XirangWorld | None = None
    try:
        await node.start()
        registry.url = node.url
        await registry.start()
        await registry.ready(5)
        await scripts.start()
        await server.attach(registry, scripts)
        server.host(owner.holder)
        w = XirangWorld(tmp_path, clock, genesis, node, registry, scripts, server, owner, prober,
                        {name: participant(name) for name in minds})  # fmt: skip
        doc = await vocab.make_vocab(vocab.std_kinds(), 1, owner.steward)
        await w.submit(owner.steward, "publish", doc="vocab", version=1, hash=await registry.put_doc(doc))
        await w.publish_denylist(1)
        await w.submit(owner.holder, "claim", plot=list(MEADOW), endpoint=server.endpoint)
        await server.sync()
        if seeded:
            for plot, name in seed.TEMPLATES.items():
                await server.seed(plot, seed.load_template(name, PLOTS), owner.holder)
        for mind in w.minds.values():
            await w.certify(owner, mind)
        await w.settle()
        yield w
    finally:
        for conn in w.conns if w else ():
            with contextlib.suppress(Exception):
                await conn.client.close()
        if w is not None and w.server is not server:  # a test restarted the plot server
            await w.server.stop()
        await server.stop()
        await scripts.stop()
        await registry.stop()
        await node.stop()


def weak_snapshot_check(snap: dict[str, Any], holder: str, plot: Sequence[int]) -> bool:
    """For registry node tests only: the structural and signature part of snapshot verification, without validating
    the plot information (the node's own default, `node.default_snapshot_check`, does that too)."""
    return (
        isinstance(snap, dict)
        and snap.get("plot") == list(plot)
        and snap.get("holder") == holder
        and isinstance(snap.get("info"), dict)
        and isinstance(snap.get("states"), dict)
        and canon.check_signed(holder, "snapshot", snap)
    )


# ---- minds' bodies: the Xirang environment over the deployment ------------------------------------------------
class FakeKernel:
    """A `kernel.events` provider."""

    def __init__(self) -> None:
        self.events: Stream[dict[str, Any]] = Stream()


@dataclass
class Body:
    """A started XirangEnv bound to its identity (and to a kernel's events), with what it perceived."""

    env: XirangEnv
    identity: IdentityEnv
    who: Participant
    got: list[Perception]
    kernel: FakeKernel | None
    wake: list[Any] = field(default_factory=lambda: [None])  # what `current_wake` returns (None: no wake)

    @property
    def key(self) -> str:
        return self.who.key

    def on(self, stream: str | None = None, trust: Trust | None = None) -> list[Perception]:
        return [p for p in self.got if (stream is None or p.stream == stream) and (trust is None or p.trust == trust)]

    def texts(self, stream: str) -> list[str]:
        return [p.text for p in self.on(stream)]

    async def act(self, action: str, **args: Any) -> str:
        r = await self.env.act(action, args)
        assert not r.is_error, r.content
        return r.content

    async def fails(self, action: str, **args: Any) -> str:
        r = await self.env.act(action, args)
        assert r.is_error, r.content
        return r.content


async def start_body(w: XirangWorld, name: str, state_dir: Path, *, kernel: bool = True, **kw: Any) -> Body:
    """Start the Xirang environment of mind `name` (a participant of `w`, certified) with its identity, as the
    `xirang` functor builds it. `kw` are XirangEnv's arguments; by default the other minds are known by their
    capitalized names, the body comes in at the desk and the fixture's plot server serves its land."""
    who = w.minds.get(name) or participant(name)
    kw.setdefault("known", {m.key: n.capitalize() for n, m in w.minds.items() if n != name})
    kw.setdefault("display", name.capitalize())
    kw.setdefault("avatar", f"char/{name}")
    kw.setdefault("zone", "desk")
    kw.setdefault("cert", who.cert)
    kw.setdefault("host", w.server)
    env = XirangEnv(me=name, registry_url=w.node.url, world=w.world, owner_key=w.owner.key,
                    owner_name=kw.pop("owner_name", "Yingte"), **kw)  # fmt: skip
    identity = IdentityEnv(who.signer, name)
    env.bind("identity", identity)
    events = FakeKernel() if kernel else None
    if events is not None:
        env.bind("kernel.events", events)
    got: list[Perception] = []
    b = Body(env, identity, who, got, events)
    ctx = EnvContext(mind=name, emit=got.append, clock=w.clock, state_dir=state_dir / name,
                     current_wake=lambda: b.wake[0])  # fmt: skip
    await identity.start(ctx)
    await env.start(ctx)
    return b


@contextlib.asynccontextmanager
async def bodies(w: XirangWorld, state_dir: Path, gateway: Any = None) -> AsyncIterator[Callable[..., Any]]:
    """`await body(name, display, **kw)`: started bodies (attached to `gateway`, which picks the main mind), all
    stopped on exit."""
    started: list[Body] = []

    async def body(name: str, display: str | None = None, **kw: Any) -> Body:
        if gateway is not None:
            kw.setdefault("gateway", gateway)
            main = getattr(gateway, "main_mind", None)
            if callable(main):
                kw.setdefault("main", lambda: main() == name)
        b = await start_body(w, name, state_dir, display=display or name.capitalize(), **kw)
        started.append(b)
        return b

    try:
        yield body
    finally:
        for b in reversed(started):
            with contextlib.suppress(Exception):
                await b.env.stop()
            with contextlib.suppress(Exception):
                await b.identity.stop()
