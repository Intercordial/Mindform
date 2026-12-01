#!/usr/bin/env python3
"""A small Nostr relay for Mindforms and their people: NIP-01, NIP-11, NIP-40 and NIP-42, kept in SQLite.

Policy (the file given with --policy, JSON, read again whenever it changes):

    {"members": ["npub1...", ...],          the keys the relay serves; empty: everyone
     "kinds": [1059, 10050, 30570, ...],    the kinds it keeps; empty: every kind
     "url": "wss://relay.example.org"}      its own URL, checked in AUTH; empty: not checked

- A gift wrap (kind 1059) is accepted only when it is addressed (`p`) to a member; every other kind only when a
  member signed it. Ephemeral kinds (20000-29999) are passed on, not kept.
- Gift wraps are read only by their recipient: a REQ that may match kind 1059 must be authenticated (NIP-42)
  and name in `#p` only keys it authenticated as. Everything else is public: anyone may check a certificate.

    relay.py --listen 0.0.0.0:7447 --db /data/relay.db --policy /data/policy.json
"""

from __future__ import annotations

import argparse
import asyncio
import http
import json
import logging
import os
import secrets
import sqlite3
import sys
import time
from pathlib import Path

import websockets

try:
    import nostr
except ImportError:  # in the repository: the body's library
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "body" / "lib"))
    import nostr

log = logging.getLogger("relay")
MAX_EVENT = 256 * 1024
MAX_SUBS, MAX_LIMIT = 32, 500
DEFAULT_KINDS = [0, nostr.KIND_WRAP, 10050, nostr.KIND_DELEGATION, nostr.KIND_REVOCATION, nostr.KIND_SUCCESSION, 22242]


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, pubkey TEXT, kind INTEGER, created_at INTEGER,
                                               expires INTEGER, raw TEXT);
            CREATE TABLE IF NOT EXISTS tags (id TEXT, name TEXT, value TEXT);
            CREATE INDEX IF NOT EXISTS tags_value ON tags (name, value);
            CREATE INDEX IF NOT EXISTS events_kind ON events (kind, pubkey);
            """
        )

    def put(self, event):
        """Keep an event; replaceable and addressable ones replace older ones. -> False when it was not newer."""
        kind, d = event["kind"], nostr.tag(event, "d") or ""
        if kind in (0, 3) or 10000 <= kind < 20000 or 30000 <= kind < 40000:
            rows = self.db.execute("SELECT id, created_at, raw FROM events WHERE pubkey=? AND kind=?", (event["pubkey"], kind)).fetchall()
            for old_id, created, raw in rows:
                if kind >= 30000 and (nostr.tag(json.loads(raw), "d") or "") != d:
                    continue
                if (created, old_id) >= (event["created_at"], event["id"]):
                    return False
                self.db.execute("DELETE FROM events WHERE id=?", (old_id,))
                self.db.execute("DELETE FROM tags WHERE id=?", (old_id,))
        expires = nostr.tag(event, "expiration")
        cur = self.db.execute(
            "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?)",
            (event["id"], event["pubkey"], kind, event["created_at"], int(expires) if expires and expires.isdigit() else None, json.dumps(event)),
        )
        if cur.rowcount:
            self.db.executemany(
                "INSERT INTO tags VALUES (?,?,?)", [(event["id"], t[0], t[1]) for t in event["tags"] if len(t) > 1 and len(t[0]) == 1]
            )
        self.db.commit()
        return bool(cur.rowcount)

    def query(self, filt):
        sql, args = ["SELECT raw FROM events WHERE (expires IS NULL OR expires > ?)"], [int(time.time())]
        for field, column in (("ids", "id"), ("authors", "pubkey"), ("kinds", "kind")):
            if field in filt:
                sql.append(f"AND {column} IN ({','.join('?' * len(filt[field]))})")
                args += filt[field]
        for key, values in filt.items():
            if key.startswith("#") and len(key) == 2:
                sql.append(f"AND id IN (SELECT id FROM tags WHERE name=? AND value IN ({','.join('?' * len(values))}))")
                args += [key[1], *values]
        if "since" in filt:
            sql.append("AND created_at >= ?")
            args.append(filt["since"])
        if "until" in filt:
            sql.append("AND created_at <= ?")
            args.append(filt["until"])
        sql.append("ORDER BY created_at DESC LIMIT ?")
        args.append(min(int(filt.get("limit", MAX_LIMIT)), MAX_LIMIT))
        return [json.loads(raw) for (raw,) in self.db.execute(" ".join(sql), args)]


def matches(filt, event):
    if "ids" in filt and event["id"] not in filt["ids"]:
        return False
    if "authors" in filt and event["pubkey"] not in filt["authors"]:
        return False
    if "kinds" in filt and event["kind"] not in filt["kinds"]:
        return False
    if "since" in filt and event["created_at"] < filt["since"]:
        return False
    if "until" in filt and event["created_at"] > filt["until"]:
        return False
    for key, values in filt.items():
        if key.startswith("#") and len(key) == 2:
            if not any(len(t) > 1 and t[0] == key[1] and t[1] in values for t in event["tags"]):
                return False
    return True


def well_formed_filter(filt):
    if not isinstance(filt, dict):
        return False
    for key, value in filt.items():
        if key in ("ids", "authors", "kinds") or (key.startswith("#") and len(key) == 2):
            if not isinstance(value, list) or len(value) > 1000:
                return False
        elif key in ("since", "until", "limit"):
            if not isinstance(value, int):
                return False
    return all(isinstance(k, int) for k in filt.get("kinds", [])) and all(
        isinstance(v, str) for key, values in filt.items() if key in ("ids", "authors") or key.startswith("#") for v in values
    )


class Policy:
    def __init__(self, path):
        self.path, self.mtime = path, None
        self.members, self.kinds, self.url = set(), set(DEFAULT_KINDS), ""
        self.load()

    def load(self):
        if not self.path:
            return
        try:
            mtime = os.stat(self.path).st_mtime
            if mtime == self.mtime:
                return
            given = json.loads(Path(self.path).read_text())
            self.members = {nostr.pubkey_hex(m) for m in given.get("members", [])}
            self.kinds = set(given.get("kinds") or DEFAULT_KINDS)
            self.url = given.get("url", "")
            self.mtime = mtime
            log.info("policy: %d members, kinds %s", len(self.members), sorted(self.kinds))
        except (OSError, ValueError) as exc:
            log.warning("policy %s not taken: %s", self.path, exc)

    def admits(self, event):
        """-> None, or why the event is refused."""
        self.load()
        if self.kinds and event["kind"] not in self.kinds:
            return "blocked: this relay does not keep that kind"
        if not self.members:
            return None
        if event["kind"] == nostr.KIND_WRAP:
            if not any(len(t) > 1 and t[0] == "p" and t[1] in self.members for t in event["tags"]):
                return "blocked: not addressed to a member of this relay"
        elif event["pubkey"] not in self.members:
            return "blocked: not a member of this relay"
        return None


class Relay:
    def __init__(self, db=":memory:", policy=None):
        self.store, self.policy = Store(db), Policy(policy)
        self.clients = {}  # id -> {"ws", "subs", "authed", "challenge"}
        self.servers = []

    async def listen(self, host="127.0.0.1", port=0):
        async def info(first, second):  # websockets before 14: (path, headers); from 14: (connection, request)
            headers = second if isinstance(first, str) else second.headers
            if "upgrade" in headers.get("Connection", "").lower():
                return None
            doc = {"name": "mindform-relay", "software": "mindform", "supported_nips": [1, 11, 40, 42, 59],
                   "limitation": {"auth_required": False, "max_message_length": MAX_EVENT, "max_subscriptions": MAX_SUBS}}  # fmt: skip
            body = json.dumps(doc).encode()
            reply = (http.HTTPStatus.OK, [("Content-Type", "application/nostr+json"), ("Access-Control-Allow-Origin", "*")], body)
            if isinstance(first, str):
                return reply
            response = first.respond(http.HTTPStatus.OK, body.decode())
            response.headers["Content-Type"] = "application/nostr+json"
            return response

        server = await websockets.serve(self.serve, host, port, process_request=info, max_size=MAX_EVENT + 1024, ping_interval=30)
        self.servers.append(server)
        return server.sockets[0].getsockname()[1]

    async def close(self):
        for server in self.servers:
            server.close()
            await server.wait_closed()

    async def serve(self, ws, *_):
        client = {"ws": ws, "subs": {}, "authed": set(), "challenge": secrets.token_hex(16)}
        self.clients[id(client)] = client
        try:
            await ws.send(json.dumps(["AUTH", client["challenge"]]))
            async for raw in ws:
                try:
                    message = json.loads(raw)
                    await self.handle(client, message)
                except (ValueError, TypeError, KeyError, IndexError) as exc:
                    await ws.send(json.dumps(["NOTICE", f"invalid: {exc}"]))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.pop(id(client), None)

    async def handle(self, client, message):
        ws, verb = client["ws"], message[0]
        if verb == "EVENT":
            await self.publish(client, message[1])
        elif verb == "REQ":
            sub, filters = message[1], message[2:]
            if not isinstance(sub, str) or not 0 < len(sub) <= 64 or not all(well_formed_filter(f) for f in filters):
                await ws.send(json.dumps(["CLOSED", str(sub), "invalid: malformed subscription"]))
                return
            refusal = self.reads(client, filters)
            if refusal:
                await ws.send(json.dumps(["CLOSED", sub, refusal]))
                return
            if sub not in client["subs"] and len(client["subs"]) >= MAX_SUBS:
                await ws.send(json.dumps(["CLOSED", sub, "rate-limited: too many subscriptions"]))
                return
            client["subs"][sub] = filters
            seen = set()
            for filt in filters:
                for event in reversed(self.store.query(filt)):
                    if event["id"] not in seen:
                        seen.add(event["id"])
                        await ws.send(json.dumps(["EVENT", sub, event]))
            await ws.send(json.dumps(["EOSE", sub]))
        elif verb == "CLOSE":
            client["subs"].pop(message[1], None)
        elif verb == "AUTH":
            event = message[1]
            ok = (
                nostr.verify_event(event)
                and event["kind"] == 22242
                and nostr.tag(event, "challenge") == client["challenge"]
                and abs(event["created_at"] - time.time()) < 600
                and (not self.policy.url or (nostr.tag(event, "relay") or "").rstrip("/") == self.policy.url.rstrip("/"))
            )
            if ok:
                client["authed"].add(event["pubkey"])
            await ws.send(json.dumps(["OK", event.get("id", ""), bool(ok), "" if ok else "auth-required: bad AUTH event"]))
        else:
            await ws.send(json.dumps(["NOTICE", f"unknown verb {verb!r}"]))

    def reads(self, client, filters):
        """-> None, or why the subscription is refused."""
        for filt in filters:
            kinds = filt.get("kinds")
            if kinds is not None and nostr.KIND_WRAP not in kinds:
                continue
            if not client["authed"]:
                return "auth-required: gift wraps are read by their recipient only"
            if not filt.get("#p") or not set(filt["#p"]) <= client["authed"]:
                return "restricted: gift wraps are read by their recipient only"
        return None

    def may_read(self, client, event):
        return event["kind"] != nostr.KIND_WRAP or nostr.tag(event, "p") in client["authed"]

    async def publish(self, client, event):
        ws = client["ws"]
        if not nostr.verify_event(event):
            await ws.send(json.dumps(["OK", event.get("id", "") if isinstance(event, dict) else "", False, "invalid: bad id or signature"]))
            return
        refusal = self.policy.admits(event)
        if refusal:
            await ws.send(json.dumps(["OK", event["id"], False, refusal]))
            return
        expires = nostr.tag(event, "expiration")
        if expires and expires.isdigit() and int(expires) <= time.time():
            await ws.send(json.dumps(["OK", event["id"], False, "invalid: expired"]))
            return
        fresh = True if 20000 <= event["kind"] < 30000 else self.store.put(event)
        await ws.send(json.dumps(["OK", event["id"], True, "" if fresh else "duplicate: already have it"]))
        if fresh:
            for other in list(self.clients.values()):
                for sub, filters in list(other["subs"].items()):
                    if self.may_read(other, event) and any(matches(f, event) for f in filters):
                        try:
                            await other["ws"].send(json.dumps(["EVENT", sub, event]))
                        except websockets.exceptions.ConnectionClosed:
                            pass
                        break


async def main(args):
    host, _, port = args.listen.rpartition(":")
    relay = Relay(args.db, args.policy)
    await relay.listen(host or "0.0.0.0", int(port))
    log.info("listening on %s", args.listen)
    await asyncio.Future()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", default="0.0.0.0:7447")
    parser.add_argument("--db", default="relay.db")
    parser.add_argument("--policy", default="")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(main(parser.parse_args()))
