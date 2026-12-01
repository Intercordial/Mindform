"""Connections to Nostr relays (NIP-01, with NIP-42 AUTH), for the gate module.

A `Pool` keeps one connection per relay URL and reconnects. Every connection subscribes to the gift wraps for the
pool's keys, authenticating as each of them when the relay asks; `publish` sends an event to some relays and
returns what each said; `query` asks the connected relays once and gathers what they hold.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time

import nostr
import websockets

log = logging.getLogger("gate.relays")
MAX_SIZE = 1024 * 1024


class Conn:
    def __init__(self, pool, url):
        self.pool, self.url = pool, url
        self.ws = None
        self.authed = asyncio.Event()
        self.waiting = {}  # event ID -> future of (ok, message)
        self.queries = {}  # subscription ID -> (list of events, future)
        self.task = asyncio.create_task(self.run())

    @property
    def up(self):
        return self.ws is not None

    async def run(self):
        delay = 1
        while True:
            try:
                async with websockets.connect(self.url, max_size=MAX_SIZE, ping_interval=30, open_timeout=10) as ws:
                    self.ws, delay = ws, 1
                    log.info("connected to %s", self.url)
                    listening = asyncio.create_task(self.listen(ws))
                    try:
                        await self.subscribe()
                        if self.pool.on_connect:
                            self.pool.on_connect(self)
                        await listening
                    finally:
                        listening.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.info("%s: %s", self.url, exc)
            finally:
                self.ws = None
                self.authed.clear()
                for future in self.waiting.values():
                    if not future.done():
                        future.set_result((False, "error: the connection closed"))
                for _, future in self.queries.values():
                    if not future.done():
                        future.set_result(None)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def send(self, message):
        await self.ws.send(json.dumps(message, ensure_ascii=False))

    async def subscribe(self):
        """Wait a moment for the relay to ask for AUTH, then subscribe to the wraps for our keys."""
        try:
            await asyncio.wait_for(self.authed.wait(), 1.5)
        except asyncio.TimeoutError:
            pass
        since = self.pool.since() - nostr.TWO_DAYS - 600
        await self.send(["REQ", "gate", {"kinds": [nostr.KIND_WRAP], "#p": self.pool.keys(), "since": since}])

    async def authenticate(self, challenge):
        replies = []
        for sk in self.pool.secret_keys():
            event = nostr.sign_event(sk, 22242, "", [["relay", self.url], ["challenge", challenge]])
            replies.append(self.expect(event["id"]))
            await self.send(["AUTH", event])
        results = await asyncio.gather(*(asyncio.wait_for(r, 10) for r in replies), return_exceptions=True)
        if any(isinstance(r, tuple) and r[0] for r in results):
            self.authed.set()
        else:
            log.warning("%s refused our AUTH: %s", self.url, results)

    def expect(self, event_id):
        future = asyncio.get_running_loop().create_future()
        self.waiting[event_id] = future
        return future

    async def listen(self, ws):
        async for raw in ws:
            try:
                message = json.loads(raw)
                verb = message[0]
                if verb == "EVENT":
                    sub, event = message[1], message[2]
                    if sub in self.queries:
                        self.queries[sub][0].append(event)
                    elif sub == "gate":
                        self.pool.on_event(self, event)
                elif verb == "EOSE":
                    if message[1] in self.queries:
                        events, future = self.queries[message[1]]
                        if not future.done():
                            future.set_result(events)
                elif verb == "OK":
                    future = self.waiting.pop(message[1], None)
                    if future and not future.done():
                        future.set_result((bool(message[2]), message[3] if len(message) > 3 else ""))
                elif verb == "AUTH":
                    asyncio.create_task(self.authenticate(message[1]))
                elif verb == "CLOSED":
                    reason = message[2] if len(message) > 2 else ""
                    if message[1] in self.queries:
                        _, future = self.queries[message[1]]
                        if not future.done():
                            future.set_result([])
                    elif message[1] == "gate":
                        log.warning("%s closed our subscription: %s", self.url, reason)
                        if reason.startswith("auth-required"):
                            asyncio.create_task(self.resubscribe())
                elif verb == "NOTICE":
                    log.info("%s says: %s", self.url, message[1])
            except (ValueError, IndexError, TypeError, KeyError) as exc:
                log.info("%s sent something unreadable: %s", self.url, exc)

    async def resubscribe(self):
        try:
            await asyncio.wait_for(self.authed.wait(), 10)
            await self.subscribe()
        except Exception as exc:
            log.info("%s: resubscribing failed: %s", self.url, exc)

    async def publish(self, event, timeout):
        if not self.up:
            return False, "error: not connected"
        future = self.expect(event["id"])
        try:
            await self.send(["EVENT", event])
            ok, message = await asyncio.wait_for(future, timeout)
            if not ok and message.startswith("auth-required"):
                await asyncio.wait_for(self.authed.wait(), timeout)
                future = self.expect(event["id"])
                await self.send(["EVENT", event])
                ok, message = await asyncio.wait_for(future, timeout)
            return ok, message
        except asyncio.TimeoutError:
            return False, "error: no answer"
        except Exception as exc:
            return False, f"error: {exc}"
        finally:
            self.waiting.pop(event["id"], None)

    async def query(self, filt, timeout):
        if not self.up:
            return []
        sub = "q" + secrets.token_hex(6)
        future = asyncio.get_running_loop().create_future()
        self.queries[sub] = ([], future)
        try:
            await self.send(["REQ", sub, filt])
            return await asyncio.wait_for(future, timeout) or []
        except Exception:
            return list(self.queries[sub][0])
        finally:
            self.queries.pop(sub, None)
            if self.up:
                try:
                    await self.send(["CLOSE", sub])
                except Exception:
                    pass

    async def close(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


class Pool:
    """`secret_keys()` -> the keys to receive for; `on_event(conn, event)` for each gift wrap that arrives;
    `on_connect(conn)` after each (re)connection; `since()` -> when we last listened."""

    def __init__(self, secret_keys, on_event, since=lambda: int(time.time()), on_connect=None):
        self.secret_keys, self.on_event, self.since, self.on_connect = secret_keys, on_event, since, on_connect
        self.conns = {}

    def keys(self):
        return [nostr.public_key(sk) for sk in self.secret_keys()]

    def ensure(self, urls):
        for url in urls:
            if url and url not in self.conns:
                self.conns[url] = Conn(self, url)

    async def publish(self, event, urls, timeout=10):
        """-> {url: (ok, message)}. Waits for a connection that is still being made, within the timeout."""
        self.ensure(urls)
        deadline = time.monotonic() + timeout

        async def one(url):
            conn = self.conns[url]
            while not conn.up and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
            return url, await conn.publish(event, max(0.5, deadline - time.monotonic()))

        return dict(await asyncio.gather(*(one(url) for url in dict.fromkeys(urls))))

    async def query(self, filt, timeout=3):
        """Every event that the connected relays hold for the filter, without repeats."""
        found = {}
        for events in await asyncio.gather(*(c.query(filt, timeout) for c in self.conns.values())):
            for event in events:
                if isinstance(event, dict) and "id" in event:
                    found[event["id"]] = event
        return list(found.values())

    async def close(self):
        await asyncio.gather(*(c.close() for c in self.conns.values()))
