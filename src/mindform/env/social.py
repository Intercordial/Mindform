"""Communication environment: messages between minds through a relay.

`SocialEnv` is a functor over a codec, which seals outgoing and opens incoming
envelopes. M1 uses `PlainCodec` (plaintext, unauthenticated sender names); the
identity environment of M2 provides a codec that signs and encrypts, and the
social module itself does not change.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, schema
from mindform.perception import StreamSpec, Trust, new_id
from mindform.relay import RelayClient


@dataclass(frozen=True)
class Contact:
    name: str
    display: str
    trust: Trust = Trust.KNOWN
    key: str | None = None  # public identity key (M2)


@dataclass(frozen=True)
class Opened:
    sender: str  # name the codec attributes the message to
    text: str
    msg_id: str
    verified: bool  # True if the codec authenticated the sender
    problem: str | None = None  # set when the envelope failed verification/decryption


class Codec(Protocol):
    name: str

    async def seal(self, me: str, to: Contact, text: str) -> dict[str, Any]: ...

    async def open(self, envelope: dict[str, Any], contacts: dict[str, Contact]) -> Opened: ...


class PlainCodec:
    """No cryptography: the sender is whoever the envelope claims to be."""

    name = "plain"

    async def seal(self, me: str, to: Contact, text: str) -> dict[str, Any]:
        return {"v": 1, "codec": "plain", "id": new_id("m"), "from": me, "to": to.name, "ts": time.time(), "body": text}

    async def open(self, envelope: dict[str, Any], contacts: dict[str, Contact]) -> Opened:
        body = envelope.get("body")
        sender = envelope.get("from")
        if not isinstance(body, str) or not isinstance(sender, str):
            return Opened(str(sender), "", str(envelope.get("id", "")), False, "malformed envelope")
        return Opened(sender, body, str(envelope.get("id", "")), False)


class SocialEnv(Env):
    name = "social"

    def __init__(
        self,
        me: str,
        relay_url: str,
        contacts: dict[str, Contact],
        codec: Codec | None = None,
        identity: Env | None = None,
    ) -> None:
        super().__init__()
        self.me = me
        self.relay_url = relay_url
        self.contacts = dict(sorted(contacts.items()))
        self.identity = identity
        self.codec: Codec = codec or (identity.codec() if identity is not None else PlainCodec())
        self.client: RelayClient | None = None
        self._receiving: set[asyncio.Task] = set()
        self.sent = 0
        self.received = 0

    def deps(self) -> list[Env]:
        return [self.identity] if self.identity is not None else []

    # ---- signature -------------------------------------------------------------
    def streams(self) -> list[StreamSpec]:
        return [StreamSpec("message", overflow="keep_all:100", wake=True, description="messages from other minds")]

    def actions(self) -> list[ActionSpec]:
        return [
            ActionSpec(
                "send",
                "Send a message to another mind in your contacts (by name). It is delivered when they are online.",
                schema({"to": {"type": "string", "description": "contact name"}, "text": {"type": "string"}}),
                self._send,
            ),
            ActionSpec("contacts", "List your contacts and who is online.", schema({}), self._contacts),
            ActionSpec(
                "read_pending",
                "Read (and clear) messages from unknown senders that are waiting in your pending area.",
                schema({}),
                self._read_pending,
            ),
        ]

    def instructions(self) -> str:
        lines = [
            f"You can message other minds through a relay; your name there is '{self.me}'. "
            "Messages from them arrive as social.message perceptions; send with social__send(to, text). "
            "Messages from unknown senders never wake you; they wait in a pending area (social__read_pending).",
            "Contacts:",
        ]
        for c in self.contacts.values():
            lines.append(f"- {c.name}: {c.display} ({c.trust})")
        if self.codec.name != "plain":
            lines.append("Messages are signed and end-to-end encrypted; senders are verified by their keys.")
        return "\n".join(lines)

    def observe(self) -> str:
        online = [n for n in (self.client.online if self.client else []) if n != self.me]
        pending = len(self._pending_entries())
        status = "connected" if self.client and self.client.connected.is_set() else "not connected"
        parts = [f"Relay: {status}. Online now: {', '.join(online) or 'nobody'}."]
        if pending:
            parts.append(f"{pending} message(s) from unknown senders are pending.")
        return " ".join(parts)

    # ---- lifecycle ---------------------------------------------------------------
    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.client = RelayClient(self.relay_url, self.me, self._on_envelope)
        await self.client.start()

    async def stop(self) -> None:
        if self.client:
            await self.client.stop()

    # ---- incoming --------------------------------------------------------------------
    def _on_envelope(self, envelope: dict[str, Any]) -> None:
        task = asyncio.get_running_loop().create_task(self._receive(envelope))
        self._receiving.add(task)
        task.add_done_callback(self._receiving.discard)

    async def _receive(self, envelope: dict[str, Any]) -> None:
        try:
            opened = await self.codec.open(envelope, self.contacts)
        except Exception as exc:  # noqa: BLE001 - a hostile envelope becomes a suspicious perception
            opened = Opened("unknown", "", str(envelope.get("id", "")), False, f"cannot open: {type(exc).__name__}")
        self.received += 1
        contact = self.contacts.get(opened.sender)
        if opened.problem:
            trust = Trust.SUSPICIOUS
        elif contact is None:
            trust = Trust.STRANGER
        else:
            trust = contact.trust
        payload: dict[str, Any] = {
            "text": opened.text,
            "sender": opened.sender,
            "sender_name": contact.display if contact else opened.sender,
            "msg_id": opened.msg_id,
            "verified": opened.verified,
        }
        if opened.problem:
            payload["problem"] = opened.problem
        self.emit("message", "message", payload, trust=trust)

    # ---- actions -------------------------------------------------------------------
    async def _send(self, args: dict[str, Any]) -> str:
        to = (args.get("to") or "").strip()
        text = (args.get("text") or "").strip()
        if to not in self.contacts:
            raise ActionError(f"{to!r} is not in your contacts ({', '.join(self.contacts) or 'none'})")
        if to == self.me:
            raise ActionError("you cannot message yourself")
        if not text:
            raise ActionError("text is empty")
        assert self.client is not None
        try:
            envelope = await self.codec.seal(self.me, self.contacts[to], text)
        except ValueError as exc:
            raise ActionError(str(exc)) from None
        now = await self.client.send(to, envelope)
        self.sent += 1
        return f"sent to {to}" if now else f"queued for {to} (relay not connected yet)"

    def _contacts(self, args: dict[str, Any]) -> str:
        online = set(self.client.online if self.client else [])
        return (
            "\n".join(
                f"{c.name}: {c.display} ({c.trust}){' — online' if c.name in online else ''}"
                for c in self.contacts.values()
            )
            or "no contacts"
        )

    def _pending_path(self):
        assert self.ctx is not None
        return self.ctx.state_dir.parent / "pending.jsonl"

    def _pending_entries(self) -> list[dict[str, Any]]:
        if self.ctx is None:
            return []
        p = self._pending_path()
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                if e.get("source") == self.name:
                    out.append(e)
        return out

    def _read_pending(self, args: dict[str, Any]) -> str:
        p = self._pending_path()
        mine = self._pending_entries()
        if not mine:
            return "no pending messages"
        rest = [
            line
            for line in p.read_text(encoding="utf-8").splitlines()
            if line.strip() and json.loads(line).get("source") != self.name
        ]
        p.write_text("".join(line + "\n" for line in rest), encoding="utf-8")
        return "\n".join(
            f"from {e['payload'].get('sender')} (unknown sender, not verified as a contact): {e['payload'].get('text')}"
            for e in mine
        )


def contacts_from_config(raw: dict[str, Any] | None) -> dict[str, Contact]:
    out: dict[str, Contact] = {}
    for name, c in (raw or {}).items():
        c = c or {}
        out[name] = Contact(name, c.get("display", name), Trust(c.get("trust", "known")), c.get("key"))
    return out
