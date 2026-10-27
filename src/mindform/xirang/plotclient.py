"""PlotClient: one connection to a plot server (design M7 6.6), and the registry node's probe.

The client dials an endpoint, checks that the server's hello names the same world and endpoint, and opens a session
by signing the server's nonce with the endpoint it dialed and its own world (so the session cannot be relayed to
another server or world). It never follows redirects. Requests carry a `rid` and may run concurrently; replies are
matched by rid. Every action the server relays is verified with `protocol.verify_relayed` (signature, plot binding,
freshness, this client's own replay memory) before `on_message` sees it; what fails is dropped and counted ([X-20]).
Only news of the plots this client asked this server about (subscribed to or entered) is passed on, so a server cannot
replay genuine actions of plots it does not serve; agent certificates in presences that do not verify for their key are
removed. The client never reconnects by itself: when the connection drops, `on_message` gets {"t": "disconnected"}
(only the client itself ever says that) and its user decides what to do.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import logging
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import aiohttp
from aiohttp.abc import ResolveResult
from aiohttp.resolver import ThreadedResolver

from mindform.clock import Clock
from mindform.xirang import plotinfo, protocol, records
from mindform.xirang.canon import ScopedSigner
from mindform.xirang.geometry import Plot, as_plot, is_plot
from mindform.xirang.node import ProbeFailed, ProbeFn
from mindform.xirang.protocol import Nonces, make_action, sign_action, sign_session, verify_relayed

log = logging.getLogger("mindform.xirang.plotclient")

CONNECT_TIMEOUT_S = 10.0
REQUEST_TIMEOUT_S = 60.0
MAX_CONCURRENT = 16  # the server's bound on concurrent requests per session
CHUNK = 768 * 1024  # upload chunk (raw bytes; base64 stays under the server's 1 MiB)
VERIFIED_CACHE = 64  # snapshot verdicts remembered (by hash, holder, plot, vocabulary and parameters)
MAX_PRESENCES = 256  # presences passed on per message (a plot server has at most 64 visitors besides its own)


class Redirected(aiohttp.ClientConnectionError):
    """The server answered with a redirect: a plot server is dialed at its endpoint, nowhere else."""


async def _refuse_redirect(session: Any, ctx: Any, params: Any) -> None:
    raise Redirected(f"redirected to {params.url}; redirects are not followed")


def _no_redirects() -> aiohttp.TraceConfig:
    """aiohttp follows redirects on a WebSocket handshake, also to literal (private) addresses that no resolver
    checks: refuse them all."""
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(_refuse_redirect)
    return trace


class PlotRefused(Exception):
    """The server refused the session (`code`: suspended, denylisted, bad_auth, capacity, wrong_world), or the
    client refused the server (wrong_world, wrong_endpoint, bad_hello, unreachable, timeout)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


class PlotError(Exception):
    """A request the server answered with an error (`code`: one of protocol.ERRORS, or unavailable / timeout)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


class NonPublicAddress(OSError):
    """A DNS name resolved to an address a public genesis does not allow (loopback, private, ...)."""


class PublicResolver(ThreadedResolver):
    """Resolves only to public addresses (`records.public_address`), so a registry of a public world cannot be made
    to probe local services through a DNS name. The addresses it returns are the ones the connection uses."""

    async def resolve(self, host: str, port: int = 0, family: Any = 0) -> list[ResolveResult]:
        results = await super().resolve(host, port, family)
        for r in results:
            try:
                ip = ipaddress.ip_address(r["host"].split("%", 1)[0])
            except ValueError as e:
                raise NonPublicAddress(f"{host} resolved to {r['host']!r}") from e
            if not records.public_address(ip):
                raise NonPublicAddress(f"{host} resolves to a non-public address")
        return results


class PlotClient:
    def __init__(
        self,
        endpoint: str,
        *,
        signer: ScopedSigner,
        world: str,
        name: str,
        avatar: str | None = None,
        cert: dict[str, Any] | None = None,
        clock: Clock,
        on_message: Callable[[dict[str, Any]], None] | None = None,
        local: bool = True,
        seen: Nonces | None = None,
    ) -> None:
        """`endpoint` is normalized (ValueError if it is not one); with `local=False` loopback, private and other
        non-public addresses are refused, after DNS resolution too. `seen` is the receiver's replay memory of
        relayed actions: a receiver that opens a new session (after a reconnect) passes the one it had, so the
        server cannot hand it an action it was given before [X-20]."""
        self.endpoint = records.normalize_endpoint(endpoint, local=local)
        self.signer = signer
        self.key = signer.public_key
        self.world = world
        self.name = name
        self.avatar = avatar
        self.cert = cert
        self.clock = clock
        self.on_message = on_message
        self.local = local
        self.connected = False
        self.plots: list[Plot] = []  # the plots the server listed at welcome
        self.seen = seen if seen is not None else Nonces()  # the receiver's replay memory of relayed actions
        self.dropped = 0  # messages dropped: relayed actions that failed verification, news of plots not asked for
        self.watching: set[Plot] = set()  # the plots asked about: subscribed to or entered (the server's view)
        self.present: Plot | None = None  # the plot of this client's presence on this server
        self._verdicts: OrderedDict[tuple[Any, ...], tuple[bool, Any]] = OrderedDict()
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._rid = 0
        self._gate = asyncio.Semaphore(MAX_CONCURRENT)
        self._closing = False

    # ---- lifecycle --------------------------------------------------------------------------------
    async def connect(self, timeout: float = CONNECT_TIMEOUT_S) -> list[Plot]:
        """Open the session: hello, auth, welcome. Returns the plots the server serves. Raises PlotRefused."""
        if self.connected:
            return self.plots
        self._closing = False
        self.watching, self.present = set(), None
        connector = aiohttp.TCPConnector(resolver=PublicResolver()) if not self.local else None
        self._session = aiohttp.ClientSession(connector=connector, trace_configs=[_no_redirects()])
        try:
            async with asyncio.timeout(timeout):
                await self._handshake()
        except TimeoutError as e:
            await self._teardown()
            raise PlotRefused("timeout", "no session within the time limit") from e
        except PlotRefused:
            await self._teardown()
            raise
        except NonPublicAddress as e:
            await self._teardown()
            raise PlotRefused("refused", str(e)) from e
        except (aiohttp.ClientError, OSError, ValueError) as e:
            await self._teardown()
            if isinstance(e, Redirected) or any(isinstance(x, NonPublicAddress) for x in (e.__cause__, e.__context__)):
                raise PlotRefused("refused", str(e)) from e
            raise PlotRefused("unreachable", str(e) or type(e).__name__) from e
        except BaseException:
            await self._teardown()
            raise
        self.connected = True
        self._reader = asyncio.create_task(self._read(self._ws))
        return self.plots

    async def _handshake(self) -> None:
        assert self._session is not None
        ws = await self._session.ws_connect(self.endpoint, max_msg_size=protocol.MAX_FRAME, heartbeat=30)
        self._ws = ws
        hello = await self._receive(ws)
        if (
            hello.get("t") != "hello"
            or hello.get("v") != protocol.PROTOCOL_VERSION
            or not isinstance(hello.get("nonce"), str)
        ):
            raise PlotRefused("bad_hello", "the server did not say hello")
        if hello.get("world") != self.world:
            raise PlotRefused("wrong_world", "the server serves another world")
        try:
            theirs = records.normalize_endpoint(str(hello.get("endpoint")), local=True)
        except ValueError:
            theirs = None
        if theirs != self.endpoint:
            raise PlotRefused("wrong_endpoint", f"the server calls itself {hello.get('endpoint')!r}")
        auth = {
            "t": "auth",
            "key": self.key,
            "name": self.name,
            "avatar": self.avatar,
            "cert": self.cert,
            "endpoint": self.endpoint,
            "world": self.world,
            "sig": await sign_session(self.signer, hello["nonce"], self.endpoint, self.world),
        }
        await ws.send_str(json.dumps(auth, ensure_ascii=False))
        reply = await self._receive(ws)
        if reply.get("t") == "refused":
            raise PlotRefused(str(reply.get("code")), str(reply.get("error", "")))
        if reply.get("t") != "welcome" or not isinstance(reply.get("plots"), list):
            raise PlotRefused("bad_hello", "no welcome")
        self.plots = [as_plot(p) for p in reply["plots"] if is_plot(p)]

    @staticmethod
    async def _receive(ws: aiohttp.ClientWebSocketResponse) -> dict[str, Any]:
        msg = await ws.receive()
        if msg.type != aiohttp.WSMsgType.TEXT:
            raise PlotRefused("unreachable", "the server closed the connection")
        try:
            data = json.loads(msg.data)
        except (ValueError, RecursionError) as e:
            raise PlotRefused("bad_hello", "not JSON") from e
        if not isinstance(data, dict):
            raise PlotRefused("bad_hello", "not a JSON object")
        return data

    async def close(self) -> None:
        self._closing = True
        reader, self._reader = self._reader, None
        if reader is not None:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
        await self._teardown()

    async def _teardown(self) -> None:
        self.connected = False
        ws, self._ws = self._ws, None
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()
        session, self._session = self._session, None
        if session is not None:
            await session.close()
        self._fail_pending("the connection to the plot server closed")

    def _fail_pending(self, why: str) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(PlotError("unavailable", why))
        self._pending.clear()

    async def __aenter__(self) -> PlotClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    # ---- incoming ---------------------------------------------------------------------------------
    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except (ValueError, RecursionError):
                    continue
                if isinstance(data, dict):
                    try:
                        self._dispatch(data)
                    except Exception:  # whatever a server sends, the connection keeps being read
                        self.dropped += 1
                        log.exception("dropped a message that could not be handled")
        finally:
            self.connected = False
            self._fail_pending("the connection to the plot server closed")
            if not self._closing:
                self._deliver({"t": "disconnected"})

    def _dispatch(self, data: dict[str, Any]) -> None:
        kind = data.get("t")
        if kind in ("ok", "err"):
            rid = data.get("rid")
            fut = self._pending.pop(rid, None) if isinstance(rid, str) else None
            if fut is not None and not fut.done():
                fut.set_result(data)
            return
        plot = data.get("plot")
        if not is_plot(plot) or as_plot(plot) not in self.watching:
            # news of a plot this client did not ask this server about (or no plot at all, such as a forged
            # "disconnected"): an honest server sends none, and a dishonest one could replay genuine actions of plots
            # it does not serve
            self.dropped += 1
            log.info("dropped a %s message about a plot not asked for", str(kind)[:32])
            return
        here = as_plot(plot)
        if kind in protocol.RELAYED and not (kind == "left" and data.get("action") is None):
            # every relayed action is checked here; a `left` without action is the server's own news (a
            # disconnection, a ban, a move inside the estate)
            if verify_relayed(data, here, self.clock.now(), self.seen) is None:
                self.dropped += 1
                log.info("dropped a relayed %s that does not verify", kind)
                return
        if kind == "joined":
            data = {**data, "presence": self._clean_presence(data.get("presence"))}
        elif kind == "snapshot":
            data = {**data, "presences": self._clean_presences(data.get("presences"))}
        elif kind == "left" and data.get("key") == self.key and self.present == here:
            self.present = None
        elif kind == "closed":
            self.watching.discard(here)
            if self.present == here:
                self.present = None
        self._deliver(data)

    def _clean_presence(self, p: Any) -> Any:
        """A presence as the server tells it, without an agent certificate that does not verify for its key."""
        if isinstance(p, dict) and p.get("cert") is not None:
            key = p.get("key")
            if not (isinstance(key, str) and protocol.check_cert(p["cert"], key, self.clock.now())):
                return {**p, "cert": None}
        return p

    def _clean_presences(self, presences: Any) -> Any:
        if not isinstance(presences, list):
            return []
        return [self._clean_presence(p) for p in presences[:MAX_PRESENCES]]

    def _deliver(self, data: dict[str, Any]) -> None:
        if self.on_message is None:
            return
        try:
            self.on_message(data)
        except Exception:
            log.exception("on_message failed")

    # ---- requests ---------------------------------------------------------------------------------
    async def request(self, t: str, *, timeout: float = REQUEST_TIMEOUT_S, **fields: Any) -> dict[str, Any]:
        """Send a request; the reply's fields. Raises PlotError (the server's code, or unavailable / timeout)."""
        async with self._gate:
            ws = self._ws
            if ws is None or ws.closed or not self.connected:
                raise PlotError("unavailable", "not connected to the plot server")
            self._rid += 1
            rid = str(self._rid)
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self._pending[rid] = fut
            try:
                await ws.send_str(json.dumps({"t": t, "rid": rid, **fields}, ensure_ascii=False))
                async with asyncio.timeout(timeout):
                    reply = await fut
            except TimeoutError as e:
                raise PlotError("timeout", f"no answer to {t}") from e
            except (ConnectionError, aiohttp.ClientError, RuntimeError) as e:
                raise PlotError("unavailable", str(e)) from e
            finally:
                self._pending.pop(rid, None)
        if reply.get("t") != "ok":
            raise PlotError(str(reply.get("code")), str(reply.get("error", "")))
        return {k: v for k, v in reply.items() if k not in ("t", "rid")}

    async def signed(self, type: str, plot: Sequence[int], **fields: Any) -> dict[str, Any]:
        """A fresh action of `type` in `plot`, signed by this client's key."""
        action = make_action(type, plot, ts=protocol.now_ms(self.clock.now()), **fields)
        return await sign_action(self.signer, action)

    async def act(
        self, type: str, plot: Sequence[int], extra: Mapping[str, Any] | None = None, **fields: Any
    ) -> dict[str, Any]:
        """Make, sign and send a say / use / play / build action."""
        msg: dict[str, Any] = {"action": await self.signed(type, plot, **fields)}
        if extra:
            msg["extra"] = dict(extra)
        return await self.request("act", **msg)

    async def enter(self, plot: Sequence[int], at: str | None = None, window: bool = False) -> dict[str, Any]:
        """Enter a plot (at a zone, or as the holder's window); returns {presence}. Entering subscribes to the plot
        (the server sends its snapshot before the answer)."""
        fields: dict[str, Any] = {"at": at}
        if window:
            fields["window"] = True
        action = await self.signed("enter", plot, **fields)
        target = as_plot(plot)
        new = target not in self.watching
        self.watching.add(target)
        try:
            reply = await self.request("enter", action=action)
        except BaseException:
            if new:
                self.watching.discard(target)
            raise
        self.present = target
        return {**reply, "presence": self._clean_presence(reply.get("presence"))}

    async def leave(self, plot: Sequence[int], timeout: float = REQUEST_TIMEOUT_S) -> dict[str, Any]:
        """Leave a plot (it stays subscribed, as on the server)."""
        reply = await self.request("leave", timeout=timeout, action=await self.signed("leave", plot))
        if self.present == as_plot(plot):
            self.present = None
        return reply

    async def subscribe(self, plots: Sequence[Sequence[int]], timeout: float = REQUEST_TIMEOUT_S) -> list[Plot]:
        """Subscribe to plots; returns those the server serves (their snapshots come as `snapshot` messages)."""
        wanted = {as_plot(p) for p in plots}
        new = wanted - self.watching
        self.watching |= new  # the snapshots come before the answer
        try:
            reply = await self.request("subscribe", timeout=timeout, plots=[list(p) for p in plots])
        except BaseException:
            self.watching -= new
            raise
        served = [as_plot(p) for p in reply.get("plots", []) if is_plot(p)]
        self.watching -= new - set(served)
        return served

    async def unsubscribe(self, plots: Sequence[Sequence[int]], timeout: float = REQUEST_TIMEOUT_S) -> None:
        """Unsubscribe from plots (the plot one is in stays subscribed). They are no longer watched from the moment
        this is asked, not when the answer comes: a subscribe sent meanwhile (after it on the connection) watches
        them again, and the late answer does not undo that."""
        self.watching -= {as_plot(p) for p in plots} - {self.present}
        await self.request("unsubscribe", timeout=timeout, plots=[list(p) for p in plots])

    async def get(self, plot: Sequence[int], timeout: float = REQUEST_TIMEOUT_S) -> dict[str, Any]:
        """{snapshot, presences} of a plot (verify the snapshot against the registry's holder before trusting it)."""
        reply = await self.request("get", timeout=timeout, plot=list(plot))
        if "presences" in reply:
            reply["presences"] = self._clean_presences(reply["presences"])
        return reply

    def verify_snapshot(
        self, snap: Any, holder: str, plot: Sequence[int], kinds: Any = None, params: Any = None
    ) -> bool:
        """Is `snap` a valid snapshot of `plot` signed by `holder` (the holder the registry names) [X-17]? Each
        (snapshot hash, holder) is verified once: a validation can be costly and a server may push the same
        snapshot again and again."""
        try:  # a verdict holds for this plot, holder, vocabulary and parameters only
            frozen = tuple(sorted(params.items())) if isinstance(params, Mapping) else params
            key = (plotinfo.snapshot_hash(snap), holder, (int(plot[0]), int(plot[1])), id(kinds), frozen)
            hash(key)
        except Exception:
            return False
        hit = self._verdicts.get(key)
        if hit is not None and hit[1] is kinds:  # (the resolver is kept, so its id is not reused meanwhile)
            self._verdicts.move_to_end(key)
            return hit[0]
        ok = plotinfo.verify_snapshot(snap, holder, plot, kinds, params)
        self._verdicts[key] = (ok, kinds)
        if len(self._verdicts) > VERIFIED_CACHE:
            self._verdicts.popitem(last=False)
        return ok

    async def move(self, plot: Sequence[int], zone: str | None = None, pos: Sequence[float] | None = None) -> dict:
        fields: dict[str, Any] = {"plot": list(plot)}
        if zone is not None:
            fields["zone"] = zone
        if pos is not None:
            fields["pos"] = list(pos)
        return await self.request("move", **fields)

    async def look(self, plot: Sequence[int], target: str | None) -> dict:
        return await self.request("look", plot=list(plot), target=target)

    async def emote(self, plot: Sequence[int], expression: str | None = None, gesture: str | None = None) -> dict:
        return await self.request("emote", plot=list(plot), expression=expression, gesture=gesture)

    async def status(self, plot: Sequence[int], status: str) -> dict:
        return await self.request("status", plot=list(plot), status=status)

    async def cut(self, plot: Sequence[int], key: str) -> bool:
        """Barge-in [V-6]: cut off the last line of an agent this client's key operates. Whether it was cut."""
        return (await self.request("cut", plot=list(plot), key=key)).get("cut") is True

    async def upload(
        self, package: str, manifest: dict[str, Any], files: Mapping[str, bytes], *, plot: Sequence[int]
    ) -> None:
        """Upload the files of an asset package for use in `plot` (then add it with a build op `asset`)."""
        first = True
        for path in sorted(files):
            data = bytes(files[path])
            offset = 0
            while True:
                chunk = data[offset : offset + CHUNK]
                final = offset + len(chunk) >= len(data)
                fields: dict[str, Any] = {
                    "plot": list(plot),
                    "package": package,
                    "path": path,
                    "offset": offset,
                    "data": base64.b64encode(chunk).decode("ascii"),
                    "final": final,
                }
                if first:
                    fields["manifest"] = manifest
                    first = False
                await self.request("upload", **fields)
                offset += len(chunk)
                if final:
                    break


# ---- the registry node's probe [X-32] ---------------------------------------------------------------------------
async def probe(
    endpoint: str, plot: Plot, prober: ScopedSigner, world: str, clock: Clock, *, local: bool = False
) -> dict[str, Any]:
    """Fetch a plot's signed snapshot the way a visitor would (a session as the genesis prober, then `get`).

    Raises ProbeFailed: unreachable (no connection), refused (the session or the request was refused, another world,
    a non-public address for a world that is not `local`), timeout, bad_snapshot (no snapshot in the answer). The
    node checks the holder and the snapshot itself."""
    try:
        client = PlotClient(
            endpoint, signer=prober, world=world, name="prober", avatar=None, cert=None, clock=clock, local=local
        )
    except ValueError as e:
        raise ProbeFailed("refused", str(e)) from e
    try:
        try:
            await client.connect()
        except PlotRefused as e:
            code = e.code if e.code in ("unreachable", "timeout") else "refused"
            raise ProbeFailed(code, e.message) from e
        try:
            reply = await client.get(plot)
        except PlotError as e:
            code = e.code if e.code in ("timeout",) else "refused" if e.code != "unavailable" else "unreachable"
            raise ProbeFailed(code, e.message) from e
    finally:
        await client.close()
    snap = reply.get("snapshot")
    if not isinstance(snap, dict):
        raise ProbeFailed("bad_snapshot", "the answer holds no snapshot")
    return snap


def make_probe(genesis: Any, clock: Clock) -> ProbeFn:
    """The registry node's 3-argument ProbeFn for a genesis (its world, and whether it is a local deployment)."""
    from mindform.xirang.registry import Genesis

    g = Genesis.parse(genesis)

    async def fn(endpoint: str, plot: Plot, prober: ScopedSigner) -> dict[str, Any]:
        return await probe(endpoint, plot, prober, g.world, clock, local=g.local)

    return fn
