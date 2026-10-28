"""Voice environment: the owner talking to the minds through a microphone.

A functor over the house's `Gateway` (the owner's window): the Gateway merges
recognized speech segments into utterances (rx.Coalescer), decides whom each one
is for (attention.py: the minds named, the one in an ongoing conversation, or
with push-to-talk the primary mind; with the owner there in person also the
mind pinched, faced or nearest, spec R-3) and hands it to that mind's voice module,
which pushes it as a `voice.utterance` perception; what is not for it reaches it
through the plot as overheard speech. Speech output is the Xirang environment's
job: `xirang.say` is synthesized with this mind's voice whenever a viewer has
audio on.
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
            "unclear). Answer out loud with xirang.say: when your owner has audio on it is spoken with your own "
            "voice, so in a spoken conversation say one short, natural sentence (about 25 characters) and let them "
            "answer — talk is a back-and-forth, not a speech. Answer first; gestures and housekeeping can follow."
        )

    def observe(self) -> str | None:
        if not self.gateway.owner_present():
            return None
        return "Your owner has audio on (your xirang.say is spoken aloud)." if self.gateway.audio_on() else None

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.gateway.voices[self.agent_id] = self

    async def stop(self) -> None:
        if self.gateway.voices.get(self.agent_id) is self:  # a successor started by hot-plug stays registered
            del self.gateway.voices[self.agent_id]

    def utterance(self, text: str, addressed: bool, note: str | None = None) -> None:
        """Something the owner said to this mind; `note` is a remark shown with it (e.g. that the mind's own line
        was just cut off by the owner talking, [V-6]; with the owner there in person, why the words are meant for
        this mind and what the owner pointed at, spec R-3, R-4)."""
        if self.ctx is None or not addressed:
            return
        payload = {"text": text, "sender": "owner", "sender_name": self.gateway.owner_name}
        if note:
            payload["note_for_mind"] = note
        self.emit("utterance", "speech", payload, trust=Trust.OWNER, modality=Modality.AUDIO)
