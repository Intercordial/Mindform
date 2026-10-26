"""Voice environment: the owner talking to the minds through a microphone.

A functor over the shared `World`: the world merges recognized speech segments
into utterances (rx.Coalescer) and hands each utterance to the addressed mind's
voice module (spec R-3: named, else the host; with the owner present in XR
also the one pinched, faced or nearest, with a note saying why), which pushes
it as a `voice.utterance` perception. Speech output is the world's job: `world__say` is synthesized with
this mind's voice whenever a viewer has audio on.
"""

from __future__ import annotations

from mindform.env.base import Env, EnvContext
from mindform.perception import Modality, StreamSpec, Trust
from mindform.world import World


class VoiceEnv(Env):
    name = "voice"

    def __init__(self, world: World, agent_id: str) -> None:
        super().__init__()
        self.world = world
        self.agent_id = agent_id

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("utterance", Modality.AUDIO, overflow="keep_all:50", wake=True, interactive=True,
                       description="what your owner said to you by voice (speech recognition)"),
        ]  # fmt: skip

    def instructions(self) -> str:
        return (
            "Your owner can also talk to you by voice in the studio. What they said arrives as voice.utterance "
            "(speech recognition, so expect small mistakes, e.g. names heard as homophones; ask if something is "
            "unclear). Answer out loud with world__say: when your owner has audio on it is spoken with your own "
            "voice, so in a spoken conversation say one short, natural sentence (about 25 characters) and let them "
            "answer — talk is a back-and-forth, not a speech. Answer first; gestures and housekeeping can follow."
        )

    def observe(self) -> str | None:
        if not self.world.owner_present():
            return None
        return "Your owner has audio on (your world__say is spoken aloud)." if self.world.audio_on() else None

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.world.voices[self.agent_id] = self

    async def stop(self) -> None:
        self.world.voices.pop(self.agent_id, None)

    def utterance(self, text: str, addressed: bool, note: str | None = None) -> None:
        """`note`: why the utterance is meant for this mind and what was pointed at (spec R-3, R-4)."""
        if self.ctx is None or not addressed:
            return
        payload = {"text": text, "sender": "owner", "sender_name": self.world.owner}
        if note:
            payload["note_for_mind"] = note
        self.emit("utterance", "speech", payload, trust=Trust.OWNER, modality=Modality.AUDIO)
