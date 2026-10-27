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

from mindform import music
from mindform.env.base import ActionError, ActionSpec, Env, EnvContext, Module, Requirement, schema
from mindform.perception import StreamSpec, Trust
from mindform.rx import Stream
from mindform.speech import TONES
from mindform.world import EXPRESSIONS, GESTURES, FloorBusy, World, sky_word

# a line said without a tone takes it from the current facial expression
EXPRESSION_TONE = {"happy": "cheerful", "sad": "sad", "angry": "angry", "surprised": "excited", "relaxed": "gentle"}


def speech_duration_ms(text: str) -> int:
    """How long a speech bubble stays (until TTS provides the real audio length): ~7 characters per second."""
    return int(max(1.8, len(text) / 7 + 1.0) * 1000)


class WorldEnv(Env):
    name = "world"
    requires = (Requirement("kernel.events", 1, optional=True),)  # with a kernel, the mind's activity is mirrored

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
        self._events: Stream[dict[str, Any]] | None = None  # the kernel's events, once bound
        self._dispose = None

    # ---- signature -------------------------------------------------------------
    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("speech", overflow="keep_all:100", wake=True, interactive=True,
                       description="someone speaks to you in the room"),
            StreamSpec("overheard", overflow="keep_all:50", wake=False,
                       description="talk in the room that was not addressed to you"),
            StreamSpec("presence", overflow="keep_all:50", wake=False,
                       description="people coming, going, moving and using things around you"),
            StreamSpec("ambient", overflow="keep_all:10", wake=False,
                       description="small things happening around you (wind, birds, rain, the koi)"),
            StreamSpec("arrival", overflow="latest", wake=True,
                       description="your owner came back to the world after a while away"),
        ]  # fmt: skip

    def actions(self) -> list[ActionSpec]:
        zones = sorted(self.world.zones)
        usable = sorted(o["id"] for o in self.world.layout.get("objects", []) if o.get("uses"))
        uses = sorted({u["id"] for o in self.world.layout.get("objects", []) for u in o.get("uses", [])})
        instruments = sorted({z["instrument"] for z in self.world.layout.get("zones", []) if z.get("instrument")})
        out = [
            ActionSpec("say", "Say something out loud (a speech bubble; your owner and whoever is in the same area "
                       "hear it). Short, spoken, no markdown. `tone` colours your voice (default: from your "
                       "facial expression).",
                       schema({"text": {"type": "string"}, "tone": {"type": "string", "enum": list(TONES)}},
                              required=["text"]), self._say),
            ActionSpec("move_to", "Walk to a place (any area: you walk there through the door).",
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
        if usable:
            out.append(ActionSpec("use", "Use a thing (you walk to it first), e.g. light the lanterns or feed the koi.",
                                  schema({"object": {"type": "string", "enum": usable},
                                          "use": {"type": "string", "enum": uses}}), self._use))  # fmt: skip
        if instruments:
            out.append(ActionSpec(
                "play",
                "Play a short piece on an instrument (you walk to it first). Notation: notes separated by spaces, "
                "pitch + optional ':beats' (default 1), e.g. 'E4 G4 A4:2 | G4:0.5 E4:0.5 D4:2'; R = rest; chords "
                f"'C4+E4+G4:2'; at most {music.MAX_TOKENS} notes and {music.MAX_SECONDS:.0f} s.",
                schema({"instrument": {"type": "string", "enum": instruments}, "notes": {"type": "string"},
                        "bpm": {"type": "integer", "minimum": music.MIN_BPM, "maximum": music.MAX_BPM},
                        "title": {"type": "string"}}, required=["instrument", "notes"]),
                self._play))  # fmt: skip
        return out

    def instructions(self) -> str:
        w = self.world
        areas = []
        for area in w.areas:
            zones = "; ".join(f"{z['id']} ({z['label']})" for z in w.layout.get("zones", [])
                              if w.area_of(z["id"]) == area["id"])  # fmt: skip
            things = []
            for o in w.layout.get("objects", []):
                if w.area_of(o["id"]) != area["id"]:
                    continue
                uses = "/".join(u["id"] for u in o.get("uses", []))
                things.append(f"{o['label']}" + (f" [{o['id']}: {uses}]" if uses else ""))
            note = f" — {area['note']}" if area.get("note") else ""
            areas.append(f"{area.get('label', area['id'])}{note}. Places: {zones}. Things: {', '.join(things)}.")
        instruments = [f"{z['instrument']} at {z['id']}" for z in w.layout.get("zones", []) if z.get("instrument")]
        others = ", ".join(f"{a.name} ({a.id})" for a in w.agents.values() if a.id != self.agent_id)
        return (
            f"You have a body in a shared 3D world ({w.layout.get('title', 'the studio')}). "
            + " ".join(areas)
            + (f" Instruments: {', '.join(instruments)} (world__play)." if instruments else "")
            + f" Living here with you: {others or 'nobody else'}. "
            "Your owner can watch through a web view and talk into the world; their words arrive as world.speech "
            "perceptions — answer them with world__say. Your owner hears everything; the others hear you only "
            "when they are in the same area as you. Talk not addressed to you arrives as world.overheard and does "
            "not wake you. Use world__move_to, world__look_at, world__emote and world__use to act naturally (e.g. "
            "go to the desk when you use your computer, look at whoever you talk to). The light follows the real "
            "time of day."
        )

    def observe(self) -> str:
        w = self.world
        me = w.agents.get(self.agent_id)
        zones = w.zones

        def where(zone: str) -> str:
            return f"the {zones.get(zone, {}).get('label', zone).lower()} ({w.area_label(w.area_of(zone)).lower()})"

        lines = []
        if me:
            lines.append(f"You are at {where(me.zone)}.")
        for a in w.agents.values():
            if a.id != self.agent_id:
                lines.append(f"{a.name} is at {where(a.zone)} ({a.status}).")
        for o in w.layout.get("objects", []):
            state = w.objects.get(o["id"]) or {}
            if o.get("uses") and state:
                shown = ", ".join(f"{k}: {'yes' if v is True else 'no' if v is False else v}" for k, v in state.items())
                lines.append(f"{o['label']}: {shown}.")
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
    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        super().bind(name, provider)
        if name == "kernel.events":
            self._events = provider.events if provider is not None else None  # type: ignore[union-attr]
            if self.ctx is not None:
                self._subscribe()

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.world.register(self)
        self._subscribe()

    async def stop(self) -> None:
        self.world.unregister(self)
        if self._speech_end and not self._speech_end.done():
            self._speech_end.cancel()
        if self._dispose:
            self._dispose()
            self._dispose = None

    def _subscribe(self) -> None:
        """Mirror the mind's activity (status, computer use) into the world: the kernel's events, if bound."""
        if self._dispose:
            self._dispose()
            self._dispose = None
        if self._events is not None:
            self._dispose = self._events.subscribe(self._on_mind_event)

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
    def hear(
        self, *, speaker_id: str, speaker_name: str, text: str, owner: bool, addressed: bool, note: str | None = None
    ) -> None:
        """Speech in the room: waking `speech` when addressed, else `overheard`. `note` is a remark for the mind
        shown with it (e.g. that its own line was just cut off, [V-6])."""
        if self.ctx is None:
            return
        stream = "speech" if addressed else "overheard"
        trust = Trust.OWNER if owner else Trust.KNOWN
        payload = {"text": text, "sender": speaker_id, "sender_name": speaker_name}
        if note:
            payload["note_for_mind"] = note
        self.emit(stream, "speech", payload, trust=trust)

    def notice(self, stream: str, text: str) -> None:
        if self.ctx is None:
            return
        self.emit(stream, "event", {"text": text}, trust=Trust.SYSTEM)

    def arrival(self, owner: str, away_s: float | None) -> None:
        """The owner opened the world after a while (waking): a chance to greet them."""
        if self.ctx is None:
            return
        away = f" after about {int(away_s // 60)} minutes away" if away_s else ""
        self.emit("arrival", "event", {"text": f"{owner} opened the window into the world again{away}."},
                  trust=Trust.SYSTEM)  # fmt: skip

    # ---- actions -------------------------------------------------------------------
    async def _say(self, args: dict[str, Any]) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise ActionError("text is empty")
        tone = args.get("tone") or None
        if tone and tone not in TONES:
            raise ActionError(f"unknown tone {tone!r}; tones: {', '.join(TONES)}")
        me = self.world.agents.get(self.agent_id)
        tone = tone or EXPRESSION_TONE.get(me.expression if me else "", "neutral")
        duration = speech_duration_ms(text)
        if self._speech_end and not self._speech_end.done():
            self._speech_end.cancel()  # a new utterance extends the speaking state
        self._speech_end = asyncio.create_task(self._after_speech(60.0))  # placeholder until the length is known
        try:
            to = await self.world.say(self.agent_id, text, duration, tone)
        except FloorBusy as exc:
            raise ActionError(str(exc)) from None
        finally:
            duration = self.world.last_duration.get(self.agent_id, duration)
            self._speech_end.cancel()
            self._speech_end = asyncio.create_task(self._after_speech(duration / 1000))
        heard = "your owner and " if self.world.owner_present() else ""
        near = [e.display for e in self.world.listeners(self.agent_id)]
        who = f"{heard}{', '.join(near)}" if near else (heard.removesuffix(" and ") or "nobody nearby")
        return f"said (heard by {who}{'; addressed: ' + ', '.join(to) if to else ''})"

    async def _after_speech(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        await self.world.set_status(self.agent_id, self.mind_status)

    async def _use(self, args: dict[str, Any]) -> str:
        try:
            did = await self.world.use(self.agent_id, str(args.get("object", "")), str(args.get("use", "")))
        except ValueError as exc:
            raise ActionError(str(exc)) from None
        return f"done: {did}"

    async def _play(self, args: dict[str, Any]) -> str:
        bpm = int(args.get("bpm") or music.DEFAULT_BPM)
        title = str(args.get("title") or "").strip()
        try:
            zone, ms = await self.world.play(self.agent_id, str(args.get("instrument", "")),
                                             str(args.get("notes", "")), bpm, title)  # fmt: skip
        except (ValueError, music.NotationError) as exc:
            raise ActionError(str(exc)) from None
        near = [e.display for e in self.world.listeners(self.agent_id)]
        heard = "your owner" + (", " + ", ".join(near) if near else "") if self.world.owner_present() else (
            ", ".join(near) or "nobody nearby")  # fmt: skip
        return f"played{' «' + title + '»' if title else ''} at {zone} ({ms / 1000:.1f} s; heard by {heard})"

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
