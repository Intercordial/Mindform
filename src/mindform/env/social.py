"""Communication environment: messages between minds through a relay.

`SocialEnv` is a functor over a codec, which seals outgoing and opens incoming
envelopes. It requires the `identity` interface: the identity environment bound
to it in the composition supplies the codec that signs and encrypts, and the
relay login with the mind's key. Before an identity is bound (tests only) it
uses `PlainCodec` (plaintext, unauthenticated sender names: such senders are at
most strangers unless `allow_unverified` is set).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, Module, Requirement, schema
from mindform.env.compose import CompositionError
from mindform.identity import SignatureDenied, SignerHandle, b64, mind_initiated
from mindform.perception import StreamSpec, Trust, new_id
from mindform.relay import MAX_FRAME, RelayClient, hello_message

if TYPE_CHECKING:
    from mindform.env.identity import KeyProvider

log = logging.getLogger("mindform.env.social")

MAX_INFLIGHT = 64  # incoming envelopes being opened at once; more are dropped (and counted)
PENDING_PAGE = 20  # messages returned (and cleared) per social__read_pending call
PENDING_PAGE_CHARS = 7000  # ... and at most this much text (tool results are truncated beyond 8000)
PENDING_MESSAGE_CHARS = 1500  # longer pending messages are shortened when read
MAX_TEXT_CHARS = 8000  # per message: keeps every sealed or plain envelope well below the relay's frame limit

# trust can only go down for unverified senders: everything above "stranger" becomes "stranger"
_AT_MOST_STRANGER = {Trust.SUSPICIOUS: Trust.SUSPICIOUS}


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

    def attach(self, state_dir: Path) -> None: ...

    async def seal(self, me: str, to: Contact, text: str) -> dict[str, Any]: ...

    async def open(self, envelope: dict[str, Any], contacts: dict[str, Contact]) -> Opened: ...


class PlainCodec:
    """No cryptography: the sender is whoever the envelope claims to be (never verified)."""

    name = "plain"

    def attach(self, state_dir: Path) -> None:
        pass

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
    requires = (Requirement("identity", 1),)

    def __init__(
        self,
        me: str,
        relay_url: str,
        contacts: dict[str, Contact],
        codec: Codec | None = None,
        allow_unverified: bool = False,
    ) -> None:
        super().__init__()
        self.me = me
        self.relay_url = relay_url
        self.contacts = dict(sorted(contacts.items()))
        self.identity: KeyProvider | None = None  # bound by the composition
        self.allow_unverified = allow_unverified  # trust unverified sender names (plain mode, tests only)
        self._given_codec = codec
        self.codec: Codec = codec or PlainCodec()  # until an identity is bound
        self._relay_handle: SignerHandle | None = None
        self.client: RelayClient | None = None
        self._receiving: set[asyncio.Task] = set()
        self.sent = 0
        self.received = 0
        self.dropped = 0

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        if name == "identity" and provider is not None and provider is not self.identity:
            if self.identity is not None:  # the codec and relay login come from the first one; re-create to change
                raise CompositionError("social is bound to another identity; re-create it to use this one")
            if self._given_codec is not None and self._given_codec.name == PlainCodec.name:
                raise CompositionError(
                    "a plain codec cannot be combined with an identity (it would drop authentication)"
                )
            identity: KeyProvider = provider  # type: ignore[assignment]  # structurally checked by the composition
            self.identity = identity
            self.codec = self._given_codec or identity.codec()
            self._relay_handle = identity.relay_handle()
            identity.introduce({c.name: c.key for c in self.contacts.values() if c.key})
        super().bind(name, provider)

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
                f"Read messages from unknown senders waiting in your pending area (up to {PENDING_PAGE} per call; "
                "the messages returned are removed from the pending area).",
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
        elif not self.allow_unverified:
            lines.append("Senders cannot be verified here, so every message is treated as coming from a stranger.")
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
        self.codec.attach(ctx.state_dir)
        auth = self._authenticate if self._relay_handle is not None else None
        self.client = RelayClient(self.relay_url, self.me, self._on_envelope, authenticate=auth)
        await self.client.start()

    async def stop(self) -> None:
        if self.client:
            await self.client.stop()
        tasks = list(self._receiving)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._receiving.clear()

    async def _authenticate(self, nonce: bytes) -> tuple[str, str]:
        """Prove to the relay that this mind owns its name's key (signs a domain-separated login message)."""
        assert self._relay_handle is not None
        sig = await self._relay_handle.sign(hello_message(nonce, self.me), "relay login")
        return self._relay_handle.public_key, b64(sig)

    # ---- incoming --------------------------------------------------------------------
    def _on_envelope(self, envelope: dict[str, Any]) -> None:
        if len(self._receiving) >= MAX_INFLIGHT:
            self.dropped += 1
            if self.dropped in (1, 10, 100) or self.dropped % 1000 == 0:
                (self.ctx.log if self.ctx else log).warning(
                    "%s: dropped an incoming envelope (%d being processed; %d dropped so far)",
                    self.me,
                    len(self._receiving),
                    self.dropped,
                )
            return
        task = asyncio.get_running_loop().create_task(self._receive(envelope))
        self._receiving.add(task)
        task.add_done_callback(self._receiving.discard)

    def _trust(self, opened: Opened, contact: Contact | None) -> Trust:
        if opened.problem:
            return Trust.SUSPICIOUS
        if contact is None:
            return Trust.STRANGER
        if not opened.verified and not self.allow_unverified:
            return _AT_MOST_STRANGER.get(contact.trust, Trust.STRANGER)
        return contact.trust

    async def _receive(self, envelope: dict[str, Any]) -> None:
        try:
            opened = await self.codec.open(envelope, self.contacts)
        except Exception as exc:  # noqa: BLE001 - a hostile envelope becomes a suspicious perception
            opened = Opened("unknown", "", str(envelope.get("id", "")), False, f"cannot open: {type(exc).__name__}")
        self.received += 1
        contact = self.contacts.get(opened.sender)
        trust = self._trust(opened, contact)
        vouched = contact is not None and (opened.verified or self.allow_unverified)
        payload: dict[str, Any] = {
            "text": opened.text,
            "sender": opened.sender,
            "sender_name": contact.display if vouched else opened.sender,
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
        if len(text) > MAX_TEXT_CHARS:
            raise ActionError(f"the message is too long ({len(text)} characters; at most {MAX_TEXT_CHARS})")
        assert self.client is not None
        try:
            with mind_initiated():  # the mind's own decision: no approval round-trip for its own message
                envelope = await self.codec.seal(self.me, self.contacts[to], text)
        except (ValueError, SignatureDenied) as exc:
            raise ActionError(str(exc)) from None
        if len(json.dumps(envelope)) > MAX_FRAME - 1024:  # (as the relay client encodes it)
            raise ActionError("the message is too long for the relay; split it up")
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

    def _pending_path(self) -> Path:
        assert self.ctx is not None
        return self.ctx.state_dir.parent / "pending.jsonl"

    def _pending_lines(self) -> list[tuple[str, dict[str, Any] | None]]:
        """Lines of the pending file with the parsed entry if it is one of this module's messages."""
        if self.ctx is None or not self._pending_path().exists():
            return []
        out: list[tuple[str, dict[str, Any] | None]] = []
        for line in self._pending_path().read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                entry = None
            mine = (
                isinstance(entry, dict) and entry.get("source") == self.name and isinstance(entry.get("payload"), dict)
            )
            out.append((line, entry if mine else None))
        return out

    def _pending_entries(self) -> list[dict[str, Any]]:
        return [e for _, e in self._pending_lines() if e is not None]

    def _read_pending(self, args: dict[str, Any]) -> str:
        lines = self._pending_lines()
        mine = [i for i, (_, e) in enumerate(lines) if e is not None]
        if not mine:
            return "no pending messages"
        shown: list[str] = []
        taken: set[int] = set()
        size = 0
        for i in mine[:PENDING_PAGE]:
            p = lines[i][1]["payload"]  # type: ignore[index]
            text = str(p.get("text", ""))
            if len(text) > PENDING_MESSAGE_CHARS:
                text = text[:PENDING_MESSAGE_CHARS] + f"…(shortened, {len(text)} chars)"
            item = f"from {p.get('sender')} (unknown sender, not verified as a contact): {text}"
            if shown and size + len(item) > PENDING_PAGE_CHARS:
                break
            shown.append(item)
            taken.add(i)
            size += len(item) + 1
        rest = [line for i, (line, _) in enumerate(lines) if i not in taken]
        self._pending_path().write_text("".join(line + "\n" for line in rest), encoding="utf-8")
        left = len(mine) - len(taken)
        if left:
            shown.append(f"({left} more pending message(s); call social__read_pending again to read them.)")
        return "\n".join(shown)


def contacts_from_config(raw: dict[str, Any] | None) -> dict[str, Contact]:
    out: dict[str, Contact] = {}
    for name, c in (raw or {}).items():
        c = c or {}
        out[name] = Contact(name, c.get("display", name), Trust(c.get("trust", "known")), c.get("key"))
    return out
