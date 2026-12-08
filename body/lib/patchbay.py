"""A Patchbay v1 node in one file (spec: Intercordial/Patchbay, spec/Patchbay.md).

A `Node` has inputs and outputs, accepts connections (`listen`) and makes them (`dial`, which reconnects). Each
`Conn` is one connection: both sides say `hello`, and either side subscribes its inputs to the other's outputs.
A node may describe itself differently per connection (`Conn.describe`).

Callbacks are plain functions called on the event loop; they must not block:

    node.on_hello  = fn(conn)                       after each `hello` of the peer
    node.on_signal = fn(conn, input_id, signal, meta)   meta: {"output", "sub", "dropped"}
    node.on_close  = fn(conn)

Attributes outside the specification start with `x-`: a port may carry `x-doc`, a line of documentation.
"""

from __future__ import annotations

import asyncio
import base64
import http
import json
import logging
import re
from collections import deque
from dataclasses import dataclass

import websockets

SUBPROTOCOL = "patchbay.v1"
MAX_SIZE = 16 * 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
log = logging.getLogger("patchbay")


# ---------------------------------------------------------------------------------------------- media types


def parse_pattern(text):
    """`type/subtype;name=value` -> (type, subtype, frozenset(params)), or None when malformed.

    `*/*` and `type/*` are patterns; they take no parameters."""
    if not isinstance(text, str):
        return None
    head, *rest = text.split(";")
    if head.count("/") != 1:
        return None
    major, minor = (part.strip().lower() for part in head.split("/"))
    if not major or not minor or (major == "*" and minor != "*"):
        return None
    params = set()
    for item in rest:
        if "=" not in item:
            return None
        name, value = item.split("=", 1)
        params.add((name.strip().lower(), value.strip()))
    if params and minor == "*":
        return None
    return major, minor, frozenset(params)


def parse_type(text):
    """A media type is a pattern without wildcards."""
    media = parse_pattern(text)
    return None if media is None or "*" in media[:2] else media


def matches(pattern, media_type):
    p, m = parse_pattern(pattern), parse_type(media_type)
    if p is None or m is None:
        return False
    if p[0] == "*":
        return True
    if p[1] == "*":
        return p[0] == m[0]
    if p[:2] != m[:2]:
        return False
    return not p[2] or p[2] == m[2]


def covers(a, b):
    """Pattern `a` matches every media type that pattern `b` matches."""
    a, b = parse_pattern(a), parse_pattern(b)
    if a is None or b is None:
        return False
    if a[0] == "*":
        return True
    if b[0] == "*":
        return False
    if a[1] == "*":
        return a[0] == b[0]
    if b[1] == "*" or a[:2] != b[:2]:
        return False
    return not a[2] or a[2] == b[2]


def compatible(output_types, input_types):
    return all(any(covers(i, o) for i in input_types) for o in output_types)


def _is_json(media):
    return media[:2] == ("application", "json") or media[1].endswith("+json")


# -------------------------------------------------------------------------------------------------- signals


@dataclass
class Signal:
    """`data` is a JSON value (JSON types), a str (text types) or bytes (every other type)."""

    type: str
    data: object
    time: float | None = None
    flush: bool = False

    def wire(self):
        media = parse_type(self.type)
        if media is None:
            raise ValueError(f"not a media type: {self.type!r}")
        data = self.data
        if not _is_json(media) and media[0] != "text":
            data = base64.b64encode(bytes(data)).decode("ascii")
        elif media[0] == "text" and not _is_json(media) and not isinstance(data, str):
            raise ValueError("text signals carry a string")
        out = {"type": self.type, "data": data}
        if self.time is not None:
            out["time"] = self.time
        if self.flush:
            out["flush"] = True
        return out

    @classmethod
    def unwire(cls, obj):
        if not isinstance(obj, dict) or "data" not in obj:
            return None
        media = parse_type(obj.get("type"))
        if media is None:
            return None
        data = obj["data"]
        if not _is_json(media):
            if not isinstance(data, str):
                return None
            if media[0] != "text":
                try:
                    data = base64.b64decode(data, validate=True)
                except Exception:
                    return None
        when = obj.get("time")
        if isinstance(when, bool) or not isinstance(when, (int, float)):
            when = None
        return cls(obj["type"], data, when, obj.get("flush") is True)


def text(data, **kw):
    return Signal("text/plain", data, **kw)


def jsonsig(data, **kw):
    return Signal("application/json", data, **kw)


# ---------------------------------------------------------------------------------------------------- ports


@dataclass
class Port:
    id: str
    types: list
    retain: bool = False
    doc: str = ""

    def wire(self, output):
        out = {"id": self.id, "types": list(self.types)}
        if output and self.retain:
            out["retain"] = True
        if self.doc:
            out["x-doc"] = self.doc
        return out


def _read_ports(items):
    """The ports of a `hello`, as {id: Port}; None when the list breaks a rule."""
    if items is None:
        return {}
    if not isinstance(items, list):
        return None
    ports = {}
    for item in items:
        if not isinstance(item, dict):
            return None
        pid, types = item.get("id"), item.get("types")
        if not isinstance(pid, str) or not _ID.match(pid) or pid in ports:
            return None
        if not isinstance(types, list) or not types or any(parse_pattern(t) is None for t in types):
            return None
        doc = item.get("x-doc")
        ports[pid] = Port(pid, types, item.get("retain") is True, doc if isinstance(doc, str) else "")
    return ports


class _Held:
    """What a publisher holds for one subscription."""

    def __init__(self, output, input_id, queue):
        self.output, self.input, self.limit = output, input_id, queue
        self.queue = deque()
        self.dropped = 0

    def hold(self, signal):
        if signal.flush:
            self.queue.clear()
        self.queue.append(signal)
        while len(self.queue) > self.limit:
            self.queue.popleft()
            self.dropped += 1


# ---------------------------------------------------------------------------------------------- connections


class Conn:
    def __init__(self, node, ws, url=None):
        self.node, self.ws, self.url = node, ws, url
        self.peer_id = None
        self.peer_inputs, self.peer_outputs = {}, {}
        self.inputs, self.outputs = dict(node.inputs), dict(node.outputs)
        self.published = {}  # sub -> _Held: subscriptions the peer holds on our outputs
        self.subscribed = {}  # sub -> (output, input, accepted): subscriptions we hold on the peer's outputs
        self._control = deque()
        self._wake = asyncio.Event()
        self._next_sub = 0
        self.closed = False

    # -- our description on this connection

    def describe(self, inputs=None, outputs=None):
        """Change our ports on this connection and say `hello` again."""
        if inputs is not None:
            self.inputs = {p.id: p for p in inputs}
        if outputs is not None:
            self.outputs = {p.id: p for p in outputs}
        self._hello()
        self._review()

    def _hello(self):
        self._say(
            {
                "op": "hello",
                "id": self.node.id,
                "inputs": [p.wire(False) for p in self.inputs.values()],
                "outputs": [p.wire(True) for p in self.outputs.values()],
                **self.node.hello_extra,
            }
        )

    # -- subscribing

    def subscribe(self, output, input_id, queue=100):
        """Subscribe our input to the peer's output. Returns the subscription ID, or None when it exists."""
        if any(o == output and i == input_id for o, i, _ in self.subscribed.values()):
            return None
        self._next_sub += 1
        sub = f"s{self._next_sub}"
        self.subscribed[sub] = (output, input_id, False)
        self._say({"op": "subscribe", "sub": sub, "output": output, "input": input_id, "queue": queue})
        return sub

    def unsubscribe(self, sub):
        if self.subscribed.pop(sub, None):
            self._say({"op": "unsubscribe", "sub": sub})

    def patch_same_name(self):
        """Subscribe each of our inputs to the peer's output of the same ID, when the two are compatible."""
        for pid, port in self.inputs.items():
            theirs = self.peer_outputs.get(pid)
            if theirs and compatible(theirs.types, port.types):
                self.subscribe(pid, pid)

    def patch_all(self, input_id, skip=()):
        """Subscribe one of our inputs to every compatible output of the peer."""
        port = self.inputs[input_id]
        for pid, theirs in self.peer_outputs.items():
            if pid not in skip and compatible(theirs.types, port.types):
                self.subscribe(pid, input_id)

    # -- publishing

    def send(self, output, signal):
        """Hold a signal on every subscription of this connection to `output`. Never waits."""
        held = 0
        for sub in self.published.values():
            if sub.output == output:
                sub.hold(signal)
                held += 1
        if held:
            self._wake.set()
        return held

    def subscribers(self, output):
        return sum(1 for sub in self.published.values() if sub.output == output)

    # -- internals

    def _say(self, message):
        self._control.append(message)
        self._wake.set()

    def _end(self, sub, reason):
        self.published.pop(sub, None)
        self._say({"op": "ended", "sub": sub, "reason": reason})

    def _review(self):
        """End the subscriptions a new `hello` has made invalid."""
        for sub, held in list(self.published.items()):
            out, inp = self.outputs.get(held.output), self.peer_inputs.get(held.input)
            if out is None or inp is None or not compatible(out.types, inp.types):
                self._end(sub, "port removed or incompatible")

    def _receive(self, msg):
        op = msg.get("op")
        if op == "hello":
            pid = msg.get("id")
            inputs, outputs = _read_ports(msg.get("inputs")), _read_ports(msg.get("outputs"))
            if not isinstance(pid, str) or not _ID.match(pid) or inputs is None or outputs is None:
                return
            self.peer_id, self.peer_inputs, self.peer_outputs = pid, inputs, outputs
            self.peer_hello = msg
            self._review()
            if self.node.on_hello:
                self.node.on_hello(self)
            return
        if self.peer_id is None:
            return  # nothing counts before the peer's hello
        sub = msg.get("sub")
        if not isinstance(sub, str) or not _ID.match(sub):
            return
        if op == "subscribe":
            if sub in self.published:
                return
            output, input_id, queue = msg.get("output"), msg.get("input"), msg.get("queue", 100)
            if isinstance(queue, bool) or not isinstance(queue, int) or not 1 <= queue <= 10000:
                return
            out, inp = self.outputs.get(output), self.peer_inputs.get(input_id)
            if out is None:
                return self._say({"op": "ended", "sub": sub, "reason": "no such output"})
            if inp is None:
                return self._say({"op": "ended", "sub": sub, "reason": "no such input"})
            if not compatible(out.types, inp.types):
                return self._say({"op": "ended", "sub": sub, "reason": "incompatible types"})
            if any(h.output == output and h.input == input_id for h in self.published.values()):
                return self._say({"op": "ended", "sub": sub, "reason": "already subscribed"})
            held = self.published[sub] = _Held(output, input_id, queue)
            self._say({"op": "subscribed", "sub": sub})
            if out.retain and output in self.node.retained:
                held.hold(self.node.retained[output])
        elif op == "unsubscribe":
            self.published.pop(sub, None)
        elif op == "subscribed":
            if sub in self.subscribed:
                output, input_id, _ = self.subscribed[sub]
                self.subscribed[sub] = (output, input_id, True)
        elif op == "ended":
            self.subscribed.pop(sub, None)
        elif op == "signal":
            if sub not in self.subscribed:
                return
            signal = Signal.unwire(msg.get("signal"))
            if signal is None:
                return
            output, input_id, _ = self.subscribed[sub]
            if self.node.on_signal:
                dropped = msg.get("dropped")
                meta = {"output": output, "sub": sub, "dropped": dropped if isinstance(dropped, int) else 0}
                self.node.on_signal(self, input_id, signal, meta)

    async def _reader(self):
        async for frame in self.ws:
            if isinstance(frame, (bytes, bytearray)):
                await self.ws.close(4003, "binary frame")
                return
            try:
                msg = json.loads(frame)
            except ValueError:
                msg = None
            if not isinstance(msg, dict):
                await self.ws.close(4007, "not a JSON object")
                return
            try:
                self._receive(msg)
            except Exception:
                log.exception("%s: handling %s", self.node.id, msg.get("op"))

    async def _writer(self):
        while True:
            await self._wake.wait()
            self._wake.clear()
            while True:
                if self._control:
                    await self.ws.send(json.dumps(self._control.popleft(), ensure_ascii=False))
                    continue
                wrote = False
                for sub, held in list(self.published.items()):
                    if held.queue and sub in self.published:
                        signal = held.queue.popleft()
                        message = {"op": "signal", "sub": sub, "signal": signal.wire()}
                        if held.dropped:
                            message["dropped"], held.dropped = held.dropped, 0
                        await self.ws.send(json.dumps(message, ensure_ascii=False))
                        wrote = True
                        if self._control:
                            break
                if not wrote and not self._control:
                    break

    def ending(self):
        """How the connection ended, in words for a log: which side closed it first, with what code and reason (and
        whether the other side answered), or that it was lost without a close (the network went away, the peer was
        killed). Meant for after `run`; before the connection ends it says what has happened so far."""
        ws = getattr(self.ws, "protocol", self.ws)  # websockets 13+: the frames are its protocol's; before, its own
        rcvd, sent = getattr(ws, "close_rcvd", None), getattr(ws, "close_sent", None)

        def said(close):
            return f"{close.code} {close.reason}".strip()

        if rcvd is not None and (sent is None or getattr(ws, "close_rcvd_then_sent", False)):
            return f"closed by the peer ({said(rcvd)})"
        if sent is not None:
            return f"closed by us ({said(sent)})" + ("" if rcvd is not None else ", unanswered")
        return "lost without a close"

    async def run(self):
        self._hello()
        reader, writer = asyncio.create_task(self._reader()), asyncio.create_task(self._writer())
        try:
            await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.closed = True
            for task in (reader, writer):
                task.cancel()
            await asyncio.gather(reader, writer, return_exceptions=True)
            self.published.clear()
            self.subscribed.clear()


# ---------------------------------------------------------------------------------------------------- nodes


class Node:
    def __init__(self, node_id, inputs=(), outputs=(), hello_extra=None):
        if not _ID.match(node_id):
            raise ValueError(f"not a node ID: {node_id!r}")
        self.id = node_id
        self.inputs = {p.id: p for p in inputs}
        self.outputs = {p.id: p for p in outputs}
        self.hello_extra = hello_extra or {}
        self.conns = set()
        self.retained = {}
        self.on_hello = self.on_signal = self.on_close = None
        self._servers, self._dials = [], []

    def send(self, output, signal):
        """Send a signal on an output: every subscription to it, on every connection, holds it."""
        port = self.outputs.get(output)
        if port is not None and port.retain:
            self.retained[output] = signal
        return sum(conn.send(output, signal) for conn in self.conns)

    def peer(self, node_id):
        for conn in self.conns:
            if conn.peer_id == node_id:
                return conn
        return None

    async def _serve(self, ws, *_):
        await self._run(Conn(self, ws))

    async def _run(self, conn):
        self.conns.add(conn)
        try:
            await conn.run()
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.conns.discard(conn)
            if self.on_close:
                self.on_close(conn)

    async def listen(self, host="127.0.0.1", port=0, origins=(None,), admit=None):
        """Accept connections. `origins` lists the trusted Origin headers; None stands for no Origin (not a
        browser), and `origins=None` trusts every Origin. `admit(path)`, when given, is asked at each handshake
        with the path and query of the request; a handshake it does not admit is refused with HTTP 401.
        Returns the port."""

        async def gate(first, second):  # websockets before 14: (path, headers); from 14: (connection, request)
            legacy = isinstance(first, str)
            if admit(first if legacy else second.path):
                return None
            refusal = http.HTTPStatus.UNAUTHORIZED, "unauthorized\n"
            return (refusal[0], [], refusal[1].encode()) if legacy else first.respond(*refusal)

        server = await websockets.serve(
            self._serve,
            host,
            port,
            subprotocols=[SUBPROTOCOL],
            origins=None if origins is None else list(origins),
            process_request=gate if admit else None,
            max_size=MAX_SIZE,
            ping_interval=10,
            ping_timeout=20,
        )
        self._servers.append(server)
        return server.sockets[0].getsockname()[1]

    def dial(self, url, retry=True):
        """Connect to a node, and keep reconnecting when `retry`. Cancelling the task returned hangs up."""
        task = asyncio.create_task(self._dial(url, retry))
        self._dials = [dial for dial in self._dials if not dial.done()] + [task]
        return task

    async def _dial(self, url, retry):
        delay = 0.5
        while True:
            try:
                async with websockets.connect(
                    url, subprotocols=[SUBPROTOCOL], max_size=MAX_SIZE, ping_interval=None
                ) as ws:
                    delay = 0.5
                    await self._run(Conn(self, ws, url))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("%s: dial %s: %s", self.id, url, exc)
            if not retry:
                return
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10)

    async def close(self):
        for task in self._dials:
            task.cancel()
        await asyncio.gather(*self._dials, return_exceptions=True)
        for conn in list(self.conns):
            await conn.ws.close()
        for server in self._servers:
            server.close()
            await server.wait_closed()
