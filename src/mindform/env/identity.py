"""Identity environment: the mind's view of its own key, parameterized by a Signer.

The environment exposes the public identity, lets the mind sign its own
statements, and turns signature requests from callers whose policy is "ask"
into perceptions the mind approves or denies. It also provides the sealed codec
used by the communication environment (`SocialEnv(identity=...)`).
"""

from __future__ import annotations

import asyncio
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, schema
from mindform.identity import SealedCodec, Signer, b64, fingerprint
from mindform.perception import StreamSpec, new_id

APPROVAL_TIMEOUT_S = 600


class IdentityEnv(Env):
    name = "identity"

    def __init__(self, signer: Signer, me: str, directory: dict[str, str] | None = None) -> None:
        super().__init__()
        self.signer = signer
        self.me = me
        self.directory = dict(directory or {})
        self._pending: dict[str, tuple[asyncio.Future[bool], str, str]] = {}
        signer.approver = self._ask

    def codec(self) -> SealedCodec:
        return SealedCodec(self.signer, self.me, self.directory)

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
        auto = sorted(k for k, v in self.signer.policy.items() if v == "auto" and k != "*")
        return (
            f"Your identity is a key pair; your public key fingerprint is {fingerprint(self.signer.public_key)}. "
            "The private key never leaves you and is never shown to you or anyone. "
            f"Your messages are signed and encrypted automatically ({', '.join(auto) or 'nothing'} may use the key "
            "without asking). Any other use arrives as an identity.sign_request perception: approve it with "
            "identity__approve_signature only if you understand and agree with what is being signed; otherwise "
            "deny it with identity__deny_signature."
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
    async def _ask(self, caller: str, purpose: str, data: bytes) -> bool:
        if self.ctx is None:
            return False
        rid = new_id("sig")
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        preview = data[:200].decode("utf-8", errors="replace")
        self._pending[rid] = (fut, caller, purpose)
        self.emit(
            "sign_request",
            "sign_request",
            {
                "text": f"{caller} asks to use your key ({purpose}): {preview}",
                "request_id": rid,
                "caller": caller,
                "purpose": purpose,
            },
        )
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
        return f"public key {self.signer.public_key} (fingerprint {fingerprint(self.signer.public_key)})"

    async def _sign_statement(self, args: dict[str, Any]) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise ActionError("text is empty")
        sig = await self.signer.sign(text.encode(), caller="self", purpose="statement")
        return f"signature (base64): {b64(sig)}"

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
