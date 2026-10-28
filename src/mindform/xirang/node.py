"""The registry node: log, documents, snapshots, the prober and the WebSocket interface (design M7 3.4, 3.5).

In M7 one node, run by the steward, keeps the log. It appends a record only if `RegistryState` accepts it, flushes
and fsyncs the log line before it answers, and rebuilds the state by replaying the log at start ([X-9]); an
incomplete last line (a crash in the middle of a write, never acknowledged) is cut off with a warning.

Files under `root` (normally var/xirang/registry):

    log.jsonl                 one entry {"height", "time", "record"} per line
    docs/<hash>.json          steward-signed vocabularies and denylists (put_doc), by hash
    snapshots/<hash>.json     holder-signed snapshots (put_snapshot, probes), by hash
    latest.json               {"i,j": {"hash", "time"}}: the last snapshot a probe obtained per plot
    probes/<i,j>.jsonl        [time, code] per probe of the plot, within the current lapse window
    probes/<hash>.json        the full probe list behind a lapse record's evidence

The prober [X-32] probes every live plot whose plot and holder are not suspended once per `probe_s`, through an
injected `ProbeFn` (the real one: `plotclient.make_probe(genesis, clock)`). When every probe since the plot's
tenure began (or was unfrozen) has failed for the whole lapse window, it signs a lapse with the genesis prober key
and submits it like any other record. A gap in probing (the node was down) breaks the evidence, so the plot does
not lapse.

WebSocket `/registry`: JSON text frames; the server opens with {"t": "hello", "world", "height"}; requests carry a
`rid` and are answered with {"t": "ok", "rid", ...} or {"t": "err", "rid", "code", "error"}. Reads need no
authentication; records, documents and snapshots carry their own signatures. Handshakes with a browser Origin are
refused (local web pages cannot reach the node), and connections and requests are capped.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import os
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.clock import Clock
from mindform.xirang import plotinfo, records, vocab
from mindform.xirang.geometry import Plot, as_plot, is_plot, parse_plot, plot_key
from mindform.xirang.records import DOCS, FAILURE_CODES, Rejected, valid_hash, valid_key
from mindform.xirang.registry import Genesis, RegistryState, evidence_problem

log = logging.getLogger("mindform.xirang.node")

ProbeFn = Callable[[str, Plot, ScopedSigner], Awaitable[dict[str, Any]]]  # endpoint, plot, prober -> snapshot
SnapshotCheck = Callable[[dict[str, Any], str, Plot], bool]  # snapshot, holder key, plot -> valid?

MAX_FRAME = 8 * 1024 * 1024
MAX_CONNECTIONS = 256
MAX_PER_IP = 32
REQUESTS_PER_S = 20
MAX_RID = 32
MAX_REGION = 33
MAX_LOG_LIMIT = 1000
OUTBOX_LIMIT = 1024  # queued replies per connection before it is dropped as too slow
OUTBOX_BYTES = 2 * MAX_FRAME  # and their total size: a client that asks but does not read cannot fill the memory
PROBE_CONCURRENCY = 16
PROBE_TIMEOUT_S = 10.0
MAX_DOC_BYTES = 4 * 1024 * 1024
SNAPSHOT_SLACK = 256 * 1024  # snapshot overhead beyond info_bytes + states_bytes
KEEP_PUT_SNAPSHOTS = 4  # put_snapshot results kept per plot besides the referenced ones
NEW_PUTS_PER_MINUTE = 10  # snapshots of one plot that are new to the node (and so fully verified) per minute
REQUESTS = frozenset(
    {"genesis", "plots", "plot", "log", "submit", "subscribe", "doc", "put_doc", "snapshot", "put_snapshot", "probes"}
)
VOCAB_FIELDS, DENYLIST_FIELDS = vocab.VOCAB_FIELDS, vocab.DENYLIST_FIELDS  # (one definition: vocab's)


class ProbeFailed(Exception):
    """A probe that did not obtain a snapshot; `code` is one of the failure codes of records.PROBE_CODES."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code if code in FAILURE_CODES else "unreachable"


class RegistryLogError(RuntimeError):
    """The log on disk does not replay (corrupted, or written under another genesis)."""


class _BadRequest(Exception):
    pass


def default_snapshot_check(
    params: dict[str, Any] | None = None, kinds: Callable[[], Any] | None = None
) -> SnapshotCheck:
    """`plotinfo.verify_snapshot` (holder, signature and plot information) under the genesis bounds `params` and the
    kinds `kinds()` resolves (None: the bundled standard vocabulary)."""

    def check(snap: dict[str, Any], holder: str, plot: Plot) -> bool:
        return plotinfo.verify_snapshot(snap, holder, plot, kinds() if kinds else None, params)

    return check


def doc_name(doc: Any) -> str | None:
    """Which document a steward document is: "vocab" (has kinds) or "denylist" (has plots)."""
    if isinstance(doc, dict):
        if "kinds" in doc:
            return "vocab"
        if "plots" in doc:
            return "denylist"
    return None


def _doc_problem(name: str, doc: dict[str, Any]) -> str | None:
    """The cheap structural checks (before the signature); vocab.check_vocab / check_denylist do the rest."""
    if set(doc) != (VOCAB_FIELDS if name == "vocab" else DENYLIST_FIELDS):
        return f"{name} fields must be {sorted(VOCAB_FIELDS if name == 'vocab' else DENYLIST_FIELDS)}"
    if not records.int_in(doc["version"], 1, records.MAX_VERSION) or not valid_key(doc["author"]):
        return "bad version or author"
    if name == "vocab":
        kinds = doc["kinds"]
        if not isinstance(kinds, list) or not all(isinstance(k, dict) and isinstance(k.get("id"), str) for k in kinds):
            return "kinds must be kind definitions with ids"
        if len({k["id"] for k in kinds}) != len(kinds):
            return "kind ids must be unique"
        return None
    for fname, ok in vocab.DENYLIST_CHECKS.items():
        if not isinstance(doc[fname], list) or not all(ok(v) for v in doc[fname]):
            return f"denylist {fname} is ill-formed"
    return None


def append_only_problem(old: dict[str, Any], new: dict[str, Any]) -> str | None:
    """Why `new` may not follow the vocabulary `old` ([X-38], `vocab.check_successor`: a higher version that keeps
    every kind of `old` canonical-equal), or None."""
    try:
        vocab.check_successor(old, new)
    except (vocab.VocabError, KeyError, TypeError) as e:
        return str(e)
    return None


@dataclass(eq=False)
class _Conn:
    ws: web.WebSocketResponse
    tokens: float
    stamp: float
    outbox: deque[str] = field(default_factory=deque)
    queued: int = 0  # characters waiting in the outbox
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    cursor: int | None = None  # next height to stream (once subscribed)
    closing: bool = False

    def send(self, msg: dict[str, Any]) -> None:
        data = json.dumps(msg, ensure_ascii=False)
        if len(self.outbox) >= OUTBOX_LIMIT or self.queued + len(data) > OUTBOX_BYTES:
            self.closing = True  # asks faster than it reads: drop the connection rather than buffer without end
        else:
            self.outbox.append(data)
            self.queued += len(data)
        self.wake.set()

    def pop(self) -> str:
        data = self.outbox.popleft()
        self.queued -= len(data)
        return data


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class RegistryNode:
    def __init__(
        self,
        root: Path,
        genesis: dict[str, Any] | Genesis,
        *,
        host: str = "127.0.0.1",
        port: int = 8772,
        clock: Clock,
        prober: ScopedSigner | None = None,
        probe: ProbeFn | None = None,
        verify_snapshot: SnapshotCheck | None = None,
        allowed_origins: tuple[str, ...] = (),
        probe_loop: bool = True,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.root = Path(root)
        self.genesis = Genesis.parse(genesis)
        if prober is not None and (prober.public_key != self.genesis.prober or "record" not in prober.purposes):
            raise ValueError("the prober signer must be the genesis prober key, able to sign records")
        self.host = host
        self.port = port
        self.clock = clock
        self.state = RegistryState.initial(self.genesis)
        self.entries: list[dict[str, Any]] = []
        self.allowed_origins = tuple(allowed_origins)
        self.max_connections = MAX_CONNECTIONS
        self.max_per_ip = MAX_PER_IP
        self.requests_per_s = REQUESTS_PER_S
        self.probe_timeout = PROBE_TIMEOUT_S
        self._prober = prober
        self._probe = probe
        self._probe_loop_on = probe_loop
        if verify_snapshot is None or verify_snapshot is plotinfo.verify_snapshot:
            # plotinfo's verifier needs the genesis bounds and the published kinds, which a 3-argument SnapshotCheck
            # does not pass: wrap it (otherwise valid plots under non-default bounds would fail probes and lapse)
            verify_snapshot = default_snapshot_check(self.genesis.params, self._kinds)
        self._check = verify_snapshot
        self._resolver: tuple[str, Any] | None = None  # (published vocabulary hash, its KindResolver)
        self._monotonic = monotonic
        self._opened = False
        self._log_file: Any = None
        self._latest: dict[Plot, dict[str, Any]] = {}  # plot -> {"hash", "time"} of the last probed snapshot
        self._probes: dict[Plot, list[tuple[int, str]]] = {}
        self._puts: dict[Plot, deque[str]] = {}
        self._put_at: dict[Plot, deque[float]] = {}  # when new snapshots of a plot were verified (rate limit)
        self._conns: set[_Conn] = set()
        self._per_ip: dict[str, int] = {}
        self._count = 0
        self._runner: web.AppRunner | None = None
        self._probe_task: asyncio.Task | None = None
        self._probe_lock = asyncio.Lock()

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"ws://{host}:{self.port}/registry"

    @property
    def world(self) -> str:
        return self.genesis.world

    # ---- lifecycle --------------------------------------------------------------------------------
    def open(self) -> None:
        """Load the log (replaying it), the probe lists and the latest snapshots. Idempotent; `start` calls it."""
        if self._opened:
            return
        for sub in ("docs", "snapshots", "probes"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        path = self.root / "log.jsonl"
        entries = self._read_log(path)
        state = RegistryState.initial(self.genesis)
        for n, entry in enumerate(entries, 1):
            try:
                state.apply(entry["record"], entry["height"], entry["time"])
            except (Rejected, ValueError, KeyError, TypeError) as e:
                raise RegistryLogError(f"{path}:{n}: the entry does not replay ({e})") from e
        self.state, self.entries = state, entries
        self._log_file = open(path, "ab")  # kept open for appends until stop()
        self._load_latest()
        self._load_probes()
        self._opened = True

    async def start(self) -> None:
        self.open()
        app = web.Application()
        app.router.add_get("/registry", self._handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:  # pick up the ephemeral port
            self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        if self._probe_loop_on and self._probe is not None and self._prober is not None:
            self._probe_task = asyncio.create_task(self._probe_loop())
        log.info("registry node of world %s listening on %s (height %d)", self.world, self.url, self.state.height)

    async def stop(self) -> None:
        if self._probe_task:
            self._probe_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._probe_task
            self._probe_task = None
        for conn in list(self._conns):
            with contextlib.suppress(Exception):
                await conn.ws.close()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        if self._log_file:
            self._log_file.close()
            self._log_file = None
        self._opened = False

    # ---- the log ----------------------------------------------------------------------------------
    @staticmethod
    def _read_log(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        data = path.read_bytes()
        end = data.rfind(b"\n") + 1
        if end < len(data):  # a write that never completed (and was never acknowledged)
            log.warning("registry log %s: cutting off an incomplete last line (%d bytes)", path, len(data) - end)
            with open(path, "r+b") as f:
                f.truncate(end)
                f.flush()
                os.fsync(f.fileno())
            data = data[:end]
        entries = []
        for n, line in enumerate(data.splitlines(), 1):
            try:
                entry = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                raise RegistryLogError(f"{path}:{n}: corrupt log line") from e
            if not isinstance(entry, dict):
                raise RegistryLogError(f"{path}:{n}: a log entry is an object")
            entries.append(entry)
        return entries

    def _append(self, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
        f = self._log_file
        pos = f.tell()
        try:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        except OSError:
            with contextlib.suppress(OSError):
                f.truncate(pos)
            raise

    def log_time(self) -> int:
        """The time the log gives the next entry: integer seconds, never before the previous entry's."""
        return max(self.state.time, int(self.clock.now()))

    def submit(self, record: Any) -> dict[str, Any]:
        """Append an external record (or the prober's lapse) if the state accepts it; returns the log entry.
        Raises Rejected. A lapse is accepted only signed by the genesis prober with valid evidence."""
        if not self._opened:
            raise RuntimeError("the registry node is not open")
        try:
            record = json.loads(json.dumps(record, allow_nan=False))  # a private plain-JSON copy
        except (TypeError, ValueError, RecursionError) as e:
            raise Rejected("malformed", "a record is plain JSON") from e
        now = self.log_time()
        self.state.check(record, now)
        if record["type"] == "publish":
            self._check_publish(record)
        elif record["type"] in ("transfer", "release") and record["snapshot"] is not None:
            self._check_snapshot_ref(record)
        entry = {"height": self.state.height + 1, "time": now, "record": record}
        self._append(entry)
        self.state.apply(record, entry["height"], now)
        self.entries.append(entry)
        for conn in self._conns:
            if conn.cursor is not None:
                conn.wake.set()
        log.info("registry +%d %s by %s", entry["height"], record["type"], record["signer"][:8])
        return entry

    # ---- documents --------------------------------------------------------------------------------
    def _load_json(self, sub: str, digest: str) -> dict[str, Any] | None:
        if not valid_hash(digest):
            return None
        path = self.root / sub / f"{digest}.json"
        try:
            return json.loads(path.read_bytes())
        except (OSError, json.JSONDecodeError):
            return None

    def doc(self, name_or_hash: str) -> dict[str, Any] | None:
        """The published document of that name ("vocab", "denylist"), or a stored document by hash."""
        if name_or_hash in DOCS:
            published = self.state.docs.get(name_or_hash)
            return self._load_json("docs", published[1]) if published else None
        return self._load_json("docs", name_or_hash)

    def put_doc(self, doc: Any) -> str:
        """Store a steward-signed vocabulary or denylist (before its publish record); returns its hash. It must be
        well-formed (`vocab.check_vocab` / `check_denylist`), and a new vocabulary must keep every kind of the
        published one unchanged ([X-38], `vocab.check_successor`). Raises Rejected."""
        name = doc_name(doc)
        if name is None:
            raise Rejected("malformed", "a document is a vocabulary (kinds) or a denylist (plots)")
        try:
            size = len(canon.canonical(doc))
        except (canon.CanonError, UnicodeError) as e:
            raise Rejected("malformed", f"no canonical encoding: {e}") from e
        if size > MAX_DOC_BYTES:
            raise Rejected("invalid", f"documents are at most {MAX_DOC_BYTES} bytes")
        problem = _doc_problem(name, doc)
        if problem:
            raise Rejected("malformed", problem)
        if doc["author"] != self.state.steward:
            raise Rejected("not_entitled", "documents are written by the steward")
        if not canon.check_signed(self.state.steward, name, doc):
            raise Rejected("bad_signature", "the steward's signature does not verify")
        try:
            (vocab.check_vocab if name == "vocab" else vocab.check_denylist)(doc, self.state.steward)
        except (vocab.VocabError, KeyError, TypeError, ValueError) as e:
            raise Rejected("malformed", f"{name}: {e}") from e
        digest = canon.digest(canon.unsigned(doc))
        path = self.root / "docs" / f"{digest}.json"
        if path.exists():
            return digest
        self._check_succession(name, doc)
        _atomic_write(path, json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        return digest

    def _check_succession(self, name: str, doc: dict[str, Any]) -> None:
        published = self.state.docs.get(name)
        if published is None:
            return
        if doc["version"] <= published[0]:
            raise Rejected("invalid", f"{name} version must be greater than the published {published[0]}")
        if name == "vocab":
            old = self._load_json("docs", published[1])
            problem = append_only_problem(old, doc) if old is not None else None
            if problem:
                raise Rejected("invalid", problem)

    def _check_snapshot_ref(self, record: dict[str, Any]) -> None:
        """A transfer or release names the snapshot the next holder builds on ([X-13]): the node must hold it, and
        it must be the holder's snapshot of that plot (put_snapshot first)."""
        snap = self.snapshot(record["snapshot"])
        if (
            not isinstance(snap, dict)
            or snap.get("plot") != record["plot"]
            or snap.get("holder") != record["signer"]
            or canon.digest(canon.unsigned(snap)) != record["snapshot"]
        ):
            raise Rejected("invalid", "the snapshot is not one of this plot by its holder (put_snapshot first)")

    def _kinds(self) -> Any:
        """The KindResolver of the published vocabulary, by the one rule of `vocab.published_kinds`."""
        published = self.state.docs.get("vocab")
        if published is None:
            return vocab.published_kinds(None, published=False)
        if self._resolver is None or self._resolver[0] != published[1]:
            doc = self._load_json("docs", published[1])
            if doc is None:
                return vocab.published_kinds(None, published=True)
            self._resolver = (published[1], vocab.published_kinds(doc, published=True))
        return self._resolver[1]

    def _check_publish(self, record: dict[str, Any]) -> None:
        doc = self._load_json("docs", record["hash"])
        if doc is None or canon.digest(canon.unsigned(doc)) != record["hash"]:
            raise Rejected("invalid", "put the document (put_doc) before publishing it")
        if doc_name(doc) != record["doc"] or doc.get("version") != record["version"]:
            raise Rejected("invalid", "the record does not match the document's name and version")
        self._check_succession(record["doc"], doc)

    # ---- snapshots --------------------------------------------------------------------------------
    def _snapshot_limit(self) -> int:
        p = self.genesis.params
        return p["info_bytes"] + p["states_bytes"] + SNAPSHOT_SLACK

    def _verify(self, snap: dict[str, Any], holder: str, plot: Plot) -> bool:
        try:
            return bool(self._check(snap, holder, plot))
        except Exception:  # a verifier must never take the node down
            log.exception("snapshot verification failed")
            return False

    def _store_snapshot(self, snap: dict[str, Any]) -> str:
        digest = canon.digest(canon.unsigned(snap))
        path = self.root / "snapshots" / f"{digest}.json"
        if not path.exists():
            _atomic_write(path, json.dumps(snap, ensure_ascii=False).encode("utf-8"))
        return digest

    def snapshot(self, digest: str) -> dict[str, Any] | None:
        return self._load_json("snapshots", digest)

    def latest_snapshot(self, plot: Plot) -> dict[str, Any] | None:
        """A ruin's kept snapshot; for a live plot the last one a probe obtained from its current holder (not one
        of a former holder: receivers verify a snapshot against the holder in the registry)."""
        plot = as_plot(plot)
        entry = self.state.plots.get(plot)
        if entry is None:
            return None
        if entry.status == "ruin":
            return self.snapshot(entry.snapshot) if entry.snapshot else None
        latest = self._latest.get(plot)
        snap = self.snapshot(latest["hash"]) if latest else None
        return snap if isinstance(snap, dict) and snap.get("holder") == entry.holder else None

    def put_snapshot(self, snap: Any) -> str:
        """Store a holder-signed snapshot of a live plot (a transfer or release refers to it); returns its hash."""
        if not isinstance(snap, dict) or not is_plot(snap.get("plot")):
            raise Rejected("malformed", "a snapshot names its plot")
        plot = as_plot(snap["plot"])
        entry = self.state.plots.get(plot)
        if entry is None or entry.status != "live":
            raise Rejected("invalid", "only snapshots of live plots are kept")
        if snap.get("holder") != entry.holder:
            raise Rejected("not_entitled", "the snapshot is not by the plot's holder")
        try:
            size = len(canon.canonical(snap))
        except (canon.CanonError, UnicodeError) as e:
            raise Rejected("malformed", f"no canonical encoding: {e}") from e
        if size > self._snapshot_limit():
            raise Rejected("invalid", "the snapshot is too large")
        if not canon.check_signed(entry.holder, "snapshot", snap):
            raise Rejected("bad_signature", "the holder's signature does not verify")
        known = (self.root / "snapshots" / f"{canon.digest(canon.unsigned(snap))}.json").exists()
        if not known:  # a snapshot the node keeps verified already; a new one is checked whole, a few a minute
            now = self.clock.now()
            recent = self._put_at.setdefault(plot, deque())
            while recent and recent[0] <= now - 60:
                recent.popleft()
            if len(recent) >= NEW_PUTS_PER_MINUTE:
                raise Rejected("rate_limited", f"at most {NEW_PUTS_PER_MINUTE} new snapshots of a plot per minute")
            recent.append(now)
            if not self._verify(snap, entry.holder, plot):
                raise Rejected("invalid", "the snapshot does not verify")
        digest = self._store_snapshot(snap)
        puts = self._puts.setdefault(plot, deque())
        if digest not in puts:
            puts.append(digest)
            if len(puts) > KEEP_PUT_SNAPSHOTS:
                self._forget([puts.popleft()])
        return digest

    def _forget(self, digests: list[str]) -> None:
        """Delete snapshots nothing refers to any more (state, latest probes, recent puts)."""
        refs: set[str] = {v["hash"] for v in self._latest.values()}
        refs |= {h for puts in self._puts.values() for h in puts}
        for e in self.state.plots.values():
            refs |= {h for h in (e.snapshot, e.offer[2] if e.offer else None) if h}
        for digest in digests:
            if digest not in refs:
                with contextlib.suppress(OSError):
                    (self.root / "snapshots" / f"{digest}.json").unlink()

    # ---- probes [X-32] ----------------------------------------------------------------------------
    def _load_latest(self) -> None:
        try:
            raw = json.loads((self.root / "latest.json").read_bytes())
        except (OSError, ValueError):
            raw = {}
        self._latest = {}
        for k, v in raw.items() if isinstance(raw, dict) else ():
            try:
                plot = parse_plot(k)
            except ValueError:
                continue
            if isinstance(v, dict) and valid_hash(v.get("hash")) and records.valid_time(v.get("time")):
                self._latest[plot] = {"hash": v["hash"], "time": v["time"]}

    def _save_latest(self) -> None:
        data = {plot_key(p): v for p, v in sorted(self._latest.items())}
        _atomic_write(self.root / "latest.json", json.dumps(data, sort_keys=True).encode())

    def _load_probes(self) -> None:
        self._probes = {}
        for path in sorted((self.root / "probes").glob("*.jsonl")):
            try:
                plot = parse_plot(path.stem)
                rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
                probes = [(t, c) for t, c in rows]
            except (OSError, ValueError, TypeError):
                log.warning("skipping unreadable probe list %s", path)
                continue
            if all(records.valid_time(t) and c in records.PROBE_CODES for t, c in probes):
                self._probes[plot] = probes
            else:
                log.warning("skipping ill-formed probe list %s", path)

    def probes(self, plot: Plot) -> list[list[Any]]:
        """The probes of a plot in its current window: [[time, code], ...] (the list behind a lapse)."""
        return [[t, c] for t, c in self._probes.get(as_plot(plot), [])]

    def evidence_probes(self, digest: str) -> list[list[Any]] | None:
        """The full probe list a lapse record's evidence hashes."""
        data = self._load_json("probes", digest)
        return data if isinstance(data, list) else None  # type: ignore[return-value]

    def _record_probe(self, plot: Plot, t: int, code: str) -> None:
        rows = self._probes.setdefault(plot, [])
        rows.append((t, code))
        entry = self.state.plots.get(plot)
        horizon = t - (self.genesis.params["lapse_s"] + 2 * self.genesis.params["probe_s"])
        floor = entry.tenure_reset if entry else t
        kept = [(pt, c) for pt, c in rows if pt >= floor and pt > horizon]
        path = self.root / "probes" / f"{plot_key(plot)}.jsonl"
        if len(kept) == len(rows):
            with open(path, "a") as f:
                f.write(json.dumps([t, code]) + "\n")
        else:
            self._probes[plot] = kept
            _atomic_write(path, "".join(json.dumps([pt, c]) + "\n" for pt, c in kept).encode())

    def _keep_latest(self, plot: Plot, snap: dict[str, Any], t: int) -> None:
        digest = self._store_snapshot(snap)
        old = self._latest.get(plot)
        self._latest[plot] = {"hash": digest, "time": t}
        self._save_latest()
        if old and old["hash"] != digest:
            self._forget([old["hash"]])

    async def _probe_one(self, plot: Plot, endpoint: str, holder: str) -> tuple[str, dict[str, Any] | None]:
        assert self._probe is not None and self._prober is not None
        try:
            async with asyncio.timeout(self.probe_timeout):
                snap = await self._probe(endpoint, plot, self._prober)
        except ProbeFailed as e:
            return e.code, None
        except TimeoutError:
            return "timeout", None
        except (OSError, aiohttp.ClientError, ConnectionError) as e:  # the plot's server cannot be reached
            log.debug("probe of %s at %s: %r", plot, endpoint, e)
            return "unreachable", None
        except Exception:  # a probe function that does not work (wrongly wired, say) must show, before plots lapse
            log.warning("probe of %s at %s failed unexpectedly", plot, endpoint, exc_info=True)
            return "unreachable", None
        if not isinstance(snap, dict) or snap.get("plot") != list(plot):
            return "bad_snapshot", None
        if snap.get("holder") != holder:
            return "wrong_holder", None
        try:
            too_large = len(canon.canonical(snap)) > self._snapshot_limit()
        except (canon.CanonError, UnicodeError, RecursionError):  # e.g. a lone surrogate the plot server sent
            too_large = True
        if too_large or not self._verify(snap, holder, plot):
            return "bad_snapshot", None
        return "ok", snap

    async def probe_once(self) -> dict[Plot, str]:
        """One probe round: every live plot whose plot and holder are not suspended; then lapse the plots whose
        evidence holds. Returns the code of each probed plot."""
        if self._probe is None or self._prober is None:
            return {}
        async with self._probe_lock:
            now = int(self.clock.now())
            targets = [
                (p, e.endpoint, e.holder)
                for p, e in sorted(self.state.plots.items())
                if e.status == "live"
                and e.endpoint
                and p not in self.state.suspended_plots
                and not self.state.is_suspended_key(e.holder, now)
            ]
            gate = asyncio.Semaphore(PROBE_CONCURRENCY)

            async def one(plot: Plot, endpoint: str, holder: str) -> tuple[str, dict[str, Any] | None]:
                async with gate:
                    try:
                        return await self._probe_one(plot, endpoint, holder)
                    except Exception:  # one plot's answer must never stop the round for every other plot
                        log.exception("probe of %s failed", plot)
                        return "bad_snapshot", None

            results = await asyncio.gather(*(one(*t) for t in targets))
            codes: dict[Plot, str] = {}
            for (plot, _endpoint, _holder), (code, snap) in zip(targets, results, strict=True):
                codes[plot] = code
                self._record_probe(plot, now, code)
                if snap is not None:
                    try:
                        self._keep_latest(plot, snap, now)
                    except (OSError, ValueError) as e:  # the probe stays ok; the node just could not keep it
                        log.error("could not keep the snapshot of %s: %s", plot, e)
            for plot in codes:
                await self._maybe_lapse(plot)
            return codes

    def _evidence(self, plot: Plot) -> tuple[dict[str, Any], list[list[Any]]] | None:
        """The compact evidence of the latest unbroken run of failed probes in the plot's tenure: back to the last
        success, or to a gap in probing (the node was down), after which a whole new window is needed."""
        entry = self.state.plots[plot]
        trail = [(t, c) for t, c in self._probes.get(plot, []) if t >= entry.tenure_reset]
        max_gap = 2 * self.genesis.params["probe_s"]
        k = len(trail)
        while k > 0 and trail[k - 1][1] != "ok" and (k == len(trail) or trail[k][0] - trail[k - 1][0] <= max_gap):
            k -= 1
        fails = trail[k:]
        if not fails:
            return None
        full = [[t, c] for t, c in fails]
        latest = self._latest.get(plot)
        kept = latest["hash"] if latest and latest.get("time", -1) >= entry.tenure_since else entry.snapshot
        evidence = {
            "first": fails[0][0],
            "last": fails[-1][0],
            "count": len(fails),
            "max_gap": max((b[0] - a[0] for a, b in itertools.pairwise(fails)), default=0),
            "codes": dict(sorted(Counter(c for _, c in fails).items())),
            "probes": canon.digest(full),
            "snapshot": kept,
        }
        return evidence, full

    async def _maybe_lapse(self, plot: Plot) -> None:
        entry = self.state.plots.get(plot)
        now = self.log_time()
        if (
            self._prober is None
            or entry is None
            or entry.status != "live"
            or plot in self.state.suspended_plots
            or self.state.is_suspended_key(entry.holder, now)
        ):
            return
        found = self._evidence(plot)
        if found is None or evidence_problem(found[0], entry.tenure_reset, now, self.genesis.params):
            return
        evidence, full = found
        _atomic_write(self.root / "probes" / f"{evidence['probes']}.json", json.dumps(full).encode())
        record = records.make("lapse", world=self.world, plot=list(plot), evidence=evidence)
        record = await records.sign_record(self._prober, record, self.state.seq.get(self._prober.public_key, 0) + 1)
        try:
            entry_ = self.submit(record)
        except Rejected as e:
            log.warning("lapse of %s refused: %s", plot, e)
            return
        log.warning("plot %s lapsed at height %d (not served since %d)", plot, entry_["height"], evidence["first"])

    async def _probe_loop(self) -> None:
        while True:
            await self.clock.sleep(self.genesis.params["probe_s"])
            try:
                await self.probe_once()
            except Exception:
                log.exception("probe round failed")

    # ---- WebSocket --------------------------------------------------------------------------------
    async def _handle(self, request: web.Request) -> web.StreamResponse:
        origin = request.headers.get("Origin")
        if origin is not None and origin not in self.allowed_origins:
            raise web.HTTPForbidden(text="the registry does not accept browser origins")
        ip = request.remote or ""
        if self._count >= self.max_connections or self._per_ip.get(ip, 0) >= self.max_per_ip:
            raise web.HTTPServiceUnavailable(text="too many connections")
        self._count += 1
        self._per_ip[ip] = self._per_ip.get(ip, 0) + 1
        ws = web.WebSocketResponse(max_msg_size=MAX_FRAME, heartbeat=30)
        conn = _Conn(ws, tokens=float(self.requests_per_s), stamp=self._monotonic())
        writer: asyncio.Task | None = None
        try:
            await ws.prepare(request)
            self._conns.add(conn)
            writer = asyncio.create_task(self._write_loop(conn))
            conn.send({"t": "hello", "world": self.world, "height": self.state.height})
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._serve(conn, msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    conn.send({"t": "err", "rid": None, "code": "bad_request", "error": "text frames only"})
                if conn.closing:
                    break
        finally:
            self._conns.discard(conn)
            self._count -= 1
            self._per_ip[ip] -= 1
            if not self._per_ip[ip]:
                del self._per_ip[ip]
            if writer:
                writer.cancel()
            if not ws.closed and ws.prepared:
                with contextlib.suppress(Exception):
                    await ws.close()
        return ws

    async def _write_loop(self, conn: _Conn) -> None:
        try:
            while not conn.closing:
                if conn.outbox:
                    await conn.ws.send_str(conn.pop())
                elif conn.cursor is not None and conn.cursor <= self.state.height:
                    entry = self.entries[conn.cursor - 1]
                    conn.cursor += 1
                    await conn.ws.send_str(json.dumps({"t": "entry", "entry": entry}, ensure_ascii=False))
                else:
                    conn.wake.clear()
                    await conn.wake.wait()
        except (ConnectionError, RuntimeError, aiohttp.ClientError):
            conn.closing = True
        if conn.closing and not conn.ws.closed:
            with contextlib.suppress(Exception):
                await conn.ws.close()

    def _take_token(self, conn: _Conn) -> bool:
        now = self._monotonic()
        conn.tokens = min(float(self.requests_per_s), conn.tokens + (now - conn.stamp) * self.requests_per_s)
        conn.stamp = now
        if conn.tokens < 1:
            return False
        conn.tokens -= 1
        return True

    def _serve(self, conn: _Conn, text: str) -> None:
        try:
            msg = json.loads(text)
        except (ValueError, RecursionError):  # JSONDecodeError is a ValueError; RecursionError: nested too deeply
            msg = None
        rid = msg.get("rid") if isinstance(msg, dict) else None
        if not isinstance(rid, str) or not 0 < len(rid) <= MAX_RID:
            rid = None  # never echo what the client sent unchecked
        if not self._take_token(conn):  # every frame counts, well-formed or not
            conn.send({"t": "err", "rid": rid, "code": "rate_limited", "error": "too many requests"})
            return
        if rid is None:
            conn.send({"t": "err", "rid": None, "code": "bad_request", "error": "requests carry a rid (<= 32 chars)"})
            return
        kind = msg.get("t")
        handler = getattr(self, f"_rq_{kind}") if isinstance(kind, str) and kind in REQUESTS else None
        if handler is None:
            conn.send({"t": "err", "rid": rid, "code": "bad_request", "error": "unknown request"})
            return
        try:
            reply = handler(conn, msg)
        except Rejected as e:
            conn.send({"t": "err", "rid": rid, "code": e.code, "error": e.message})
        except _BadRequest as e:
            conn.send({"t": "err", "rid": rid, "code": "bad_request", "error": str(e)})
        except OSError as e:
            log.error("registry request %s failed: %s", kind, e)
            conn.send({"t": "err", "rid": rid, "code": "internal", "error": "the node could not store it"})
        except Exception:  # a request must never take the connection (or the node) down
            log.exception("registry request %s failed", kind)
            conn.send({"t": "err", "rid": rid, "code": "internal", "error": "the request failed"})
        else:
            conn.send({"t": "ok", "rid": rid, **reply})

    # requests (each returns the reply's fields)
    @staticmethod
    def _plot_arg(msg: dict[str, Any], name: str = "plot") -> Plot:
        if not is_plot(msg.get(name)):
            raise _BadRequest(f"{name} must be [i, j]")
        return as_plot(msg[name])

    @staticmethod
    def _height_arg(msg: dict[str, Any], name: str, default: int) -> int:
        value = msg.get(name, default)
        if not records.int_in(value, 0, canon.MAX_SAFE):
            raise _BadRequest(f"{name} must be a non-negative integer")
        return max(1, value)

    def _rq_genesis(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        return {"genesis": self.genesis.raw}

    def _rq_plots(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        lo, hi = self._plot_arg(msg, "from"), self._plot_arg(msg, "to")
        (i0, i1), (j0, j1) = sorted((lo[0], hi[0])), sorted((lo[1], hi[1]))
        if i1 - i0 >= MAX_REGION or j1 - j0 >= MAX_REGION:
            raise _BadRequest(f"at most {MAX_REGION}x{MAX_REGION} plots per request")
        now = self.log_time()
        views = [
            self.state.view((i, j), now)
            for i in range(i0, i1 + 1)
            for j in range(j0, j1 + 1)
            if (i, j) in self.state.plots and (i, j) not in self.state.suspended_plots
        ]
        return {"plots": views}

    def _rq_plot(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        return {"plot": self.state.view(self._plot_arg(msg), self.log_time())}

    def _rq_log(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        start = self._height_arg(msg, "from", 1)
        limit = msg.get("limit", MAX_LOG_LIMIT)
        if not records.int_in(limit, 1, MAX_LOG_LIMIT + 1):
            raise _BadRequest(f"limit must be 1..{MAX_LOG_LIMIT}")
        return {"entries": self.entries[start - 1 : start - 1 + limit], "height": self.state.height}

    def _rq_submit(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        return {"entry": self.submit(msg.get("record"))}

    def _rq_subscribe(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        conn.cursor = self._height_arg(msg, "from", 1)  # the writer sends this reply first, then the entries
        return {"height": self.state.height}

    def _rq_doc(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        key = msg.get("name", msg.get("hash"))
        if not isinstance(key, str):
            raise _BadRequest("doc needs a name or a hash")
        return {"doc": self.doc(key)}

    def _rq_put_doc(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        return {"hash": self.put_doc(msg.get("doc"))}

    def _rq_snapshot(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        if "plot" in msg:
            snap = self.latest_snapshot(self._plot_arg(msg))
        elif isinstance(msg.get("hash"), str):
            snap = self.snapshot(msg["hash"])
        else:
            raise _BadRequest("snapshot needs a plot or a hash")
        if snap is not None and is_plot(snap.get("plot")) and as_plot(snap["plot"]) in self.state.suspended_plots:
            snap = None  # suspended plots are not shown
        return {"snapshot": snap}

    def _rq_put_snapshot(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        return {"hash": self.put_snapshot(msg.get("snapshot"))}

    def _rq_probes(self, conn: _Conn, msg: dict[str, Any]) -> dict[str, Any]:
        if isinstance(msg.get("hash"), str):
            return {"probes": self.evidence_probes(msg["hash"])}
        return {"probes": self.probes(self._plot_arg(msg))}
