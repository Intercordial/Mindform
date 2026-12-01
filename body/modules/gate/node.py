#!/usr/bin/env python3
"""The gate module: the Mindform's messages over Nostr. NIP-17 private messages (NIP-44 encryption, NIP-59 gift
wraps) through a few relays, with MindGate's envelope v1, acks and invitations, and contacts in tiers.

    in  send      {"to": npub | contact name, "text", "ref"?}
    in  contact   {"add": npub, "name", "tier"?, "relays"?} | {"set": who, ...} | {"block": who} | {"remove": who}
                  | {"list": true}
    in  invite    {"create": {"name"?, "tier"?, "uses"?, "days"?}} | {"redeem": token, "name"?, "tier"?}
                  | {"revoke": id} | {"list": true}
    in  look      {"from"?: npub}: the messages of strangers, in full
    in  state     the mind's state: what is quiet waits until the mind is awake
    out message   a message from master or friend
    out digest    {"messages": [...]}: acquaintances' messages, once the mind is awake (or after digest_hours)
    out strangers {"senders": [...]} at most once per stranger_hours; {"messages": [...]} for `look`
    out ack       {"id", "to", "name", "status": relayed | stored | failed, "relays"?, "error"?, "text"}
    out invite    {"event": created | redeemed | joined | refused | revoked | list, ...}
    out contacts  {"contacts": [...], "changed"?}
    out error     {"error", "request"}

The key is the secret MINDFORM_NSEC (MINDFORM_NSEC_PREVIOUS: the one before a rotation, still read). The owner's
certificate and the identity events to publish are in .mindform/identity/ (see the boot tool's `identity`).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import time
import tomllib
from pathlib import Path

import nostr
import otlp
from patchbay import Node, Port, jsonsig
from relays import Pool

log = logging.getLogger("gate")
VERSION = "0.1.0"
TIERS = ("master", "friend", "acquaintance", "blocked")
KIND_REDEEM = 25001
INVITE_SCHEME = "mindgate-invite://"
MAX_TEXT = 40000  # bytes; with the envelope and two layers of encryption it stays under NIP-44's 64 KiB
KEEP_SEEN, KEEP_OUTBOX, KEEP_STRANGERS = 20000, 500, 500


def short(text, n=280):
    return text if len(text) <= n else text[: n - 1] + "…"


def go_json(obj):
    """JSON as Go's encoding/json writes a map: sorted keys, no spaces, <>& and U+2028/9 escaped. Invite
    signatures are over this form, so that MindGate and this module verify each other's tokens."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    for char, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(char, escaped)
    return text


INVITE_FIELDS = ("v", "issuer_npub", "issuer_relay", "issuer_label_hint", "redeemer_label_hint", "id", "expires_at", "max_uses")


def invite_digest(payload):
    return hashlib.sha256(go_json({**{k: payload[k] for k in INVITE_FIELDS}, "sig": ""}).encode()).digest()


def make_invite(sk, relay, issuer_label, redeemer_label, expires_at, max_uses):
    payload = {
        "v": 1, "issuer_npub": nostr.npub(nostr.public_key(sk)), "issuer_relay": relay, "issuer_label_hint": issuer_label,
        "redeemer_label_hint": redeemer_label, "id": os.urandom(32).hex(), "expires_at": expires_at, "max_uses": max_uses,
    }  # fmt: skip
    payload["sig"] = nostr.schnorr_sign(sk, invite_digest(payload)).hex()
    return payload, INVITE_SCHEME + base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")


def read_invite(token):
    """-> the payload of a token whose signature is its issuer's. Raises ValueError."""
    body = token.strip().removeprefix(INVITE_SCHEME)
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        issuer = nostr.pubkey_hex(payload["issuer_npub"])
        good = nostr.schnorr_verify(bytes.fromhex(issuer), invite_digest(payload), bytes.fromhex(payload["sig"]))
    except (ValueError, KeyError, TypeError):
        raise ValueError("not an invitation") from None
    if not good:
        raise ValueError("the invitation's signature is not its issuer's")
    if payload["expires_at"] and payload["expires_at"] <= time.time():
        raise ValueError("the invitation has expired")
    return payload


class Gate:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)
        home = Path(os.environ.get("MINDFORM_HOME", "."))
        self.identity = Path(config.get("identity") or home / ".mindform" / "identity")
        self.settings_file = home / "mindform.toml"
        try:
            self.sk = nostr.decode_nsec(os.environ.get("MINDFORM_NSEC", "")).hex()
        except ValueError:
            raise SystemExit("gate: the secret MINDFORM_NSEC is not an nsec; `mindform identity init` makes the key") from None
        previous = os.environ.get("MINDFORM_NSEC_PREVIOUS", "")
        self.previous = nostr.decode_nsec(previous).hex() if previous else None
        self.pk = nostr.public_key(self.sk)
        self.npub = nostr.npub(self.pk)
        self.relays = list(config.get("relays", []))
        self.state = self.load()
        self.pending = [tuple(item) for item in self.state.pop("undelivered", [])]  # (output, data) for the mind
        self.quiet = []  # signals that wait for the mind to be awake
        self.awake = None  # unknown until the mind's state arrives: then nothing waits
        self.files = {}
        self.pool = Pool(self.secret_keys, self.on_wrap, since=lambda: self.state["since"], on_connect=self.on_connect)
        doc = {
            "send": '{"to": npub | contact name, "text", "ref"?: id of the message answered}',
            "contact": '{"add": npub, "name", "tier"?: master|friend|acquaintance|blocked, "relays"?} | {"set": who, ...} | {"block": who} | {"remove": who} | {"list": true}',
            "invite": '{"create": {"name"?, "tier"?, "uses"?, "days"?}} | {"redeem": token, "name"?, "tier"?} | {"revoke": id} | {"list": true}',
            "look": '{"from"?: npub}: the held messages of strangers, in full',
        }
        self.node = Node(
            config.get("id", "gate"),
            inputs=[Port(name, ["application/json"], doc=text) for name, text in doc.items()] + [Port("state", ["application/json"])],
            outputs=[
                Port("message", ["application/json"], doc=f"messages to {self.npub} from master and friends"),
                Port("digest", ["application/json"], doc="acquaintances' messages, when you are awake anyway"),
                Port("strangers", ["application/json"], doc="who wrote without being a contact (at most daily), or their messages for `look`"),
                Port("ack", ["application/json"], doc="relayed ✓ / stored ✓✓ / failed, for what you sent"),
                Port("invite", ["application/json"], doc="invitations made, redeemed, joined"),
                Port("contacts", ["application/json"], doc="the contacts after a change"),
                Port("error", ["application/json"], doc="a request that failed"),
            ],
        )
        self.node.on_hello = self.on_hello
        self.node.on_signal = self.on_signal

    # -- persistence

    def load(self):
        path = self.data / "state.json"
        try:
            state = json.loads(path.read_text()) if path.exists() else {}
        except ValueError:
            log.error("state.json cannot be read; it is kept as state.json.broken and the gate starts afresh")
            path.replace(self.data / "state.json.broken")
            state = {}
        defaults = {"contacts": {}, "invites": {}, "outbox": {}, "seen": [], "strangers": [], "acquaintances": [],
                    "summarized": 0, "revocations": {}, "since": int(time.time()) - 7 * 86400}  # fmt: skip
        return {**defaults, **state}

    def save(self):
        self.state["seen"] = self.state["seen"][-KEEP_SEEN:]
        self.state["strangers"] = self.state["strangers"][-KEEP_STRANGERS:]
        if len(self.state["outbox"]) > KEEP_OUTBOX:
            self.state["outbox"] = dict(list(self.state["outbox"].items())[-KEEP_OUTBOX:])
        tmp = self.data / "state.json.tmp"
        tmp.write_text(json.dumps({**self.state, "undelivered": self.pending + self.quiet}, ensure_ascii=False))
        tmp.replace(self.data / "state.json")

    def secret_keys(self):
        return [self.sk] + ([self.previous] if self.previous else [])

    def read_json(self, path):
        """A JSON file, read again only when it changed; None when it is missing or broken."""
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        if self.files.get(path, (None,))[0] != mtime:
            try:
                self.files[path] = (mtime, json.loads(path.read_text()))
            except ValueError:
                self.files[path] = (mtime, None)
        return self.files[path][1]

    def setting(self, section, key):
        """A setting of mindform.toml, read again whenever the file changes."""
        try:
            mtime = self.settings_file.stat().st_mtime
            if self.files.get("settings", (None,))[0] != mtime:
                with open(self.settings_file, "rb") as handle:
                    self.files["settings"] = (mtime, tomllib.load(handle))
            return self.files["settings"][1].get(section, {}).get(key, "")
        except (OSError, tomllib.TOMLDecodeError):
            return ""

    def owner(self):
        """The owner's key: [owner] npub of mindform.toml, or `owner` of the module's settings."""
        given = self.config.get("owner") or self.setting("owner", "npub")
        try:
            return nostr.pubkey_hex(given) if given else None
        except ValueError:
            return None

    def certificate(self):
        """Our owner's certificate, when it is valid for our key as far as we know."""
        cert = self.read_json(self.identity / "delegation.json")
        try:
            nostr.check_delegation(cert, self.pk, self.owner(), revocations=self.identity_events())
            return cert
        except nostr.Invalid:
            return None

    def identity_events(self):
        """The identity events the boot tool left to publish: certificates, revocations, successions."""
        events = [self.read_json(path) for path in sorted((self.identity / "publish").glob("*.json"))]
        return [e for e in events if isinstance(e, dict)]

    # -- Patchbay

    def on_hello(self, conn):
        conn.patch_same_name()
        self.flush()

    def on_signal(self, conn, input_id, signal, meta):
        if input_id == "state":
            if isinstance(signal.data, dict):
                self.awake = signal.data.get("status") == "awake"
                self.digest()
                self.summarize()
                self.flush()
            return
        handler = {"send": self.send, "contact": self.contact, "invite": self.invite, "look": self.look}[input_id]
        asyncio.create_task(self.safely(handler, signal.data))

    async def safely(self, handler, request):
        try:
            if not isinstance(request, dict):
                raise ValueError("a request is a JSON object")
            await handler(request)
        except Exception as exc:
            log.warning("%s failed: %s", handler.__name__, exc)
            self.emit("error", {"error": f"{type(exc).__name__}: {exc}", "request": request})

    def emit(self, output, data, quiet=False):
        """Tell the mind. What is quiet (acks, digests, summaries) waits until the mind is awake anyway."""
        (self.quiet if quiet and self.awake is False else self.pending).append((output, data))
        self.flush()

    def flush(self):
        if self.awake is not False and self.quiet:
            self.pending += self.quiet
            self.quiet = []
        sent = False
        while self.pending and self.node.send(self.pending[0][0], jsonsig(self.pending[0][1], time=time.time())):
            self.pending.pop(0)
            sent = True
        if sent:
            self.save()

    # -- contacts

    def find(self, who):
        """A contact's key, by npub, hex or name; or the key itself for an npub that is not a contact."""
        who = (who or "").strip()
        for key, contact in self.state["contacts"].items():
            if contact.get("name", "").lower() == who.lower():
                return key
        return nostr.pubkey_hex(who)

    def contact_list(self):
        return [{"npub": nostr.npub(k), **c, **({"owner": nostr.npub(c["owner"])} if c.get("owner") else {})} for k, c in self.state["contacts"].items()]

    def put_contact(self, key, name=None, tier=None, relays=None):
        if tier is not None and tier not in TIERS:
            raise ValueError(f"tier is one of {', '.join(TIERS)}")
        if name and any(c.get("name", "").lower() == name.lower() for k, c in self.state["contacts"].items() if k != key):
            raise ValueError(f"another contact is called {name}")
        contact = self.state["contacts"].setdefault(key, {"name": "", "tier": "friend", "relays": [], "added": int(time.time())})
        if name is not None:
            contact["name"] = name
        if tier is not None:
            contact["tier"] = tier
        if relays is not None:
            contact["relays"] = [r for r in relays if isinstance(r, str) and r.startswith(("ws://", "wss://"))]
        self.pool.ensure(contact["relays"])
        self.release(key)
        return contact

    async def contact(self, request):
        changed = None
        if "add" in request or "set" in request:
            key = nostr.pubkey_hex(request["add"]) if "add" in request else self.find(request["set"])
            if "set" in request and key not in self.state["contacts"]:
                raise ValueError("not a contact")
            self.put_contact(key, request.get("name"), request.get("tier", "friend" if "add" in request else None), request.get("relays"))
            changed = nostr.npub(key)
        elif "block" in request:
            key = self.find(request["block"])
            self.put_contact(key, tier="blocked")
            changed = nostr.npub(key)
        elif "remove" in request:
            key = self.find(request["remove"])
            if self.state["contacts"].pop(key, None) is None:
                raise ValueError("not a contact")
            changed = nostr.npub(key)
        elif not request.get("list"):
            raise ValueError("one of add, set, block, remove, list")
        self.save()
        self.emit("contacts", {"contacts": self.contact_list(), **({"changed": changed} if changed else {})})

    def tier(self, key, delegation=None):
        if key == self.owner():
            return "master"
        if key in self.state["contacts"]:
            return self.state["contacts"][key]["tier"]
        if delegation and nostr.pubkey_hex(delegation["owner"]) == self.owner():
            return "friend"  # another Mindform of our owner
        return None

    # -- sending

    def envelope(self, kind, key, **fields):
        """The rumor's content: MindGate's envelope v1, with our certificate; plain text for a contact who writes plainly."""
        if kind == "chat" and self.state["contacts"].get(key, {}).get("format") == "plain":
            return fields["text"]
        out = {"v": 1, "type": kind, **fields, "client": {"name": "mindform", "ver": VERSION}}
        if kind != "ack":
            cert = self.certificate()
            if cert:
                out["cert"] = cert
            succession = self.read_json(self.identity / "succession.json")
            if succession and nostr.tag(succession, "p") == self.pk:
                out["succession"] = succession
        return json.dumps(out, ensure_ascii=False)

    def targets(self, key):
        return list(dict.fromkeys(self.relays + self.state["contacts"].get(key, {}).get("relays", [])))

    async def send(self, request):
        text = request.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError('"text" is a non-empty string')
        if len(text.encode()) > MAX_TEXT:
            raise ValueError(f"the text is longer than {MAX_TEXT} bytes")
        key = self.find(request.get("to"))
        if self.state["contacts"].get(key, {}).get("tier") == "blocked":
            raise ValueError("that contact is blocked")
        ref = request.get("ref")
        fields = {"text": text, **({"ref": ref} if ref else {})}
        tags = [["p", key]] + ([["e", ref]] if ref else [])
        inner = nostr.rumor(self.pk, nostr.KIND_CHAT, self.envelope("chat", key, **fields), tags)
        gift = nostr.wrap(self.sk, key, inner)
        name = self.state["contacts"].get(key, {}).get("name", "")
        self.state["outbox"][inner["id"]] = {"to": key, "time": inner["created_at"], "status": "sending", "text": short(text, 80)}
        self.save()
        results = await self.pool.publish(gift, self.targets(key), self.config.get("publish_timeout", 10))
        accepted = [url for url, (ok, _) in results.items() if ok]
        entry = self.state["outbox"][inner["id"]]
        report = {"id": inner["id"], "to": nostr.npub(key), "name": name, "text": entry["text"]}
        if accepted:
            entry.update(status="relayed" if entry["status"] == "sending" else entry["status"], relays=accepted)
            self.emit("ack", {**report, "status": "relayed", "relays": accepted}, quiet=True)
        else:
            entry["status"] = "failed"
            errors = "; ".join(f"{url}: {message}" for url, (_, message) in results.items()) or "no relay is configured"
            self.emit("ack", {**report, "status": "failed", "error": errors})
        self.save()

    async def publish_quietly(self, key, content, kind=nostr.KIND_CHAT):
        inner = nostr.rumor(self.pk, kind, content, [["p", key]])
        await self.pool.publish(nostr.wrap(self.sk, key, inner), self.targets(key), self.config.get("publish_timeout", 10))

    def on_connect(self, conn):
        """Publish our identity on every relay we reach: the certificate, revocations, successions, and the
        relays where we read our messages (NIP-17's kind 10050)."""
        events = [e for e in [self.read_json(self.identity / "delegation.json")] + self.identity_events() if isinstance(e, dict)]
        if self.relays:
            events.append(nostr.sign_event(self.sk, 10050, "", [["relay", url] for url in self.relays]))
        for event in events:
            asyncio.create_task(conn.publish(event, 10))

    def identity_changed(self):
        """Has the boot tool written new identity events since we last looked?"""
        stamp = sorted((p.name, p.stat().st_mtime) for p in [self.identity / "delegation.json", *self.identity.glob("publish/*.json")] if p.exists())
        changed, self.stamp = stamp != getattr(self, "stamp", stamp), stamp
        return changed

    # -- receiving

    def on_wrap(self, conn, gift):
        if not isinstance(gift, dict) or gift.get("id") in self.state["seen"]:
            return
        self.state["seen"].append(gift.get("id"))
        asyncio.create_task(self.receive(gift))

    async def receive(self, gift):
        try:
            to = nostr.tag(gift, "p")
            sk = next((sk for sk in self.secret_keys() if nostr.public_key(sk) == to), None)
            if sk is None:
                return
            try:
                inner = nostr.unwrap(sk, gift)
            except ValueError as exc:
                log.info("a wrap that does not open: %s", exc)
                return
            if inner["id"] in self.state["seen"]:
                return
            self.state["seen"].append(inner["id"])
            self.state["since"] = max(self.state["since"], int(time.time()) - 60)
            if inner["kind"] == KIND_REDEEM:
                await self.redeemed(inner)
            elif inner["kind"] == nostr.KIND_CHAT:
                await self.chat(inner, to)
            else:
                log.info("ignored a rumor of kind %s from %s", inner["kind"], inner["pubkey"])
        finally:
            self.save()

    async def check_certificate(self, cert, sender):
        """-> {"owner", "scopes", "expires"} of a certificate for the sender, or {"error"}. Asks the relays for
        revocations of the key at most once an hour."""
        try:
            info = nostr.check_delegation(cert, sender)
        except nostr.Invalid as exc:
            return {"error": str(exc)}
        known = self.state["revocations"].setdefault(sender, {"checked": 0, "events": []})
        if time.time() - known["checked"] > 3600:
            found = await self.pool.query({"kinds": [nostr.KIND_REVOCATION], "authors": [info["owner"]], "#p": [sender]})
            known["events"] = [e for e in known["events"] + found if nostr.verify_event(e)][-20:]
            known["checked"] = int(time.time())
        try:
            nostr.check_delegation(cert, sender, revocations=known["events"])
        except nostr.Invalid as exc:
            return {"error": str(exc), "owner": nostr.npub(info["owner"])}
        return {"owner": nostr.npub(info["owner"]), "scopes": info["scopes"], "expires": info["expires"]}

    def succeed(self, succession, sender, delegation):
        """A contact's Mindform changed its key: carry the contact over to the new key, when the new key's
        certificate is from the owner the old key had shown."""
        try:
            old, new = nostr.check_succession(succession)
        except nostr.Invalid:
            return None
        contact = self.state["contacts"].get(old)
        if new != sender or not contact or not contact.get("owner") or "error" in (delegation or {"error": 1}):
            return None
        if nostr.pubkey_hex(delegation["owner"]) != contact["owner"]:
            return None
        self.state["contacts"][new] = self.state["contacts"].pop(old)
        log.info("contact %s moved from %s to %s", contact.get("name"), old, new)
        self.emit("contacts", {"contacts": self.contact_list(), "changed": nostr.npub(new), "succeeded": nostr.npub(old)})
        return nostr.npub(old)

    async def chat(self, inner, to):
        sender = inner["pubkey"]
        try:
            envelope = json.loads(inner["content"])
            if not isinstance(envelope, dict) or "v" not in envelope or "type" not in envelope:
                raise ValueError
        except ValueError:
            envelope = None  # a plain NIP-17 client
        if envelope is not None and (envelope.get("v") != 1 or envelope.get("type") not in ("chat", "command", "ack")):
            log.info("an envelope this module does not read from %s: %.200s", sender, inner["content"])
            return
        if self.state["contacts"].get(sender, {}).get("tier") == "blocked":
            return
        kind = envelope["type"] if envelope else "chat"
        if kind == "ack":
            sent = self.state["outbox"].get(envelope.get("ref", ""))
            if sent and sent["to"] == sender and sent["status"] != "stored":
                sent["status"] = "stored"
                self.emit("ack", {"id": envelope["ref"], "to": nostr.npub(sender), "name": self.state["contacts"].get(sender, {}).get("name", ""),
                                  "status": "stored", "text": sent.get("text", "")}, quiet=True)  # fmt: skip
            return
        delegation = await self.check_certificate(envelope["cert"], sender) if envelope and isinstance(envelope.get("cert"), dict) else None
        succeeded = None
        if envelope and sender not in self.state["contacts"] and isinstance(envelope.get("succession"), dict):
            succeeded = self.succeed(envelope["succession"], sender, delegation)
        contact = self.state["contacts"].get(sender)
        if contact is not None:
            if delegation and "error" not in delegation:
                contact["owner"] = nostr.pubkey_hex(delegation["owner"])
            contact["format"] = "envelope" if envelope else "plain"
        tier = self.tier(sender, delegation if delegation and "error" not in delegation else None)
        text = envelope.get("text", "") if envelope else inner["content"]
        if kind == "command" and tier != "master":
            log.info("a command from %s, who is not master: dropped", sender)
            return
        if not isinstance(text, str) or (kind == "chat" and not text):
            return
        message = {"from": nostr.npub(sender), "name": (contact or {}).get("name", ""), "tier": tier or "unknown", "type": kind,
                   "text": text, "id": inner["id"], "time": inner["created_at"], "received": int(time.time())}  # fmt: skip
        if envelope and kind == "command":
            message["command"] = envelope.get("command")
        if envelope and envelope.get("ref"):
            message["ref"] = envelope["ref"]
        if delegation:
            message["delegation"] = delegation
        if succeeded:
            message["succeeded"] = succeeded
        if to != self.pk:
            message["to"] = nostr.npub(to)  # our previous key
        if tier is None:
            self.state["strangers"].append(message)
            self.summarize()
            return
        if envelope:  # a known contact: tell them it is stored (✓✓)
            asyncio.create_task(self.publish_quietly(sender, self.envelope("ack", sender, ref=inner["id"])))
        self.deliver(tier, message)

    def deliver(self, tier, message):
        if tier == "acquaintance":
            self.state["acquaintances"].append(message)
            self.digest()
        else:
            self.emit("message", message)

    def release(self, key):
        """A stranger became a contact: what they wrote goes where their tier says."""
        npub = nostr.npub(key)
        mine = [m for m in self.state["strangers"] if m["from"] == npub]
        if not mine:
            return
        self.state["strangers"] = [m for m in self.state["strangers"] if m["from"] != npub]
        tier = self.state["contacts"][key]["tier"]
        if tier != "blocked":
            for message in mine:
                self.deliver(tier, {**message, "tier": tier, "name": self.state["contacts"][key].get("name", "")})

    def digest(self, force=False):
        """Acquaintances' messages go out together when the mind is awake anyway, or once the oldest has waited
        `digest_hours`."""
        held = self.state["acquaintances"]
        if not held:
            return
        overdue = time.time() - held[0]["received"] >= self.config.get("digest_hours", 12) * 3600
        if self.awake is not False or force or overdue:
            self.state["acquaintances"] = []
            self.emit("digest", {"messages": held})
            self.save()

    def summarize(self):
        """Who wrote without being a contact: at most once per `stranger_hours`, when the mind is awake anyway."""
        since = self.state["summarized"]
        new = [m for m in self.state["strangers"] if not m.get("told")]
        if not new or self.awake is False or time.time() - since < self.config.get("stranger_hours", 24) * 3600:
            return
        senders = {}
        for m in self.state["strangers"]:
            entry = senders.setdefault(m["from"], {"from": m["from"], "messages": 0, "first": m["time"], "last": m["time"]})
            entry.update(messages=entry["messages"] + 1, last=max(entry["last"], m["time"]), preview=short(m["text"]))
            if m.get("delegation"):
                entry["delegation"] = m["delegation"]
        for m in self.state["strangers"]:
            m["told"] = True
        self.state["summarized"] = int(time.time())
        self.emit("strangers", {"senders": list(senders.values()), "count": len(self.state["strangers"]), "new": len(new)})
        self.save()

    async def look(self, request):
        who = request.get("from")
        npub = nostr.npub(nostr.pubkey_hex(who)) if who else None
        self.emit("strangers", {"messages": [m for m in self.state["strangers"] if npub is None or m["from"] == npub]})

    # -- invitations

    async def invite(self, request):
        invites = self.state["invites"]
        if "create" in request:
            spec = request["create"] if isinstance(request["create"], dict) else {}
            tier = spec.get("tier", "friend")
            if tier not in TIERS or tier == "blocked":
                raise ValueError("tier is master, friend or acquaintance")
            days, uses = spec.get("days", 7), int(spec.get("uses", 1))
            expires = int(time.time() + days * 86400) if days else 0
            payload, token = make_invite(self.sk, self.relays[0] if self.relays else "", self.config.get("name") or self.setting("mind", "name"), spec.get("name", ""), expires, uses)
            invites[payload["id"]] = {"created": int(time.time()), "expires": expires, "uses": uses, "used": 0, "by": [],
                                      "tier": tier, "name": spec.get("name", ""), "revoked": False}  # fmt: skip
            self.save()
            self.emit("invite", {"event": "created", "id": payload["id"], "token": token, "expires": expires, "uses": uses, "tier": tier})
        elif "redeem" in request:
            payload = read_invite(request["redeem"])
            issuer = nostr.pubkey_hex(payload["issuer_npub"])
            if issuer == self.pk:
                raise ValueError("that is our own invitation")
            relays = [payload["issuer_relay"]] if payload.get("issuer_relay") else []
            existing = self.state["contacts"].get(issuer, {})
            self.put_contact(issuer, request.get("name") or existing.get("name") or payload.get("issuer_label_hint") or f"invited-{payload['id'][:8]}",
                             request.get("tier", existing.get("tier", "friend")), list(dict.fromkeys(existing.get("relays", []) + relays)))  # fmt: skip
            self.save()
            content = go_json({"v": 1, "invite_id": payload["id"], "redeemer_relay": self.relays[0] if self.relays else "",
                               "redeemer_label_hint": payload.get("redeemer_label_hint", "")})  # fmt: skip
            inner = nostr.rumor(self.pk, KIND_REDEEM, content, [["p", issuer]])
            results = await self.pool.publish(nostr.wrap(self.sk, issuer, inner), self.targets(issuer), self.config.get("publish_timeout", 10))
            accepted = [url for url, (ok, _) in results.items() if ok]
            self.emit("invite", {"event": "redeemed", "id": payload["id"], "issuer": payload["issuer_npub"],
                                 "name": self.state["contacts"][issuer]["name"], "relays": accepted})  # fmt: skip
            if not accepted:
                raise RuntimeError("no relay took the redemption: " + "; ".join(f"{u}: {m}" for u, (_, m) in results.items()))
        elif "revoke" in request:
            matches = [i for i in invites if i.startswith(str(request["revoke"]))]
            if len(matches) != 1:
                raise ValueError("no single invitation has that ID")
            invites[matches[0]]["revoked"] = True
            self.save()
            self.emit("invite", {"event": "revoked", "id": matches[0]})
        elif request.get("list"):
            self.emit("invite", {"event": "list", "invites": [{"id": i, **v} for i, v in invites.items()]})
        else:
            raise ValueError("one of create, redeem, revoke, list")

    async def redeemed(self, inner):
        sender = inner["pubkey"]
        try:
            body = json.loads(inner["content"])
            invite = self.state["invites"].get(body["invite_id"])
        except (ValueError, KeyError, TypeError):
            return
        reason = (
            "unknown invitation" if invite is None
            else "revoked" if invite["revoked"]
            else "expired" if invite["expires"] and invite["expires"] <= time.time()
            else "already redeemed by this key" if nostr.npub(sender) in invite["by"]
            else "used up" if invite["uses"] and invite["used"] >= invite["uses"]
            else None
        )  # fmt: skip
        if reason:
            self.emit("invite", {"event": "refused", "id": body.get("invite_id"), "from": nostr.npub(sender), "reason": reason})
            return
        invite["used"] += 1
        invite["by"].append(nostr.npub(sender))
        name = invite["name"] or body.get("redeemer_label_hint") or f"invitee-{body['invite_id'][:8]}"
        if sender not in self.state["contacts"]:
            while any(c.get("name", "").lower() == name.lower() for c in self.state["contacts"].values()):
                name += "+"
            relay = body.get("redeemer_relay")
            self.put_contact(sender, name, invite["tier"], [relay] if isinstance(relay, str) and relay else [])
        self.emit("invite", {"event": "joined", "id": body["invite_id"], "from": nostr.npub(sender),
                             "name": self.state["contacts"][sender]["name"], "tier": self.state["contacts"][sender]["tier"]})  # fmt: skip

    # -- running

    async def tick(self):
        self.identity_changed()
        while True:
            await asyncio.sleep(self.config.get("tick_seconds", 60))
            if self.identity_changed():
                for conn in self.pool.conns.values():
                    if conn.up:
                        self.on_connect(conn)
            if any(conn.up for conn in self.pool.conns.values()):
                self.state["since"] = max(self.state["since"], int(time.time()) - 60)
            keep = time.time() - self.config.get("stranger_days", 30) * 86400
            self.state["strangers"] = [m for m in self.state["strangers"] if m["received"] >= keep]
            self.digest()
            self.summarize()
            self.save()

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        log.info("gate for %s on %s", self.npub, ", ".join(self.relays) or "no relays")
        self.pool.ensure(self.relays + [r for c in self.state["contacts"].values() for r in c.get("relays", [])])
        await self.tick()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("gate")
    asyncio.run(Gate(args.port, args.data, json.loads(args.config)).run())
