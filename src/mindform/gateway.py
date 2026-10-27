"""Gateway: the owner's window into Xirang (design M7 8, 20).

The Gateway took over the viewer half of the M6 studio server: it serves the three.js viewer (web/dist), the
character models, `/voice/config`, the speech audio it synthesized (`/audio/<id>.mp3`) and the viewer protocol v2 on
`/ws` behind the [W-10] guard (access token beyond plain localhost, same origin, allowed host names, forwarded
headers believed only from a loopback peer; the window needs an Origin header, so only browsers open it). Behind
it, it is a network client of Xirang like any mind: a registry replica and one `PlotClient` per plot server,
signing as the owner's viewer ([X-8]); the browser trusts its house and verifies nothing itself.

What it does:

- **The window**: the 3x3 plots around the focus plot. Live plots come from their servers (subscriptions), each
  snapshot verified against the holder in the registry [X-17]; plots that cannot be reached and ruins show the
  registry's stored snapshot, read only; suspended and denylisted plots are not drawn. Information is filtered by the
  steward's denylist before the browser sees it [X-31][X-39], and every element says whether its definition's
  signature verified (`attributed`, [X-27]). Presences of denylisted or suspended keys are left out; at most
  MAX_PRESENCES per plot message.
- **The owner's presence**: while a viewer is connected, the owner is present in the focus plot: as a window
  (`window: true`, no position, heard plot-wide at once) on plots of the owner or of the owner's minds, as an
  ordinary presence standing next to the primary mind elsewhere. It enters the new plot before it leaves the old one
  [X-19]; the last viewer leaving closes it with a signed leave. Minds perceive it through their presence streams.
- **Owner speech**: a signed say in the focus plot, addressed (`to`) to the presences named in it (the house's minds
  first), and to the primary mind when it names none of the house's minds there. Voice utterances go to the
  addressed minds' voice modules as well, and the say is marked `via: voice` where the server keeps the mark (the
  owner's own side), so a mind does not hear it twice.
- **Attention** ([V-5], attention.py): an utterance that names none of the house's minds is for the mind in a
  conversation with the owner, else (push-to-talk) the primary mind, else (hands-free) nobody: then its say names
  no mind of the house and every mind there overhears it. Typed speech engages the minds it is for; a mind's own
  line keeps its conversation going. In hands-free speech a short name counts only where it calls someone.
- **Barge-in** ([V-6]): a viewer that hears the owner start talking over a line (hands-free, with headphones)
  sends `barge_in`. A line of one of the house's minds that is still on the air is cut: every viewer is told
  (`speech_cut`, never before the line's `say`), the mind stops speaking and learns of it with the next owner speech
  that reaches it, and its plot server (`cut`) gives the rest of the floor back and drops the mind's waiting lines.
- **The primary mind** is the first of the house's minds (in house order) in the focus plot, else the house's first
  mind: it answers when nobody is named, gets the owner's glances and the arrival greeting (not at night by the
  house clock, not after a short absence, at most once per absence window [W-9]). When it travels out of the window,
  the window follows it.
- **Speech audio**: only clips the Gateway synthesized itself are passed on as `say.audio`; asset packages are
  proxied from their plot servers at `/assets/<i,j>/<package>/<path>` with their hashes checked.
- **The owner in person** (XR, spec/presence.md, `xr.XRHub`): an immersed viewer's head pose, pointing and gestures
  in the focus plot become the house minds' presence perceptions and steer whom owner speech is for (R-3: a pinch,
  names, facing, then the conversation, then the nearest mind); the body exists only here, and while it does the
  focus stays where it is.

Time comes from the injected clock (rate limits, arrival windows, retries, the plot's time of day); socket
timeouts are real time.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import hmac
import json
import logging
import math
import re
import secrets
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any

import aiohttp
from aiohttp import web

from mindform import music
from mindform.attention import BARGE_IN_SLACK_S, ENGAGEMENT_WINDOW_S, Attention, called
from mindform.clock import Clock
from mindform.identity import fingerprint
from mindform.paths import REPO_ROOT
from mindform.presence import strongest_hint
from mindform.rx import Coalescer
from mindform.speech import TONES, AzureSpeech, mp3_duration_ms, voice_params
from mindform.xirang import plotinfo, protocol, records, vocab
from mindform.xirang.assets import package_id
from mindform.xirang.geometry import Plot, as_plot, is_plot, plot_key
from mindform.xirang.plotclient import PlotClient, PlotError, PlotRefused, PublicResolver
from mindform.xirang.regclient import RegistryClient, RegistryError
from mindform.xirang.sky import daylight_at
from mindform.xirang.vocab import Denied, KindResolver
from mindform.xr import MESSAGES as XR_MESSAGES
from mindform.xr import XRHub

log = logging.getLogger("mindform.gateway")

MAX_VIEWER_TEXT = 2000
MAX_FRAME = 8 * 1024 * 1024  # bytes of one frame to a viewer (design 18.4)
MAX_PRESENCES = 320  # presences in one plot message, and remembered per plot (design 18.4)
MAX_WS_MESSAGE = 2 * 1024 * 1024  # a viewer's message (room for one image)
MAX_BACKLOG = 64 * 1024 * 1024  # unsent bytes to one viewer before it is dropped as too slow
SEND_TIMEOUT_S = 30.0
MAX_AUDIO_FILES = 60
AUDIO_KEEP_S = 600
MIN_GLANCE_INTERVAL_S = 3.0
MIN_WATCH_INTERVAL_S = 3.0  # the client also sends a fresh frame with each thing the owner says
ARRIVAL_ABSENCE_S = 1200.0  # the owner coming back after this long is greeted (at most this often)
LOOPBACK = ("127.0.0.1", "::1", "localhost")
TIME_EVERY_S = 60.0
FOLLOW_EVERY_S = 2.0  # how often the primary mind's whereabouts are checked (besides on its comings and goings)
FETCH_EVERY_S = 2.0  # the focus plot's new snapshot is fetched at most this often after `version` pushes
NEIGHBOUR_FETCH_EVERY_S = 30.0  # and a neighbour's (each one is verified on the house's one event loop)
RETRY_S = (2.0, 60.0)  # backoff of a plot server that could not be reached
READY_TIMEOUT_S = 10.0
PEER_TIMEOUT_S = 5.0  # how long the window waits for another plot server (subscribe, get, leave, unsubscribe)
ASSET_CACHE_BYTES = 64 * 1024 * 1024
ASSET_TIMEOUT_S = 30.0
NAMES_MIN = 2  # a visitor's name shorter than this never addresses anyone (it would match nearly any text)
MAX_UTTERANCE_PARTS = 40  # recognized segments merged into one utterance; more pending ones are dropped
FLOOR_GAP_S = protocol.FLOOR_GAP_S  # the plot server's pause after a line: a floor is the line's length plus this
AUDIO_URL_RE = re.compile(r"^/audio/([A-Za-z0-9_-]{1,64})\.mp3\Z")
PLOT_JSON_RE = re.compile(r"^(-?\d{1,10}),(-?\d{1,10})\.json\Z")
ASSET_ROUTE = r"/assets/{plot:-?\d{1,10},-?\d{1,10}}/{package:[0-9a-f]{64}}/{path:[a-z0-9][a-z0-9_./-]{0,255}}"
EFFECT_RE = re.compile(r"^[a-z0-9_]{1,32}\Z")


def _hostname(host: str) -> str:
    """'Example.org:8770' -> 'example.org', '[::1]:8770' -> '::1'."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _netloc(netloc: str, scheme: str) -> str:
    """Host and port with the scheme's default port left out, for comparing an Origin with a Host."""
    netloc = netloc.strip().lower()
    default = {"https": ":443", "wss": ":443", "http": ":80", "ws": ":80"}.get(scheme.lower(), "")
    return netloc[: -len(default)] if default and netloc.endswith(default) else netloc


def _plot_of(env: Any) -> Plot | None:
    """A mind's current plot as its environment tells it (None when it is nowhere)."""
    p = getattr(env, "plot", None)
    return as_plot(p) if is_plot(p) else None


@dataclass(eq=False)
class _Viewer:
    """One browser connection: frames are queued and written in order by one writer task."""

    ws: web.WebSocketResponse
    frames: deque[str] = field(default_factory=deque)
    queued: int = 0
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    closing: bool = False
    audio: bool = False
    want_focus: Plot | None = None
    focus_task: asyncio.Task | None = None

    def put(self, data: str) -> None:
        if self.closing:
            return
        if self.queued + len(data) > MAX_BACKLOG:
            self.closing = True  # reads slower than the world talks: drop it rather than buffer without end
        else:
            self.frames.append(data)
            self.queued += len(data)
        self.wake.set()


@dataclass(eq=False)
class _View:
    """What the window knows of one plot."""

    plot: Plot
    fact: tuple[str, str | None, str | None, bool]  # the registry's (status, holder, endpoint, hidden)
    source: str | None = None  # "server" (subscribed), "registry" (a stored snapshot, read only), None: not yet
    snap: dict[str, Any] | None = None  # the last verified snapshot (as signed)
    snap_hash: str | None = None
    taken_at: float = -math.inf  # when a snapshot of this plot was last verified (clock seconds)
    info: dict[str, Any] | None = None  # its information, filtered by the denylist
    states: dict[str, Any] = field(default_factory=dict)
    version: int | None = None
    presences: dict[str, dict[str, Any]] = field(default_factory=dict)  # key -> presence as the server tells it
    shown: dict[str, Any] | None = None  # the information as the browser gets it (cached)
    sent: int = -1  # the window epoch its last plot message was sent in
    want: str | None = None  # the hash of the newest snapshot announced (`version`)

    @property
    def status(self) -> str:
        """live | ruin | free | unreachable, as the browser is told."""
        reg, _, _, hidden = self.fact
        if hidden:
            return "unreachable"
        if reg == "live":
            return "live" if self.source == "server" else "unreachable"
        return reg

    @property
    def holder(self) -> str | None:
        return self.fact[1]

    @property
    def endpoint(self) -> str | None:
        return self.fact[2]

    @property
    def hidden(self) -> bool:
        return self.fact[3]


@dataclass(frozen=True)
class _Line:
    """A line of one of the house's minds as the window heard it, with its floor window (clock seconds) [V-6]."""

    agent: str  # the speaker as the browser names it
    mind: str
    key: str
    plot: Plot
    endpoint: str | None
    text: str
    start: float
    until: float  # the end of its floor (the line plus the pause after it)


@dataclass(eq=False)
class _Endpoint:
    url: str
    client: PlotClient | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    retry_at: float = -math.inf
    delay: float = RETRY_S[0]


class Gateway:
    def __init__(
        self,
        *,
        owner: protocol.ScopedSigner,
        owner_key: str,
        owner_name: str,
        registry_url: str,
        world: str,
        home: Sequence[int] = (0, 0),
        clock: Clock,
        host: str = "127.0.0.1",
        port: int = 8770,
        static_dir: Path = REPO_ROOT / "web" / "dist",
        models_dir: Path = REPO_ROOT / "assets" / "models",
        access_token: str | None = None,
        allowed_hosts: tuple[str, ...] = (),
        speech: AzureSpeech | None = None,
        registry: RegistryClient | None = None,
        attention_window_s: float = ENGAGEMENT_WINDOW_S,
    ) -> None:
        """`owner` is the owner's viewer capability (purposes action and session) of `owner_key`. With `registry`
        the Gateway follows that replica (shared, not stopped here); otherwise it runs its own on `registry_url`.
        A conversation of the owner with a mind stays engaged `attention_window_s` [V-5]."""
        if owner.public_key != owner_key or not {"action", "session"} <= owner.purposes:
            raise ValueError("the owner's viewer capability must be of owner_key and sign actions and sessions")
        self.viewer = owner
        self.owner_key = owner_key
        self.owner_name = owner_name
        self.registry_url = registry_url
        self.world = world
        self.home: Plot = as_plot(tuple(home))
        self.clock = clock
        self.host = host
        self.port = port
        self.static_dir = Path(static_dir)
        self.models_dir = Path(models_dir)
        self.access_token = access_token
        self.allowed_hosts = tuple(allowed_hosts)
        self.speech = speech or AzureSpeech()
        self.registry = registry or RegistryClient(registry_url, clock)
        self._own_registry = registry is None
        self.routes: list[web.RouteDef] = []  # extra routes of the house (/modules), behind the same guard
        self.on_user_say: list[Callable[[str], None]] = []  # e.g. echo to a CLI log
        self.voices: dict[str, Any] = {}  # mind -> its voice module (hears the microphone)
        self.eyes: dict[str, Any] = {}  # mind -> its glance module
        self.watchers: dict[str, Any] = {}  # mind -> its watch module
        self.presences: dict[str, Any] = {}  # mind -> its presence module (the owner in person, XR)
        self.order: list[str] = []  # the house's minds in house order (the first is the primary by default)
        self.focus: Plot = self.home
        self.watching = False
        self.transcript: deque[dict[str, Any]] = deque(maxlen=40)  # recent talk, for the `world` message
        self._name = protocol.clean_name(owner_name) or "owner"
        self._minds: dict[str, Any] = {}
        self._viewers: dict[web.WebSocketResponse, _Viewer] = {}
        self._views: dict[Plot, _View] = {}
        self._endpoints: dict[str, _Endpoint] = {}
        self._seen = protocol.Nonces()  # relayed actions already taken, over every session (no replays [X-20])
        self._present: tuple[str, Plot] | None = None  # (endpoint, plot) of the owner's presence
        self._present_window = False
        self._epoch = 0  # increases with every focus change (plot messages are resent per epoch)
        self._lock = asyncio.Lock()  # changes of the window: focus, subscriptions, the owner's presence
        self._kinds: KindResolver = vocab.published_kinds(None, published=False)  # the published vocabulary
        self._vocab_hash: str | None = None
        self._denied = Denied()
        self._denylist_hash: str | None = None
        self._params: dict[str, int] | None = None
        self._local = True
        self._audio: dict[str, tuple[bytes, float]] = {}
        self._ear: Coalescer | None = None
        self.attention = Attention(clock.now, attention_window_s)  # whom an utterance naming nobody is for [V-5]
        self.xr = XRHub(self)  # the owner's body in XR, pointing, gestures, telemetry (spec/presence.md)
        self._lines: dict[str, _Line] = {}  # the browser's id of a mind -> its last line, until it is cut [V-6]
        self._on_air: _Line | None = None  # the last line of the house's minds
        self._last_frame: dict[str, float] = {}
        self._watch_owner: web.WebSocketResponse | None = None
        self._viewers_left_at: float | None = None  # when the last viewer left (None: never connected yet)
        self._last_arrival: float | None = None
        self._time_offset: int | None = None  # the UTC offset of the last plot looked at that has one
        self._following: str | None = None  # the primary mind at the last look, and where it was
        self._following_at: Plot | None = None
        self._fetching: dict[Plot, asyncio.Task] = {}
        self._subscribing: Counter[Plot] = Counter()  # plots with a subscription on the way (outside the lock)
        self._fetched_at: dict[Plot, float] = {}
        self._refresh_due = False
        self._refresher: asyncio.Task | None = None
        self._asset_cache: OrderedDict[str, bytes] = OrderedDict()
        self._asset_bytes = 0
        self._http: aiohttp.ClientSession | None = None
        self._runner: web.AppRunner | None = None
        self._tasks: set[asyncio.Task] = set()
        self._started = False
        self._stopping = False

    # ---- the minds (design 20) ----------------------------------------------------------------------
    def attach_mind(self, name: str, env: Any) -> None:
        """Called by a mind's Xirang environment when it starts."""
        self._minds[name] = env
        self._minds_changed()

    def detach_mind(self, name: str) -> None:
        """Called by a mind's Xirang environment when it stops."""
        self._minds.pop(name, None)
        self._minds_changed()

    def _minds_changed(self) -> None:
        for v in self._views.values():  # names, `mine` and the order of presences are the minds'
            v.shown, v.sent = None, -1
        self._kick()

    @property
    def minds(self) -> Mapping[str, Any]:
        """The attached minds' Xirang environments (read only)."""
        return MappingProxyType(self._minds)

    def _ordered(self) -> list[Any]:
        rank = {n: i for i, n in enumerate(self.order)}
        names = sorted(self._minds, key=lambda n: rank.get(n, len(rank)))  # sorted is stable: attach order next
        return [self._minds[n] for n in names]

    def _mind_by_key(self) -> dict[str, Any]:
        return {k: env for env in self._ordered() if isinstance(k := getattr(env, "key", None), str)}

    def primary(self) -> Any | None:
        """The mind that answers when nobody is named: the first of the house's minds in the focus plot, else the
        house's first mind (design 7.5)."""
        envs = self._ordered()
        return next((e for e in envs if _plot_of(e) == self.focus), envs[0] if envs else None)

    def main_mind(self) -> str | None:
        """The primary mind's name (the environments ask whether owner speech to nobody in particular is theirs)."""
        return getattr(self.primary(), "me", None)

    # ---- the owner ------------------------------------------------------------------------------
    @property
    def viewers(self) -> set[web.WebSocketResponse]:
        return set(self._viewers)

    def owner_present(self) -> bool:
        return bool(self._viewers)

    def audio_on(self) -> bool:
        return any(v.audio for v in self._viewers.values())

    def is_night(self) -> bool:
        return not 7 <= self.clock.local().hour < 23

    def _names(self) -> dict[str, str]:
        """Display names of the keys the house knows: the owner and its minds."""
        out = {self.owner_key: self.owner_name}
        for key, env in self._mind_by_key().items():
            out[key] = str(getattr(env, "display", "") or getattr(env, "me", "") or "")
        return out

    def _shown_name(self, key: str, p: Mapping[str, Any] | None) -> str:
        """The name the browser shows for `key`: the house's own name for the owner and its minds; anyone else's
        claimed name (cleaned), with its fingerprint when it imitates a name of the house (no look-alike owner or
        Sora in the owner's own window), or the fingerprint."""
        names = self._names()
        if names.get(key):
            return names[key]
        fp = fingerprint(key)[:8]
        name = protocol.clean_name((p or {}).get("name"))
        if not name:
            return fp
        house = {self.owner_name, *names.values()}
        for env in self._ordered():
            house |= {str(getattr(env, "me", "") or ""), *map(str, getattr(env, "aliases", ()) or ())}
        if name.casefold() in {n.strip().casefold() for n in house if n}:
            return f"{name} · {fp}"
        return name

    def _blocked(self, key: Any) -> bool:
        """A participant the window does not show or hear: denylisted or suspended [X-39]."""
        if not isinstance(key, str) or key in self._denied.keys:
            return True
        state = self.registry.state
        return state is not None and state.is_suspended_key(key, int(self.clock.now()))

    # ---- lifecycle -----------------------------------------------------------------------------
    async def start(self) -> None:
        if (self.host not in LOOPBACK or self.allowed_hosts) and not self.access_token:
            self.access_token = secrets.token_urlsafe(18)
        if self._own_registry:
            await self.registry.start()
        await self.registry.ready(READY_TIMEOUT_S)
        genesis = self.registry.genesis
        assert genesis is not None
        if genesis.world != self.world:
            raise ValueError(f"the registry serves world {genesis.world}, not {self.world}")
        self._local, self._params = genesis.local, dict(genesis.params)
        self.registry.on_entry.append(self._on_entry)
        connector = None if self._local else aiohttp.TCPConnector(resolver=PublicResolver())
        self._http = aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=ASSET_TIMEOUT_S))
        async with self._lock:
            self._refresh_due = False
            await self._load_docs()
        await self._resolve()
        app = web.Application(middlewares=[self._guard], client_max_size=4 * 1024 * 1024)
        app.on_response_prepare.append(self._not_framed)
        app.router.add_get("/ws", self._handle_ws)
        app.router.add_get("/models/index.json", self._model_index)
        app.router.add_get("/voice/config", self._voice_config)
        app.router.add_get("/audio/{name}", self._audio_file)
        app.router.add_get("/models/{name}", self._model)
        app.router.add_get("/world/plot/{name}", self._plot_json)
        app.router.add_get(ASSET_ROUTE, self._asset)  # before the bundle's own /assets (a comma: never a file there)
        app.router.add_get("/", self._index)
        app.add_routes(self.routes)
        if (self.static_dir / "index.html").exists():
            app.router.add_static("/", self.static_dir, show_index=False)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:
            self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self._spawn(self._tick())
        self._spawn(self._follow_loop())
        self._started = True
        if self._refresh_due:  # registry entries or retries while starting
            self._kick()
        log.info("the owner's window at http://%s:%d/", self.host, self.port)

    async def stop(self) -> None:
        self._stopping = True
        self.xr.stop()  # the owner's body ends with the window
        if self._ear is not None and self._ear._timer:
            self._ear._timer.cancel()  # a half-heard utterance is dropped, not delivered after shutdown
        if self._on_entry in self.registry.on_entry:
            self.registry.on_entry.remove(self._on_entry)
        tasks = list(self._tasks)
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        for ws in list(self._viewers):
            with contextlib.suppress(Exception):
                await ws.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        for ep in self._endpoints.values():
            if ep.client is not None:
                await ep.client.close()  # the owner's presence goes with the session
                ep.client = None
        self._present = None
        for t in list(self._tasks):  # spawned while the viewers went
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        if self._http is not None:
            await self._http.close()
            self._http = None
        if self._own_registry:
            await self.registry.stop()

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Run a coroutine in the background, keeping a reference until it is done (cancelled on stop)."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("a background task of the owner's window failed", exc_info=task.exception())

    # ---- the registry ---------------------------------------------------------------------------
    def _on_entry(self, entry: dict[str, Any]) -> None:
        """Every registry entry may change what the window shows (statuses, holders, endpoints, sanctions, the
        steward's documents): look again (coalesced)."""
        self._kick()

    def _kick(self) -> None:
        self._refresh_due = True
        if self._stopping or not self._started or (self._refresher is not None and not self._refresher.done()):
            return
        self._refresher = self._spawn(self._refresh_loop())

    async def _kick_later(self, delay: float) -> None:
        await self.clock.sleep(delay)
        self._kick()

    async def _refresh_loop(self) -> None:
        while self._refresh_due and not self._stopping:
            self._refresh_due = False
            try:
                await self.refresh()
            except Exception:
                log.exception("the owner's window could not be refreshed")

    async def refresh(self) -> None:
        """Bring the window in line with the registry and the plot servers, and the owner's presence with the
        viewers; then follow the primary mind if it left the window."""
        async with self._lock:
            if await self._load_docs():
                for v in self._views.values():
                    self._reapply(v)
        await self._resolve()
        async with self._lock:
            if self._viewers:
                await self._open_window()
        await self._check_follow()

    async def _load_docs(self) -> bool:
        """(Re)load the published vocabulary and denylist when their hashes changed; True if either did."""
        state = self.registry.state
        assert state is not None
        changed = False
        for name in ("vocab", "denylist"):
            published = state.docs.get(name)
            digest = published[1] if published else None
            if digest == (self._vocab_hash if name == "vocab" else self._denylist_hash):
                continue
            if name == "vocab" and self._vocab_hash is None and self._kinds.vocab_ids:  # published, not loaded yet:
                self._kinds = vocab.published_kinds(None, published=True)  # nothing is shown on a guess meanwhile
                changed = True
            doc: dict[str, Any] | None = None
            if digest is not None:
                try:
                    doc = await self.registry.doc(name)
                except RegistryError as e:
                    log.warning("the published %s cannot be fetched now: %s", name, e)
                    self._spawn(self._kick_later(RETRY_S[0]))
                    continue
                verified = vocab.verify_vocab if name == "vocab" else vocab.verify_denylist
                if doc is None or not verified(doc, state.steward) or vocab.doc_hash(doc) != digest:
                    log.warning("the published %s does not verify; keeping the previous one", name)
                    continue
            if name == "vocab":
                self._kinds = vocab.published_kinds(doc, published=digest is not None)
                self._vocab_hash = digest
            else:
                self._denied = Denied.of(doc)
                self._denylist_hash = digest
            changed = True
        return changed

    def _fact(self, plot: Plot) -> tuple[str, str | None, str | None, bool]:
        """What the registry says of a plot: (live | ruin | free, holder, endpoint, hidden). Suspended and
        denylisted plots are hidden: not drawn [X-37][X-39]."""
        state = self.registry.state
        assert state is not None
        entry = state.plots.get(plot)
        if entry is None:
            return ("free", None, None, False)
        hidden = plot in state.suspended_plots or plot in self._denied.plots
        live = entry.status == "live"
        return ("live" if live else "ruin", entry.holder, entry.endpoint if live else None, hidden)

    # ---- the window --------------------------------------------------------------------------------
    def window(self) -> list[Plot]:
        """The 3x3 plots around the focus, row by row."""
        fi, fj = self.focus
        return [(fi + di, fj + dj) for dj in (-1, 0, 1) for di in (-1, 0, 1)]

    def in_window(self, plot: Plot) -> bool:
        return abs(plot[0] - self.focus[0]) <= 1 and abs(plot[1] - self.focus[1]) <= 1

    def _view(self, plot: Plot) -> _View:
        """The view of a plot, renewed when the registry's facts about it changed."""
        fact = self._fact(plot)
        v = self._views.get(plot)
        if v is None or v.fact != fact:
            v = self._views[plot] = _View(plot, fact)
        return v

    async def _resolve(self) -> None:
        """Subscribe to the window's live plots, fall back to the registry for the others, drop what left the
        window, and send the plot messages the browsers do not have yet. Call it WITHOUT the lock: it takes the lock
        to plan and to finish, but talks to the plot servers outside it, side by side and with a short timeout, so
        a server that never answers holds up neither the owner's speech nor the focus."""
        async with self._lock:
            plots = self.window()
            present = self._present[1] if self._present else None
            for p in list(self._views):
                if p not in plots and p != present:
                    del self._views[p]
            wanted: dict[str, list[Plot]] = {}
            for p in plots:
                v = self._view(p)
                reg, _, endpoint, hidden = v.fact
                if not hidden and reg == "live" and endpoint and v.source != "server":
                    wanted.setdefault(endpoint, []).append(p)
            self._subscribing.update(p for ps in wanted.values() for p in ps)
        try:
            await asyncio.gather(*(self._subscribe(endpoint, ps) for endpoint, ps in wanted.items()))
        finally:
            self._subscribing.subtract(p for ps in wanted.values() for p in ps)
            self._subscribing = +self._subscribing  # (drops the plots that reached zero)
        async with self._lock:
            plots = self.window()
            for p in plots:
                v = self._view(p)
                reg, _, _, hidden = v.fact
                if not hidden and reg != "free" and v.source is None and p not in self._subscribing:
                    await self._from_registry(v)  # a ruin, or a live plot its server does not give
            self._prune_clients(set(plots))
            for p in plots:
                v = self._views.get(p)
                if v is not None and v.sent != self._epoch:
                    self._send_plot(v)

    async def _subscribe(self, endpoint: str, plots: list[Plot]) -> None:
        """Subscribe to `plots` at `endpoint` (their snapshots arrive as pushes before the answer); plots the
        client already watches are fetched with `get` instead (a second subscribe sends nothing)."""
        client = await self._client(endpoint)
        if client is None:
            return
        fresh = [p for p in plots if p not in client.watching]
        try:
            if fresh:
                await client.subscribe(fresh, timeout=PEER_TIMEOUT_S)
            for p in plots:
                if p not in fresh:
                    await self._fetch_now(client, p)
        except PlotError as e:
            log.info("plots at %s: %s", endpoint, e)
            if e.code == "rate_limited":
                self._spawn(self._kick_later(RETRY_S[0]))

    async def _fetch_now(self, client: PlotClient, plot: Plot) -> None:
        self._fetched_at[plot] = self.clock.now()
        reply = await client.get(plot, timeout=PEER_TIMEOUT_S)
        v = self._views.get(plot)
        if v is not None and v.endpoint == client.endpoint:
            self._take_snapshot(client, v, reply.get("snapshot"), reply.get("presences"))

    async def _from_registry(self, v: _View) -> None:
        """A plot the window cannot get from a server (a ruin, or a live plot whose server is out of reach): the
        registry's stored snapshot, verified against the (former) holder, read only."""
        snap: Any = None
        try:
            snap = await self.registry.snapshot(plot=v.plot)
        except RegistryError as e:
            log.info("no stored snapshot of %s now: %s", plot_key(v.plot), e)
        if self._views.get(v.plot) is not v or v.source == "server":
            return  # the plot changed meanwhile (or its server answered)
        v.source = "registry"
        signer = self._signer_of(v, snap)
        if isinstance(snap, dict) and signer and self._verify(None, snap, signer, v.plot):
            self._apply(v, snap)
        else:
            v.snap = v.info = None
            v.states, v.version, v.shown = {}, None, None
        v.presences.clear()
        self._send_plot(v)

    def _signer_of(self, v: _View, snap: Any) -> str | None:
        """Whom a plot's snapshot must be signed by: the registry's holder; for a ruin, whoever signed the snapshot
        the registry keeps for it (it may be an earlier holder's: one that claimed the ruin or accepted it, then
        never served it, left the plot with the snapshot it inherited [X-13])."""
        state = self.registry.state
        entry = state.plots.get(v.plot) if state is not None else None
        if v.fact[0] == "ruin" and entry is not None and entry.snapshot and isinstance(snap, dict):
            signer = snap.get("holder")
            if records.valid_key(signer) and vocab.doc_hash(snap) == entry.snapshot:
                return signer  # (the registry names this very snapshot)
        return v.holder

    def _verify(self, client: PlotClient | None, snap: Any, holder: str, plot: Plot) -> bool:
        if client is not None:
            return client.verify_snapshot(snap, holder, plot, self._kinds, self._params)
        return plotinfo.verify_snapshot(snap, holder, plot, self._kinds, self._params)

    def _apply(self, v: _View, snap: dict[str, Any]) -> None:
        """Take a verified snapshot: its information filtered by the denylist [X-39], its states."""
        info, states, _ = plotinfo.filtered(snap["info"], snap["states"], snap["writers"], self._denied, self._kinds)
        v.snap, v.snap_hash, v.info, v.states = snap, plotinfo.snapshot_hash(snap), info, dict(states)
        v.version, v.shown = snap["version"], None

    def _reapply(self, v: _View) -> None:
        """The vocabulary or the denylist changed: verify and filter the information again (keeping the states
        that arrived since the snapshot), and leave out who is now denylisted."""
        v.presences = {k: p for k, p in v.presences.items() if not self._blocked(k)}
        v.sent = -1
        if v.snap is None:
            return
        signer = self._signer_of(v, v.snap)
        if signer is None or not self._verify(None, v.snap, signer, v.plot):
            v.snap = v.info = None
            v.states, v.shown, v.source = {}, None, None
            return
        newer = dict(v.states)
        self._apply(v, v.snap)
        v.states.update({k: s for k, s in newer.items() if k in v.states})

    async def _client(self, endpoint: str) -> PlotClient | None:
        """The session at `endpoint` (connected on demand; None while it cannot be reached, retried with backoff)."""
        ep = self._endpoints.get(endpoint)
        if ep is None:
            ep = self._endpoints[endpoint] = _Endpoint(endpoint)
        async with ep.lock:
            if ep.client is not None and ep.client.connected:
                return ep.client
            if ep.client is not None:  # a session that broke off: its resources go
                await ep.client.close()
                ep.client = None
            if self.clock.now() < ep.retry_at:
                return None
            try:
                client = PlotClient(endpoint, signer=self.viewer, world=self.world, name=self._name, avatar=None,
                                    cert=None, clock=self.clock, local=self._local, seen=self._seen,
                                    on_message=functools.partial(self._on_plot_message, endpoint))  # fmt: skip
                await client.connect()
            except (PlotRefused, ValueError) as e:
                ep.retry_at = self.clock.now() + ep.delay
                self._spawn(self._kick_later(ep.delay))
                ep.delay = min(ep.delay * 2, RETRY_S[1])
                log.info("plot server %s cannot be reached: %s", endpoint, e)
                return None
            ep.client, ep.delay, ep.retry_at = client, RETRY_S[0], -math.inf
            return client

    def _prune_clients(self, plots: set[Plot]) -> None:
        """Unsubscribe from the plots that left the window, and close sessions with nothing left to watch (closing
        needs no answer; an unsubscribe is sent in the background, so a server that does not answer holds up
        nothing)."""
        present = self._present
        for url, ep in list(self._endpoints.items()):
            client = ep.client
            if client is None or not client.connected:
                continue
            here = present[1] if present and present[0] == url else None
            stale = [
                p
                for p in client.watching
                if p != here
                and p not in self._subscribing
                and (p not in plots or p not in self._views or self._views[p].endpoint != url or self._views[p].hidden)
            ]
            if here is None and set(stale) == client.watching and not ep.lock.locked():
                self._spawn(client.close())
                ep.client = None
            elif stale:
                self._spawn(self._unsubscribe(client, stale))
        # forget the servers and fetch times of plots the window left (they stay bounded by what it shows)
        used = {v.endpoint for v in self._views.values() if v.endpoint}
        idle = [u for u, ep in self._endpoints.items() if ep.client is None and not ep.lock.locked()]
        for url in idle:
            if url not in used:
                del self._endpoints[url]
        for p in [p for p in self._fetched_at if p not in self._views]:
            del self._fetched_at[p]

    @staticmethod
    async def _unsubscribe(client: PlotClient, plots: list[Plot]) -> None:
        with contextlib.suppress(PlotError):
            await client.unsubscribe(plots, timeout=PEER_TIMEOUT_S)

    # ---- what the plot servers say --------------------------------------------------------------------
    def _on_plot_message(self, endpoint: str, msg: dict[str, Any]) -> None:
        """A message of the plot server at `endpoint`, after the client verified what it relays ([X-20])."""
        t = msg.get("t")
        if t == "disconnected":
            self._disconnected(endpoint)
            return
        if not is_plot(msg.get("plot")):  # (the client passes only news of the plots it asked about)
            return
        plot = as_plot(msg["plot"])
        self._track_owner(endpoint, plot, t, msg)
        v = self._views.get(plot)
        if v is None or v.endpoint != endpoint:
            return  # not (or no longer) the server the registry names for this plot
        if v.hidden:
            return  # suspended or denylisted: nothing of it reaches the browser, whatever its server sends [X-39]
        ep = self._endpoints.get(endpoint)
        client = ep.client if ep is not None else None
        if t == "snapshot":
            if v.source == "server" and self.clock.now() - v.taken_at < self._fetch_every(plot):
                self._announced(v, None)  # pushed again so soon: fetched (and verified) a little later
            else:
                self._take_snapshot(client, v, msg.get("snapshot"), msg.get("presences"))
        elif t == "version":
            self._announced(v, msg.get("hash"))
        elif t == "closed":
            v.source, v.presences = None, {}
            self._kick()
        elif v.source == "server":
            handler = getattr(self, f"_on_{t}", None)
            if handler is not None:
                handler(v, msg)

    def _track_owner(self, endpoint: str, plot: Plot, t: Any, msg: dict[str, Any]) -> None:
        """Where the owner's own presence is, as the servers say."""
        if t == "joined" and (msg.get("presence") or {}).get("key") == self.owner_key:
            self._present = (endpoint, plot)
            self._present_window = bool(msg["presence"].get("window"))
        elif (t == "left" and msg.get("key") == self.owner_key) or t == "closed":
            if self._present == (endpoint, plot):
                self._present = None
                if self._viewers:
                    self._kick()  # removed (banned, closed): find a place again

    def _disconnected(self, endpoint: str) -> None:
        ep = self._endpoints.get(endpoint)
        if ep is not None:
            if ep.client is not None:
                self._spawn(ep.client.close())  # the session's resources (it ended already)
            ep.client = None
            ep.retry_at = self.clock.now() + ep.delay
            self._spawn(self._kick_later(ep.delay))
        if self._present and self._present[0] == endpoint:
            self._present = None
        for v in self._views.values():
            if v.endpoint == endpoint and v.source == "server":
                v.source, v.presences = None, {}
        self._kick()

    def _take_snapshot(self, client: PlotClient | None, v: _View, snap: Any, presences: Any) -> None:
        """A plot's snapshot from its server: verified against the registry's holder [X-17]; one that does not
        verify makes the plot unreachable (the registry's stored snapshot is shown instead)."""
        v.taken_at = self.clock.now()
        if not isinstance(snap, dict) or v.holder is None or not self._verify(client, snap, v.holder, v.plot):
            log.warning("plot %s: a snapshot that does not verify against its holder", plot_key(v.plot))
            if v.source == "server":
                v.source, v.presences = None, {}
                self._kick()
            elif v.source is None:
                self._kick()
            return
        old, old_states, old_presences = v.snap, dict(v.states), {k: dict(p) for k, p in v.presences.items()}
        same = old is not None and v.snap_hash == plotinfo.snapshot_hash(snap)
        if not same:
            self._apply(v, snap)
        if isinstance(presences, list):
            v.presences = {}
            for p in presences[:MAX_PRESENCES]:
                if isinstance(p, dict) and isinstance(p.get("key"), str) and not self._blocked(p["key"]):
                    v.presences[p["key"]] = p
        was, v.source = v.source, "server"
        new_info = not same and (old is None or old["info"] != snap["info"])
        if was != "server" or new_info or v.sent != self._epoch or v.presences != old_presences:
            self._send_plot(v)
        elif not same:  # the same information: only states changed (most were pushed already)
            for eid, state in v.states.items():
                if old_states.get(eid) != state:
                    self._broadcast({"type": "element", "plot": list(v.plot), "id": eid, "state": state})

    def _announced(self, v: _View, digest: Any) -> None:
        """`version` (or a snapshot pushed too soon after the last one, `digest` None): the plot has a newer
        snapshot; fetch it, at most every FETCH_EVERY_S (a neighbour: NEIGHBOUR_FETCH_EVERY_S) per plot (verifying
        a snapshot can be costly)."""
        if digest is not None and (not isinstance(digest, str) or digest == v.snap_hash):
            return
        v.want = digest if digest is not None else "?"
        if v.plot not in self._fetching:
            self._fetching[v.plot] = self._spawn(self._fetch_later(v.plot))

    def _fetch_every(self, plot: Plot) -> float:
        """How often a plot's newer snapshots are taken: the focus plot's soon, its neighbours' seldom (a hostile
        neighbour publishing big snapshots without pause cannot keep the house busy verifying them)."""
        return FETCH_EVERY_S if plot == self.focus else NEIGHBOUR_FETCH_EVERY_S

    async def _fetch_later(self, plot: Plot) -> None:
        try:
            while True:
                wait = self._fetched_at.get(plot, -math.inf) + self._fetch_every(plot) - self.clock.now()
                if wait > 0:
                    await self.clock.sleep(wait)
                v = self._views.get(plot)
                ep = self._endpoints.get(v.endpoint or "") if v is not None else None
                if v is None or ep is None or ep.client is None or v.source != "server":
                    return
                want = v.want
                try:
                    await self._fetch_now(ep.client, plot)
                except PlotError as e:
                    if e.code != "rate_limited":
                        return
                    self._fetched_at[plot] = self.clock.now()
                    continue
                v = self._views.get(plot)
                if v is None or v.snap is None or v.want in (want, v.snap_hash):
                    return
        finally:
            self._fetching.pop(plot, None)

    # presence and content events (the plot server's names), translated for the browser (design 8.1)
    def _on_joined(self, v: _View, msg: dict[str, Any]) -> None:
        p = msg.get("presence")
        key = p.get("key") if isinstance(p, dict) else None
        if not isinstance(key, str) or self._blocked(key):
            return
        if key not in v.presences and len(v.presences) >= MAX_PRESENCES:
            return  # a crowd beyond what a plot message carries: not forwarded
        v.presences[key] = p
        self._broadcast({"type": "joined", "plot": list(v.plot), "agent": self._agent(p)})
        if key in self._mind_by_key():
            self._spawn(self._check_follow())

    def _on_left(self, v: _View, msg: dict[str, Any]) -> None:
        key = msg.get("key")
        if v.presences.pop(key, None) is None:
            return
        self._broadcast({"type": "left", "plot": list(v.plot), "agent": fingerprint(key)})
        if key in self._mind_by_key():
            self._spawn(self._check_follow())

    def _on_moved(self, v: _View, msg: dict[str, Any]) -> None:
        p = v.presences.get(msg.get("key"))
        if p is None:
            return
        p.update(zone=msg.get("zone"), pos=msg.get("pos"), area=msg.get("area"))
        if protocol.valid_id(msg.get("zone")):  # a person moved to a position (no zone) is not shown moving
            self._broadcast({"type": "move", "plot": list(v.plot), "agent": fingerprint(p["key"]), "to": msg["zone"]})

    def _on_looked(self, v: _View, msg: dict[str, Any]) -> None:
        p = v.presences.get(msg.get("key"))
        if p is None:
            return
        target = msg.get("target")
        p["look"] = target
        if records.valid_key(target):
            target = fingerprint(target)  # the browser names characters by fingerprint
        elif not protocol.valid_id(target):
            target = None
        self._broadcast({"type": "look", "plot": list(v.plot), "agent": fingerprint(p["key"]), "target": target})

    def _on_emoted(self, v: _View, msg: dict[str, Any]) -> None:
        p = v.presences.get(msg.get("key"))
        if p is None:
            return
        out: dict[str, Any] = {"type": "emote", "plot": list(v.plot), "agent": fingerprint(p["key"])}
        if msg.get("expression") in protocol.EXPRESSIONS:
            p["expression"] = out["expression"] = msg["expression"]
        if msg.get("gesture") in protocol.GESTURES and msg["gesture"] != "none":
            out["gesture"] = msg["gesture"]
        self._broadcast(out)

    def _on_status(self, v: _View, msg: dict[str, Any]) -> None:
        p = v.presences.get(msg.get("key"))
        if p is None or msg.get("status") not in protocol.STATUSES:
            return
        p["status"] = msg["status"]
        self._broadcast({"type": "status", "plot": list(v.plot), "agent": fingerprint(p["key"]), "status": p["status"]})

    def _on_said(self, v: _View, msg: dict[str, Any]) -> None:
        action = msg["action"]
        key = action["key"]
        if key == self.owner_key or self._blocked(key):
            return  # the owner's own words were shown as user_said / heard
        agent = fingerprint(key)
        area = msg.get("area") if protocol.valid_id(msg.get("area")) else None
        out: dict[str, Any] = {"type": "say", "plot": list(v.plot), "area": area, "agent": agent,
                               "text": action["text"], "id": f"{agent}-{action['nonce']}",
                               "duration_ms": action["duration_ms"]}  # fmt: skip
        if action.get("tone") in TONES and action["tone"] != "neutral":
            out["tone"] = action["tone"]
        audio = (msg.get("extra") or {}).get("audio") if isinstance(msg.get("extra"), dict) else None
        if self._own_audio(audio):
            out["audio"] = audio
        name = self._shown_name(key, v.presences.get(key))
        entry: dict[str, Any] = {"type": "say", "agent": agent, "name": name, "text": action["text"],
                                 "plot": list(v.plot), "ts": self.clock.now()}  # fmt: skip
        avatar = getattr(self._mind_by_key().get(key), "avatar", None)
        if isinstance(avatar, str) and protocol.valid_avatar(avatar):
            entry["avatar"] = avatar  # a house mind's line keeps her colour in a replayed transcript
        self.transcript.append(entry)
        self._broadcast(out)
        mind = getattr(self._mind_by_key().get(key), "me", None)
        if isinstance(mind, str):
            self.attention.spoke(mind)  # her line keeps a conversation with the owner going [V-5]
            # only a line that went out can be cut: a speech_cut never reaches a viewer before its say [V-6]
            now = self.clock.now()
            self._lines = {a: x for a, x in self._lines.items() if x.until + BARGE_IN_SLACK_S > now}
            until = now + action["duration_ms"] / 1000 + FLOOR_GAP_S
            self._lines[agent] = self._on_air = _Line(agent, mind, key, v.plot, v.endpoint, action["text"], now, until)

    def _on_used(self, v: _View, msg: dict[str, Any]) -> None:
        key = msg["action"]["key"]
        if self._blocked(key):
            return
        self._element_changes(v, msg, fingerprint(key))

    def _on_event(self, v: _View, msg: dict[str, Any]) -> None:
        self._element_changes(v, msg, None)

    def _element_changes(self, v: _View, msg: dict[str, Any], agent: str | None) -> None:
        """New states and events of elements, as `element` messages (only elements the window shows)."""
        if v.info is None:
            return
        ids = {el["id"] for el in v.info["elements"]}
        changed: dict[str, Any] = {}
        states = msg.get("states")
        for eid, state in states.items() if isinstance(states, dict) else ():
            if eid in ids and isinstance(state, dict):
                v.states[eid] = changed[eid] = state
        events = msg.get("events")
        for ev in events if isinstance(events, list) else ():
            eid = ev.get("element") if isinstance(ev, dict) else None
            if eid not in ids:
                continue
            out: dict[str, Any] = {"type": "element", "plot": list(v.plot), "id": eid,
                                   "state": changed.pop(eid, v.states.get(eid, {}))}  # fmt: skip
            event: dict[str, Any] = {}
            if isinstance(ev.get("text"), str):
                event["text"] = ev["text"][:500]
            if isinstance(ev.get("effect"), str) and EFFECT_RE.match(ev["effect"]):
                event["effect"] = ev["effect"]
            if event:
                out["event"] = event
            if agent:
                out["agent"] = agent
            self._broadcast(out)
        for eid, state in changed.items():
            out = {"type": "element", "plot": list(v.plot), "id": eid, "state": state}
            if agent:
                out["agent"] = agent
            self._broadcast(out)

    def _on_played(self, v: _View, msg: dict[str, Any]) -> None:
        action = msg["action"]
        key = action["key"]
        el = next((e for e in (v.info or {}).get("elements", []) if e["id"] == action["element"]), None)
        if self._blocked(key) or el is None:
            return
        kinds = self._kinds.with_plot((v.info or {}).get("kinds", []))
        instrument = (kinds(el["kind"]) or {}).get("instrument")
        try:  # the signed notes, not the server's rendering of them
            notes, length = music.parse(action["notes"], action["bpm"])
        except music.NotationError:
            return
        if not isinstance(instrument, str):
            return
        agent = fingerprint(key)
        self._broadcast({"type": "play", "plot": list(v.plot), "area": el["area"], "agent": agent,
                         "element": el["id"], "instrument": instrument, "bpm": action["bpm"],
                         "title": action["title"], "notes": [n.to_json() for n in notes], "duration_ms": length,
                         "id": f"{agent}-{action['nonce']}"})  # fmt: skip

    # ---- what the browser gets ---------------------------------------------------------------------------
    def _agent(self, p: dict[str, Any]) -> dict[str, Any]:
        """A presence as the browser sees it (design 8.1 `Agent`)."""
        key = p["key"]
        mind = self._mind_by_key().get(key)
        cert = p.get("cert")  # the client removed certificates that do not verify for the key
        operator = cert.get("operator") if isinstance(cert, dict) else None
        state = self.registry.state
        if operator is None and state is not None:
            operator = state.agent_operator(key, int(self.clock.now()))  # certified in the registry only
        agent: dict[str, Any] | None = None
        if isinstance(operator, str):
            agent = {"operator": operator}
            if names := self._names().get(operator):
                agent["operator_name"] = names
        avatar = p.get("avatar")
        return {
            "id": fingerprint(key),
            "key": key,
            "name": self._shown_name(key, p),
            "avatar": avatar if isinstance(avatar, str) and protocol.valid_avatar(avatar) else None,
            "window": p.get("window") is True,
            "mine": mind is not None,
            "agent": agent,
            "zone": p.get("zone") if protocol.valid_id(p.get("zone")) else None,
            "area": p.get("area") if protocol.valid_id(p.get("area")) else None,
            "expression": p.get("expression") if p.get("expression") in protocol.EXPRESSIONS else "neutral",
            "status": p.get("status") if p.get("status") in protocol.STATUSES else "idle",
        }

    def _agents(self, v: _View) -> list[dict[str, Any]]:
        """A plot's presences, the house's minds first in house order, at most MAX_PRESENCES."""
        mine = [k for k in self._mind_by_key() if k in v.presences and not self._blocked(k)]
        rest = sorted(k for k in v.presences if k not in mine and not self._blocked(k))
        return [self._agent(v.presences[k]) for k in (mine + rest)[:MAX_PRESENCES]]

    def _shown(self, v: _View) -> dict[str, Any] | None:
        """The plot information as the browser gets it: elements with `attributed` (and the author's name when the
        house knows it) instead of signatures, manifests with their package id, no grants, kind scripts or
        signatures (design 8.1, 18.4)."""
        if v.info is None:
            return None
        if v.shown is None:
            names = self._names()
            elements = []
            for el in v.info.get("elements", []):
                out = {k: x for k, x in el.items() if k != "sig"}
                out["attributed"] = plotinfo.attributed(el)
                if out["attributed"] and names.get(el.get("author")):
                    out["author_name"] = names[el["author"]]
                elements.append(out)
            kinds = [{k: x for k, x in kd.items() if k not in ("sig", "script")} for kd in v.info.get("kinds", [])]
            manifests = [{**{k: x for k, x in m.items() if k != "sig"}, "package": package_id(m)}
                         for m in v.info.get("assets", [])]  # fmt: skip
            rest = {k: x for k, x in v.info.items() if k not in ("grants", "elements", "kinds", "assets")}
            v.shown = {**rest, "elements": elements, "kinds": kinds, "assets": manifests}
        return v.shown

    def _plot_msg(self, v: _View) -> dict[str, Any]:
        status = v.status
        msg: dict[str, Any] = {"type": "plot", "plot": list(v.plot), "status": status, "readonly": status != "live"}
        if v.hidden:
            return msg
        if v.holder:
            msg["holder"] = {"key": v.holder}
            if v.holder in self._names():
                msg["holder"]["name"] = self._names()[v.holder]
        shown = self._shown(v)
        if shown is not None and status != "free":
            msg.update(info=shown, states=v.states, version=v.version)
        if status == "live":
            msg["presences"] = self._agents(v)
        return msg

    def _plot_frame(self, v: _View) -> str:
        """The plot message as one frame of at most MAX_FRAME bytes (states, then the information, are left out
        of a plot too large to send)."""
        msg = self._plot_msg(v)
        for drop in ((), ("states",), ("states", "info", "version")):
            for k in drop:
                msg.pop(k, None)
            data = json.dumps(msg, ensure_ascii=False)
            if len(data) * 4 <= MAX_FRAME or len(data.encode("utf-8")) <= MAX_FRAME:
                if drop:
                    log.warning("plot %s is too large for one frame: sent without %s", plot_key(v.plot), drop)
                return data
        return json.dumps({"type": "plot", "plot": list(v.plot), "status": "unreachable", "readonly": True})

    def _send_plot(self, v: _View) -> None:
        if not self.in_window(v.plot):
            return
        v.sent = self._epoch
        data = self._plot_frame(v)
        for viewer in self._viewers.values():
            viewer.put(data)

    def _broadcast(self, msg: dict[str, Any]) -> None:
        if "plot" in msg and msg["type"] not in ("user_said", "heard") and not self.in_window(tuple(msg["plot"])):
            return  # the window does not see that plot
        data = json.dumps(msg, ensure_ascii=False)
        if len(data) * 4 > MAX_FRAME and len(data.encode("utf-8")) > MAX_FRAME:
            log.warning("a %s message is too large for a frame; dropped", msg.get("type"))
            return
        for viewer in self._viewers.values():
            viewer.put(data)

    def time_info(self) -> dict[str, Any]:
        """The time of day in the focus plot (its UTC offset); looking at land without one (free land), that of the
        plot looked at before, so the house next door does not turn to night; else the house's time zone."""
        v = self._views.get(self.focus)
        offset = v.info.get("utc_offset") if v is not None and v.info is not None else None
        if isinstance(offset, int) and not isinstance(offset, bool):
            self._time_offset = offset
        else:
            offset = self._time_offset
        if isinstance(offset, int):
            now = datetime.fromtimestamp(self.clock.now(), timezone(timedelta(minutes=offset)))
        else:
            now = self.clock.local()
        hour = now.hour + now.minute / 60
        return {"iso": now.isoformat(timespec="seconds"), "daylight": round(daylight_at(hour), 3)}

    def _world_msg(self) -> dict[str, Any]:
        return {
            "type": "world",
            "you": {"key": self.owner_key, "name": self.owner_name},
            "home": list(self.home),
            "focus": list(self.focus),
            "time": self.time_info(),
            "transcript": list(self.transcript),
            "watching": self.watching,
        }

    # ---- the owner's presence and the focus -------------------------------------------------------------
    def _may_window(self, holder: str | None) -> bool:
        """Does the owner open a window on a plot of `holder` (its own, or one of its minds', design 17.2)?"""
        state = self.registry.state
        if holder is None or state is None:
            return False
        return holder == self.owner_key or state.agent_operator(holder, int(self.clock.now())) == self.owner_key

    async def _enter(self, plot: Plot, endpoint: str, holder: str | None) -> str | None:
        """Put the owner's presence into `plot`: entered there first, then out of the old plot if that is on
        another server ([X-19]; on the same server the entry moves it [X-18]). None, or why it was refused."""
        if self._present == (endpoint, plot):
            return None
        client = await self._client(endpoint)
        if client is None:
            return f"the plot server of {plot_key(plot)} cannot be reached"
        window = self._may_window(holder)
        try:
            await client.enter(plot, window=window)
        except PlotError as e:
            log.info("the owner's window could not enter %s: %s", plot_key(plot), e)
            return f"{plot_key(plot)} does not let you in ({e.code})"
        old, self._present, self._present_window = self._present, (endpoint, plot), window
        if old is not None and old[0] != endpoint:
            await self._leave(old)
        if not window:
            # a guest stands next to the primary mind there, if one is there (not `primary()`: set_focus enters `plot`
            # before it is the focus)
            mind = next((e for e in self._ordered() if _plot_of(e) == plot), None)
            zone = getattr(mind, "zone", None)
            if mind is not None and protocol.valid_id(zone):
                with contextlib.suppress(PlotError):
                    await client.move(plot, zone=zone)
        return None

    async def _leave(self, where: tuple[str, Plot]) -> None:
        ep = self._endpoints.get(where[0])
        if ep is not None and ep.client is not None and ep.client.connected:
            with contextlib.suppress(PlotError):
                await ep.client.leave(where[1], timeout=PEER_TIMEOUT_S)
        if self._present == where:
            self._present = None

    async def _open_window(self) -> str | None:
        """The owner present in the focus plot (call with the lock held). None, or why not."""
        v = self._views.get(self.focus)
        if v is None or v.status != "live" or v.endpoint is None:
            if self._present is not None:
                await self._leave(self._present)  # looking at land where nobody can stand
            return "nobody can be present there"
        return await self._enter(self.focus, v.endpoint, v.holder)

    async def _window(self) -> None:
        """Open or close the owner's presence as viewers come and go."""
        async with self._lock:
            if self._viewers:
                await self._open_window()
            elif self._present is not None:
                await self._leave(self._present)

    async def set_focus(self, plot: Sequence[int]) -> str | None:
        """Move the window to `plot`. Returns None, or why it was refused (the focus then stays)."""
        try:
            target = as_plot(tuple(plot))
        except (TypeError, ValueError):
            return "not a plot"
        async with self._lock:
            if target == self.focus:
                return None
            reg, holder, endpoint, hidden = self._fact(target)
            if hidden:
                return f"{plot_key(target)} is not shown (suspended or denylisted)"
            why = None
            if self._viewers and reg == "live" and endpoint:
                self._view(target)  # its snapshot comes with the entry
                why = await self._enter(target, endpoint, holder)
                ep = self._endpoints.get(endpoint)
                if why is not None and ep is not None and ep.client is not None:
                    # refused by the plot itself (a ban, capacity): the focus stays where it was
                    if not self.in_window(target):
                        self._views.pop(target, None)
                    return why
            if (why is not None or not self._viewers or reg != "live") and self._present is not None:
                await self._leave(self._present)  # looking at land where the owner cannot stand
            before = set(self.window())
            self.focus = target
            self.xr.focus_moved()  # a body in the old focus plot ends [D3]
            self._epoch += 1
            self._broadcast(self._world_msg())
            for p in self.window_order(before - set(self.window())):
                for viewer in self._viewers.values():
                    viewer.put(json.dumps({"type": "unplot", "plot": list(p)}))
            log.info("the owner's window moved to %s", plot_key(target))
        await self._resolve()
        return None

    @staticmethod
    def window_order(plots: set[Plot]) -> list[Plot]:
        return sorted(plots, key=lambda p: (p[1], p[0]))

    async def _check_follow(self) -> None:
        """When the primary mind travels out of the window, the window follows it (design 18.4: the browser never
        sees it arrive there). The mind followed is the one that was primary at the last look: once she left, another
        of the house's minds may be the first in the focus plot, and that must not keep the window behind. While the
        owner is in the focus plot in person (XR) the window stays (and catches up after)."""
        if self.xr.body is not None:
            return
        name, prev = self._following, self._following_at
        env = self._minds.get(name) if name is not None else None
        if env is not None and prev is not None:
            at = _plot_of(env)
            if at is None:
                return  # on her way (reconnecting, going home): look again when she is somewhere
            if at != prev and self.in_window(prev) and not self.in_window(at):
                self._following_at = at
                why = await self.set_focus(at)
                if why is not None:
                    log.info("the window cannot follow %s to %s: %s", name, plot_key(at), why)
        mind = self.primary()
        self._following = getattr(mind, "me", None)
        self._following_at = _plot_of(mind) if mind is not None else None

    async def _follow_loop(self) -> None:
        while True:
            await self.clock.sleep(FOLLOW_EVERY_S)
            await self._check_follow()

    async def _tick(self) -> None:
        while True:
            await self.clock.sleep(TIME_EVERY_S)
            self._broadcast({"type": "time", **self.time_info()})
            self._prune_audio()

    # ---- owner speech ---------------------------------------------------------------------------------
    @staticmethod
    def _calls(env: Any, text: str, strict: bool = False) -> bool:
        """Does `text` call the house's mind `env` by its display name, name or an alias (attention.called: Latin
        names as whole words; `strict` for hands-free speech, where a short name counts only as a call) [V-5]?"""
        display = getattr(env, "display", "")
        names = [n for n in (getattr(env, "me", ""), *(getattr(env, "aliases", ()) or ())) if isinstance(n, str)]
        return called(text, display if isinstance(display, str) else "", names, strict=strict)

    def _addressed(self, text: str, plot: Plot, strict: bool = False) -> list[str]:
        """Keys of the presences in `plot` that `text` names: the house's minds (by name, display name or alias)
        first, then others by their names."""
        v = self._views.get(plot)
        if v is None:
            return []
        out: list[str] = []
        for key, env in self._mind_by_key().items():
            if key in v.presences and self._calls(env, text, strict):
                out.append(key)
        for key, p in sorted(v.presences.items()):
            name = protocol.clean_name(p.get("name"))
            if key in out or key == self.owner_key or p.get("window") or self._blocked(key):
                continue
            if name and len(name) >= NAMES_MIN and called(text, name, strict=strict):
                out.append(key)
        return out[: protocol.MAX_TO]

    def _named_minds(self, text: str, strict: bool = False) -> list[Any]:
        """The house's minds `text` names (anywhere), in house order."""
        return [env for env in self._ordered() if self._calls(env, text, strict)]

    def _to(
        self, text: str, plot: Plot, minds: Sequence[Any] | None = None, strict: bool = False, also: Sequence[Any] = ()
    ) -> list[str]:
        """The `to` of the owner's line in `plot`: the presences it names; when it names none of the house's minds
        there, `minds` as well, by default the primary mind (design 8): a visitor whose name happens to be in the line
        (a common word, say) does not take the owner's words away from the house's own mind. For an utterance that
        names none of the house's minds, attention passes whom it is for ([V-5]: the mind in a conversation, the
        primary mind, or nobody: then the line names no mind of the house and every mind overhears it). The minds
        `also` present in `plot` are added (R-3: the mind pinched beside those named)."""
        to = self._addressed(text, plot, strict)
        if not any(k in self._mind_by_key() for k in to):
            keys = [getattr(env, "key", None) for env in ([self.primary()] if minds is None else minds)]
            keys = [k for k in dict.fromkeys(keys) if records.valid_key(k) and k != self.owner_key and k not in to]
            to = [*keys, *to][: protocol.MAX_TO]
        v = self._views.get(plot)
        for env in also:
            k = getattr(env, "key", None)
            if v is not None and k in v.presences and k not in to and len(to) < protocol.MAX_TO:
                to.append(k)
        return to

    async def _present_here(self) -> None:
        """The owner present in the focus plot before speaking there; the window's lock only when that takes an
        entry (it is not waited for while the owner is there already)."""
        if self._viewers and (self._present is None or self._present[1] != self.focus):
            async with self._lock:
                if self._viewers and (self._present is None or self._present[1] != self.focus):
                    await self._open_window()

    async def _say(
        self,
        text: str,
        via_voice: bool = False,
        to: list[str] | None = None,
        minds: Sequence[Any] | None = None,
        strict: bool = False,
        aside: bool = False,
        also: Sequence[Any] = (),
    ) -> str | None:
        """The owner says `text` in the focus plot (signed by the viewer capability), to `to` (by default as
        `_to(text, plot, minds, strict)` says). An `aside` (hands-free talk) that addresses nobody is said only
        where nobody but the house's minds is there to hear it, else it stays with the owner. None, or why not."""
        await self._present_here()
        present = self._present
        if present is None or present[1] != self.focus:
            return "you are not present in this plot, so nobody here can hear you"
        ep = self._endpoints.get(present[0])
        if ep is None or ep.client is None:
            return "the plot server cannot be reached"
        if to is None:
            to = self._to(text, present[1], minds, strict, also)
        if aside and not to and not self._only_the_house(present[1]):
            return None  # (a side remark, a phone call: never signed and sent to a visitor or another holder)
        extra = {"via": "voice"} if via_voice else None
        duration = protocol.speech_duration_ms(text)  # a window is heard at once; a guest waits for the floor
        if not self._present_window:  # and holds it for a bounded time
            duration = min(duration, protocol.MAX_VISITOR_LINE_MS)
        try:
            await ep.client.act("say", present[1], extra=extra, text=text, to=to, duration_ms=duration)
        except PlotError as e:
            return f"it could not be said ({e.code})"
        return None

    def _only_the_house(self, plot: Plot) -> bool:
        """Is nobody but the owner and the house's minds present in `plot` (and is it a plot of the owner's side,
        where nobody else hears its speech either)?"""
        v = self._views.get(plot)
        if v is None or not self._may_window(v.holder):
            return False
        mine = self._mind_by_key()
        return all(k == self.owner_key or k in mine for k in v.presences)

    async def user_say(self, text: str, viewer: _Viewer | None = None) -> None:
        """Typed owner speech: said in the focus plot (to whom `_to` says); it engages the house's minds it names,
        else the primary mind [V-5], or with the owner there in person the nearest mind (R-3)."""
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        names = [n for m in self._named_minds(text) if isinstance(n := getattr(m, "me", None), str)]
        picked = [self._minds[n] for n in self.xr.route(text, names, self.main_mind(), typed=True) if n in self._minds]
        entry = {"type": "user_said", "text": text, "from": self.owner_name, "plot": list(self.focus)}
        self._broadcast(entry)
        self.transcript.append({**entry, "ts": self.clock.now()})
        for fn in self.on_user_say:
            fn(text)
        why = await self._say(text, minds=None if names else picked, also=picked)
        if why is not None and viewer is not None:
            viewer.put(json.dumps({"type": "error", "error": why}, ensure_ascii=False))

    async def voice(self, text: str, mode: str = "ptt", hint: tuple[str | None, str | None] = (None, None)) -> None:
        """A recognized speech segment from the owner's microphone; merged into utterances by pauses. `mode` is how
        the microphone was used: "ptt" (push-to-talk, the default) or "handsfree" (always on) [V-5]; `hint` is the
        segment's validated addressing hint (XR: the house mind pinched or faced, and how; `XRHub.hint`)."""
        text = text.strip()[:MAX_VIEWER_TEXT]
        if not text:
            return
        if self._ear is None:
            # browser recognition already ends a segment at a pause; this only joins segments said in one go
            self._ear = Coalescer(self._utterance, quiet_s=0.7, max_wait_s=8.0)
        if len(self._ear) < MAX_UTTERANCE_PARTS:  # a flood of segments cannot grow it without limit
            self._ear.push((text, mode == "handsfree", *hint))

    def _utterance(self, parts: list[tuple[str, bool, str | None, str | None]]) -> None:
        texts = [p[0] for p in parts[:MAX_UTTERANCE_PARTS]]
        text = "".join(p if p[-1:] in "，。！？,.!?；;…" else p + "，" for p in texts).rstrip("，,")
        # hands-free only if every segment was: a push-to-talk segment makes the whole utterance deliberate
        hands_free = all(p[1] for p in parts)
        hint = strongest_hint((p[2], p[3]) for p in parts)  # a pinch over facing, the latest of a kind (R-3)
        self._spawn(self.dispatch_utterance(text[:MAX_VIEWER_TEXT], hands_free, hint))

    async def dispatch_utterance(
        self, text: str, hands_free: bool = False, hint: tuple[str | None, str | None] = (None, None)
    ) -> None:
        """One utterance of the owner: to the voice modules of the minds it is for ([V-5]: those it names, else the
        mind in a conversation, else with push-to-talk the primary mind, else nobody; with the owner there in person
        R-3: a pinch, the names, facing, the conversation, the nearest mind), and said in the focus plot (marked
        `via: voice` where the mark is kept, so the minds there do not hear it twice) [V-1]. `heard` names them, those
        the say is addressed to included, before it is said."""
        named = self._named_minds(text, strict=hands_free)
        names = [n for m in named if isinstance(n := getattr(m, "me", None), str)]
        routed = self.xr.route(text, names, self.main_mind(), hands_free=hands_free, hint=hint)
        minds = [self._minds[n] for n in routed if n in self._minds]
        default = None if named else list(minds)  # naming nobody: the line is for whom attention chose
        chosen = list(minds)  # (a mind pinched is addressed beside those named)
        await self._present_here()
        present = self._present
        here_now = present is not None and present[1] == self.focus
        marked = here_now and self._present_window
        to = self._to(text, self.focus, default, hands_free, chosen) if here_now else None
        by_key = self._mind_by_key()
        for key in to or ():  # a mind the say is addressed to gets it too (when marked it ignores the say: by voice)
            env = by_key.get(key)
            if env is not None and all(env is not m for m in minds):
                minds.append(env)
        ids = [fingerprint(k) for env in minds if records.valid_key(k := getattr(env, "key", None))]
        entry = {"type": "heard", "text": text, "from": self.owner_name, "plot": list(self.focus), "to": ids}
        self._broadcast(entry)
        self.transcript.append({**entry, "ts": self.clock.now()})
        if not self.voices:  # no voice module: still let the owner be heard, as speech in the plot
            await self._say(text, to=to, minds=default, strict=hands_free, aside=hands_free, also=chosen)
            return
        here = self._views.get(self.focus)
        for env in minds:
            voice = self.voices.get(getattr(env, "me", ""))
            # where the mark is stripped (someone else's plot) a mind present there hears the say instead
            if voice is not None and (marked or here is None or getattr(env, "key", None) not in here.presences):
                # a line of hers the owner just talked over [V-6]; why it is for her, what was pointed at (R-3, R-4)
                take_note = getattr(env, "take_note", None)
                voice.utterance(text, addressed=True, note=take_note(text) if callable(take_note) else None)
        await self._say(text, via_voice=marked, to=to, minds=default, strict=hands_free, aside=hands_free)

    async def barge_in(self, agent: str | None = None) -> str | None:
        """The owner started talking over a line being played (hands-free, wearing headphones) [V-6]. `agent` is the
        character the viewer was playing (as the browser names it): its last line is cut up to BARGE_IN_SLACK_S after
        its floor window (the viewer plays behind the plot server); without it, the line whose floor window holds the
        present. Only lines of the house's minds are cut: every viewer is told (`speech_cut`), the mind stops
        speaking and is told with the next owner speech that reaches it, and its plot server gives the rest of the
        floor back (unless someone queued behind it) and drops the mind's lines still waiting for the floor there.
        Returns the mind that was cut off, if any."""
        now = self.clock.now()
        if agent is not None:
            line = self._lines.get(agent)
            if line is None or not line.start <= now < line.until + BARGE_IN_SLACK_S:
                return None
        else:
            line = self._on_air
            if line is None or not line.start <= now < line.until:
                return None
        if self._lines.get(line.agent) is line:
            del self._lines[line.agent]
        if self._on_air is line:
            self._on_air = None
        self._broadcast({"type": "speech_cut", "plot": list(line.plot), "agent": line.agent})
        cut_off = getattr(self._minds.get(line.mind), "cut_off", None)
        if callable(cut_off):
            cut_off(line.text)  # no longer speaking; the note for the next owner speech
        ep = self._endpoints.get(line.endpoint) if line.endpoint else None
        if ep is not None and ep.client is not None:
            try:
                await ep.client.cut(line.plot, line.key)
            except PlotError as e:  # the viewers stopped it anyway; only the floor is not given back
                log.info("the plot server did not cut %s's line: %s", line.mind, e)
        return line.mind

    # ---- vision ---------------------------------------------------------------------------------------
    def frame(self, kind: str, source: str, image: str) -> bool:
        from mindform.env.vision import decode_data_url

        now = self.clock.now()
        interval = MIN_GLANCE_INTERVAL_S if kind == "glance" else MIN_WATCH_INTERVAL_S
        if now - self._last_frame.get(kind, -math.inf) < interval:
            return False
        decoded = decode_data_url(image)
        if decoded is None:
            return False
        media_type, raw = decoded
        source = source if source in ("camera", "screen") else "camera"
        if kind == "glance":
            target = self.eyes.get(getattr(self.primary(), "me", "")) or next(iter(self.eyes.values()), None)
            if target is None:
                return False
            target.frame(source, media_type, raw)
        else:
            if not self.watching:
                return False
            for w in self.watchers.values():
                w.frame(source, media_type, raw)
        self._last_frame[kind] = now  # rate limit counts delivered frames only
        return True

    async def set_watching(self, enabled: bool, by: web.WebSocketResponse | None = None) -> None:
        """Continuous observation belongs to the viewer that turned it on and ends when that viewer leaves."""
        enabled = bool(enabled) and bool(self.watchers)
        self._watch_owner = by if enabled else None
        if enabled != self.watching:
            self.watching = enabled
            self._broadcast({"type": "watching", "enabled": enabled})
        elif by is not None and by in self._viewers:  # unchanged: confirm to the asker
            self._viewers[by].put(json.dumps({"type": "watching", "enabled": enabled}))

    # ---- speech audio ------------------------------------------------------------------------------
    async def speak_audio(self, agent: str, text: str, tone: str | None) -> tuple[str, int] | None:
        """The TTS hook of the minds' environments: (url, duration ms) of `text` spoken with `agent`'s voice, only
        while some viewer has audio on and the mind has a voice."""
        settings = getattr(self._minds.get(agent), "voice", None) or {}  # the [voice] of its mind.toml (one source)
        voice = settings.get("azure") if isinstance(settings, dict) else None
        if not (voice and self.audio_on() and self.speech.available):
            return None
        where = _plot_of(self._minds.get(agent))
        if where is not None and not self.in_window(where):
            return None  # nobody hears a plot the window does not show: no synthesis (and no cost)
        style, degree, prosody = voice_params(settings, tone)
        try:
            data = await self.speech.synthesize(text, voice, style, degree=degree, prosody=prosody)
        except Exception as exc:  # noqa: BLE001 - no audio is better than no bubble
            log.warning("speech synthesis failed for %s: %s", agent, exc)
            return None
        self._prune_audio()
        while len(self._audio) >= MAX_AUDIO_FILES:
            self._audio.pop(next(iter(self._audio)))
        aid = f"{re.sub(r'[^A-Za-z0-9_]', '', agent)[:24] or 'voice'}-{secrets.token_hex(8)}"
        self._audio[aid] = (data, self.clock.now())
        return f"/audio/{aid}.mp3", mp3_duration_ms(data)

    def _own_audio(self, url: Any) -> bool:
        """Is `url` a clip this Gateway synthesized (the only audio passed on to browsers)?"""
        m = AUDIO_URL_RE.match(url) if isinstance(url, str) else None
        return m is not None and m.group(1) in self._audio

    def _prune_audio(self) -> None:
        now = self.clock.now()
        self._audio = {k: v for k, v in self._audio.items() if now - v[1] < AUDIO_KEEP_S}

    # ---- viewers ------------------------------------------------------------------------------------
    async def _writer(self, v: _Viewer) -> None:
        try:
            while not v.closing:
                while v.frames and not v.closing:
                    data = v.frames.popleft()
                    v.queued -= len(data)
                    await asyncio.wait_for(v.ws.send_str(data), SEND_TIMEOUT_S)
                if v.closing:
                    break
                v.wake.clear()
                await v.wake.wait()
        except (ConnectionError, RuntimeError, TimeoutError):
            pass
        v.closing = True
        with contextlib.suppress(Exception):
            await v.ws.close()

    async def _focus_requests(self, v: _Viewer) -> None:
        """A viewer's focus requests, one at a time (the latest wins)."""
        while v.want_focus is not None:
            plot, v.want_focus = v.want_focus, None
            why = self.xr.refuse_focus(plot) or await self.set_focus(plot)  # not while the owner is there in person
            if why is not None:
                v.put(json.dumps({"type": "error", "error": why}, ensure_ascii=False))

    def _arrival(self) -> bool:
        """Is the owner opening the window an arrival worth a greeting? Not at night, not after a short absence,
        at most once per ARRIVAL_ABSENCE_S [W-9]."""
        now = self.clock.now()
        recent = [t for t in (self._viewers_left_at, self._last_arrival) if t is not None]
        if self.is_night() or any(now - t < ARRIVAL_ABSENCE_S for t in recent):
            return False
        self._last_arrival = now
        return True

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        if not request.headers.get("Origin"):
            # browsers (and the desktop pet, which loads its page from here) always send one; a client that does
            # not is no viewer of the owner: e.g. a plot client (a mind's, the prober's) dialling an endpoint that
            # someone pointed at this port must never open the owner's window [W-10]
            raise web.HTTPForbidden(text="the owner's window is opened from a browser (an Origin header is required)")
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_WS_MESSAGE)
        await ws.prepare(request)
        viewer = _Viewer(ws)
        first = not self._viewers
        viewer.put(json.dumps(self._world_msg(), ensure_ascii=False))
        for p in self.window():
            v = self._views.get(p)
            viewer.put(self._plot_frame(v) if v is not None else json.dumps(
                {"type": "plot", "plot": list(p), "status": "free", "readonly": True}))  # fmt: skip
        self._viewers[ws] = viewer
        writer = self._spawn(self._writer(viewer))
        if first:
            away = None if self._viewers_left_at is None else self.clock.now() - self._viewers_left_at
            if self._arrival():
                mind = self.primary()
                if mind is not None and hasattr(mind, "arrival"):
                    mind.arrival(self.owner_name, away)
            self._spawn(self._window())
        try:
            async for raw in ws:
                if raw.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    msg = json.loads(raw.data)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(msg, dict):
                    continue
                try:
                    await self._viewer_message(viewer, msg)
                except (ValueError, AttributeError, TypeError, KeyError, IndexError, RecursionError):
                    log.info("a malformed viewer message was dropped", exc_info=True)  # never closes the window
        finally:
            self.xr.gone(viewer)  # the owner's body ends with the viewer that had it
            del self._viewers[ws]
            viewer.closing = True
            viewer.wake.set()
            if viewer.focus_task is not None:
                viewer.focus_task.cancel()
            if self.watching and (ws is self._watch_owner or not self._viewers):
                await self.set_watching(False)  # observation never outlives the page that started it
            if not self._viewers and not self._stopping:
                self._viewers_left_at = self.clock.now()
                self._spawn(self._window())
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(writer, 1.0)
        return ws

    async def _viewer_message(self, viewer: _Viewer, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "user_say" and isinstance(msg.get("text"), str):
            self._spawn(self.user_say(msg["text"], viewer))  # a guest's line may wait for the floor
        elif kind == "voice" and isinstance(msg.get("text"), str):
            mode = "handsfree" if msg.get("mode") == "handsfree" else "ptt"
            await self.voice(msg["text"], mode=mode, hint=self.xr.hint(viewer, msg))
        elif kind in XR_MESSAGES:
            self.xr.message(viewer, kind, msg)  # validated and rate-limited there; never raises
        elif kind == "barge_in":
            agent = msg.get("agent")
            mine = {fingerprint(k) for k in self._mind_by_key()}
            self._spawn(self.barge_in(agent if isinstance(agent, str) and agent in mine else None))
        elif kind == "audio_on":
            viewer.audio = bool(msg.get("enabled"))
        elif kind in ("glance", "watch_frame") and isinstance(msg.get("image"), str):
            ok = self.frame("glance" if kind == "glance" else "watch", str(msg.get("source")), msg["image"])
            if not ok and kind == "glance":
                viewer.put(json.dumps({"type": "error", "error": "the picture could not be delivered"}))
        elif kind == "watch":
            await self.set_watching(bool(msg.get("enabled")), by=viewer.ws)
        elif kind == "focus":
            if not is_plot(msg.get("plot")):
                viewer.put(json.dumps({"type": "error", "error": "focus needs a plot [i, j]"}))
                return
            viewer.want_focus = as_plot(msg["plot"])
            if viewer.focus_task is None or viewer.focus_task.done():
                viewer.focus_task = self._spawn(self._focus_requests(viewer))
        # `hello` (and anything else) is ignored: the viewer is the owner's window

    # ---- HTTP ------------------------------------------------------------------------------------------
    def _viewer_host(self, request: web.Request) -> tuple[str, str]:
        """(host as the viewer's browser sees it, scheme). Behind a local reverse proxy (`tailscale serve`) the
        forwarded headers say so; they are only believed from a loopback peer."""
        local_peer = (request.remote or "") in ("127.0.0.1", "::1")
        host = (request.headers.get("X-Forwarded-Host") if local_peer else None) or request.host
        scheme = (request.headers.get("X-Forwarded-Proto") if local_peer else None) or request.scheme
        return host.split(",")[0].strip(), scheme.split(",")[0].strip()

    @staticmethod
    async def _not_framed(request: web.Request, response: web.StreamResponse) -> None:
        """No page of the window may be framed by another site [W-10]: a framed page has the window's own origin,
        so it would pass the same-origin check, open the owner's presence and could be clickjacked."""
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        response.headers["X-Frame-Options"] = "DENY"

    @web.middleware
    async def _guard(self, request: web.Request, handler):
        """Viewers are untrusted [W-10]: same-origin only (no cross-site WebSocket hijacking); on loopback only
        localhost or an allowed proxy name (no DNS rebinding); a token for anything that is not plain localhost.
        The window itself (/ws) also needs an Origin header (`_handle_ws`)."""
        from urllib.parse import urlsplit

        host, scheme = self._viewer_host(request)
        hostname = _hostname(host)
        on_loopback = self.host in LOOPBACK
        if on_loopback and hostname not in LOOPBACK and hostname not in self.allowed_hosts:
            raise web.HTTPForbidden(text="open the studio via localhost (or a host name allowed with --allow-host)")
        origin = request.headers.get("Origin")
        if origin:
            o = urlsplit(origin)
            if _netloc(o.netloc, o.scheme) != _netloc(host, scheme):
                raise web.HTTPForbidden(text="cross-origin requests are not allowed")
        needs_token = not on_loopback or hostname not in LOOPBACK
        if needs_token:
            given = request.query.get("token") or request.cookies.get("mindform_token")
            if not self.access_token or not given or not hmac.compare_digest(given, self.access_token):
                raise web.HTTPForbidden(text="open the URL with ?token=… printed by `mindform up`")
            response = await handler(request)
            if request.query.get("token") and isinstance(response, web.StreamResponse) and not response.prepared:
                response.set_cookie("mindform_token", self.access_token, httponly=True, samesite="Strict",
                                    secure=scheme == "https", max_age=180 * 86400)  # fmt: skip
            return response
        return await handler(request)

    async def _index(self, request: web.Request) -> web.StreamResponse:
        index = self.static_dir / "index.html"
        if index.exists():
            return web.FileResponse(index, headers={"Cache-Control": "no-store"})
        return web.Response(text="web/dist is not built: cd web && npm install && npm run build")

    async def _voice_config(self, request: web.Request) -> web.Response:
        if not self.speech.available:
            return web.json_response({"enabled": False})
        try:
            token, ttl = await self.speech.token()
        except Exception as exc:  # noqa: BLE001
            log.warning("could not get a speech token: %s", exc)
            return web.json_response({"enabled": False})
        names = {self.owner_name}
        for env in self._ordered():
            names |= {getattr(env, "display", ""), getattr(env, "me", ""), *(getattr(env, "aliases", ()) or ())}
        phrases = sorted(n for n in names if isinstance(n, str) and n)
        return web.json_response(
            {"enabled": True, "region": self.speech.region, "token": token, "expires_in": ttl, "lang": "zh-CN",
             "phrases": phrases},  # recognition hints, so names are not heard as homophones
            headers={"Cache-Control": "no-store"},
        )  # fmt: skip

    async def _audio_file(self, request: web.Request) -> web.Response:
        self._prune_audio()
        name = request.match_info["name"]
        entry = self._audio.get(name.removesuffix(".mp3"))
        if entry is None or not name.endswith(".mp3"):
            raise web.HTTPNotFound()
        return web.Response(body=entry[0], content_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    async def _model_index(self, request: web.Request) -> web.Response:
        names = sorted(p.name for p in self.models_dir.glob("*.vrm")) if self.models_dir.is_dir() else []
        return web.json_response({"models": names}, headers={"Cache-Control": "no-store"})

    async def _model(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if "/" in name or ".." in name or not name.endswith(".vrm"):
            raise web.HTTPNotFound()
        path = (self.models_dir / name).resolve()
        if not path.is_file() or self.models_dir.resolve() not in path.parents:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-store"})

    async def _plot_json(self, request: web.Request) -> web.Response:
        """`/world/plot/<i,j>.json`: the current information of a plot of the window (offline mode, debugging)."""
        m = PLOT_JSON_RE.match(request.match_info["name"])
        plot = (int(m.group(1)), int(m.group(2))) if m else None
        v = self._views.get(plot) if plot is not None and is_plot(plot) and self.in_window(plot) else None
        shown = self._shown(v) if v is not None and not v.hidden else None
        if shown is None:
            raise web.HTTPNotFound()
        body = json.dumps(shown, ensure_ascii=False)
        return web.json_response(text=body, headers={"Cache-Control": "no-cache"})

    async def _asset(self, request: web.Request) -> web.Response:
        """`/assets/<i,j>/<package>/<path>`: a file of an asset package of a plot in the window, fetched from the
        plot's server (`protocol.asset_url`) and checked against its manifest; denylisted packages, authors and
        plots are not served [X-31][X-39]."""
        i, j = request.match_info["plot"].split(",")
        plot = (int(i), int(j))
        package, path = request.match_info["package"], request.match_info["path"]
        v = self._views.get(plot) if is_plot(plot) and self.in_window(plot) else None
        if v is None or v.info is None or v.hidden or not v.endpoint:
            raise web.HTTPNotFound()
        manifest = next((m for m in v.info.get("assets", []) if package_id(m) == package), None)
        if manifest is None or package in self._denied.assets or manifest.get("author") in self._denied.authors:
            raise web.HTTPNotFound()
        file = next((f for f in manifest.get("files", []) if f.get("path") == path), None)
        if file is None:
            raise web.HTTPNotFound()
        data = self._asset_cache.get(file["sha256"])
        if data is None:
            data = await self._fetch_asset(protocol.asset_url(v.endpoint, package, path), int(file["size"]))
            if data is None or hashlib.sha256(data).hexdigest() != file["sha256"]:
                raise web.HTTPBadGateway(text="the plot server did not deliver the file")
            self._cache_asset(file["sha256"], data)
        else:
            self._asset_cache.move_to_end(file["sha256"])
        return web.Response(body=data, content_type=file["type"],
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})  # fmt: skip

    async def _fetch_asset(self, url: str, size: int) -> bytes | None:
        if self._http is None:
            return None
        try:
            async with self._http.get(url, allow_redirects=False) as r:
                if r.status != 200:
                    return None
                data = bytearray()
                while len(data) <= size:  # read(n) returns what has arrived (at most n), not n bytes
                    chunk = await r.content.read(size + 1 - len(data))
                    if not chunk:
                        break
                    data += chunk
        except (aiohttp.ClientError, OSError, TimeoutError) as e:
            log.info("asset %s: %s", url, e)
            return None
        return bytes(data) if len(data) == size else None

    def _cache_asset(self, digest: str, data: bytes) -> None:
        if len(data) > ASSET_CACHE_BYTES // 4:
            return
        self._asset_cache[digest] = data
        self._asset_bytes += len(data)
        while self._asset_bytes > ASSET_CACHE_BYTES:
            _, old = self._asset_cache.popitem(last=False)
            self._asset_bytes -= len(old)
