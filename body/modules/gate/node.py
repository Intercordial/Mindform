#!/usr/bin/env python3
"""The gate module: the Mindform's messages over Nostr. NIP-17 private messages (NIP-44 encryption, NIP-59 gift
wraps) through a few relays, with MindGate's envelope v1, acks and invitations, and contacts in tiers.

    in  send      {"to": npub | contact name, "text", "ref"?}
    in  contact   {"add": npub, "name", "tier"?, "relays"?} | {"set": who, ...} | {"block": who} | {"remove": who}
                  | {"list": true}
    in  invite    {"create": {"name"?, "tier"?, "uses"?, "days"?, "via"?}} | {"redeem": token, "name"?, "tier"?}
                  | {"revoke": id} | {"list": true}
    in  card      {"make": {"level": public | acquaintance | friend, "uses"?, "days"?, "name"?, "via"?}} | {"show": true}
    in  look      {"from"?: npub}: the messages of strangers, in full
    in  state     the mind's state: what is quiet waits until the mind is awake
    out message   a message from master or friend
    out digest    {"messages": [...]}: acquaintances' messages, once the mind is awake (or after digest_hours)
    out strangers {"senders": [...]} at most once per stranger_hours; {"messages": [...]} for `look`
    out ack       {"id", "to", "name", "status": relayed | stored | failed, "relays"?, "error"?, "text"}
    out invite    {"event": created | redeemed | joined | refused | revoked | list, ...}
    out card      {"level", "link", "text", "svg", "qr", "invite"?, "note"?}: the Mindform's card, to hand to someone
    out contacts  {"contacts": [...], "changed"?}
    out error     {"error", "request"}

The key is the secret MINDFORM_NSEC (MINDFORM_NSEC_PREVIOUS: the one before a rotation, still read). The owner's
certificate and the identity events to publish are in .mindform/identity/ (see the boot tool's `identity`), and so
are the owner's grants of `master` (masters/): no port of this module makes a master. The invitations are in the
register the modules of a body share (lib/invites.py), the card in the folder beside it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import time
import tomllib
import zlib
from pathlib import Path

import card as cards
import durable
import invites
import nostr
import otlp
from invites import INVITE_SCHEME, go_json, invite_digest, make_invite, read_invite  # noqa: F401  (the token's home is the library)
from patchbay import Node, Port, jsonsig
from relays import Pool

log = logging.getLogger("gate")
VERSION = "0.1.0"
TIERS = ("friend", "acquaintance", "blocked")  # what a port can make of a contact; `master` is the owner's to give
OWNERS = "a master is the owner's to make, with the owner's key: `mindform identity grant-master NPUB` or `mindform identity invite-master`"
KIND_REDEEM = 25001
CARD_LEVELS = ("public", "acquaintance", "friend")
CARD_USES, CARD_DAYS = 100, 365  # the most a card's invitation can be for
MAX_TEXT = 40000  # bytes; with the envelope and two layers of encryption it stays under NIP-44's 64 KiB
KEEP_SEEN, KEEP_OUTBOX, KEEP_STRANGERS = 20000, 500, 500


def short(text, n=280):
    return text if len(text) <= n else text[: n - 1] + "…"


class Gate:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)
        self.home = home = Path(os.environ.get("MINDFORM_HOME", "."))
        self.identity = Path(config.get("identity") or home / ".mindform" / "identity")
        self.settings_file = home / "mindform.toml"
        self.register = invites.Register(home)
        self.social = self.register.folder  # the card is kept beside the invitations: the pet's page shows it
        self.master_cache = (None, 0, {})  # (what the grants looked like, when, key -> is it a master)
        self.files = {}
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
        self.profile = None  # our kind 0, once the card is made
        self.pool = Pool(self.secret_keys, self.on_wrap, since=lambda: self.state["since"], on_connect=self.on_connect)
        doc = {
            "send": '{"to": npub | contact name, "text", "ref"?: id of the message answered}',
            "contact": '{"add": npub, "name", "tier"?: friend|acquaintance|blocked, "relays"?} | {"set": who, ...} | {"block": who} | {"remove": who} | {"list": true}. '
                       "A master is the owner's to make, not yours",
            "invite": '{"create": {"name"?, "tier"?: friend|acquaintance, "uses"?, "days"?, "via"?}} | {"redeem": token, "name"?, "tier"?} | {"revoke": id} | {"list": true}: '
                      "the same invitation is redeemed over Nostr (a contact) or on the pet's page (a guest); the list says who used each, where, through whom",
            "card": 'your card, to hand to someone: {"make": {"level": "public" | "acquaintance" | "friend", "uses"?: 1, "days"?: 7, "name"?, "via"?}} | {"show": true}. '
                    "`public` says who you are and whose; the other levels carry an invitation besides, to that tier. `via`: the name of the friend you hand "
                    "it to, to pass on to people they know (acquaintance, 5 uses unless you say). Answered on `card`",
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
                Port("card", ["application/json"], doc='{"level", "link", "text": to paste into a chat, "svg", "qr": files of the card and of the QR code alone, '
                     '"invite"?: {"id", "token", "tier", "uses", "expires", "via"?}, "note"?}'),
                Port("contacts", ["application/json"], doc="the contacts after a change"),
                Port("error", ["application/json"], doc="a request that failed"),
            ],
        )
        self.node.on_hello = self.on_hello
        self.node.on_signal = self.on_signal

    # -- persistence

    def load(self):
        # one that cannot be read is set aside (state.json.broken-<time>) and its backup read; without a backup, the
        # gate starts afresh
        state, _ = durable.load_json(self.data / "state.json", {}, dict, log)
        defaults = {"contacts": {}, "invites": {}, "outbox": {}, "seen": [], "strangers": [], "acquaintances": [],
                    "summarized": 0, "revocations": {}, "since": int(time.time()) - 7 * 86400}  # fmt: skip
        state = {**defaults, **state}
        # Before the owner's grants, a port could make a contact a master. Such a contact is a friend from now on.
        demoted = [c for c in state["contacts"].values() if isinstance(c, dict) and c.get("tier") == "master"]
        for contact in demoted:
            contact["tier"] = "friend"
        if demoted:
            log.warning("%d contact(s) were set to master through a port (%s): they are friends now. %s", len(demoted),
                        ", ".join(c.get("name") or "?" for c in demoted), OWNERS[0].upper() + OWNERS[1:])  # fmt: skip
        self.adopt(state.pop("invites"))
        return state

    def adopt(self, old):
        """The invitations this module kept for itself before the register: entered there, once."""
        if not old:
            return
        with self.register.change() as kept:
            for invite_id, invite in old.items():
                if invite_id in kept or not isinstance(invite, dict):
                    continue
                tier = invite.get("tier") if invite.get("tier") in invites.TIERS else "friend"  # a master's is void: the owner makes those
                kept[invite_id] = {"tier": tier, "uses": invite.get("uses", 1), "used": invite.get("used", 0), "created": invite.get("created", 0),
                                   "expires": invite.get("expires", 0), "revoked": bool(invite.get("revoked")), "name": invite.get("name", ""), "via": "",
                                   "payload": None, "by": [{"who": who, "where": "nostr", "time": 0} for who in invite.get("by", [])]}  # fmt: skip
        log.info("%d invitation(s) moved to the register %s", len(old), self.register.path)

    def save(self):
        self.state["seen"] = self.state["seen"][-KEEP_SEEN:]
        self.state["strangers"] = self.state["strangers"][-KEEP_STRANGERS:]
        if len(self.state["outbox"]) > KEEP_OUTBOX:
            self.state["outbox"] = dict(list(self.state["outbox"].items())[-KEEP_OUTBOX:])
        durable.write_json(self.data / "state.json", {**self.state, "undelivered": self.pending + self.quiet}, backup=True)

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

    def setting(self, section, key, sub=None):
        """A setting of mindform.toml (`[section] key`, or `[section.key] sub`), read again whenever the file changes."""
        try:
            mtime = self.settings_file.stat().st_mtime
            if self.files.get("settings", (None,))[0] != mtime:
                with open(self.settings_file, "rb") as handle:
                    self.files["settings"] = (mtime, tomllib.load(handle))
            found = self.files["settings"][1].get(section, {}).get(key, "")
            return found if sub is None else found.get(sub, "") if isinstance(found, dict) else ""
        except (OSError, tomllib.TOMLDecodeError, AttributeError):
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

    # -- masters

    def master_events(self):
        """What the owner signed about masters (grants, withdrawals; not published), and the revocations of keys."""
        events = [self.read_json(path) for path in sorted((self.identity / "masters").glob("*.json"))]
        return [e for e in events if isinstance(e, dict)] + [e for e in self.identity_events() if e.get("kind") == nostr.KIND_REVOCATION]

    def master_grants(self, now=None, key=None):
        """What the owner's valid grants say, each as check_master gives it. `now`: when they have to hold;
        `key`: the key that redeemed an invitation, whose withdrawal voids the invitation's grant for it."""
        owner, events, found = self.owner(), self.master_events(), []
        for grant in events if owner else []:
            if grant.get("kind") == nostr.KIND_MASTER:
                try:
                    found.append(nostr.check_master(grant, self.pk, owner, now=now, withdrawals=events, master_pk=key))
                except nostr.Invalid:
                    pass
        return found

    def granted(self, key):
        """Is this key a master by the owner's signature? By a grant for the key that holds now, or by a grant
        for an invitation that held when this key redeemed it and was not withdrawn since."""
        folders = [self.identity / "masters", self.identity / "publish"]
        stamp = sorted((str(p), p.stat().st_mtime) for folder in folders for p in folder.glob("*.json")), self.owner()
        if self.master_cache[0] != stamp or time.time() - self.master_cache[1] > 60:
            self.master_cache = (stamp, time.time(), {})
        known = self.master_cache[2]
        if key not in known:
            redeemed = self.state["contacts"].get(key, {}).get("master_invite") or {}
            known[key] = any(g["master"] == key for g in self.master_grants()) or bool(redeemed) and any(
                g["invite"] == redeemed.get("id") for g in self.master_grants(now=redeemed.get("time"), key=key)
            )
        return known[key]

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
        handler = {"send": self.send, "contact": self.contact, "invite": self.invite, "look": self.look, "card": self.card}[input_id]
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
        return [{"npub": nostr.npub(k), **c, "tier": self.tier(k), **({"owner": nostr.npub(c["owner"])} if c.get("owner") else {})} for k, c in self.state["contacts"].items()]

    def put_contact(self, key, name=None, tier=None, relays=None):
        if tier == "master":
            raise ValueError(OWNERS)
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
        if self.state["contacts"].get(key, {}).get("tier") == "blocked":
            return "blocked"
        if self.granted(key):
            return "master"  # by the owner's signature, never by what the contacts say
        if key in self.state["contacts"]:
            return self.state["contacts"][key]["tier"] if self.state["contacts"][key]["tier"] != "master" else "friend"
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
        events = [e for e in [self.read_json(self.identity / "delegation.json")] + self.identity_events() + [self.profile] if isinstance(e, dict)]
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
        tier = self.tier(key)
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

    def issue(self, tier, uses, days, name="", via=""):
        """Sign an invitation and enter it in the register: (payload, token)."""
        expires = int(time.time() + days * 86400) if days else 0
        label = self.config.get("name") or self.setting("mind", "name")
        payload, token = make_invite(self.sk, self.relays[0] if self.relays else "", label, name, expires, uses)
        self.register.add(payload, tier, name, via)
        return payload, token

    def join_link(self, payload):
        """Where the pet's page redeems an invitation: the short token after `#`, which a browser sends to no server."""
        base = self.public_url()
        return f"{base}/join#{invites.short_of(payload)}" if base else ""

    async def invite(self, request):
        if "create" in request:
            spec = request["create"] if isinstance(request["create"], dict) else {}
            tier = spec.get("tier", "friend")
            if tier == "master":
                raise ValueError(OWNERS)
            if tier not in invites.TIERS:
                raise ValueError("tier is friend or acquaintance")
            days, uses, name, via = spec.get("days", 7), int(spec.get("uses", 1)), spec.get("name", ""), spec.get("via", "")
            if not isinstance(name, str) or not isinstance(via, str) or uses < 0 or not isinstance(days, (int, float)) or days < 0:
                raise ValueError("name and via are text; uses and days are not negative (0: without limit)")
            payload, token = self.issue(tier, uses, days, name, via)
            link = self.join_link(payload)
            self.emit("invite", {"event": "created", "id": payload["id"], "token": token, "expires": payload["expires_at"], "uses": uses, "tier": tier,
                                 **({"via": via} if via else {}), **({"link": link} if link else {})})  # fmt: skip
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
            self.emit("invite", {"event": "revoked", "id": self.register.revoke(str(request["revoke"]))})
        elif request.get("list"):
            self.emit("invite", {"event": "list", "invites": self.register.listing()})
        else:
            raise ValueError("one of create, redeem, revoke, list")

    async def redeemed(self, inner):
        sender, now = inner["pubkey"], time.time()
        try:
            body = json.loads(inner["content"])
            invite_id = body["invite_id"]
        except (ValueError, KeyError, TypeError):
            return
        if not isinstance(invite_id, str):
            return

        def owners(entry):  # an invitation to master counts only with the owner's signature for it, valid now
            if entry["tier"] == "master" and not any(g["invite"] == invite_id for g in self.master_grants(now=now)):
                return "not the owner's"
            return None

        try:
            invite = self.register.use(invite_id, nostr.npub(sender), "nostr", now, allow=owners)
        except invites.Refused as exc:
            self.emit("invite", {"event": "refused", "id": invite_id, "from": nostr.npub(sender), "reason": exc.reason})
            return
        name = invite["name"] or body.get("redeemer_label_hint") or f"invitee-{invite_id[:8]}"
        if sender not in self.state["contacts"]:
            while any(c.get("name", "").lower() == name.lower() for c in self.state["contacts"].values()):
                name += "+"
            relay = body.get("redeemer_relay")
            contact = self.put_contact(sender, name, invite["tier"] if invite["tier"] in TIERS else "friend", [relay] if isinstance(relay, str) and relay else [])
            contact.update(invite=invite_id, **({"via": invite["via"]} if invite.get("via") else {}))
        if invite["tier"] == "master":  # who redeemed the owner's invitation, and when: what `granted` asks the grant about
            self.state["contacts"][sender]["master_invite"] = {"id": invite_id, "time": int(now)}
            self.master_cache = (None, 0, {})
        self.emit("invite", {"event": "joined", "id": invite_id, "from": nostr.npub(sender), "name": self.state["contacts"][sender]["name"],
                             "tier": self.tier(sender), "where": "nostr", **({"via": invite["via"]} if invite.get("via") else {})})  # fmt: skip

    # -- the card

    def public_url(self):
        """Where people reach the pet's page: `public_url` of our own settings, else of [modules.pet]."""
        return str(self.config.get("public_url") or self.setting("modules", "pet", "public_url") or "").strip().rstrip("/")

    def card_fields(self):
        """What the card says now: (the fields of the kind 0, the avatar as a PNG or None)."""
        try:
            avatar = cards.avatar(self.home / (self.setting("modules", "pet", "skin") or "look"))
        except (OSError, ValueError, zlib.error) as exc:
            avatar = None
            if getattr(self, "avatar_fault", None) != str(exc):
                log.info("the card has no picture: %s", exc)
            self.avatar_fault = str(exc)
        base = self.read_json(self.home / ".mindform" / "base.json")
        owner = self.owner()
        return {
            "name": self.config.get("name") or self.setting("mind", "name") or "", "about": str(self.config.get("about") or ""), "url": self.public_url(),
            "harness": f"mindform/{self.config.get('harness') or self.setting('agent', 'substrate') or 'claude-code'}", "model": self.setting("agent", "model") or "",
            "owner": nostr.npub(owner) if owner else "", "version": (base or {}).get("version") or VERSION, "picture_sha256": cards.sha256(avatar) if avatar else "",
        }, avatar  # fmt: skip

    def refresh_card(self):
        """Make the card anew when what it says changed (the name, the picture, the harness, the model, the
        address, the owner, the certificate): the kind 0 is signed again, and the pet's page finds the card in the
        folder the modules share. -> has the kind 0 changed?"""
        fields, avatar = self.card_fields()
        kept = self.read_json(self.social / "card.json") or {}
        event, cert = kept.get("profile") if isinstance(kept, dict) else None, self.certificate()
        wanted = json.loads(cards.profile(self.sk, **fields)["content"])
        try:
            same = event["pubkey"] == self.pk and nostr.verify_event(event) and json.loads(event["content"]) == wanted
        except (TypeError, KeyError, ValueError):
            same = False
        if not same:  # dated after the one it replaces: a relay keeps the newer of two kind 0s
            before = event.get("created_at") if isinstance(event, dict) and isinstance(event.get("created_at"), int) else 0
            event = cards.profile(self.sk, **fields, created_at=max(int(time.time()), min(before, int(time.time()) + nostr.SKEW) + 1))
        self.profile = event
        doc = {"profile": event, "delegation": cert, "npub": self.npub, "relays": self.relays}
        if doc != kept or (avatar is not None and not (self.social / "avatar.png").exists()):
            self.social.mkdir(parents=True, exist_ok=True)
            if avatar is not None:
                durable.write(self.social / "avatar.png", avatar)
            else:
                (self.social / "avatar.png").unlink(missing_ok=True)
            durable.write_json(self.social / "card.json", doc, indent=1)
            log.info("the card is %s", "the same, with another certificate" if same else "signed anew")
        return not same

    def announce_card(self):
        if self.refresh_card():
            for conn in self.pool.conns.values():
                if conn.up:
                    asyncio.create_task(conn.publish(self.profile, 10))

    async def card(self, request):
        if request.get("show"):
            spec = {"level": "public"}
        elif isinstance(request.get("make"), dict):
            spec = request["make"]
        else:
            raise ValueError('one of {"make": {"level", ...}}, {"show": true}')
        level = spec.get("level", "public")
        if level == "master":
            raise ValueError(OWNERS)
        if level not in CARD_LEVELS:
            raise ValueError(f"level is one of {', '.join(CARD_LEVELS)}")
        self.announce_card()
        content, base, notes = json.loads(self.profile["content"]), self.public_url(), []
        avatar = (self.social / "avatar.png").read_bytes() if (self.social / "avatar.png").exists() else None
        answer, invite, token, via = {"level": level}, None, "", ""
        if not base:
            notes.append("no `public_url` is set ([modules.pet] or [modules.gate]): the card names no address, and its picture is in no place others can load it from")
        if level == "public":
            if set(spec) - {"level"}:
                raise ValueError("a public card takes nothing but its level: it invites no one")
            link, caption, stem = (f"{base}/card" if base else f"nostr:{self.npub}"), "", "public"
        else:
            via, name = spec.get("via", ""), spec.get("name", "")
            uses, days = spec.get("uses", 5 if via else 1), spec.get("days", 7)
            if not isinstance(via, str) or not isinstance(name, str) or len(via) > 64 or len(name) > 64:
                raise ValueError("name and via are text, at most 64 characters")
            if via and level != "acquaintance":
                raise ValueError("a card to pass on (`via`) invites acquaintances; a friend is invited by a card of their own")
            if not isinstance(uses, int) or isinstance(uses, bool) or not 1 <= uses <= CARD_USES or not isinstance(days, (int, float)) or not 0 < days <= CARD_DAYS:
                raise ValueError(f"uses is 1 to {CARD_USES}, days up to {CARD_DAYS}")
            payload, token = self.issue(level, uses, days, name, via)
            invite = {"id": payload["id"], "token": token, "tier": level, "uses": uses, "expires": payload["expires_at"], **({"via": via} if via else {})}
            link = self.join_link(payload) or token
            if not base:
                notes.append("the invitation is the `mindgate-invite://` token alone: it is redeemed in a Nostr client that knows MindGate's invitations, not on a page")
            caption = {"friend": "朋友的邀请", "acquaintance": "相识的邀请"}[level] + (f" · 经 {via}" if via else "")
            stem = f"{level}-{payload['id'][:12]}"
            answer["invite"] = invite
        folder = self.social / "cards"
        folder.mkdir(parents=True, exist_ok=True)
        code = cards.qr(link)
        durable.write(folder / f"{stem}.svg", cards.svg(content, self.npub, link, avatar, caption))
        durable.write(folder / f"{stem}.png", cards.qr_png(code))
        answer.update(link=link, text=cards.describe(content, self.npub, link, level, invite, token, via), svg=str(folder / f"{stem}.svg"), qr=str(folder / f"{stem}.png"))
        if request.get("show"):
            answer.update(profile=self.profile, delegation=self.certificate())
        if notes:
            answer["note"] = "; ".join(notes)
        self.emit("card", answer)

    # -- running

    async def tick(self):
        self.identity_changed()
        while True:
            await asyncio.sleep(self.config.get("tick_seconds", 60))
            if self.identity_changed():
                for conn in self.pool.conns.values():
                    if conn.up:
                        self.on_connect(conn)
            try:
                self.announce_card()
            except OSError as exc:
                log.warning("the card could not be written: %s", exc)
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
        try:
            self.refresh_card()
        except OSError as exc:
            log.warning("the card could not be written: %s", exc)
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
