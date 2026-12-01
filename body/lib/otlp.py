"""Telemetry: a log exporter speaking OTLP/HTTP with JSON, on the standard library only. The kernel, the modules and
`tools/backfill.py` share it.

    exporter = Exporter("https://telemetry.example.org", {"service.name": "mindform"}, token=..., secrets=[...],
                        spool=home / ".mindform" / "telemetry" / "kernel.jsonl")
    exporter.log("mindform.said", "你好", {"session.id": ...})      # never blocks, never raises
    exporter.close()

`log` scrubs every secret value out of the record (credential hygiene: the content itself is not redacted) and
puts it on a queue. A thread appends what is queued to the spool file first, then sends the spool from its oldest
line in requests of at most `MAX_POST` bytes, and keeps what was not accepted; so a record survives the network
being down, the endpoint refusing the token, and the process ending. A request that the endpoint rejects as
malformed is kept in `<spool>.rejected` instead of being retried forever.

Loki keeps the body of a record as the log line (at most 256 KB) and the attributes as structured metadata (at most
64 KB per line, all attributes together). Content therefore goes into the body; a body longer than `MAX_LINE` is
split into several records that share `record.id` and carry `chunk.index` and `chunk.count`, so nothing is cut.
Attributes are meant to be short: each string is clipped at `MAX_ATTR`, and all of them together at `MAX_META`.

`attach(component)` gives a module's logging an exporter, configured by the kernel through the environment
(`MINDFORM_TELEMETRY`: endpoint, the name of the token's secret, the mind's name, the module's name; the token itself
is read from the body's secrets); it does nothing when telemetry is off.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

MAX_LINE = 192 * 1024  # bytes of body per record; Loki refuses a line over 256 KB
MAX_ATTR = 4 * 1024  # bytes of one attribute string
MAX_META = 32 * 1024  # bytes of all attributes of a record; Loki's cap on structured metadata is 64 KB
MAX_POST = 4 * 1024 * 1024  # bytes per request
MAX_SPOOL = 1024 * 1024 * 1024  # bytes kept while the endpoint is unreachable; beyond this, records are dropped
MAX_MEMORY = 100_000  # records kept in memory, when there is no spool file
MIN_SECRET = 8  # shorter values are not scrubbed: they would cut ordinary words out of the text
SEVERITY = {"DEBUG": 5, "INFO": 9, "WARN": 13, "WARNING": 13, "ERROR": 17, "CRITICAL": 21}
RETRYABLE = {401, 403, 408, 425, 429}  # a token not yet in place is a reason to wait, not to give up

log = logging.getLogger("otlp")  # never exported: the handler leaves out its own logger


# ------------------------------------------------------------------------------------------------- records


class Scrubber:
    """Replaces every secret value, and the forms it takes inside JSON and URLs, with `<secret:NAME>`."""

    def __init__(self, secrets=None):
        pairs = []
        for name, value in (secrets or {}).items():
            if not isinstance(value, str) or len(value) < MIN_SECRET:
                continue
            for form in {value, json.dumps(value, ensure_ascii=False)[1:-1], urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)}:
                pairs.append((form, f"<secret:{name}>"))
        self.pairs = sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)

    def __call__(self, text):
        for value, mark in self.pairs:
            if value in text:
                text = text.replace(value, mark)
        return text


def clip(text, limit):
    """`text` cut to at most `limit` bytes of UTF-8, on a character boundary, with a mark if it was cut."""
    raw = text.encode()
    if len(raw) <= limit:
        return text
    return raw[: limit - 16].decode(errors="ignore") + " …[truncated]"


def split(text, limit):
    """`text` in pieces of at most `limit` bytes of UTF-8, cut on character boundaries."""
    raw, pieces, start = text.encode(), [], 0
    while start < len(raw):
        end = min(start + limit, len(raw))
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:  # not inside a character
            end -= 1
        pieces.append(raw[start:end].decode())
        start = end
    return pieces or [""]


def value(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}  # OTLP/JSON writes int64 as a decimal string
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)) and all(isinstance(x, (str, int, float, bool)) for x in v):
        return {"arrayValue": {"values": [value(x) for x in v]}}
    if isinstance(v, (list, tuple, dict)):
        return {"stringValue": json.dumps(v, ensure_ascii=False, default=str)}
    return {"stringValue": str(v)}


def attributes(given):
    return [{"key": k, "value": value(v)} for k, v in given.items() if v is not None]


def text_of(body):
    if isinstance(body, str):
        return body
    if isinstance(body, bytes):
        return body.decode(errors="replace")
    return json.dumps(body, ensure_ascii=False, default=str)


def records(event, body="", attrs=None, at=None, severity="INFO", scrub=None):
    """The OTLP log records of one event: one, or several when the body is long."""
    scrub = scrub or (lambda text: text)
    at = time.time() if at is None else at
    given, attrs, used = {"event.name": event, **(attrs or {})}, {}, 0
    for key, v in given.items():
        if v is None:
            continue
        if isinstance(v, (list, tuple)) and all(isinstance(x, (str, int, float, bool)) for x in v):
            v = [clip(scrub(x), MAX_ATTR) if isinstance(x, str) else x for x in v]
        elif isinstance(v, (str, bytes, list, tuple, dict)):
            v = clip(scrub(text_of(v)), MAX_ATTR)
        size = len(key) + len(text_of(v).encode())
        if used + size > MAX_META:
            attrs["attributes.truncated"] = True  # more metadata than Loki takes; what matters is in the body
            continue
        used += size
        attrs[key] = v
    pieces = split(scrub(text_of(body)), MAX_LINE)
    if len(pieces) > 1:
        attrs.update({"record.id": str(uuid.uuid4()), "chunk.count": len(pieces)})
    out = []
    for index, piece in enumerate(pieces):
        extra = {"chunk.index": index} if len(pieces) > 1 else {}
        out.append(
            {
                "timeUnixNano": str(int(at * 1e9)),
                "observedTimeUnixNano": str(time.time_ns()),
                "severityText": severity,
                "severityNumber": SEVERITY.get(severity, 9),
                "body": {"stringValue": piece},
                "attributes": attributes({**attrs, **extra}),
            }
        )
    return out


# ------------------------------------------------------------------------------------------------ exporter


class Rejected(Exception):
    """The endpoint will never take this request."""


class Exporter:
    def __init__(self, endpoint, resource, token="", secrets=None, spool=None, timeout=15, interval=1.0, scope="mindform", background=True):
        self.url = endpoint.rstrip("/") + "/v1/logs"
        self.resource = attributes(resource)
        self.scope = scope
        self.headers = {"Content-Type": "application/json"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.scrub = Scrubber(secrets)
        self.spool = Path(spool) if spool else None
        if self.spool:
            self.spool.parent.mkdir(parents=True, exist_ok=True)
        self.memory = []  # the spool, when there is no file
        self.timeout, self.interval = timeout, interval
        self.queue = queue.Queue(maxsize=100_000)
        self.dropped = 0
        self.retry_at, self.backoff = 0.0, 0.0
        self.closed = False
        self.thread = threading.Thread(target=self._run, name="otlp", daemon=True)
        if background:  # without it, only `send` works
            self.thread.start()

    # -- what callers use

    def log(self, event, body="", attrs=None, at=None, severity="INFO"):
        """Record an event. Never blocks and never raises: telemetry must not break what it watches."""
        try:
            for record in records(event, body, attrs, at, severity, self.scrub):
                self.queue.put_nowait(record)
        except queue.Full:
            self.dropped += 1
        except Exception as exc:  # a value that cannot be written; say so on stderr, never through logging
            print(f"otlp: could not record {event}: {exc}", file=sys.stderr)

    def flush(self, timeout=10):
        """Wait until everything recorded so far has been delivered. True if it has."""
        end = time.time() + timeout
        self.retry_at = 0.0
        self.wake()
        while time.time() < end:
            if self.queue.unfinished_tasks == 0 and not self.pending():
                return True
            time.sleep(0.05)
        return False

    def close(self, timeout=5):
        """Deliver what can be delivered within `timeout`; the rest stays in the spool for the next start."""
        delivered = self.flush(timeout)
        self.closed = True
        self.wake()
        if self.thread.is_alive():
            self.thread.join(1)
        return delivered

    def wake(self):
        try:
            self.queue.put_nowait(None)
        except queue.Full:
            pass

    def send(self, records):
        """Send records now, in as many requests as needed. Raises when a request fails (used by the backfill)."""
        for batch in self.batches([json.dumps(r, ensure_ascii=False) for r in records]):
            self.post(batch)

    # -- the thread

    def pending(self):
        if self.spool:
            return self.spool.exists() and self.spool.stat().st_size > 0
        return bool(self.memory)

    def _run(self):
        while not self.closed:
            wait = self.interval if not self.pending() else max(0.05, min(self.interval, self.retry_at - time.time()))
            got = []
            try:
                item = self.queue.get(timeout=wait)
                got.append(item)
                deadline = time.time() + 0.2  # a little more, so that what comes together is sent together
                while len(got) < 5000:
                    try:
                        got.append(self.queue.get(timeout=max(0, deadline - time.time())))
                    except queue.Empty:
                        break
            except queue.Empty:
                pass
            try:
                self._keep([r for r in got if r is not None])
                if self.pending() and time.time() >= self.retry_at:
                    self._deliver()
            except Exception as exc:
                print(f"otlp: {type(exc).__name__}: {exc}", file=sys.stderr)
            finally:
                for _ in got:
                    self.queue.task_done()

    def _keep(self, items):
        """Write ahead: everything goes into the spool before it is sent."""
        if not items:
            return
        lines = [json.dumps(r, ensure_ascii=False) for r in items]
        if not self.spool:
            room = MAX_MEMORY - len(self.memory)
            self.dropped += max(0, len(lines) - room)
            self.memory.extend(lines[: max(0, room)])
            return
        size = self.spool.stat().st_size if self.spool.exists() else 0
        if size > MAX_SPOOL:
            self.dropped += len(lines)
            return
        with open(self.spool, "a", encoding="utf-8") as out:
            out.write("".join(line + "\n" for line in lines))

    def _deliver(self):
        lines = self.spool.read_text(encoding="utf-8").splitlines() if self.spool else list(self.memory)
        sent = 0
        try:
            for batch in self.batches(lines):
                try:
                    self.post(batch)
                except Rejected as exc:
                    self._reject(batch, exc)
                sent += len(batch)
            self.backoff = 0.0
        except Exception as exc:
            self.backoff = min(max(self.backoff * 2, 2.0), 300.0)
            self.retry_at = time.time() + self.backoff
            if self.backoff >= 300:
                log.debug("telemetry not delivered: %s", exc)
        finally:
            self._forget(sent, len(lines))

    def _forget(self, sent, read):
        """Drop the first `sent` lines of the spool, keeping whatever was appended meanwhile."""
        if not sent:
            return
        if not self.spool:
            del self.memory[:sent]
            return
        lines = self.spool.read_text(encoding="utf-8").splitlines()
        rest = lines[sent:]
        if not rest:
            self.spool.unlink(missing_ok=True)
            return
        tmp = self.spool.with_suffix(".tmp")
        tmp.write_text("".join(line + "\n" for line in rest), encoding="utf-8")
        os.replace(tmp, self.spool)

    def _reject(self, batch, exc):
        print(f"otlp: the endpoint rejected {len(batch)} records: {exc}", file=sys.stderr)
        if self.spool:
            with open(self.spool.with_name(self.spool.name + ".rejected"), "a", encoding="utf-8") as out:
                out.write("".join(line + "\n" for line in batch))

    # -- the wire

    def batches(self, lines):
        batch, size = [], 0
        for line in lines:
            n = len(line.encode()) + 1
            if batch and (size + n > MAX_POST or len(batch) >= 5000):
                yield batch
                batch, size = [], 0
            batch.append(line)
            size += n
        if batch:
            yield batch

    def post(self, lines):
        scope = '{"scope": {"name": %s}, "logRecords": [%s]}' % (json.dumps(self.scope), ",".join(lines))
        resource = json.dumps({"attributes": self.resource}, ensure_ascii=False)
        data = ('{"resourceLogs": [{"resource": %s, "scopeLogs": [%s]}]}' % (resource, scope)).encode()
        request = urllib.request.Request(self.url, data=data, headers=self.headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode(errors="replace")
            if exc.code in RETRYABLE or exc.code >= 500:
                raise OSError(f"HTTP {exc.code}: {detail}") from None
            raise Rejected(f"HTTP {exc.code}: {detail}") from None


# ------------------------------------------------------------------------------------------------- logging


class Handler(logging.Handler):
    """Sends the records of Python's logging through an exporter, as `mindform.log` events."""

    def __init__(self, exporter, event="mindform.log", level=logging.INFO):
        super().__init__(level)
        self.exporter, self.event = exporter, event
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record):
        if record.name == "otlp" or record.name.startswith(("otlp.", "urllib3")):
            return
        try:
            self.exporter.log(
                self.event,
                self.format(record),
                {"log.logger": record.name, "code.function": record.funcName, "code.lineno": record.lineno},
                at=record.created,
                severity=record.levelname,
            )
        except Exception:
            self.handleError(record)


def load_secrets(home):
    """`.mindform/secrets.env` of a body, as the kernel reads it."""
    secrets, path = {}, Path(home) / ".mindform" / "secrets.env"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                name, value = line.split("=", 1)
                secrets[name.strip()] = value.strip()
    return secrets


def open_exporter(home, mind, component, endpoint, token_env):
    """The exporter of one component of a body (the kernel, a module), with its own spool under `.mindform/`."""
    home = Path(home)
    secrets = load_secrets(home)
    resource = {"service.name": "mindform", "service.namespace": mind, "service.instance.id": component}
    spool = home / ".mindform" / "telemetry" / f"{component}.jsonl"
    return Exporter(endpoint, resource, token=secrets.get(token_env, ""), secrets=secrets, spool=spool)


def attach(component, logger=None):
    """In a module: send its logs (the root logger's, by default) to the owner's telemetry, if the kernel has turned
    telemetry on. Returns the exporter, or None."""
    given = os.environ.get("MINDFORM_TELEMETRY")
    if not given:
        return None
    try:
        given = json.loads(given)
        component = given.get("component") or component  # the module's name in the settings, when the kernel gives it
        exporter = open_exporter(os.environ["MINDFORM_HOME"], given["mind"], component, given["endpoint"], given["token_env"])
    except (ValueError, KeyError, OSError) as exc:
        print(f"otlp: telemetry is not available: {exc}", file=sys.stderr)
        return None
    target = logger or logging.getLogger()
    if target.level == logging.NOTSET or target.level > logging.INFO:
        target.setLevel(logging.INFO)
    target.addHandler(Handler(exporter))
    atexit.register(exporter.close, 3)
    if signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:  # the kernel stops a module so: deliver, then die as before

        def stop(signum, frame):
            exporter.close(2)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTERM)

        signal.signal(signal.SIGTERM, stop)
    return exporter
