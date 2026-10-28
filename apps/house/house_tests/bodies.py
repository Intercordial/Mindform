"""Minds' bodies over a Xirang deployment: an `XirangEnv` bound to the mind's identity (`IdentityEnv`) and a
fake kernel, for the tests that need both the mind and Xirang (`fixtures.py` is the deployment)."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mindform.env.base import EnvContext
from mindform.env.identity import IdentityEnv
from mindform.perception import Perception, Trust
from mindform.rx import Stream
from xirang.env import XirangEnv
from xirang_tests.fixtures import Participant, XirangWorld, participant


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
