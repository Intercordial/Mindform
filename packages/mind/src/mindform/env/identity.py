"""Identity environment: the mind's view of its own key, parameterized by a Signer.

The environment exposes the public identity, lets the mind sign its own
statements, and turns key uses by callers whose policy is "ask" into perceptions
the mind approves or denies. It mints the caller-bound signer handles of the
communication environment: the sealed codec (`codec()`, caller "social") and the
relay login (`relay_handle()`, caller "relay").
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from mindform.canon import ScopedSigner
from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, Interface, schema
from mindform.identity import SealedCodec
from mindform.keys import SELF, SignatureDenied, Signer, SignerHandle, b64, fingerprint
from mindform.perception import StreamSpec, new_id

APPROVAL_TIMEOUT_S = 600
PREVIEW_CHARS = 2000
STATEMENT_DOMAIN = b"mindform/statement/v1\n"  # [I-18]: a statement can never be a signature for another protocol


@dataclass(frozen=True)
class XirangSigners:
    """The key capabilities of the Xirang environment [X-40], each bound to one caller and scoped to purposes."""

    world: ScopedSigner  # caller "xirang" (auto): actions, sessions, element, kind and asset definitions,
    # and its consent to an operator's agent certificate
    land: ScopedSigner  # caller "xirang_land" (ask): registry records and grants
    host: ScopedSigner  # caller "xirang_host" (auto): snapshots of the plots the mind holds, signed by its host


@runtime_checkable
class KeyProvider(Protocol):
    """What dependents need from an identity: the sealed codec, the relay login, Xirang signers and a directory."""

    @property
    def public_key(self) -> str: ...
    def codec(self) -> SealedCodec: ...
    def relay_handle(self) -> SignerHandle: ...
    def xirang_signers(self) -> XirangSigners: ...
    def introduce(self, keys: dict[str, str]) -> None: ...


IDENTITY = Interface("identity", 1, KeyProvider)


class IdentityEnv(Env):
    name = "identity"
    provides = (IDENTITY,)

    def __init__(self, signer: Signer, me: str, directory: dict[str, str] | None = None) -> None:
        super().__init__()
        self._signer = signer
        self._self = signer.handle(SELF)
        self.me = me
        self.directory = dict(directory or {})
        self._names: dict[str, str] = {key: name for name, key in sorted(self.directory.items())}
        self._pending: dict[str, tuple[asyncio.Future[bool], str, str]] = {}
        signer.approver = self._ask

    @property
    def public_key(self) -> str:
        return self._signer.public_key

    def codec(self) -> SealedCodec:
        return SealedCodec(self._signer.handle("social"), self.me, self.directory)

    def relay_handle(self) -> SignerHandle:
        return self._signer.handle("relay")

    def xirang_signers(self) -> XirangSigners:
        return XirangSigners(
            world=ScopedSigner(
                self._signer.handle("xirang"), {"action", "session", "element", "kind", "asset", "cert"}
            ),
            land=ScopedSigner(self._signer.handle("xirang_land"), {"record", "grant"}),
            host=ScopedSigner(self._signer.handle("xirang_host"), {"snapshot"}),
        )

    def introduce(self, keys: dict[str, str]) -> None:
        """Learn whose keys these are (name -> key), to name counterparts in approval requests."""
        for name, key in keys.items():
            self._names[key] = name

    # ---- signature -------------------------------------------------------------
    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec(
                "sign_request", overflow="keep_all:50", wake=True, description="someone asks to use your identity key"
            )
        ]

    def actions(self) -> list[ActionSpec]:
        return [
            ActionSpec("whoami", "Show your public identity key and its fingerprint.", schema({}), self._whoami),
            ActionSpec(
                "sign_statement",
                "Sign a statement with your identity key (to prove it was you).",
                schema({"text": {"type": "string"}}),
                self._sign_statement,
            ),
            ActionSpec(
                "approve_signature",
                "Approve a pending request to use your identity key.",
                schema({"request_id": {"type": "string"}}),
                self._approve,
            ),
            ActionSpec(
                "deny_signature",
                "Deny a pending request to use your identity key.",
                schema({"request_id": {"type": "string"}}),
                self._deny,
            ),
        ]

    def instructions(self) -> str:
        policy = self._signer.policy
        auto = sorted(k for k, v in policy.items() if v == "auto" and k != "*")
        return (
            f"Your identity is a key pair; your public key fingerprint is {fingerprint(self.public_key)}. "
            "The private key never leaves you and is never shown to you or anyone. "
            f"Your messages are signed and encrypted automatically ({', '.join(auto) or 'nothing'} may use the key "
            "without asking); what you do yourself with your tools (e.g. identity.sign_statement) never needs "
            "approval. Any other use arrives as an identity.sign_request perception: approve it with "
            "identity.approve_signature only if you understand and agree with what is being signed; otherwise "
            "deny it with identity.deny_signature."
        )

    def observe(self) -> str | None:
        if not self._pending:
            return None
        return f"{len(self._pending)} signature request(s) waiting for your decision."

    async def stop(self) -> None:
        for fut, _, _ in self._pending.values():
            if not fut.done():
                fut.set_result(False)
        self._pending.clear()

    # ---- approval flow ------------------------------------------------------------
    def describe(self, caller: str, purpose: str, data: bytes, counterpart: str | None) -> str:
        """What the mind sees when asked: who, for what, with whom, and enough of the data to decide."""
        lines = [f"{caller} asks to use your key ({purpose})."]
        if counterpart is not None:
            try:
                fp = fingerprint(counterpart)
            except (ValueError, TypeError):
                fp = "invalid key"
            lines.append(f"Counterpart: {self._names.get(counterpart, 'unknown key')} (key fingerprint {fp}).")
        lines.append(f"Data: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            lines.append("The data is binary and not shown.")
        else:
            shown = f"first {PREVIEW_CHARS} of {len(text)}" if len(text) > PREVIEW_CHARS else f"all {len(text)}"
            lines.append(f"Content ({shown} characters):\n{text[:PREVIEW_CHARS]}")
        return "\n".join(lines)

    async def _ask(self, caller: str, purpose: str, data: bytes, counterpart: str | None = None) -> bool:
        if self.ctx is None:
            return False
        rid = new_id("sig")
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[rid] = (fut, caller, purpose)
        payload: dict[str, Any] = {
            "text": self.describe(caller, purpose, data, counterpart),
            "request_id": rid,
            "caller": caller,
            "purpose": purpose,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        if counterpart is not None:
            payload["counterpart"] = counterpart
            payload["counterpart_name"] = self._names.get(counterpart)
        self.emit("sign_request", "sign_request", payload)
        try:
            return await asyncio.wait_for(fut, APPROVAL_TIMEOUT_S)
        except TimeoutError:
            return False
        finally:
            self._pending.pop(rid, None)

    def _resolve(self, rid: str, value: bool) -> str:
        entry = self._pending.get(rid)
        if entry is None:
            raise ActionError(f"no pending signature request {rid}")
        fut, caller, purpose = entry
        if not fut.done():
            fut.set_result(value)
        return f"{'approved' if value else 'denied'}: {caller} ({purpose})"

    def _approve(self, args: dict[str, Any]) -> str:
        return self._resolve(args.get("request_id", ""), True)

    def _deny(self, args: dict[str, Any]) -> str:
        return self._resolve(args.get("request_id", ""), False)

    def _whoami(self, args: dict[str, Any]) -> str:
        return f"public key {self.public_key} (fingerprint {fingerprint(self.public_key)})"

    async def _sign_statement(self, args: dict[str, Any]) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise ActionError("text is empty")
        try:
            sig = await self._self.sign(STATEMENT_DOMAIN + text.encode(), "statement")
        except SignatureDenied as exc:
            raise ActionError(str(exc)) from None
        return f"signature (base64) of 'mindform/statement/v1\\n' followed by the text: {b64(sig)}"

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
