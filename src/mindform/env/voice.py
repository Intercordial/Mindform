"""Voice environment: the owner talking to the minds through a microphone.

A functor over the house's `Gateway` (the owner's window): the Gateway merges
recognized speech segments into utterances (rx.Coalescer) and hands each
utterance to the addressed mind's voice module (or the primary mind's), which
pushes it as a `voice.utterance` perception. Speech output is the Xirang
environment's job: `xirang__say` is synthesized with this mind's voice whenever
a viewer has audio on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mindform.env.base import Env, EnvContext
from mindform.perception import Modality, StreamSpec, Trust

if TYPE_CHECKING:
    from mindform.gateway import Gateway


class VoiceEnv(Env):
    name = "voice"

    def __init__(self, gateway: Gateway, agent_id: str) -> None:
        super().__init__()
        self.gateway = gateway
        self.agent_id = agent_id

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("utterance", Modality.AUDIO, overflow="keep_all:50", wake=True, interactive=True,
                       description="what your owner said to you by voice (speech recognition)"),
        ]  # fmt: skip

    def instructions(self) -> str:
        return (
            "Your owner can also talk to you by voice. What they said arrives as voice.utterance "
            "(speech recognition, so expect small mistakes, e.g. names heard as homophones; ask if something is "
            "unclear). Answer out loud with xirang__say: when your owner has audio on it is spoken with your own "
            "voice, so in a spoken conversation say one short, natural sentence (about 25 characters) and let them "
            "answer — talk is a back-and-forth, not a speech. Answer first; gestures and housekeeping can follow."
        )

    def observe(self) -> str | None:
        if not self.gateway.owner_present():
            return None
        return "Your owner has audio on (your xirang__say is spoken aloud)." if self.gateway.audio_on() else None

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.gateway.voices[self.agent_id] = self

    async def stop(self) -> None:
        if self.gateway.voices.get(self.agent_id) is self:  # a successor started by hot-plug stays registered
            del self.gateway.voices[self.agent_id]

    def utterance(self, text: str, addressed: bool) -> None:
        if self.ctx is None or not addressed:
            return
        self.emit("utterance", "speech", {"text": text, "sender": "owner", "sender_name": self.gateway.owner_name},
                  trust=Trust.OWNER, modality=Modality.AUDIO)  # fmt: skip
