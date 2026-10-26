"""Presence environment: the owner visiting the world in person (a VR headset).

A functor over the shared `World`, modelled on the voice module: while a viewer
is immersed (WebXR), the world tracks the owner's body (mindform.presence,
mindform.xr) and hands this module a few semantic events, never raw poses
(spec R-1): the owner arriving, leaving, changing area, coming close to this
mind or stepping away (`presence.near`), looking at it for a while
(`presence.attention`) and waving at it (`presence.gesture`, the only stream
that wakes, R-5). Who the owner's speech is for and what they pointed at
travel as notes on the speech itself (R-3, R-4). The module requires a body
in the world (the `world` interface), so it cannot be attached without one.
"""

from __future__ import annotations

from mindform.env.base import Env, EnvContext, Requirement
from mindform.perception import Modality, StreamSpec, Trust
from mindform.presence import PresenceEvent, horizontal
from mindform.world import World


class PresenceEnv(Env):
    name = "presence"
    requires = (Requirement("world", 1),)

    def __init__(self, world: World, agent_id: str) -> None:
        super().__init__()
        self.world = world
        self.agent_id = agent_id

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("near", Modality.EVENT, overflow="latest", wake=False,
                       description="your owner in person: arriving, leaving, changing area, coming close or "
                                   "stepping away"),
            StreamSpec("attention", Modality.EVENT, overflow="latest", wake=False,
                       description="your owner has been looking at you for a few seconds"),
            StreamSpec("gesture", Modality.EVENT, overflow="keep_all:5", wake=True, interactive=True,
                       description="your owner made a gesture at you (e.g. waved)"),
        ]  # fmt: skip

    def instructions(self) -> str:
        owner = self.world.owner
        return (
            f"Your owner {owner} can also visit the world in person, wearing a VR headset: then they stand among "
            "you as the viewer, without a body of their own in the world. presence.near tells you when they "
            "arrive, leave, change area, come close to you or step away; presence.attention that they have been "
            "looking at you for a few seconds; neither wakes you. presence.gesture (e.g. a wave at you) wakes you: "
            "answer it naturally, with a gesture or a few words. To look at them, use world__look_at with target "
            "'viewer'. When they speak in person, their words may carry a note: why the words are meant for you "
            "(they looked at you and pinched, faced you, or you were the nearest) and what they pointed at while "
            "saying it — 'this', 'that one', '这个' in their words then means that pointed thing. While they are "
            "here, your observation says where they are."
        )

    def observe(self) -> str | None:
        w = self.world
        body = w.xr.body
        if body is None:
            return None
        where = self._where(body.area, body.zone, body.nearest)
        me, spot = w.agents.get(self.agent_id), w.xr.spots().get(self.agent_id)
        parts = [f"Your owner {w.owner} is here in person (VR headset), {where}"]
        if me is not None and spot is not None and spot.pos is not None and spot.area == body.area:
            d = max(0.5, round(horizontal(body.pos, spot.pos) * 2) / 2)
            parts.append(f"about {d:g} m from you")
        elif me is not None:
            parts.append("not in your area")
        if body.facing == self.agent_id:
            parts.append("facing you")
        elif body.facing is not None and (other := w.agents.get(body.facing)) is not None:
            parts.append(f"facing {other.name}")
        return ", ".join(parts) + "."

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.world.presences[self.agent_id] = self

    async def stop(self) -> None:
        if self.world.presences.get(self.agent_id) is self:
            self.world.presences.pop(self.agent_id, None)

    # ---- perceptions (called by the World's XR hub) ------------------------------------------
    def presence(self, ev: PresenceEvent) -> None:
        if self.ctx is None or ev.agent not in (None, self.agent_id):
            return
        owner, where = self.world.owner, self._where(ev.area, ev.zone, ev.nearest)
        if ev.type == "arrived":
            stream, text = "near", f"{owner} stepped into the world in person (VR headset), {where}."
        elif ev.type == "area_changed":
            stream, text = "near", f"{owner} walked over and is now {where} (in person)."
        elif ev.type == "left":
            stream, text = "near", f"{owner} took off the headset and is no longer here in person."
        elif ev.type == "near":
            stream, text = "near", f"{owner} came up close to you (in person)."
        elif ev.type == "far":
            stream, text = "near", f"{owner} stepped away from you."
        elif ev.type == "attention":
            stream, text = "attention", f"{owner} has been looking at you for a few seconds."
        elif ev.type == "gesture" and ev.kind == "wave":
            stream, text = "gesture", f"{owner} waved at you."
        else:
            return
        self.emit(stream, ev.type, {"text": text, "sender": "owner", "sender_name": owner},
                  trust=Trust.OWNER, modality=Modality.EVENT)  # fmt: skip

    def _where(self, area: str | None, zone: str | None, nearest: str | None = None) -> str:
        """'in the spring garden, near pond (By the koi pond)' within 2 m of a place, else the nearest place of the
        area: 'in the spring garden, a few metres from bridge (On the arched bridge)' — words and ids, never
        coordinates."""
        w = self.world
        out = f"in the {w.area_label(area).lower()}" if area else "in the world"
        if zone and zone in w.zones:
            out += f", near {zone} ({w.zones[zone].get('label', zone)})"
        elif nearest and nearest in w.zones:
            out += f", a few metres from {nearest} ({w.zones[nearest].get('label', nearest)})"
        return out
