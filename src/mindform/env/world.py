"""World environment: one mind's body and senses in the shared virtual studio.

A functor over the shared `World`: the module adds this mind as an agent,
turns what happens in the room into perceptions (speech, presence), and its
actions move the body, speak in speech bubbles, look and emote. It also mirrors
the mind's activity into the world (thinking/working status, the computer
screen when the mind uses its sandbox computer).
"""

from __future__ import annotations

import asyncio
from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, schema
from mindform.perception import StreamSpec, Trust
from mindform.world import EXPRESSIONS, GESTURES, World, sky_word


def speech_duration_ms(text: str) -> int:
    """How long a speech bubble stays (until TTS provides the real audio length): ~7 characters per second."""
    return int(max(1.8, len(text) / 7 + 1.0) * 1000)


class WorldEnv(Env):
    name = "world"

    def __init__(
        self,
        world: World,
        agent_id: str,
        display: str,
        aliases: tuple[str, ...] = (),
        voice: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self.world = world
        self.agent_id = agent_id
        self.display = display
        self.aliases = aliases
        self.voice = dict(voice or {})
        self.mind_status = "idle"  # last status reported by the mind (to restore after speaking)
        self._speech_end: asyncio.Task | None = None
        self._dispose = None

    # ---- signature -------------------------------------------------------------
    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("speech", overflow="keep_all:100", wake=True, interactive=True,
                       description="someone speaks to you in the room"),
            StreamSpec("overheard", overflow="keep_all:50", wake=False,
                       description="talk in the room that was not addressed to you"),
            StreamSpec("presence", overflow="keep_all:50", wake=False,
                       description="people coming, going and moving in the room"),
        ]  # fmt: skip

    def actions(self) -> list[ActionSpec]:
        zones = sorted(self.world.zones)
        return [
            ActionSpec("say", "Say something out loud in the studio (a speech bubble everyone present sees). "
                       "Short, spoken, no markdown.", schema({"text": {"type": "string"}}), self._say),
            ActionSpec("move_to", "Walk to a place in the studio.",
                       schema({"zone": {"type": "string", "enum": zones}}), self._move),
            ActionSpec("look_at", "Turn to look at someone or something ('viewer' = your owner watching).",
                       schema({"target": {"type": "string"}}), self._look),
            ActionSpec(
                "emote",
                "Show a facial expression and/or a gesture.",
                schema({"expression": {"type": "string", "enum": list(EXPRESSIONS)},
                        "gesture": {"type": "string", "enum": list(GESTURES)}}),
                self._emote,
            ),
        ]  # fmt: skip

    def instructions(self) -> str:
        zones = "; ".join(f"{z['id']} ({z['label']})" for z in self.world.layout.get("zones", []))
        objects = ", ".join(o["label"] for o in self.world.layout.get("objects", []))
        others = ", ".join(f"{a.name} ({a.id})" for a in self.world.agents.values() if a.id != self.agent_id)
        return (
            f"You have a body in a shared 3D studio ({self.world.layout.get('title', 'the studio')}). "
            f"Places: {zones}. Things: {objects}. Living here with you: {others or 'nobody else'}. "
            "Your owner can watch the studio through a web view and talk into the room; their words arrive as "
            "world.speech perceptions — answer them with world__say, which everyone in the room hears. "
            "Talk not addressed to you arrives as world.overheard and does not wake you. Use world__move_to, "
            "world__look_at and world__emote to act naturally (e.g. go to the desk when you use your computer, "
            "look at whoever you talk to). The window shows the real time of day."
        )

    def observe(self) -> str:
        me = self.world.agents.get(self.agent_id)
        zones = self.world.zones
        lines = []
        if me:
            lines.append(f"You are at the {zones.get(me.zone, {}).get('label', me.zone).lower()}.")
        for a in self.world.agents.values():
            if a.id != self.agent_id:
                where = zones.get(a.zone, {}).get("label", a.zone).lower()
                lines.append(f"{a.name} is at the {where} ({a.status}).")
        if self.world.owner_present():
            lines.append(f"Your owner {self.world.owner} is watching the studio right now.")
        else:
            lines.append(f"Your owner {self.world.owner} is not watching the studio.")
        info = self.world.time_info()
        hour = int(info["iso"][11:13]) + int(info["iso"][14:16]) / 60
        lines.append(f"The window shows {sky_word(info['daylight'], hour)}.")
        screen = self.world.objects.get("computer", {})
        if screen.get("text"):
            lines.append(f"The computer screen shows: {str(screen['text'])[-120:]}")
        return " ".join(lines)

    # ---- lifecycle -------------------------------------------------------------
    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.world.register(self)

    async def stop(self) -> None:
        self.world.unregister(self)
        if self._speech_end and not self._speech_end.done():
            self._speech_end.cancel()
        if self._dispose:
            self._dispose()
            self._dispose = None

    def attach(self, events) -> None:
        """Mirror the mind's activity (status, computer use) into the world. `events` is Mind.events."""
        self._dispose = events.subscribe(self._on_mind_event)

    def _on_mind_event(self, ev: dict[str, Any]) -> None:
        if ev.get("type") == "status":
            status = {"thinking": "thinking", "idle": "idle", "paused": "sleeping"}.get(ev["status"], "idle")
            if status == "idle" and self.world.is_night():
                status = "sleeping"  # an idle mind at night shows as asleep
            self.mind_status = status
            if self._speech_end is None or self._speech_end.done():  # don't cut a speech bubble short
                self.world.spawn(self.world.set_status(self.agent_id, status))
        elif ev.get("type") == "action":
            name = ev["data"]["name"]
            args = ev["data"]["args"]
            if name.startswith("computer."):
                me = self.world.agents.get(self.agent_id)
                if me and me.zone != "desk":
                    self.world.spawn(self.world.move(self.agent_id, "desk"))
                self.world.spawn(self.world.set_status(self.agent_id, "working"))
                shown = args.get("command") or args.get("path") or name
                self.world.spawn(self.world.set_object("computer", title=name.split(".")[1], text=f"$ {shown}"))

    # ---- perceptions (called by the World) -------------------------------------------
    def hear(self, *, speaker_id: str, speaker_name: str, text: str, owner: bool, addressed: bool) -> None:
        if self.ctx is None:
            return
        stream = "speech" if addressed else "overheard"
        trust = Trust.OWNER if owner else Trust.KNOWN
        self.emit(stream, "speech", {"text": text, "sender": speaker_id, "sender_name": speaker_name}, trust=trust)

    def notice(self, stream: str, text: str, wake: bool = False, owner: bool = False) -> None:
        if self.ctx is None:
            return
        self.emit(stream, "event", {"text": text}, trust=Trust.SYSTEM)

    # ---- actions -------------------------------------------------------------------
    async def _say(self, args: dict[str, Any]) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise ActionError("text is empty")
        duration = speech_duration_ms(text)
        if self._speech_end and not self._speech_end.done():
            self._speech_end.cancel()  # a new utterance extends the speaking state
        self._speech_end = asyncio.create_task(self._after_speech(60.0))  # placeholder until the length is known
        try:
            await self.world.set_status(self.agent_id, "speaking")
            to = await self.world.say(self.agent_id, text, duration)
        finally:
            duration = self.world.last_duration.get(self.agent_id, duration)
            self._speech_end.cancel()
            self._speech_end = asyncio.create_task(self._after_speech(duration / 1000))
        heard = "your owner and " if self.world.owner_present() else ""
        return f"said in the room (heard by {heard}everyone present{'; addressed: ' + ', '.join(to) if to else ''})"

    async def _after_speech(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        await self.world.set_status(self.agent_id, self.mind_status)

    async def _move(self, args: dict[str, Any]) -> str:
        zone = args.get("zone", "")
        if zone not in self.world.zones:
            raise ActionError(f"unknown place {zone!r}; places: {', '.join(sorted(self.world.zones))}")
        await self.world.move(self.agent_id, zone)
        return f"walked to the {self.world.zones[zone]['label'].lower()}"

    async def _look(self, args: dict[str, Any]) -> str:
        target = (args.get("target") or "").strip() or None
        valid = set(self.world.zones) | set(self.world.objects) | set(self.world.agents) | {"viewer"}
        if target and target not in valid:
            raise ActionError(f"unknown target {target!r}; try one of: {', '.join(sorted(valid))}")
        await self.world.look(self.agent_id, target)
        return f"looking at {target or 'nothing in particular'}"

    async def _emote(self, args: dict[str, Any]) -> str:
        expr = args.get("expression") or None
        gesture = args.get("gesture") or None
        if expr and expr not in EXPRESSIONS:
            raise ActionError(f"unknown expression {expr!r}")
        if gesture and gesture not in GESTURES:
            raise ActionError(f"unknown gesture {gesture!r}")
        await self.world.emote(self.agent_id, expr, gesture)
        return "ok"
