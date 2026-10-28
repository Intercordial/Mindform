"""PlotServer: the reference plot server (design M7 6.2, 6.4, 6.5).

It serves, at one endpoint, every plot that the registry replica lists as live at that endpoint and whose holder
has handed it a snapshot signer (`host`). For each plot it keeps the information, the element states, the pending
timers and the bans, publishes holder-signed snapshots (coalesced) and runs the plot interface over WebSocket:
signed sessions, presences, movement, speech with one speaker at a time per area, uses through the script host,
music, building, asset uploads and an HTTP route for asset files.

Rules worth knowing:

- Content-bearing actions are signed by their actors and relayed with their signatures ([X-20]); the server checks
  each one (key = the session's, plot served, |ts - now| <= 300 s, nonce unseen) before it acts.
- A participant has at most one presence on this server; entering another plot of the estate removes the old one
  atomically ([X-18]). Moving between servers is the participant's business: enter, then leave ([X-19]).
- Speech and music are pushed only to the sessions present in the plot and the holder's side (holder, its agents,
  its operator); a session that only subscribed sees the plot but does not hear it.
- Behaviour runs only through the script host ([X-23]); a kind that keeps failing in a plot is disabled there.
  Failures of transactions a visitor triggered do not count (design 18.3).
- The steward's denylist and the registry's suspensions apply: suspended and denylisted plots are not served
  (only the prober may still fetch them, so a suspension never makes a plot lapse), suspended and denylisted keys
  cannot enter and their actions are not executed, denylisted content is neither published nor run ([X-39]).
- Whatever waits (for the floor, or for the plot's lock) is judged again when its turn comes: a line whose speaker
  was removed meanwhile, or cut off by its operator talking over its last line (barge-in, `cut`, [V-6]), is
  dropped, and a use or build is checked against the plot as it then is (it may have changed hands). Stored content
  of a plot that changed hands is set aside, never resumed, even when the change happened while the server was down
  ([X-12], [X-13]); a hand-over whose snapshot cannot be fetched is retried, not replaced by open land. After any
  change of the information, presences stand where they still can ([X-15]).
- The genesis prober is never refused, whatever the steward's lists say: served land answers its probes ([X-14]).
- Bounds against a crowd: snapshots on request only to sessions that read what they are sent, a bounded backlog of
  presence handlers per plot, a replay memory of their own for the holder's side, bounded unfinished and unadded
  uploads per session and uploader.

Files under `root` (normally var/xirang/plots): `<i,j>/{info,states,timers,bans,snapshot,basis}.json` and
`assets/<package>/<sha256>`. Time comes from the injected clock only (rate limits, floors, timers, coalescing);
the handshake deadline and request timeouts are socket timeouts in real time.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import copy
import json
import logging
import math
import os
import secrets
from collections import Counter, deque
from collections.abc import Callable, Coroutine, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web

from mindform import music, schema_check
from mindform.attention import BARGE_IN_SLACK_S
from mindform.clock import Clock
from mindform.identity import b64
from mindform.xirang import assets, canon, plotinfo, protocol, records, vocab
from mindform.xirang import seed as seeding
from mindform.xirang.canon import CanonError, ScopedSigner
from mindform.xirang.geometry import Plot, as_plot, in_column, in_rect, is_plot, plot_key, point_in_polygon
from mindform.xirang.plotinfo import PlotError, TooLarge
from mindform.xirang.protocol import Presence
from mindform.xirang.regclient import RegistryClient
from mindform.xirang.registry import DEFAULT_PARAMS, PlotEntry
from mindform.xirang.script import DISABLE_AFTER, ScriptHost, Trigger, TxContext, TxResult
from mindform.xirang.vocab import Denied, KindResolver

log = logging.getLogger("mindform.xirang.plotserver")

MAX_SESSIONS = 256  # ordinary sessions
MAX_PER_IP = 32  # ordinary sessions per address
MAX_RESERVED = 64  # sessions of reserved keys (holders, their agents and operators, the prober)
MAX_PENDING = 64  # connections that have not authenticated yet
MAX_PENDING_PER_IP = 16
AUTH_DEADLINE_S = 10.0
MAX_INFLIGHT = 16  # concurrent requests per session
MAX_SUBSCRIBE = 16  # plots per subscribe request
MAX_PRESENCES = 64  # per plot, besides the holder, its agents and the prober
REACH_M = 3.0  # how close a person (or an agent at an element without zone) must stand to use or play it
FLOOR_GAP_S = protocol.FLOOR_GAP_S  # pause between two speakers of one area
MAX_FLOOR_WAIT_S = 45.0
MAX_ON_PRESENCE = 16  # elements told of one arrival or departure
MAX_PRESENCE_JOBS = 64  # arrivals and departures waiting for their handlers, per plot; beyond, scripts miss them
TIMER_TX_PER_S = 20  # timer transactions per plot and second; more wait
SAVE_EVERY_S = 1.0
SIGN_EVERY_S = 2.0
UPLOAD_CHUNK = 1024 * 1024  # bytes of one upload chunk (decoded)
MAX_UPLOAD_BUFFER = 64 * 1024 * 1024  # bytes buffered by unfinished uploads, all sessions together
OUTBOX_LIMIT = 4096  # queued messages per session before it is dropped as too slow
OUTBOX_BYTES = 64 * 1024 * 1024
MAX_BACKLOG = 16 * 1024 * 1024  # unread bytes of a session beyond which it is sent no more snapshots on request
MAX_TOTAL_BACKLOG = 256 * 1024 * 1024  # unread bytes made for single sessions, all together, likewise
MAX_UPLOADS = 8  # unfinished packages per session
MAX_PENDING_PACKAGES = 64  # uploaded packages not (yet) added to the plot, per plot and uploader
MAX_UNSUBSCRIBE = 256  # plots per unsubscribe request
HANDED = "handed"  # marker file: the stored content predates a change of hands (accept, claim)
BASIS = "basis.json"  # {"snapshot": the registry's snapshot hash of the plot when the stored content was taken up}
STORED = (*(f"{n}.json" for n in ("info", "states", "timers", "bans", "disabled")), HANDED, BASIS)
RETRY_S = (2.0, 60.0)  # backoff of a sync that could not reach the registry (a document or a hand-over snapshot)
_NO_BASIS = object()
MAX_EXTRA_AUDIO = 200
# request class -> (tokens per second, burst)
RATES: dict[str, tuple[float, float]] = {"move": (5.0, 10.0), "fetch": (1.0, 4.0), "act": (2.0, 6.0),
                                         "upload": (20.0, 40.0)}  # fmt: skip
REQUEST_CLASS = {
    "move": "move",
    "look": "move",
    "emote": "move",
    "status": "move",
    "cut": "move",
    "enter": "move",
    "leave": "move",
    "subscribe": "fetch",
    "unsubscribe": "fetch",
    "get": "fetch",
    "act": "act",
    "upload": "upload",
}
FILES = ("info", "states", "timers", "bans", "disabled")  # disabled: kinds that kept failing stay so [X-25]
HOLDER_ONLY_OPS = frozenset({"grant", "revoke", "ban", "unban", "enable"})
ELEMENT_FIELDS = frozenset({"id", "kind", "pos", "yaw", "params", "author", "sig", "asset", "area", "zone", "by"})
DEFINITION_FIELDS = frozenset({"kind", "params", "author", "sig", "asset"})


class ServeError(Exception):
    """A request answered with an error (`code`: one of protocol.ERRORS)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class _Unavailable(Exception):
    """The registry node could not be asked just now; the sync is tried again later."""


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _dumps(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _vec(v: Any, n: int) -> bool:
    return isinstance(v, list) and len(v) == n and all(vocab.finite(x) for x in v)


def _dist_xz(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(a[0] - b[0], a[2] - b[2])


@dataclass(eq=False)
class _Upload:
    plot: Plot
    manifest: dict[str, Any]
    buffers: dict[str, bytearray] = field(default_factory=dict)
    done: set[str] = field(default_factory=set)


@dataclass(eq=False)
class Session:
    """One authenticated connection."""

    ws: web.WebSocketResponse
    ip: str
    key: str = ""
    name: str = ""
    avatar: str | None = None
    cert: dict[str, Any] | None = None  # a certificate that verified at auth
    reserved: bool = False
    subs: set[Plot] = field(default_factory=set)
    buckets: dict[str, tuple[float, float]] = field(default_factory=dict)  # class -> (tokens, stamp)
    inflight: int = 0
    tasks: set[asyncio.Task] = field(default_factory=set)
    uploads: dict[str, _Upload] = field(default_factory=dict)
    buffered: int = 0  # upload bytes held for this session
    outbox: deque[tuple[str, bool]] = field(default_factory=deque)  # (frame, a copy of its own)
    queued: int = 0  # bytes not sent yet
    private: int = 0  # of which in frames made for this session alone (replies), not shared with others (pushes)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    closing: bool = False

    def send(self, msg: dict[str, Any]) -> None:
        self.send_text(json.dumps(msg, ensure_ascii=False), private=True)

    def send_text(self, data: str, private: bool = False) -> None:
        """Queue a frame; `private` if it was made for this session alone (a push is one string for everyone)."""
        if self.closing:
            return
        if len(self.outbox) >= OUTBOX_LIMIT or self.queued + len(data) > OUTBOX_BYTES:
            self.closing = True  # reads slower than the plot talks: drop it rather than buffer without end
        else:
            self.outbox.append((data, private))
            self.queued += len(data)
            self.private += len(data) if private else 0
        self.wake.set()

    def pop(self) -> str:
        data, private = self.outbox.popleft()
        self.queued -= len(data)
        self.private -= len(data) if private else 0
        return data


@dataclass(eq=False)
class PlotRuntime:
    """A served plot: its full information (the published snapshot leaves out denylisted content), states,
    writers, pending timers, bans, presences and speaking floors."""

    plot: Plot
    info: dict[str, Any]
    states: dict[str, dict[str, Any]]
    writers: dict[str, str]
    timers: dict[tuple[str, str], int]  # (element, name) -> at (ms)
    bans: set[str]
    blank: bool = False  # newly claimed open land nobody built on yet (not persisted until it changes)
    closed: str | None = None  # "suspended" | "denylisted": only the prober may fetch it
    snapshot: dict[str, Any] | None = None
    snap_hash: str | None = None
    snap_version: int = 0
    presences: dict[str, Presence] = field(default_factory=dict)  # key -> presence
    owners: dict[str, Session] = field(default_factory=dict)  # key -> the session holding its presence
    floors: dict[str | None, float] = field(default_factory=dict)  # area -> when it is free (clock seconds)
    lines: dict[str, tuple[str | None, float, float]] = field(default_factory=dict)  # key -> its last line's floor
    cut_at: dict[str, float] = field(default_factory=dict)  # key -> when its operator last cut it off [V-6]
    failures: Counter[str] = field(default_factory=Counter)  # kind -> consecutive failures
    disabled: set[str] = field(default_factory=set)
    kinds: KindResolver = field(default_factory=KindResolver)
    visible: dict[str, dict[str, Any]] = field(default_factory=dict)  # elements not denylisted (run and shown)
    zones: dict[str, dict[str, Any]] = field(default_factory=dict)
    grants: list[dict[str, Any]] = field(default_factory=list)  # the valid ones
    packages: dict[str, dict[str, Any]] = field(default_factory=dict)  # package id -> manifest (not denylisted)
    states_size: int = 2
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # transactions and builds of this plot
    sign_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    timer_wake: asyncio.Event = field(default_factory=asyncio.Event)
    timer_task: asyncio.Task | None = None
    fired: deque[float] = field(default_factory=deque)  # times of the last timer transactions
    presence_jobs: int = 0  # presence handler runs spawned and not finished
    uploaded: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)  # uploader -> package -> manifest
    dirty: set[str] = field(default_factory=set)
    saved_at: float = -math.inf
    save_task: asyncio.Task | None = None
    sign_due: bool = False
    signed_at: float = -math.inf
    sign_task: asyncio.Task | None = None

    @property
    def holder(self) -> str:
        return self.info["holder"]

    def element(self, eid: Any) -> dict[str, Any] | None:
        return self.visible.get(eid) if isinstance(eid, str) else None

    def area_of(self, eid: str) -> str | None:
        el = self.visible.get(eid) or next((e for e in self.info["elements"] if e["id"] == eid), None)
        return el["area"] if el else None


class PlotServer:
    def __init__(
        self,
        root: Path,
        *,
        clock: Clock,
        host: str = "127.0.0.1",
        port: int = 8773,
        endpoint: str | None = None,
        public_origins: tuple[str, ...] = (),
    ) -> None:
        self.root = Path(root)
        self.clock = clock
        self.bind_host = host
        self.port = port
        self._endpoint_arg = endpoint
        self.endpoint = ""  # the public endpoint, known after listen()
        self.endpoints: set[str] = set()  # every endpoint a client may have dialed to reach this server
        self.public_origins = tuple(public_origins)
        self.registry: RegistryClient | None = None
        self.scripts: ScriptHost | None = None
        self.params: dict[str, int] = dict(DEFAULT_PARAMS)
        self.world = ""
        self.prober = ""
        self.served: dict[Plot, PlotRuntime] = {}
        self.max_sessions = MAX_SESSIONS
        self.max_per_ip = MAX_PER_IP
        self.max_reserved = MAX_RESERVED
        self.max_presences = MAX_PRESENCES
        self.rates = dict(RATES)
        self._own_scripts = False
        self._hosts: dict[str, ScopedSigner] = {}
        self._vocab = vocab.published_kinds(None, published=False)  # the published vocabulary, once loaded
        self._vocab_hash: str | None = None
        self._denied = Denied()
        self._denylist_hash: str | None = None
        self._sessions: set[Session] = set()
        self._by_key: dict[str, set[Session]] = {}  # key -> its sessions (roles look up certificates by key)
        self._pending = 0
        self._pending_ip: Counter[str] = Counter()
        self._nonces = protocol.Nonces()  # replay memory of ordinary sessions
        self._reserved_nonces = protocol.Nonces()  # of reserved ones: a crowd of visitors cannot push them out
        self._where: dict[str, Plot] = {}  # key -> the plot of its presence
        self._buffered = 0  # upload bytes held, all sessions
        self._runner: web.AppRunner | None = None
        self._sync_lock = asyncio.Lock()
        self._kicked = asyncio.Event()
        self._refresher: asyncio.Task | None = None
        self._retry: asyncio.Task | None = None  # a kick after the registry could not be reached
        self._retry_delay = RETRY_S[0]
        self._unavailable = False  # set by a sync that could not reach the registry
        self._tasks: set[asyncio.Task] = set()
        self._stopping = False
        self._handlers: dict[str, Callable[[Session, dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]] = {
            t: getattr(self, f"_rq_{t}") for t in REQUEST_CLASS
        }

    # ---- lifecycle --------------------------------------------------------------------------------
    async def listen(self) -> None:
        """Bind the socket (and learn the port and endpoint) before the registry exists."""
        app = web.Application()
        app.router.add_get(protocol.PATH, self._handle_ws)
        app.router.add_get(protocol.ASSETS_PATH + "/{package}/{path:.+}", self._handle_asset)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.bind_host, self.port)
        await site.start()
        if self.port == 0:
            self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        host = f"[{self.bind_host}]" if ":" in self.bind_host else self.bind_host
        local = records.normalize_endpoint(f"ws://{host}:{self.port}{protocol.PATH}", local=True)
        self.endpoint = records.normalize_endpoint(self._endpoint_arg, local=True) if self._endpoint_arg else local
        self.endpoints = {self.endpoint, local}
        log.info("plot server listening on %s", local)

    async def attach(self, registry: RegistryClient, scripts: ScriptHost | None = None) -> None:
        """Start serving: follow the registry replica (which must be ready) and run behaviour on `scripts` (a host
        of its own if None)."""
        if registry.state is None or registry.genesis is None:
            raise RuntimeError("attach a registry client whose replica is ready")
        self.registry = registry
        self.params = dict(registry.genesis.params)
        self.world = registry.genesis.world
        self.prober = registry.genesis.prober
        if scripts is None:
            scripts = ScriptHost(self.params)
            await scripts.start()
            self._own_scripts = True
        self.scripts = scripts
        registry.on_entry.append(self._on_entry)
        await self.sync()
        self._refresher = asyncio.create_task(self._refresh_loop())

    def host(self, signer: ScopedSigner) -> None:
        """Serve the plots of `signer`'s key (it signs their snapshots, and nothing else). Idempotent."""
        if "snapshot" not in signer.purposes:
            raise ValueError("a host signer must be able to sign snapshots")
        self._hosts[signer.public_key] = signer
        self._kick()

    def unhost(self, key: str) -> None:
        """Stop serving the plots of `key`."""
        if self._hosts.pop(key, None) is not None:
            self._kick()

    async def stop(self) -> None:
        self._stopping = True
        if self.registry is not None and self._on_entry in self.registry.on_entry:
            self.registry.on_entry.remove(self._on_entry)
        tasks = [t for t in (self._refresher, self._retry, *self._tasks) if t is not None]
        for rt in self.served.values():
            tasks += [t for t in (rt.timer_task, rt.sign_task, rt.save_task) if t is not None]
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        for rt in self.served.values():
            self._save_now(rt)
        for s in list(self._sessions):
            s.closing = True
            s.wake.set()
            with contextlib.suppress(Exception):
                await s.ws.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        if self._own_scripts and self.scripts is not None:
            await self.scripts.stop()
        self.served.clear()

    async def flush(self) -> None:
        """Sign every pending snapshot and write every pending file now (tests; stop does the files too)."""
        for rt in list(self.served.values()):
            if rt.sign_due:
                await self._publish(rt)
            self._save_now(rt)

    # ---- what is served ---------------------------------------------------------------------------
    def _kick(self) -> None:
        self._kicked.set()

    def _on_entry(self, entry: dict[str, Any]) -> None:
        """Called for every registry entry as the replica applies it. A plot whose hands change (accept, claim) may
        later come back to a holder whose stored content predates the change: mark that content as stale now, while
        the change is seen (the next start takes the registry's snapshot instead, [X-12], [X-13])."""
        record = entry.get("record") if isinstance(entry, dict) else None
        if isinstance(record, dict) and record.get("type") in ("accept", "claim") and is_plot(record.get("plot")):
            d = self._dir(as_plot(record["plot"]))
            if (d / "info.json").exists():
                try:
                    _atomic_write(d / HANDED, b"")
                except OSError as e:
                    log.error("plot %s: cannot mark its stored content as handed over: %s", d.name, e)
        self._kick()

    async def _refresh_loop(self) -> None:
        while True:
            await self._kicked.wait()
            self._kicked.clear()
            try:
                await self.sync()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("plot server sync failed")

    def _after_sync(self) -> None:
        """A sync that could not reach the registry (a document, a hand-over snapshot) is tried again later, with
        backoff on the clock; nothing is served from a guess meanwhile (no open land for a plot whose content could
        not be fetched)."""
        if not self._unavailable:
            self._retry_delay = RETRY_S[0]
            return
        if self._retry is None or self._retry.done():
            delay, self._retry_delay = self._retry_delay, min(self._retry_delay * 2, RETRY_S[1])
            self._retry = asyncio.create_task(self._kick_after(delay))

    async def _kick_after(self, delay: float) -> None:
        await self.clock.sleep(delay)
        self._kick()

    def _now(self) -> int:
        return int(self.clock.now())

    @property
    def state(self) -> Any:
        assert self.registry is not None and self.registry.state is not None
        return self.registry.state

    def open_plots(self) -> list[Plot]:
        """The plots served to everyone (not suspended or denylisted)."""
        return sorted(p for p, rt in self.served.items() if rt.closed is None)

    async def sync(self) -> None:
        """Bring the served plots in line with the registry replica, the hosted keys and the steward's documents."""
        if self.registry is None or self._stopping:
            return
        async with self._sync_lock:
            self._unavailable = False
            docs_changed = await self._load_docs()
            st = self.state
            want: dict[Plot, PlotEntry] = {
                plot: e
                for plot, e in st.plots.items()
                if e.status == "live" and e.endpoint in self.endpoints and e.holder in self._hosts
            }
            for plot in [p for p in self.served if p not in want]:
                self._drop(plot, "not_served")
            for plot, entry in sorted(want.items()):
                rt = self.served.get(plot)
                if rt is None:
                    rt = await self._start_plot(plot, entry)
                elif rt.holder != entry.holder:
                    if not await self._handoff(rt, entry):
                        rt = None
                elif docs_changed:  # what is published and run changes now, not at the next coalesced signing
                    async with rt.lock:
                        self._refresh(rt, rerun=True)
                    await self._publish(rt)
                if rt is not None:
                    closed = "denylisted" if plot in self._denied.plots else None
                    self._set_closed(rt, "suspended" if plot in st.suspended_plots else closed)
            self._enforce_keys()
            self._after_sync()

    async def _load_docs(self) -> bool:
        """Fetch newly published steward documents (verified); True if the vocabulary or the denylist changed."""
        assert self.registry is not None
        st = self.state
        changed = False
        for name in ("vocab", "denylist"):
            published = st.docs.get(name)
            have = self._vocab_hash if name == "vocab" else self._denylist_hash
            if published is None or published[1] == have:
                continue
            if name == "vocab" and have is None:  # published, not loaded yet: nothing validates meanwhile
                self._vocab = vocab.published_kinds(None, published=True)
            try:
                doc = await self.registry.doc(published[1])
            except Exception as e:
                log.warning("cannot fetch the published %s: %s; trying again later", name, e)
                self._unavailable = True
                continue
            ok = vocab.verify_vocab if name == "vocab" else vocab.verify_denylist
            if not isinstance(doc, dict) or vocab.doc_hash(doc) != published[1] or not ok(doc, st.steward):
                log.warning("the published %s cannot be had or does not verify; keeping the previous one", name)
                self._unavailable = True  # (tried again later, with backoff)
                continue
            if name == "vocab":
                self._vocab, self._vocab_hash = vocab.published_kinds(doc, published=True), published[1]
            else:
                self._denied, self._denylist_hash = Denied.of(doc), published[1]
            changed = True
        return changed

    def _dir(self, plot: Plot) -> Path:
        return self.root / plot_key(plot)

    def _load_files(self, plot: Plot) -> dict[str, Any] | None:
        """The persisted content of a plot (None if it has none). Raises if info.json exists but is unreadable: such
        a plot is not served, rather than overwritten."""
        d = self._dir(plot)
        if not (d / "info.json").exists():
            return None
        info = json.loads((d / "info.json").read_bytes())
        if not isinstance(info, dict):
            raise ValueError("info.json is not an object")

        def read(name: str, default: Any) -> Any:
            try:
                return json.loads((d / f"{name}.json").read_bytes())
            except FileNotFoundError:
                return default
            except (OSError, ValueError) as e:
                log.warning("plot %s: unreadable %s.json (%s); starting without it", plot, name, e)
                return default

        states = read("states", {})
        timers = read("timers", [])
        bans = read("bans", [])
        disabled = read("disabled", [])
        snap = read("snapshot", None)
        basis = read("basis", None)
        if isinstance(basis, dict) and (basis.get("snapshot") is None or vocab.valid_hash(basis.get("snapshot"))):
            basis = basis.get("snapshot")
        else:
            basis = _NO_BASIS  # unknown (content stored before basis.json existed): taken as current
        return {
            "basis": basis,
            "info": info,
            "states": dict(states.get("states", {})) if isinstance(states, dict) else {},
            "writers": dict(states.get("writers", {})) if isinstance(states, dict) else {},
            "timers": {
                (t[0], t[1]): int(t[2])
                for t in timers
                if isinstance(t, list)
                and len(t) == 3
                and isinstance(t[0], str)
                and isinstance(t[1], str)
                and isinstance(t[2], int)
            },  # fmt: skip
            "bans": {k for k in bans if records.valid_key(k)} if isinstance(bans, list) else set(),
            "disabled": {k for k in disabled if isinstance(k, str) and vocab.KIND_ID_RE.match(k)}
            if isinstance(disabled, list)
            else set(),
            "snapshot": snap if isinstance(snap, dict) else None,
        }

    async def _registry_snapshot(self, plot: Plot, digest: str) -> dict[str, Any] | None:
        """The snapshot `digest` of `plot` as the registry node keeps it, if it is one (signed by the holder it
        names); None if the node has no such snapshot. Raises _Unavailable if the node could not be asked."""
        assert self.registry is not None
        try:
            snap = await self.registry.snapshot(hash=digest)
        except Exception as e:
            raise _Unavailable(f"plot {plot_key(plot)}: cannot fetch its snapshot {digest[:12]}: {e}") from e
        if (
            isinstance(snap, dict)
            and snap.get("plot") == list(plot)
            and records.valid_key(snap.get("holder"))
            and isinstance(snap.get("info"), dict)
            and isinstance(snap.get("states"), dict)
            and isinstance(snap.get("writers"), dict)
            and vocab.doc_hash(snap) == digest
            and canon.check_signed(snap["holder"], "snapshot", snap)
        ):
            return snap
        return None

    async def _resumes(self, plot: Plot, entry: PlotEntry, loaded: dict[str, Any]) -> bool:
        """May the stored content be resumed for `entry`'s holder? Not if it is another holder's, nor if the plot
        changed hands since it was stored: seen while running (the `handed` marker), or, for changes made while this
        server was down, told by the registry's snapshot of the plot, which every change of hands sets (accept,
        claim) to the previous tenure's snapshot or to null ([X-12], [X-13])."""
        if loaded["info"].get("holder") != entry.holder or (self._dir(plot) / HANDED).exists():
            return False
        basis = loaded["basis"]
        if basis is _NO_BASIS or basis == entry.snapshot:
            return True
        if entry.snapshot is None:  # taken over with nothing to build on (an offer or a ruin without snapshot)
            return False
        snap = await self._registry_snapshot(plot, entry.snapshot)
        if snap is None:  # cannot tell: keep what is stored rather than lose it
            log.warning("plot %s: its registry snapshot %s cannot be had; resuming the stored content", plot,
                        entry.snapshot[:12])  # fmt: skip
            return True
        return snap["holder"] == entry.holder  # this holder's own (a restore, a re-claim) or another's (handed)

    def _write_basis(self, plot: Plot, digest: str | None) -> None:
        try:
            _atomic_write(self._dir(plot) / BASIS, _dumps({"snapshot": digest}))
        except OSError as e:
            log.error("plot %s: cannot write %s: %s", plot, BASIS, e)

    async def _handoff_content(self, plot: Plot, entry: PlotEntry) -> tuple[dict, dict, dict, bool]:
        """The content a holder starts from when the plot changed hands (accept, a claimed ruin [X-13]): the snapshot
        the registry keeps for it, rebased to the new holder; open land if there is none (or it is not valid).
        Raises _Unavailable if the registry could not be asked. -> (info, states, writers, blank)."""
        if entry.snapshot:
            snap = await self._registry_snapshot(plot, entry.snapshot)
            if snap is not None:
                if snap["holder"] == entry.holder:
                    info = copy.deepcopy(snap["info"])
                else:
                    info = plotinfo.rebase(snap["info"], entry.holder, kinds=self._vocab, denied=self._denied)
                ids = {el.get("id") for el in info.get("elements", [])}
                states = {k: v for k, v in snap["states"].items() if k in ids}
                writers = {k: v for k, v in snap["writers"].items() if k in ids and records.valid_key(v)}
                if plotinfo.is_valid(info, self._vocab, self.params):
                    log.info("plot %s: taking over snapshot %s for %s", plot, entry.snapshot[:12], entry.holder[:8])
                    return info, states, writers, False
                log.warning("plot %s: its snapshot is not valid information; starting from open land", plot)
            else:
                log.warning("plot %s: its snapshot cannot be had or does not verify; starting from open land", plot)
        return plotinfo.blank(plot, entry.holder), {}, {}, True

    async def _start_plot(self, plot: Plot, entry: PlotEntry) -> PlotRuntime | None:
        try:
            loaded = self._load_files(plot)
        except (OSError, ValueError) as e:
            log.error("plot %s: its information cannot be read (%s); not serving it", plot, e)
            return None
        try:
            if loaded is not None and await self._resumes(plot, entry, loaded):
                rt = PlotRuntime(plot, loaded["info"], loaded["states"], loaded["writers"], loaded["timers"],
                                 loaded["bans"], snapshot=loaded["snapshot"], disabled=loaded["disabled"])  # fmt: skip
                persist = False
            else:
                info, states, writers, blank = await self._handoff_content(plot, entry)
                rt = PlotRuntime(plot, info, states, writers, {}, set(), blank=blank)
                persist = not blank
                self._set_aside(plot)
        except _Unavailable as e:
            log.warning("%s; trying again later", e)
            self._unavailable = True
            return None
        self._write_basis(plot, entry.snapshot)
        if loaded is not None and isinstance(loaded["snapshot"], dict):
            rt.snap_version = int(loaded["snapshot"].get("version", 0) or 0)  # versions keep growing
        if not plotinfo.is_valid(rt.info, self._vocab, self.params) or rt.info.get("plot") != list(plot):
            if self._vocab_hash is None and "vocab" in self.state.docs:
                log.warning("plot %s: not served until the published vocabulary is loaded; trying again later", plot)
                self._unavailable = True
            else:
                log.error("plot %s: its information is not valid (under the published vocabulary); not serving it",
                          plot)  # fmt: skip
            return None
        self._refresh(rt)
        self.served[plot] = rt
        if persist:
            self._dirty(rt, *FILES)
        await self._publish(rt, push=False)
        rt.timer_task = asyncio.create_task(self._timer_loop(rt))
        log.info("serving plot %s for %s", plot, entry.holder[:8])
        return rt

    def _refresh(self, rt: PlotRuntime, rerun: bool = False) -> None:
        """Recompute what follows from the information, the vocabulary and the denylist."""
        before = set(rt.visible)
        rt.kinds = self._vocab.with_plot(rt.info.get("kinds", []))
        shown, _, _ = plotinfo.filtered(rt.info, {}, {}, self._denied, self._vocab)
        rt.visible = {el["id"]: el for el in shown["elements"]}
        rt.zones = {z["id"]: z for z in rt.info["zones"]}
        rt.grants = plotinfo.valid_grants(rt.info)
        rt.packages = {assets.package_id(m): m for m in shown["assets"]}
        for el in rt.info["elements"]:  # an element starts from its kind's initial state
            kind = rt.kinds(el["kind"])
            if el["id"] not in rt.states and kind and kind.get("initial"):
                rt.states[el["id"]] = copy.deepcopy(kind["initial"])
        rt.states_size = len(canon.canonical(rt.states))
        if rerun:  # elements that became visible (a denylist entry lifted) start their timers again
            appeared = set(rt.visible) - before
            if appeared and rt.timer_task is not None:
                self._spawn(self._init_timers(rt, appeared))

    async def _handoff(self, rt: PlotRuntime, entry: PlotEntry) -> bool:
        """The plot changed hands while served here (both holders hosted by this server). False if the new content
        could not be fetched: the plot is then closed (not served under its former holder) until a later sync."""
        async with rt.lock:
            try:
                info, states, writers, blank = await self._handoff_content(rt.plot, entry)
            except _Unavailable as e:
                log.warning("%s; closing the plot until it can be had", e)
                self._unavailable = True
                self._drop(rt.plot, "not_served")
                return False
            rt.info, rt.states, rt.writers, rt.timers, rt.bans, rt.blank = info, states, writers, {}, set(), blank
            rt.dirty.clear()
            self._set_aside(rt.plot)
            self._write_basis(rt.plot, entry.snapshot)
            rt.failures.clear()
            rt.disabled.clear()
            rt.uploaded.clear()
            rt.visible = {}
            self._refresh(rt)
            if not blank:
                self._dirty(rt, *FILES)
            for key, p in list(rt.presences.items()):
                if p.window and not self._may_window(rt, key):
                    self._remove_presence(rt, key, "handed over")
        await self._publish(rt, push=False)
        self._push(rt, self._snapshot_msg(rt))
        self._resettle(rt)  # the new content may lack the zones (or floors) people stood on
        rt.timer_wake.set()
        self._spawn(self._init_timers(rt, set(rt.visible)))
        return True

    def _set_aside(self, plot: Plot) -> None:
        """The stored content of a plot that changed hands is superseded: move it (and the marker) out of the way, so
        that it is never taken for the new tenure's, not even after a restart before anything new was written."""
        d = self._dir(plot)
        for name in STORED:
            if (d / name).exists():
                try:
                    (d / "previous").mkdir(parents=True, exist_ok=True)
                    os.replace(d / name, d / "previous" / name)
                except OSError as e:
                    log.error("plot %s: cannot set aside its old %s: %s", plot, name, e)

    def _drop(self, plot: Plot, reason: str) -> None:
        rt = self.served.pop(plot)
        for t in (rt.timer_task, rt.sign_task, rt.save_task):
            if t is not None:
                t.cancel()
        self._save_now(rt)
        self._close_to_everyone(rt, reason)
        log.info("no longer serving plot %s (%s)", plot, reason)

    def _close_to_everyone(self, rt: PlotRuntime, reason: str) -> None:
        for key in list(rt.presences):
            self._take_out(rt, key)
        msg = json.dumps({"t": "closed", "plot": list(rt.plot), "reason": reason})
        for s in self._sessions:
            if rt.plot in s.subs:
                s.subs.discard(rt.plot)
                s.send_text(msg)

    def _set_closed(self, rt: PlotRuntime, reason: str | None) -> None:
        if reason == rt.closed:
            return
        rt.closed = reason
        if reason is not None:
            self._close_to_everyone(rt, reason)
            log.info("plot %s is %s: closed to all but the prober", rt.plot, reason)
        elif rt.timer_task is not None:  # reopened: elements whose timers were dropped meanwhile start again
            self._spawn(self._init_timers(rt, set(rt.visible)))
        rt.timer_wake.set()

    def _key_block(self, key: str, cert: dict[str, Any] | None = None) -> str | None:
        """Why a key may not take part ("suspended" / "denylisted"), or None ([X-7], [X-37], [X-39]). The genesis
        prober is never refused: a plot that is served must answer its probes whatever the steward's lists say, or
        the steward could make served land lapse ([X-14], [X-32], [X-38])."""
        if key == self.prober:
            return None
        st, now = self.state, self._now()
        if st.is_suspended_key(key, now):
            return "suspended"
        if key in self._denied.keys:
            return "denylisted"
        operator = st.agent_operator(key, now)
        if operator is not None and operator in self._denied.keys:
            return "denylisted"
        if cert is not None:
            if st.is_suspended_key(cert["operator"], now):
                return "suspended"
            if cert["operator"] in self._denied.keys:
                return "denylisted"
        return None

    def _enforce_keys(self) -> None:
        """Remove the presences of keys that became suspended or denylisted, and close their sessions."""
        for s in list(self._sessions):
            block = self._key_block(s.key, s.cert)
            if block is None:
                continue
            for rt in self.served.values():
                if rt.owners.get(s.key) is s:
                    self._remove_presence(rt, s.key, block)
            s.closing = True
            s.wake.set()

    # ---- roles ------------------------------------------------------------------------------------
    def _cert_valid(self, cert: dict[str, Any] | None) -> bool:
        return cert is not None and cert["issued"] <= self.clock.now() < cert["expires"]

    def _agent_of(self, key: str, cert: dict[str, Any] | None = None) -> str | None:
        """The operator of `key` if it is an agent: certified in the registry, or by the certificate it showed."""
        operator = self.state.agent_operator(key, self._now())
        if operator is None and self._cert_valid(cert):
            operator = cert["operator"]  # type: ignore[index]
        return operator

    def _operator_of(self, holder: str) -> str | None:
        return self.state.agent_operator(holder, self._now())

    def _cert_of(self, key: str) -> dict[str, Any] | None:
        return next((s.cert for s in self._by_key.get(key, ()) if s.cert is not None), None)

    def _forget(self, s: Session) -> None:
        self._sessions.discard(s)
        mine = self._by_key.get(s.key)
        if mine is not None:
            mine.discard(s)
            if not mine:
                del self._by_key[s.key]

    def _role(self, rt: PlotRuntime, key: str | None, cert: dict[str, Any] | None = None) -> str:
        """holder | agent (of the holder) | grantee | visitor."""
        if key is None:
            return "visitor"
        if key == rt.holder:
            return "holder"
        if self._agent_of(key, cert if cert is not None else self._cert_of(key)) == rt.holder:
            return "agent"
        if any(g["to"] == key for g in rt.grants):
            return "grantee"
        return "visitor"

    def _may_window(self, rt: PlotRuntime, key: str) -> bool:
        """Only the holder, and the holder's operator when the holder is an agent, open a window on a plot."""
        return key == rt.holder or (key is not None and self._operator_of(rt.holder) == key)

    def _holder_side(self, rt: PlotRuntime, s: Session) -> bool:
        return s.key == rt.holder or self._agent_of(s.key, s.cert) == rt.holder or self._operator_of(rt.holder) == s.key

    def _reserved(self, key: str, cert: dict[str, Any] | None) -> bool:
        """Keys that always get in: the prober, holders served here, their agents and their operators."""
        if key == self.prober:
            return True
        holders = {rt.holder for rt in self.served.values()}
        if key in holders or self._agent_of(key, cert) in holders:
            return True
        return any(self._operator_of(h) == key for h in holders)

    # ---- pushing ----------------------------------------------------------------------------------
    def _push(self, rt: PlotRuntime, msg: dict[str, Any]) -> None:
        """To every session that subscribed to the plot (a presence implies a subscription)."""
        data = json.dumps(msg, ensure_ascii=False)
        for s in self._sessions:
            if rt.plot in s.subs:
                s.send_text(data)

    def _push_hearers(self, rt: PlotRuntime, msg: dict[str, Any]) -> None:
        """Speech and music: to the sessions present in the plot and the holder's side, not to mere watchers."""
        data = json.dumps(msg, ensure_ascii=False)
        present = set(rt.owners.values())
        for s in self._sessions:
            if s in present or (rt.plot in s.subs and self._holder_side(rt, s)):
                s.send_text(data)

    def _presences(self, rt: PlotRuntime) -> list[dict[str, Any]]:
        return [rt.presences[k].view() for k in sorted(rt.presences)]

    def _snapshot_msg(self, rt: PlotRuntime) -> dict[str, Any]:
        return {"t": "snapshot", "plot": list(rt.plot), "snapshot": rt.snapshot, "presences": self._presences(rt)}

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ---- snapshots and files ----------------------------------------------------------------------
    async def _publish(self, rt: PlotRuntime, push: bool = True) -> dict[str, Any]:
        """Sign a new snapshot of the published view [X-17][X-39] and, with `push`, tell the subscribers."""
        async with rt.sign_lock:
            signer = self._hosts.get(rt.holder)
            if signer is None:
                raise RuntimeError(f"no signer for the holder of {rt.plot}")
            rt.sign_due = False
            info, states, writers = plotinfo.filtered(rt.info, rt.states, rt.writers, self._denied, self._vocab)
            rt.snap_version += 1
            snap = await plotinfo.make_snapshot(
                signer, info, states, writers, version=rt.snap_version, time=self._now(), params=self.params
            )
            rt.snapshot, rt.snap_hash, rt.signed_at = snap, plotinfo.snapshot_hash(snap), self.clock.now()
        if not rt.blank:
            try:
                _atomic_write(self._dir(rt.plot) / "snapshot.json", _dumps(snap))
            except OSError as e:
                log.error("plot %s: cannot write its snapshot: %s", rt.plot, e)
        if push:
            self._push(rt, {"t": "version", "plot": list(rt.plot), "version": snap["version"], "hash": rt.snap_hash})
        return snap

    def _changed(self, rt: PlotRuntime) -> None:
        """The published view changed: a new snapshot at most every SIGN_EVERY_S, then a `version` push."""
        rt.sign_due = True
        if rt.sign_task is None or rt.sign_task.done():
            rt.sign_task = asyncio.create_task(self._sign_later(rt))

    async def _sign_later(self, rt: PlotRuntime) -> None:
        try:
            while rt.sign_due and self.served.get(rt.plot) is rt:
                wait = rt.signed_at + SIGN_EVERY_S - self.clock.now()
                if wait > 0:
                    await self.clock.sleep(wait)
                    continue
                await self._publish(rt)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("plot %s: signing a snapshot failed", rt.plot)

    def _dirty(self, rt: PlotRuntime, *names: str) -> None:
        rt.dirty.update(names)
        if rt.save_task is None or rt.save_task.done():
            rt.save_task = asyncio.create_task(self._save_later(rt))

    async def _save_later(self, rt: PlotRuntime) -> None:
        try:
            while rt.dirty:
                wait = rt.saved_at + SAVE_EVERY_S - self.clock.now()
                if wait > 0:
                    await self.clock.sleep(wait)
                    continue
                self._save_now(rt)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("plot %s: saving failed", rt.plot)

    def _save_now(self, rt: PlotRuntime) -> None:
        if rt.blank or not rt.dirty:
            rt.dirty.clear()
            return
        d = self._dir(rt.plot)
        names, rt.dirty = rt.dirty, set()
        rt.saved_at = self.clock.now()
        data = {
            "info": lambda: rt.info,
            "states": lambda: {"states": rt.states, "writers": rt.writers},
            "timers": lambda: sorted([e, n, at] for (e, n), at in rt.timers.items()),
            "bans": lambda: sorted(rt.bans),
            "disabled": lambda: sorted(rt.disabled),
        }
        for name in sorted(names):
            try:
                _atomic_write(d / f"{name}.json", _dumps(data[name]()))
            except OSError as e:
                log.error("plot %s: cannot write %s.json: %s", rt.plot, name, e)
                rt.dirty.add(name)

    async def put_snapshot(self, plot: Sequence[int]) -> str:
        """Sign the plot's current snapshot and store it on the registry node (before a transfer or release names
        it); returns its hash."""
        assert self.registry is not None
        rt = self.served.get(as_plot(plot))
        if rt is None:
            raise ValueError(f"plot {tuple(plot)} is not served here")
        snap = await self._publish(rt)
        return await self.registry.put_snapshot(snap)

    async def seed(
        self, plot: Sequence[int], template: dict[str, Any], author: ScopedSigner, utc_offset: int | None = None
    ) -> bool:
        """Give a served plot its content from a template if it has none yet (it is still open land nobody built
        on). Element definitions are signed by `author`; `utc_offset` (minutes) overrides the template's. Returns
        whether it was seeded; PlotError if the template is not valid under the published vocabulary."""
        await self.sync()
        rt = self.served.get(as_plot(plot))
        if rt is None or not rt.blank:
            return False
        info = await seeding.plot_from_template(template, rt.plot, rt.holder, author, utc_offset)
        plotinfo.validate(info, self._vocab, self.params)
        async with rt.lock:
            if not rt.blank:
                return False
            rt.info, rt.states, rt.writers, rt.timers, rt.blank = info, {}, {}, {}, False
            self._refresh(rt)
            self._dirty(rt, *FILES)
        await self._publish(rt, push=False)
        self._push(rt, self._snapshot_msg(rt))
        self._resettle(rt)  # whoever stood on the open land's zones
        self._spawn(self._init_timers(rt, set(rt.visible)))
        log.info("seeded plot %s", rt.plot)
        return True

    async def set_utc_offset(self, plot: Sequence[int], minutes: int) -> bool:
        """The holder's own server sets the time zone of a plot it serves (a new version of its information,
        published in a new snapshot): the sky, the time of day scripts see and the minds' "local time" follow it.
        Returns whether anything changed; PlotError for an offset outside -720..840."""
        await self.sync()
        rt = self.served.get(as_plot(plot))
        if rt is None or rt.blank or int(rt.info.get("utc_offset", 0)) == int(minutes):
            return False
        async with rt.lock:
            info = {**rt.info, "utc_offset": int(minutes), "version": int(rt.info["version"]) + 1}
            plotinfo.validate(info, self._vocab, self.params)
            rt.info = info
            self._refresh(rt)
            self._dirty(rt, *FILES)
        await self._publish(rt, push=False)
        self._push(rt, self._snapshot_msg(rt))
        log.info("plot %s: utc_offset is now %+d minutes", rt.plot, int(minutes))
        return True

    # ---- transactions -----------------------------------------------------------------------------
    def _tx(self, rt: PlotRuntime) -> TxContext:
        return TxContext(
            plot=rt.plot,
            holder=rt.holder,
            utc_offset=rt.info["utc_offset"],
            time_ms=protocol.now_ms(self.clock.now()),
            kinds=rt.kinds,
            elements=rt.visible,
            states=rt.states,
            role=lambda key: self._role(rt, key),
            timers=dict(rt.timers),
            disabled=rt.disabled.__contains__,
            states_size=rt.states_size,
        )

    async def _run_tx(self, rt: PlotRuntime, trigger: Trigger, *, visitor: bool, writer: str | None) -> TxResult:
        """Run one transaction and apply it (call with rt.lock held). Failures count against the blamed kind,
        except those of transactions a visitor triggered (design 18.3); a kind failing DISABLE_AFTER times in a
        row is disabled in this plot ([X-25])."""
        assert self.scripts is not None
        res = await self.scripts.run(self._tx(rt), trigger)
        if not res.ok:
            if res.blamed is not None and res.error_kind != "disabled" and not visitor:
                rt.failures[res.blamed] += 1
                if rt.failures[res.blamed] >= DISABLE_AFTER and res.blamed not in rt.disabled:
                    rt.disabled.add(res.blamed)
                    self._dirty(rt, "disabled")  # until it is deployed again or re-enabled, restarts included
                    log.warning("plot %s: kind %s disabled after %d failures", rt.plot, res.blamed, DISABLE_AFTER)
            log.info("plot %s: %s of %s failed: %s", rt.plot, trigger.handler, trigger.element, res.error)
            return res
        for eid in res.chain:
            el = rt.visible.get(eid)
            if el is not None:
                rt.failures.pop(el["kind"], None)
        ids = {el["id"] for el in rt.info["elements"]}
        changed = False
        for eid, state in res.states.items():
            if eid in ids:
                rt.states[eid] = state
                changed = True
                if writer is not None:
                    rt.writers[eid] = writer
        if res.states_size is not None:
            rt.states_size = res.states_size
        for eid, at, name in res.timers:
            if eid in ids:
                rt.timers[(eid, name)] = at
        if res.timers:
            rt.timer_wake.set()
            self._dirty(rt, "timers")
        if changed:
            self._dirty(rt, "states")
            self._changed(rt)
        return res

    def _events(self, rt: PlotRuntime, res: TxResult) -> list[dict[str, Any]]:
        return [{"element": eid, "area": rt.area_of(eid), **ev} for eid, ev in res.events]

    def _push_event(self, rt: PlotRuntime, eid: str, res: TxResult, writer: str | None) -> None:
        """Changes without a signed action behind them (timers, presence handlers). `writer` is whoever triggered
        it (the presence that came or went), sent as `actor`: receivers count it in the trust of the events'
        text even when no state changed [X-42]."""
        if not res.ok or (not res.states and not res.events):
            return
        msg = {
            "t": "event",
            "plot": list(rt.plot),
            "element": eid,
            "area": rt.area_of(eid),
            "states": res.states,
            "writers": {e: writer for e in res.states} if writer else {},
            "events": self._events(rt, res),
            "chain": res.chain,
        }
        if writer:
            msg["actor"] = writer
        self._push(rt, msg)

    async def _has_handler(self, rt: PlotRuntime, el: dict[str, Any], handler: str) -> bool:
        assert self.scripts is not None
        kind = rt.kinds(el["kind"])
        script = kind.get("script") if kind else None
        if not isinstance(script, str) or not script.strip() or el["kind"] in rt.disabled:
            return False
        return handler in await self.scripts.handlers(script)

    async def _init_timers(self, rt: PlotRuntime, eids: Iterable[str]) -> None:
        """`onTimer("init")` for elements that define it and have no pending timer: once when placed, or when the
        plot starts."""
        try:
            for eid in sorted(eids):
                if self.served.get(rt.plot) is not rt or rt.closed:
                    return
                el = rt.visible.get(eid)
                if el is None or any(e == eid for e, _ in rt.timers) or not await self._has_handler(rt, el, "onTimer"):
                    continue
                async with rt.lock:
                    if eid not in rt.visible or any(e == eid for e, _ in rt.timers):
                        continue
                    res = await self._run_tx(rt, Trigger(eid, "onTimer", {"name": "init"}), visitor=False, writer=None)
                self._push_event(rt, eid, res, None)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("plot %s: starting timers failed", rt.plot)

    async def _sleep_or_wake(self, rt: PlotRuntime, delay: float) -> None:
        sleeper = asyncio.ensure_future(self.clock.sleep(max(0.0, delay)))
        waker = asyncio.ensure_future(rt.timer_wake.wait())
        try:
            await asyncio.wait({sleeper, waker}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (sleeper, waker):
                t.cancel()

    async def _timer_loop(self, rt: PlotRuntime) -> None:
        """Fire due timers in order (at, element, name), at most TIMER_TX_PER_S transactions a second."""
        await self._init_timers(rt, list(rt.visible))
        while self.served.get(rt.plot) is rt:
            try:
                rt.timer_wake.clear()
                if rt.closed or not rt.timers:
                    await rt.timer_wake.wait()
                    continue
                (eid, name), at = min(rt.timers.items(), key=lambda kv: (kv[1], kv[0]))
                now = self.clock.now()
                if at > now * 1000 + 1:  # 1 ms of rounding slack
                    await self._sleep_or_wake(rt, (at - now * 1000) / 1000)
                    continue
                while rt.fired and rt.fired[0] <= now - 1:
                    rt.fired.popleft()
                if len(rt.fired) >= TIMER_TX_PER_S:
                    await self._sleep_or_wake(rt, rt.fired[0] + 1 - now)
                    continue
                rt.fired.append(now)
                async with rt.lock:
                    if rt.timers.get((eid, name)) != at:
                        continue  # replaced or removed meanwhile
                    del rt.timers[(eid, name)]
                    self._dirty(rt, "timers")
                    if eid not in rt.visible:
                        continue  # removed or denylisted: the timer is dropped
                    res = await self._run_tx(rt, Trigger(eid, "onTimer", {"name": name}), visitor=False, writer=None)
                self._push_event(rt, eid, res, None)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("plot %s: timer failed", rt.plot)

    def _presence_event(self, rt: PlotRuntime, p: Presence, event: str, area: str | None) -> None:
        """Tell the elements of an area (that define onPresence) that someone arrived or left."""
        if area is None or rt.closed:
            return
        if rt.presence_jobs >= MAX_PRESENCE_JOBS:  # comings and goings faster than the scripts take them
            log.info("plot %s: too many presence handlers waiting; %s of %s not told", rt.plot, event, p.key[:8])
            return
        who = {"key": p.key, "name": p.name, "agent": self._agent_of(p.key, p.cert) is not None,
               "role": self._role(rt, p.key, p.cert)}  # fmt: skip
        rt.presence_jobs += 1
        self._spawn(self._on_presence(rt, who, event, area))

    async def _on_presence(self, rt: PlotRuntime, who: dict[str, Any], event: str, area: str) -> None:
        try:
            targets = []
            for eid in sorted(rt.visible):
                el = rt.visible[eid]
                if el["area"] == area and await self._has_handler(rt, el, "onPresence"):
                    targets.append(eid)
                    if len(targets) >= MAX_ON_PRESENCE:
                        break
            actor = {"key": who["key"], "name": who["name"], "agent": who["agent"]}
            for eid in targets:
                async with rt.lock:
                    if self.served.get(rt.plot) is not rt or eid not in rt.visible:
                        return
                    trigger = Trigger(eid, "onPresence", {"event": event, "who": who}, actor=actor)
                    res = await self._run_tx(rt, trigger, visitor=who["role"] == "visitor", writer=who["key"])
                self._push_event(rt, eid, res, who["key"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("plot %s: presence handlers failed", rt.plot)
        finally:
            rt.presence_jobs -= 1

    # ---- sessions ---------------------------------------------------------------------------------
    async def _handle_ws(self, request: web.Request) -> web.StreamResponse:
        origin = request.headers.get("Origin")
        if origin is not None and origin not in self.public_origins:
            raise web.HTTPForbidden(text="the plot interface does not accept browser origins")
        if self.registry is None or self._stopping:
            raise web.HTTPServiceUnavailable(text="not serving yet")
        ip = request.remote or ""
        if (
            self._pending >= MAX_PENDING
            or self._pending_ip[ip] >= MAX_PENDING_PER_IP
            or len(self._sessions) >= self.max_sessions + self.max_reserved
        ):
            raise web.HTTPServiceUnavailable(text="too many connections")
        ws = web.WebSocketResponse(max_msg_size=protocol.MAX_FRAME, heartbeat=30)
        s = Session(ws, ip)
        self._pending += 1
        self._pending_ip[ip] += 1
        try:
            await ws.prepare(request)
            async with asyncio.timeout(AUTH_DEADLINE_S):
                ok = await self._authenticate(s)
        except Exception:  # a timeout, a connection gone, garbage: no session
            ok = False
        finally:
            self._pending -= 1
            self._pending_ip[ip] -= 1
            if not self._pending_ip[ip]:
                del self._pending_ip[ip]
        if not ok:
            self._forget(s)
            with contextlib.suppress(Exception):
                await ws.close()
            return ws
        writer = asyncio.create_task(self._write_loop(s))
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._on_frame(s, msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    s.send({"t": "err", "rid": None, "code": "bad_request", "error": "text frames only"})
                if s.closing:
                    break
        finally:
            self._forget(s)
            s.closing = True
            for t in list(s.tasks):
                t.cancel()
            self._buffered -= s.buffered
            s.uploads.clear()
            self._disconnected(s)
            writer.cancel()
            with contextlib.suppress(Exception):
                await ws.close()
        return ws

    async def _authenticate(self, s: Session) -> bool:
        """hello -> auth -> welcome | refused (design 6.1). Registers the session on success."""
        nonce = b64(secrets.token_bytes(32))
        hello = {"t": "hello", "v": protocol.PROTOCOL_VERSION, "server": protocol.SERVER_NAME, "nonce": nonce,
                 "world": self.world, "endpoint": self.endpoint}  # fmt: skip
        await s.ws.send_str(json.dumps(hello))
        msg = await s.ws.receive()
        if msg.type != aiohttp.WSMsgType.TEXT:
            return False
        try:
            auth = json.loads(msg.data)
        except (ValueError, RecursionError):
            auth = None
        refusal = self._admit(s, auth, nonce)
        if refusal is not None:
            await s.ws.send_str(json.dumps({"t": "refused", "code": refusal[0], "error": refusal[1]}))
            return False
        await s.ws.send_str(json.dumps({"t": "welcome", "plots": [list(p) for p in self.open_plots()]}))
        return True

    def _admit(self, s: Session, auth: Any, nonce: str) -> tuple[str, str] | None:
        """Check an auth message; registers the session (no await between the capacity check and that)."""
        if not isinstance(auth, dict) or auth.get("t") != "auth":
            return "bad_auth", "expected auth"
        key, avatar, cert = auth.get("key"), auth.get("avatar"), auth.get("cert")
        name = protocol.clean_name(auth.get("name"))
        if not records.valid_key(key) or name is None or not protocol.valid_avatar(avatar):
            return "bad_auth", "key, name (1..40 printable characters) or avatar is malformed"
        if auth.get("world", self.world) != self.world:
            return "wrong_world", f"this plot server belongs to world {self.world}"
        endpoint = auth.get("endpoint")
        if endpoint not in self.endpoints:
            return "bad_auth", "the session is not signed for this server's endpoint"
        if not protocol.check_session(key, nonce, endpoint, self.world, auth.get("sig")):
            return "bad_auth", "the session signature does not verify"
        if cert is not None and not protocol.check_cert(cert, key, self.clock.now()):
            return "bad_auth", "the agent certificate does not verify"
        block = self._key_block(key, cert)
        if block is not None:
            return block, f"this key is {block}"
        reserved = self._reserved(key, cert)
        if reserved:
            if sum(1 for x in self._sessions if x.reserved) >= self.max_reserved:
                return "capacity", "too many sessions"
        else:
            ordinary = [x for x in self._sessions if not x.reserved]
            if len(ordinary) >= self.max_sessions or sum(1 for x in ordinary if x.ip == s.ip) >= self.max_per_ip:
                return "capacity", "too many sessions"
        s.key, s.name, s.avatar, s.cert, s.reserved = key, name, avatar, cert, reserved
        self._sessions.add(s)
        self._by_key.setdefault(key, set()).add(s)
        return None

    async def _write_loop(self, s: Session) -> None:
        try:
            while True:
                if s.closing:
                    break
                if s.outbox:
                    await s.ws.send_str(s.pop())
                else:
                    s.wake.clear()
                    await s.wake.wait()
        except (ConnectionError, RuntimeError, aiohttp.ClientError):
            s.closing = True
        if not s.ws.closed:
            with contextlib.suppress(Exception):
                await s.ws.close()

    def _take_token(self, s: Session, cls: str) -> bool:
        rate, burst = self.rates[cls]
        now = self.clock.now()
        tokens, stamp = s.buckets.get(cls, (burst, now))
        tokens = min(burst, tokens + max(0.0, now - stamp) * rate)
        if tokens < 1:
            s.buckets[cls] = (tokens, now)
            return False
        s.buckets[cls] = (tokens - 1, now)
        return True

    def _on_frame(self, s: Session, text: str) -> None:
        try:
            msg = json.loads(text)
        except (ValueError, RecursionError):
            msg = None
        rid = msg.get("rid") if isinstance(msg, dict) else None
        if not isinstance(rid, str) or not 0 < len(rid) <= protocol.MAX_RID:
            s.send({"t": "err", "rid": None, "code": "bad_request", "error": "requests carry a rid (<= 32 chars)"})
            return
        t = msg.get("t")
        handler = self._handlers.get(t) if isinstance(t, str) else None
        if handler is None:
            s.send({"t": "err", "rid": rid, "code": "bad_request", "error": "unknown request"})
            return
        if s.inflight >= MAX_INFLIGHT or not self._take_token(s, REQUEST_CLASS[t]):
            s.send({"t": "err", "rid": rid, "code": "rate_limited", "error": "too many requests"})
            return
        s.inflight += 1
        task = asyncio.create_task(self._serve(s, rid, handler, msg))
        s.tasks.add(task)
        task.add_done_callback(s.tasks.discard)

    async def _serve(self, s: Session, rid: str, handler: Callable, msg: dict[str, Any]) -> None:
        try:
            reply = await handler(s, msg)
        except ServeError as e:
            s.send({"t": "err", "rid": rid, "code": e.code, "error": e.message})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("plot request %s failed", msg.get("t"))
            s.send({"t": "err", "rid": rid, "code": "internal", "error": "the request failed"})
        else:
            s.send({"t": "ok", "rid": rid, **reply})
        finally:
            s.inflight -= 1

    def _disconnected(self, s: Session) -> None:
        for rt in list(self.served.values()):
            if rt.owners.get(s.key) is s:
                self._remove_presence(rt, s.key, "disconnected")

    # ---- presences --------------------------------------------------------------------------------
    def _take_out(self, rt: PlotRuntime, key: str) -> Presence | None:
        p = rt.presences.pop(key, None)
        rt.owners.pop(key, None)
        if self._where.get(key) == rt.plot:
            del self._where[key]
        return p

    def _remove_presence(self, rt: PlotRuntime, key: str, reason: str, action: dict | None = None) -> None:
        p = self._take_out(rt, key)
        if p is None:
            return
        msg: dict[str, Any] = {"t": "left", "plot": list(rt.plot), "key": key, "action": action}
        if action is None:
            msg["reason"] = reason
        self._push(rt, msg)
        self._presence_event(rt, p, "leave", p.area)

    # ---- request helpers --------------------------------------------------------------------------
    @staticmethod
    def _plot_arg(msg: dict[str, Any], name: str = "plot") -> Plot:
        if not is_plot(msg.get(name)):
            raise ServeError("bad_request", f"{name} must be [i, j]")
        return as_plot(msg[name])

    def _open(self, plot: Plot) -> PlotRuntime:
        rt = self.served.get(plot)
        if rt is None:
            raise ServeError("not_served", f"plot {plot_key(plot)} is not served here")
        if rt.closed is not None:
            raise ServeError(rt.closed, f"plot {plot_key(plot)} is {rt.closed}")
        return rt

    @staticmethod
    def _present(rt: PlotRuntime, s: Session) -> Presence:
        p = rt.presences.get(s.key)
        if p is None:
            raise ServeError("not_present", f"you are not in plot {plot_key(rt.plot)}")
        return p

    def _signed(self, s: Session, action: Any, types: Iterable[str]) -> PlotRuntime:
        """Check a signed action before acting on it [X-20]; the plot it is for."""
        code = protocol.check_action(action)
        if code is not None:
            raise ServeError(code, protocol.action_problem(action) or code)
        if action["type"] not in types:
            raise ServeError("bad_action", f"expected an action of type {' or '.join(types)}")
        if action["key"] != s.key:
            raise ServeError("bad_action", "the action is not signed by this session's key")
        rt = self._open(as_plot(action["plot"]))
        now = self.clock.now()
        if not protocol.fresh(action, now):
            raise ServeError("bad_action", f"the action's ts is more than {protocol.TS_WINDOW_S} s from now")
        block = self._key_block(s.key, s.cert)
        if block is not None:
            raise ServeError(block, f"this key is {block}")
        nonces = self._reserved_nonces if s.reserved else self._nonces
        if not nonces.check(action["key"], action["nonce"], action["ts"], now):
            raise ServeError("replayed", "this action was seen before")
        return rt

    def _floor_at(self, rt: PlotRuntime, x: float, z: float) -> tuple[str, float] | None:
        for f in rt.info["floors"]:
            if point_in_polygon(x, z, f["polygon"]):
                return f["area"], f["y"]
        return None

    @staticmethod
    def _reachable(zones: dict[str, dict[str, Any]], start: str | None, goal: str) -> bool:
        if start is None or start not in zones:
            return False
        seen, queue = {start}, deque([start])
        while queue:
            z = queue.popleft()
            if z == goal:
                return True
            for nxt in zones[z]["links"]:
                if nxt not in seen and nxt in zones:
                    seen.add(nxt)
                    queue.append(nxt)
        return False

    async def _take_floor(self, rt: PlotRuntime, area: str | None, length_ms: int) -> tuple[float, float]:
        """One performer at a time per (plot, area) [X-21]: wait for the floor, reserving it for the line; a queue
        longer than MAX_FLOOR_WAIT_S is refused. A cancelled wait gives its time back. -> the reservation."""
        now = self.clock.now()
        start = max(now, rt.floors.get(area, 0.0))
        if start - now > MAX_FLOOR_WAIT_S:
            raise ServeError("floor_busy", f"others are still talking or playing for {start - now:.0f} s")
        end = start + length_ms / 1000 + FLOOR_GAP_S
        rt.floors[area] = end
        if start > now:
            try:
                await self.clock.sleep(start - now)
            except asyncio.CancelledError:
                self._give_back(rt, area, start, end)
                raise
        return start, end

    @staticmethod
    def _give_back(rt: PlotRuntime, area: str | None, start: float, end: float) -> None:
        if rt.floors.get(area) == end:  # nobody queued after it
            rt.floors[area] = start

    def _still_there(self, s: Session, rt: PlotRuntime, p: Presence, area: str | None) -> None:
        """After waiting for the floor: the performer must still be in the plot, in the same area, and allowed to act
        (a ban, a suspension or a closed plot meanwhile drops the line)."""
        if (
            s.closing
            or self.served.get(rt.plot) is not rt
            or rt.closed is not None
            or rt.presences.get(s.key) is not p
            or p.area != area
        ):
            raise ServeError("not_present", "you left (or were removed) while waiting for the floor")
        block = self._key_block(s.key, s.cert)
        if block is not None:
            raise ServeError(block, f"this key is {block}")

    def _close_enough(self, s: Session, p: Presence, el: dict[str, Any]) -> bool:
        """Agents stand on the element's zone (or within reach of an element without one); people within reach."""
        if p.window or p.pos is None:
            return False
        if self._agent_of(s.key, s.cert) is not None and "zone" in el:
            return p.zone == el["zone"]
        return _dist_xz(p.pos, el["pos"]) <= REACH_M

    def _room(self, s: Session) -> None:
        """A session that does not read what it is sent (or a server holding too much unread data) gets no more
        snapshots on request: each one is a copy of its own, and they would pile up without end."""
        if s.queued > MAX_BACKLOG or sum(x.private for x in self._sessions) > MAX_TOTAL_BACKLOG:
            raise ServeError("rate_limited", "read what you were sent first")

    # ---- requests ---------------------------------------------------------------------------------
    async def _rq_subscribe(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        plots = msg.get("plots")
        if not isinstance(plots, list) or not 0 < len(plots) <= MAX_SUBSCRIBE or not all(map(is_plot, plots)):
            raise ServeError("bad_request", f"plots must be 1..{MAX_SUBSCRIBE} plots [i, j]")
        ok = sorted({as_plot(p) for p in plots if as_plot(p) in self.served and self.served[as_plot(p)].closed is None})
        if any(plot not in s.subs for plot in ok):
            self._room(s)
        for plot in ok:
            if plot not in s.subs:
                s.subs.add(plot)
                s.send(self._snapshot_msg(self.served[plot]))
        return {"plots": [list(p) for p in ok]}

    async def _rq_unsubscribe(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        plots = msg.get("plots")
        if not isinstance(plots, list) or len(plots) > MAX_UNSUBSCRIBE or not all(map(is_plot, plots)):
            raise ServeError("bad_request", f"plots must be a list of at most {MAX_UNSUBSCRIBE} plots [i, j]")
        for p in map(as_plot, plots):
            rt = self.served.get(p)
            if rt is None or rt.owners.get(s.key) is not s:  # the plot one is present in stays subscribed
                s.subs.discard(p)
        return {}

    async def _rq_get(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        plot = self._plot_arg(msg)
        rt = self.served.get(plot)
        if rt is None:
            raise ServeError("not_served", f"plot {plot_key(plot)} is not served here")
        if rt.closed is not None:
            if s.key != self.prober:
                raise ServeError(rt.closed, f"plot {plot_key(plot)} is {rt.closed}")
            return {"snapshot": rt.snapshot, "presences": []}  # a suspension never makes a plot lapse
        self._room(s)
        return {"snapshot": rt.snapshot, "presences": self._presences(rt)}

    async def _rq_enter(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        action = msg.get("action")
        rt = self._signed(s, action, ("enter",))
        key = s.key
        if key in rt.bans:
            raise ServeError("banned", "the holder does not admit you here")
        if rt.plot not in s.subs:
            self._room(s)
        role = self._role(rt, key, s.cert)
        window, at = bool(action.get("window", False)), action.get("at")
        if window and not self._may_window(rt, key):
            raise ServeError("not_permitted", "only the holder (or its operator) opens a window on a plot")
        exempt = role in ("holder", "agent") or key == self.prober
        if not exempt and key not in rt.presences:
            others = sum(1 for k in rt.presences if self._role(rt, k) not in ("holder", "agent") and k != self.prober)
            if others >= self.max_presences:
                raise ServeError("capacity", "the plot is full")
        if window:
            zone = None
        elif at is not None:
            zone = rt.zones.get(at)
            if zone is None:
                raise ServeError("unknown_zone", f"there is no zone {at!r} here")
            if role == "visitor" and "gate" not in zone and at != rt.info.get("spawn"):
                raise ServeError("not_permitted", "visitors come in at a gate or the spawn")
        else:
            zone = rt.zones.get(rt.info.get("spawn", "")) or rt.info["zones"][0]
        p = Presence(key=key, name=s.name, avatar=s.avatar, cert=s.cert, window=window)
        if zone is not None:
            p.zone, p.pos, p.area = zone["id"], list(zone["pos"]), zone["area"]
        # one presence per server [X-18]: entering another plot of the estate leaves the old one at once, after
        # the entry, as a move between servers goes (watchers hear `joined` first, then the old plot's `left`) [X-19]
        old_plot = self._where.get(key)
        moved_from = self.served.get(old_plot) if old_plot is not None and old_plot != rt.plot else None
        old = rt.presences.get(key)
        if old is not None:
            p.expression, p.status = old.expression, old.status
        rt.presences[key] = p
        rt.owners[key] = s
        self._where[key] = rt.plot
        if rt.plot not in s.subs:
            s.subs.add(rt.plot)
            s.send(self._snapshot_msg(rt))
        self._push(rt, {"t": "joined", "plot": list(rt.plot), "presence": p.view(), "action": action})
        if moved_from is not None:
            self._remove_presence(moved_from, key, "moved")
        if old is None or old.area != p.area:
            if old is not None:
                self._presence_event(rt, old, "leave", old.area)
            self._presence_event(rt, p, "enter", p.area)
        return {"presence": p.view()}

    async def _rq_leave(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        action = msg.get("action")
        rt = self._signed(s, action, ("leave",))
        self._present(rt, s)
        self._remove_presence(rt, s.key, "left", action)
        return {}

    async def _rq_move(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        rt = self._open(self._plot_arg(msg))
        p = self._present(rt, s)
        if p.window:
            raise ServeError("not_permitted", "a window has no place to move")
        agent = self._agent_of(s.key, s.cert) is not None
        if msg.get("zone") is not None:
            zid = msg["zone"]
            zone = rt.zones.get(zid) if isinstance(zid, str) else None
            if zone is None:
                raise ServeError("unknown_zone", f"there is no zone {zid!r} here")
            if agent and zid != p.zone and not self._reachable(rt.zones, p.zone, zid):
                raise ServeError("unreachable_zone", f"{zid} cannot be reached from {p.zone} along the paths")
            new_zone, pos, area = zid, list(zone["pos"]), zone["area"]
        elif msg.get("pos") is not None:
            pos = msg["pos"]
            if agent:
                raise ServeError("not_permitted", "agents move from zone to zone")
            if not _vec(pos, 3):
                raise ServeError("bad_request", "pos must be [x, y, z]")
            found = self._floor_at(rt, pos[0], pos[2]) if in_column(pos[0], pos[2]) else None
            if found is None:
                raise ServeError("not_on_floor", "that position is not on a floor of this plot [X-15]")
            new_zone, area = None, found[0]
            pos = canon.normalize([pos[0], found[1], pos[2]])
        else:
            raise ServeError("bad_request", "move needs a zone or a pos")
        old_area = p.area
        p.zone, p.pos, p.area = new_zone, pos, area
        self._push(rt, {"t": "moved", "plot": list(rt.plot), "key": s.key, "zone": new_zone, "pos": pos, "area": area})
        if old_area != area:
            self._presence_event(rt, p, "leave", old_area)
            self._presence_event(rt, p, "enter", area)
        return {"zone": new_zone, "pos": pos, "area": area}

    async def _rq_look(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        rt = self._open(self._plot_arg(msg))
        p = self._present(rt, s)
        target = msg.get("target")
        if target is not None and not (protocol.valid_id(target) or records.valid_key(target)):
            raise ServeError("bad_request", "target must be an id, a key or null")
        p.look = target
        self._push(rt, {"t": "looked", "plot": list(rt.plot), "key": s.key, "target": target})
        return {}

    async def _rq_emote(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        rt = self._open(self._plot_arg(msg))
        p = self._present(rt, s)
        expression, gesture = msg.get("expression"), msg.get("gesture")
        if expression is not None and expression not in protocol.EXPRESSIONS:
            raise ServeError("bad_request", f"expression must be one of {', '.join(protocol.EXPRESSIONS)}")
        if gesture is not None and gesture not in protocol.GESTURES:
            raise ServeError("bad_request", f"gesture must be one of {', '.join(protocol.GESTURES)}")
        if expression is None and gesture is None:
            raise ServeError("bad_request", "emote needs an expression or a gesture")
        if expression is not None:
            p.expression = expression
        self._push(rt, {"t": "emoted", "plot": list(rt.plot), "key": s.key, "expression": expression,
                        "gesture": gesture})  # fmt: skip
        return {}

    async def _rq_status(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        rt = self._open(self._plot_arg(msg))
        p = self._present(rt, s)
        status = msg.get("status")
        if status not in protocol.STATUSES:
            raise ServeError("bad_request", f"status must be one of {', '.join(protocol.STATUSES)}")
        p.status = status
        self._push(rt, {"t": "status", "plot": list(rt.plot), "key": s.key, "status": status})
        return {}

    async def _rq_cut(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        """Barge-in [V-6]: the operator of an agent talks over the agent's last line in a plot. If that line's floor
        (plus BARGE_IN_SLACK_S: the operator's viewer plays behind the server) still holds the present, the rest of
        it is given back unless someone queued behind it, and the agent's lines still waiting for the floor in this
        plot are not said. -> {cut: bool}"""
        rt = self._open(self._plot_arg(msg))
        key = msg.get("key")
        if not records.valid_key(key):
            raise ServeError("bad_request", "key must be a public key")
        if self._agent_of(key, self._cert_of(key)) != s.key:
            raise ServeError("not_permitted", "only the operator of an agent cuts its lines")
        now = self.clock.now()
        line = rt.lines.get(key)
        if line is None or not line[1] <= now < line[2] + BARGE_IN_SLACK_S:
            return {"cut": False}
        area, _, end = line
        del rt.lines[key]
        if rt.floors.get(area) == end:  # nobody queued behind it (a queued line keeps its turn)
            rt.floors[area] = min(now, end)
        rt.cut_at = {k: t for k, t in rt.cut_at.items() if now - t <= MAX_FLOOR_WAIT_S}  # (nothing waits longer)
        rt.cut_at[key] = now
        return {"cut": True}

    async def _rq_act(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        action = msg.get("action")
        rt = self._signed(s, action, ("say", "use", "play", "build"))
        return await getattr(self, f"_act_{action['type']}")(s, rt, action, msg.get("extra"))

    async def _act_say(self, s: Session, rt: PlotRuntime, action: dict[str, Any], extra: Any) -> dict[str, Any]:
        p = self._present(rt, s)
        long = action["duration_ms"] > protocol.MAX_VISITOR_LINE_MS
        if long and not self._holder_side(rt, s) and self._role(rt, s.key, s.cert) == "visitor":
            # one visitor cannot keep an area quiet for minutes with one long line (the holder's side may)
            raise ServeError("bad_action", f"a visitor's line holds the floor for at most "
                             f"{protocol.MAX_VISITOR_LINE_MS // 1000} s: duration_ms must be at most "
                             f"{protocol.MAX_VISITOR_LINE_MS}")  # fmt: skip
        asked = self.clock.now()
        out: dict[str, Any] = {}
        if isinstance(extra, dict):
            audio = extra.get("audio")
            if isinstance(audio, str) and 0 < len(audio) <= MAX_EXTRA_AUDIO:
                out["audio"] = audio
            # only the owner's side speaks by voice here: the holder, or the operator of an agent holder (the keys
            # that may open a window, design 17.2), so the owner's voice on a plot of its mind is marked as well
            if extra.get("via") == "voice" and self._may_window(rt, s.key):
                out["via"] = "voice"
        area = p.area
        if not p.window:  # a window is heard plot-wide, at once [W-2][W-6]
            start, end = await self._take_floor(rt, area, action["duration_ms"])
            try:
                self._still_there(s, rt, p, area)
                if rt.cut_at.get(s.key, asked) > asked:  # its operator cut it off while the line waited [V-6]
                    raise ServeError("speech_cut", "not said: you were cut off while this line waited for its turn")
            except ServeError:
                self._give_back(rt, area, start, end)
                raise
        msg = {"t": "said", "plot": list(rt.plot), "key": s.key, "area": None if p.window else area,
               "action": action}  # fmt: skip
        if out:
            msg["extra"] = out
        self._push_hearers(rt, msg)
        if not p.window:  # only a line that went out can be cut
            now = self.clock.now()
            rt.lines = {k: v for k, v in rt.lines.items() if v[2] + BARGE_IN_SLACK_S > now}
            rt.lines[s.key] = (area, start, end)
        heard = sorted(
            k for k, q in rt.presences.items() if k != s.key and not q.window and (p.window or q.area == p.area)
        )
        return {"heard_by": heard}

    async def _act_use(self, s: Session, rt: PlotRuntime, action: dict[str, Any], extra: Any) -> dict[str, Any]:
        self._use_checks(s, rt, action)  # answer at once when it cannot work
        async with rt.lock:  # and check again on what the transaction runs on: a build may have come first
            el, use, role = self._use_checks(s, rt, action)
            actor = {"key": s.key, "name": s.name, "agent": self._agent_of(s.key, s.cert) is not None}
            trigger = Trigger(el["id"], "onUse", {"use": use["id"], "args": action["args"]}, actor=actor)
            res = await self._run_tx(rt, trigger, visitor=role == "visitor", writer=s.key)
        if not res.ok:
            code = "script_disabled" if res.error_kind == "disabled" else "script_error"
            raise ServeError(code, res.error or code)
        events = self._events(rt, res)
        self._push(rt, {
            "t": "used",
            "plot": list(rt.plot),
            "key": s.key,
            "area": el["area"],
            "element": el["id"],
            "action": action,
            "states": res.states,
            "writers": {e: s.key for e in res.states},
            "events": events,
            "chain": res.chain,
        })  # fmt: skip
        return {"events": events, "states": res.states, "chain": res.chain}

    def _use_checks(self, s: Session, rt: PlotRuntime, action: dict[str, Any]) -> tuple[dict, dict, str]:
        """Whether this use may run now [X-26]: -> (element, use, role of the user)."""
        if self.served.get(rt.plot) is not rt or rt.closed is not None:
            raise ServeError(rt.closed or "not_served", f"plot {plot_key(rt.plot)} is not open here")
        p = self._present(rt, s)
        if p.window:
            raise ServeError("not_permitted", "a window cannot use things")
        el = rt.element(action["element"])
        kind = rt.kinds(el["kind"]) if el else None
        if el is None or kind is None:
            raise ServeError("unknown_element", f"there is no {action['element']!r} here")
        use = vocab.use_of(kind, action["use"])
        if use is None:
            uses = ", ".join(u["id"] for u in kind.get("uses", [])) or "nothing"
            raise ServeError("unknown_use", f"{el['id']} can be used to: {uses}")
        errors = schema_check.validate(use["args"], action["args"])
        if errors:
            raise ServeError("bad_args", "; ".join(errors[:3]))
        role = self._role(rt, s.key, s.cert)
        if use.get("who", "anyone") == "members" and role == "visitor":
            raise ServeError("not_permitted", f"only the holder's people may {use['id']} the {el['id']}")
        if not self._close_enough(s, p, el):
            raise ServeError("too_far", f"go to {el.get('zone') or el['id']} first")
        block = self._key_block(s.key, s.cert)
        if block is not None:
            raise ServeError(block, f"this key is {block}")
        return el, use, role

    async def _act_play(self, s: Session, rt: PlotRuntime, action: dict[str, Any], extra: Any) -> dict[str, Any]:
        p = self._present(rt, s)
        if p.window:
            raise ServeError("not_permitted", "a window cannot play")
        el = rt.element(action["element"])
        kind = rt.kinds(el["kind"]) if el else None
        if el is None or kind is None:
            raise ServeError("unknown_element", f"there is no {action['element']!r} here")
        instrument = kind.get("instrument")
        if not instrument:
            raise ServeError("bad_args", f"{el['id']} is not an instrument")
        if not self._close_enough(s, p, el):
            raise ServeError("too_far", f"go to {el.get('zone') or el['id']} first")
        try:
            notes, length = music.parse(action["notes"], action["bpm"])
        except music.NotationError as e:
            raise ServeError("bad_args", str(e)) from e
        area = p.area
        start, end = await self._take_floor(rt, el["area"], length)
        try:
            self._still_there(s, rt, p, area)
            if rt.element(el["id"]) is None:
                raise ServeError("unknown_element", f"{el['id']} is gone")
        except ServeError:
            self._give_back(rt, el["area"], start, end)
            raise
        self._push_hearers(rt, {
            "t": "played",
            "plot": list(rt.plot),
            "key": s.key,
            "area": el["area"],
            "element": el["id"],
            "instrument": instrument,
            "action": action,
            "notes": [n.to_json() for n in notes],
            "duration_ms": length,
        })  # fmt: skip
        return {"duration_ms": length}

    def _builder(self, s: Session, rt: PlotRuntime) -> str:
        """The role a build is judged by [X-28]; asked again once the plot's lock is held (the plot may have changed
        hands, a grant been revoked or the key been suspended while the build waited)."""
        if self.served.get(rt.plot) is not rt or rt.closed is not None:
            raise ServeError(rt.closed or "not_served", f"plot {plot_key(rt.plot)} is not open here")
        block = self._key_block(s.key, s.cert)
        if block is not None:
            raise ServeError(block, f"this key is {block}")
        role = self._role(rt, s.key, s.cert)
        if role == "visitor":
            raise ServeError("not_permitted", "only the holder, its agents and grantees build here")
        return role

    async def _act_build(self, s: Session, rt: PlotRuntime, action: dict[str, Any], extra: Any) -> dict[str, Any]:
        self._builder(s, rt)
        async with rt.lock:
            b = _Build(self, rt, s.key, self._builder(s, rt))
            for i, op in enumerate(action["ops"]):
                try:
                    b.apply(op)
                except ServeError as e:
                    raise ServeError(e.code, f"op {i} ({op.get('op')}): {e.message}") from e
                except (KeyError, IndexError, TypeError, ValueError, AttributeError, CanonError) as e:
                    raise ServeError("invalid_plot", f"op {i} ({op.get('op')}): malformed ({e})") from e
            info = b.info
            info["version"] = int(rt.info["version"]) + 1
            try:
                plotinfo.validate(info, self._vocab, self.params)
            except TooLarge as e:
                raise ServeError("too_large", str(e)) from e
            except PlotError as e:
                raise ServeError("invalid_plot", str(e)) from e
            ids = {el["id"] for el in info["elements"]}
            kinds = self._vocab.with_plot(info["kinds"])
            states = {k: v for k, v in rt.states.items() if k in ids and k not in b.reset}
            for el in info["elements"]:
                kind = kinds(el["kind"])
                if el["id"] not in states and kind and kind.get("initial"):
                    states[el["id"]] = copy.deepcopy(kind["initial"])
            try:
                plotinfo.check_states(states, self.params)
            except TooLarge as e:
                raise ServeError("too_large", str(e)) from e
            except PlotError as e:
                raise ServeError("invalid_plot", str(e)) from e
            # commit
            banned = b.bans - rt.bans
            rt.info, rt.states, rt.blank = info, states, False
            rt.writers = {k: v for k, v in rt.writers.items() if k in ids and k not in b.reset}
            rt.timers = {(e, n): at for (e, n), at in rt.timers.items() if e in ids and e not in b.reset}
            rt.bans = b.bans
            for kid in b.redeployed | b.enabled:
                rt.disabled.discard(kid)
                rt.failures.pop(kid, None)
            self._refresh(rt)
            self._dirty(rt, *FILES)
            rt.timer_wake.set()
        await self._publish(rt, push=False)
        self._push(rt, {"t": "built", "plot": list(rt.plot), "key": s.key, "action": action})
        self._push(rt, self._snapshot_msg(rt))
        for key in sorted(banned):
            if key in rt.presences:
                self._remove_presence(rt, key, "banned")
        self._resettle(rt)
        rerun = set(b.placed) | {e for e, el in rt.visible.items() if el["kind"] in b.redeployed | b.enabled}
        self._spawn(self._init_timers(rt, rerun))
        return {"version": info["version"], "elements": b.placed}

    def _resettle(self, rt: PlotRuntime) -> None:
        """After the information changed (a build, a hand-over, seeding) every presence stands somewhere it still
        exists [X-15]: on its zone as the zone now is, at its position if that is still on a floor, or else at the
        spawn (or the first zone). Changes are pushed as `moved`; a presence never stays on a zone that is gone
        (from which it could not move along links)."""
        landing = rt.zones.get(rt.info.get("spawn", "")) or rt.info["zones"][0]
        for key, p in sorted(rt.presences.items()):
            if p.window:
                continue
            zone = rt.zones.get(p.zone) if p.zone is not None else None
            found = self._floor_at(rt, p.pos[0], p.pos[2]) if p.zone is None and p.pos is not None else None
            if zone is not None:
                where = (zone["id"], list(zone["pos"]), zone["area"])
            elif found is not None:
                where = (None, canon.normalize([p.pos[0], found[1], p.pos[2]]), found[0])  # type: ignore[index]
            else:
                where = (landing["id"], list(landing["pos"]), landing["area"])
            if where == (p.zone, p.pos, p.area):
                continue
            old_area = p.area
            p.zone, p.pos, p.area = where
            self._push(rt, {"t": "moved", "plot": list(rt.plot), "key": key, "zone": p.zone, "pos": p.pos,
                            "area": p.area})  # fmt: skip
            if old_area != p.area:
                self._presence_event(rt, p, "leave", old_area)
                self._presence_event(rt, p, "enter", p.area)

    async def _rq_upload(self, s: Session, msg: dict[str, Any]) -> dict[str, Any]:
        rt = self._open(self._plot_arg(msg))
        role = self._role(rt, s.key, s.cert)
        if role == "visitor" or (role == "grantee" and not any(g["to"] == s.key and "build" in g["rights"]
                                                               for g in rt.grants)):  # fmt: skip
            raise ServeError("not_permitted", "only those who may build here upload assets")
        package = msg.get("package")
        if not vocab.valid_hash(package):
            raise ServeError("bad_request", "package must be a manifest hash")
        up = s.uploads.get(package)
        if up is not None and up.plot != rt.plot:  # the same package for another plot: start over
            self._release(s, s.uploads.pop(package))
            up = None
        if up is None:
            if len(s.uploads) >= MAX_UPLOADS:
                raise ServeError("too_large", f"at most {MAX_UPLOADS} unfinished packages per session")
            manifest = msg.get("manifest")
            try:
                assets.check_manifest(manifest, self.params)
            except assets.AssetError as e:
                raise ServeError("bad_asset", str(e)) from e
            if assets.package_id(manifest) != package or not assets.attributed(manifest):
                raise ServeError("bad_asset", "the manifest is not this package's, or not signed by its author")
            self._reserve_upload(rt, s.key, package, manifest)
            up = s.uploads[package] = _Upload(rt.plot, manifest)
        path = msg.get("path")
        entry = assets.find_file(up.manifest, path) if isinstance(path, str) else None
        if entry is None:
            raise ServeError("bad_asset", f"{path!r} is not a file of this package")
        buf = up.buffers.setdefault(path, bytearray())
        if msg.get("offset") != len(buf):
            raise ServeError("bad_request", f"the next chunk of {path} starts at {len(buf)}")
        data = msg.get("data")
        try:
            chunk = base64.b64decode(data, validate=True) if isinstance(data, str) else None
        except (binascii.Error, ValueError):
            chunk = None
        if chunk is None or len(chunk) > UPLOAD_CHUNK:
            raise ServeError("bad_request", f"data must be base64 of at most {UPLOAD_CHUNK} bytes")
        if len(buf) + len(chunk) > entry["size"]:
            raise ServeError("bad_asset", f"{path} is larger than its manifest says")
        if self._buffered + len(chunk) > MAX_UPLOAD_BUFFER or s.buffered + len(chunk) > self.params["asset_file_bytes"]:
            raise ServeError("too_large", "too many unfinished uploads")
        buf += chunk
        s.buffered += len(chunk)
        self._buffered += len(chunk)
        received = len(buf)
        if msg.get("final") is True:
            data_ = bytes(buf)
            del up.buffers[path]
            s.buffered -= len(data_)
            self._buffered -= len(data_)
            try:
                assets.check_entry(entry, data_, self.params)
            except assets.AssetError as e:
                if not up.done:  # nothing of it was stored: it takes no room
                    self._release(s, s.uploads.pop(package))
                    rt.uploaded.get(s.key, {}).pop(package, None)
                raise ServeError("bad_asset", f"{path}: {e}") from e
            target = self._asset_path(package, entry["sha256"])
            if not target.exists():
                _atomic_write(target, data_)
            up.done.add(path)
            if up.done >= {f["path"] for f in up.manifest["files"]}:
                del s.uploads[package]
        return {"received": received}

    def _reserve_upload(self, rt: PlotRuntime, key: str, package: str, manifest: dict[str, Any]) -> None:
        """Room for a package in a plot: the packages the plot lists, and those this uploader stored for it that are
        not (yet) listed (files on disk all the same), together within `asset_plot_bytes` ([X-30])."""
        listed = {assets.package_id(m): m for m in rt.info["assets"]}
        mine = rt.uploaded.setdefault(key, {})
        for pid in [pid for pid in mine if pid in listed]:
            del mine[pid]
        if package not in listed and package not in mine and len(mine) >= MAX_PENDING_PACKAGES:
            raise ServeError("too_large", f"at most {MAX_PENDING_PACKAGES} packages uploaded and not added")
        held = [m for pid, m in (listed | mine).items() if pid != package]
        if assets.total_bytes([*held, manifest]) > self.params["asset_plot_bytes"]:
            raise ServeError("too_large", f"assets of a plot are at most {self.params['asset_plot_bytes']} bytes")
        if package not in listed:
            mine[package] = manifest

    def _release(self, s: Session, up: _Upload) -> None:
        held = sum(len(b) for b in up.buffers.values())
        s.buffered -= held
        self._buffered -= held

    def _asset_path(self, package: str, sha256: str) -> Path:
        return self.root / "assets" / package / sha256

    async def _handle_asset(self, request: web.Request) -> web.StreamResponse:
        """GET /xirang/assets/<package>/<path>: a file of a package some open plot here uses (not denylisted)."""
        package, path = request.match_info["package"], request.match_info["path"]
        if not vocab.valid_hash(package) or not assets.valid_path(path):
            raise web.HTTPNotFound()
        for rt in self.served.values():
            manifest = rt.packages.get(package) if rt.closed is None else None
            entry = assets.find_file(manifest, path) if manifest else None
            if entry is None:
                continue
            try:
                data = self._asset_path(package, entry["sha256"]).read_bytes()
            except OSError:
                continue
            return web.Response(
                body=data,
                content_type=entry["type"],
                headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
            )
        raise web.HTTPNotFound()


class _Build:
    """The operations of one build action applied to a copy of the information, with the permission rules of
    [X-28] (design 6.4). The server validates the result as a whole and commits it, or nothing."""

    def __init__(self, server: PlotServer, rt: PlotRuntime, key: str, role: str) -> None:
        self.server = server
        self.rt = rt
        self.key = key
        self.role = role  # holder | agent | grantee
        self.info = copy.deepcopy(rt.info)
        self.bans = set(rt.bans)
        self.placed: list[str] = []
        self.reset: set[str] = set()  # elements whose state starts over (new, or of another kind now)
        self.redeployed: set[str] = set()
        self.enabled: set[str] = set()
        self.by_id = {e["id"]: e for e in self.info["elements"]}  # kept in step with info["elements"]
        self._n = 0  # e<n> ids are tried from here on
        self._resolver: KindResolver | None = None  # of info["kinds"]; reset by a kind op

    # -- helpers
    @property
    def member(self) -> bool:
        return self.role in ("holder", "agent")

    def _deny(self, why: str) -> None:
        raise ServeError("not_permitted", why)

    def _need(self, ok: Any, why: str, code: str = "invalid_plot") -> None:
        if not ok:
            raise ServeError(code, why)

    def _granted(self, points: Iterable[Sequence[float]], right: str = "build") -> bool:
        """`plotinfo.granted` on the plot's valid grants as they stood before this build (verified once, when the
        information last changed: checking every grant's signature for every point would let one grantee build
        stall the server)."""
        if self.member:
            return True
        pts = [(p[0], p[1]) for p in points]
        return any(
            g["to"] == self.key and right in g["rights"] and all(in_rect(x, z, g["region"]) for x, z in pts)
            for g in self.rt.grants
        )

    def _kinds(self) -> KindResolver:
        if self._resolver is None:
            self._resolver = self.server._vocab.with_plot(self.info["kinds"])
        return self._resolver

    def _element(self, eid: Any) -> dict[str, Any]:
        el = self.by_id.get(eid) if isinstance(eid, str) else None
        if el is None:
            raise ServeError("unknown_element", f"there is no element {eid!r}")
        return el

    def _footprint(self, el: dict[str, Any]) -> list[tuple[float, float]]:
        kind = self._kinds()(el["kind"])
        self._need(kind is not None, f"unknown kind {el.get('kind')!r}")
        try:
            return [*plotinfo.footprint(el, kind), (el["pos"][0], el["pos"][2])]
        except vocab.VocabError as e:
            raise ServeError("invalid_plot", str(e)) from e

    def _own(self, el: dict[str, Any]) -> None:
        """A grantee changes only the elements it placed, inside its region."""
        if self.member:
            return
        if el.get("by") != self.key or not self._granted(self._footprint(el)):
            self._deny(f"{el['id']} is not yours to change (or lies outside your region)")

    def _next_id(self) -> str:
        """The first free e<n> (ids taken earlier in this build stay taken, so the scan never goes back)."""
        self._n += 1
        while f"e{self._n}" in self.by_id:
            self._n += 1
        return f"e{self._n}"

    def _new_element(self, el: Any) -> dict[str, Any]:
        self._need(isinstance(el, dict), "an element is an object")
        extra = set(el) - ELEMENT_FIELDS
        self._need(not extra, f"unexpected element fields {sorted(extra)}")
        out = canon.normalize({k: copy.deepcopy(v) for k, v in el.items() if k != "by"})
        out["by"] = self.key  # who placed it: the grant rules go by it
        if "id" not in out:
            out["id"] = self._next_id()
        self._need(protocol.valid_id(out["id"]), f"bad element id {out['id']!r}")
        self._need(out["id"] not in self.by_id, f"element id {out['id']} is taken")
        for name in ("pos", "yaw", "kind", "params", "area"):
            self._need(name in out, f"an element needs {name}")
        if not self.member and not self._granted(self._footprint(out)):
            self._deny(f"{out['id']} lies outside your region")
        return out

    def _place(self, el: dict[str, Any]) -> None:
        self.info["elements"].append(el)
        self.by_id[el["id"]] = el
        self.placed.append(el["id"])
        self.reset.add(el["id"])

    def _link_back(self, zone_id: str, old: Iterable[str], new: Iterable[str]) -> None:
        """Keep links symmetric: the server adds (and removes) the reverse links of a zone's links."""
        zones = {z["id"]: z for z in self.info["zones"]}
        for other in set(old) - set(new):
            if other in zones and zone_id in zones[other]["links"]:
                zones[other]["links"].remove(zone_id)
        for other in new:
            if other in zones and zone_id not in zones[other]["links"]:
                zones[other]["links"] = sorted([*zones[other]["links"], zone_id])

    def _signed_by(self, item: dict[str, Any]) -> dict[str, Any]:
        """An area or zone as this build writes it: marked `by` the builder unless that is the holder (its labels
        and notes are the builder's words, judged by their trust [X-42])."""
        item.pop("by", None)
        if self.key != self.rt.holder:
            item["by"] = self.key
        return item

    def _zone_ok(self, zone: dict[str, Any]) -> bool:
        return self._granted([(zone["pos"][0], zone["pos"][2])])

    def _floor_ok(self, floor: dict[str, Any]) -> bool:
        return self._granted([(p[0], p[1]) for p in floor["polygon"]])

    # -- operations
    def apply(self, op: dict[str, Any]) -> None:
        name = op["op"]
        if name in HOLDER_ONLY_OPS and self.role != "holder":
            self._deny(f"only the holder may {name}")
        if name != "kind" and not self._granted((), "build"):
            self._deny("this needs the build right")
        getattr(self, f"_op_{name}")(op)

    def _op_place(self, op: dict[str, Any]) -> None:
        self._place(self._new_element(op.get("element")))

    def _op_blueprint(self, op: dict[str, Any]) -> None:
        origin, yaw = op.get("origin"), op.get("yaw", 0)
        self._need(_vec(origin, 3), "origin must be [x, y, z]")
        self._need(vocab.finite(yaw) and -360 <= yaw <= 360, "yaw must be -360..360 degrees")
        ox, oy, oz = origin
        c, sn = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

        def xz(x: float, z: float) -> list[float]:  # turned as geometry.footprint (three.js rotation.y)
            return [ox + x * c + z * sn, oz - x * sn + z * c]

        def xyz(p: Any) -> list[float]:
            self._need(_vec(p, 3), "positions are [x, y, z]")
            x, z = xz(p[0], p[2])
            return [x, oy + p[1], z]

        taken = {
            "area": {a["id"] for a in self.info["areas"]},
            "zone": {z["id"] for z in self.info["zones"]},
        }
        for a in op.get("areas", []):
            self._need(isinstance(a, dict) and a.get("id") not in taken["area"], f"area id {a.get('id')!r} is taken")
            self.info["areas"].append(self._signed_by(copy.deepcopy(a)))
            taken["area"].add(a["id"])
        for f in op.get("floors", []):
            self._need(isinstance(f, dict) and isinstance(f.get("polygon"), list), "a floor is {area, polygon, y}")
            poly = []
            for p in f["polygon"]:
                self._need(_vec(p, 2), "floor points are [x, z]")
                poly.append(xz(p[0], p[1]))
            floor = {**copy.deepcopy(f), "polygon": poly, "y": oy + f.get("y", 0)}
            if not self._floor_ok(floor):
                self._deny("a floor lies outside your region")
            self.info["floors"].append(canon.normalize(floor))
        new_zones = []
        for z in op.get("zones", []):
            self._need(isinstance(z, dict) and z.get("id") not in taken["zone"], f"zone id {z.get('id')!r} is taken")
            zone = copy.deepcopy(z)
            for hint in ("pos", "face", "seat"):
                if hint in zone:
                    zone[hint] = xyz(zone[hint])
            zone = self._signed_by(canon.normalize(zone))
            self._need("pos" in zone, "a zone needs a pos")
            if not self._zone_ok(zone):
                self._deny(f"zone {zone['id']} lies outside your region")
            self.info["zones"].append(zone)
            taken["zone"].add(zone["id"])
            new_zones.append(zone)
        for zone in new_zones:
            self._link_back(zone["id"], (), zone.get("links", []))
        for el in op.get("elements", []):
            self._need(isinstance(el, dict), "an element is an object")
            moved = {**el, "pos": xyz(el.get("pos")), "yaw": self._turn(el.get("yaw", 0), yaw)}
            self._place(self._new_element(moved))

    @staticmethod
    def _turn(a: Any, b: float) -> float:
        if not vocab.finite(a):
            raise ServeError("invalid_plot", "yaw must be a number")
        v = a + b
        if v > 360:
            v -= 360
        if v < -360:
            v += 360
        return v

    def _op_move(self, op: dict[str, Any]) -> None:
        el = self._element(op.get("element"))
        self._own(el)
        self._need(_vec(op.get("pos"), 3), "pos must be [x, y, z]")
        yaw = op.get("yaw", el["yaw"])
        self._need(vocab.finite(yaw) and -360 <= yaw <= 360, "yaw must be -360..360 degrees")
        el["pos"], el["yaw"] = canon.normalize(op["pos"]), canon.normalize(yaw)
        if not self.member and not self._granted(self._footprint(el)):
            self._deny(f"{el['id']} would leave your region")

    def _op_params(self, op: dict[str, Any]) -> None:
        el = self._element(op.get("element"))
        self._own(el)
        d = op.get("definition")
        self._need(isinstance(d, dict) and {"kind", "params", "author", "sig"} <= set(d) <= DEFINITION_FIELDS,
                   "definition is {kind, params, asset?, author, sig}")  # fmt: skip
        if d["kind"] != el["kind"]:
            self.reset.add(el["id"])
        el.pop("asset", None)
        el.update(canon.normalize(copy.deepcopy(d)))
        if not self.member and not self._granted(self._footprint(el)):
            self._deny(f"{el['id']} would leave your region")

    def _op_remove(self, op: dict[str, Any]) -> None:
        el = self._element(op.get("element"))
        self._own(el)
        self.info["elements"].remove(el)
        del self.by_id[el["id"]]
        self.reset.discard(el["id"])
        if el["id"] in self.placed:
            self.placed.remove(el["id"])

    def _op_kind(self, op: dict[str, Any]) -> None:
        kind = op.get("kind")
        try:
            vocab.check_kind(kind, std=False)
        except vocab.VocabError as e:
            raise ServeError("invalid_plot", str(e)) from e
        kind = canon.normalize(kind)
        existing = next((k for k in self.info["kinds"] if k["id"] == kind["id"]), None)
        if not self.member:
            if not self._granted((), "script"):
                self._deny("defining kinds needs the script right")
            if kind["author"] != self.key or (existing is not None and existing.get("author") != self.key):
                self._deny("a grantee deploys only kinds it authored")
        if existing is not None:
            self.info["kinds"][self.info["kinds"].index(existing)] = kind
        else:
            self.info["kinds"].append(kind)
        self._resolver = None
        self.redeployed.add(kind["id"])

    def _op_enable(self, op: dict[str, Any]) -> None:
        kid = op.get("kind")
        self._need(isinstance(kid, str) and vocab.KIND_ID_RE.match(kid), "kind must be a kind id")
        self.enabled.add(kid)

    def _op_area(self, op: dict[str, Any]) -> None:
        if "set" in op:
            a = op["set"]
            self._need(isinstance(a, dict) and isinstance(a.get("id"), str), "an area is {id, label, kind?, note?}")
            existing = next((x for x in self.info["areas"] if x["id"] == a["id"]), None)
            if existing is not None:
                if not self.member:
                    self._deny("grantees add areas but do not change existing ones")
                self.info["areas"][self.info["areas"].index(existing)] = self._signed_by(copy.deepcopy(a))
            else:
                self.info["areas"].append(self._signed_by(copy.deepcopy(a)))
        else:
            if not self.member:
                self._deny("grantees do not remove areas")
            aid = op.get("remove")
            before = len(self.info["areas"])
            self.info["areas"] = [x for x in self.info["areas"] if x["id"] != aid]
            self._need(len(self.info["areas"]) < before, f"there is no area {aid!r}")

    def _op_floor(self, op: dict[str, Any]) -> None:
        if "set" in op:
            f = op["set"]
            self._need(isinstance(f, dict) and isinstance(f.get("polygon"), list), "a floor is {area, polygon, y}")
            self._need(all(_vec(p, 2) for p in f["polygon"]), "floor points are [x, z]")
            if not self._floor_ok(f):
                self._deny("the floor lies outside your region")
            self.info["floors"].append(canon.normalize(copy.deepcopy(f)))
        else:
            i = op.get("remove")
            self._need(isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(self.info["floors"]),
                       "remove takes a floor index")  # fmt: skip
            if not self._floor_ok(self.info["floors"][i]):
                self._deny("the floor lies outside your region")
            del self.info["floors"][i]

    def _op_zone(self, op: dict[str, Any]) -> None:
        zones = self.info["zones"]
        if "set" in op:
            z = op["set"]
            self._need(isinstance(z, dict) and isinstance(z.get("id"), str) and _vec(z.get("pos"), 3),
                       "a zone is {id, area, label, pos, links, ...}")  # fmt: skip
            self._need(isinstance(z.get("links", []), list), "links must be a list of zone ids")
            zone = self._signed_by(canon.normalize(copy.deepcopy(z)))
            existing = next((x for x in zones if x["id"] == zone["id"]), None)
            if not self._zone_ok(zone) or (existing is not None and not self._zone_ok(existing)):
                self._deny(f"zone {zone['id']} lies outside your region")
            old_links = existing.get("links", []) if existing else []
            if existing is not None:
                zones[zones.index(existing)] = zone
            else:
                zones.append(zone)
            self._link_back(zone["id"], old_links, zone.get("links", []))
        else:
            zid = op.get("remove")
            existing = next((x for x in zones if x["id"] == zid), None)
            self._need(existing is not None, f"there is no zone {zid!r}")
            if not self._zone_ok(existing):
                self._deny(f"zone {zid} lies outside your region")
            zones.remove(existing)
            self._link_back(zid, existing.get("links", []), ())

    def _op_asset(self, op: dict[str, Any]) -> None:
        manifest = op.get("manifest")
        try:
            assets.check_manifest(manifest, self.server.params)
        except assets.AssetError as e:
            raise ServeError("bad_asset", str(e)) from e
        if not assets.attributed(manifest):
            raise ServeError("bad_asset", "the manifest is not signed by its author")
        pid = assets.package_id(manifest)
        for f in manifest["files"]:
            path = self.server._asset_path(pid, f["sha256"])
            if not path.is_file() or path.stat().st_size != f["size"]:
                raise ServeError("bad_asset", f"{f['path']} has not been uploaded (upload the package first)")
        if all(assets.package_id(m) != pid for m in self.info["assets"]):
            self.info["assets"].append(canon.normalize(copy.deepcopy(manifest)))

    def _op_unasset(self, op: dict[str, Any]) -> None:
        if not self.member:
            self._deny("only the holder and its agents remove packages")
        pid = op.get("package")
        before = len(self.info["assets"])
        self.info["assets"] = [m for m in self.info["assets"] if assets.package_id(m) != pid]
        self._need(len(self.info["assets"]) < before, f"there is no package {pid!r}")

    def _op_grant(self, op: dict[str, Any]) -> None:
        g = op.get("grant")
        probe = {"holder": self.info["holder"], "plot": self.info["plot"], "grants": [g]}
        self._need(isinstance(g, dict) and plotinfo.valid_grants(probe), "the grant is not the holder's for this plot")
        g = canon.normalize(copy.deepcopy(g))
        if g not in self.info["grants"]:
            self.info["grants"].append(g)

    def _op_revoke(self, op: dict[str, Any]) -> None:
        to = op.get("to")
        self._need(records.valid_key(to), "revoke takes a key")
        self.info["grants"] = [g for g in self.info["grants"] if g.get("to") != to]

    def _op_ban(self, op: dict[str, Any]) -> None:
        key = op.get("key")
        self._need(records.valid_key(key) and key != self.info["holder"], "ban takes a key other than the holder's")
        self.bans.add(key)

    def _op_unban(self, op: dict[str, Any]) -> None:
        key = op.get("key")
        self._need(records.valid_key(key), "unban takes a key")
        self.bans.discard(key)
