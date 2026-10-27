"""Presence environment: the owner visiting Xirang in person (a VR headset).

    Presence : () -> ENV    (applied only with the mind's Xirang body in its plan)

A functor over the house's `Gateway` (the owner's window), modelled on the
voice module: while a viewer is immersed (WebXR) in the window's focus plot, the
Gateway tracks the owner's body (mindform.presence, mindform.xr) and hands this
module a few semantic events, never raw poses (spec R-1): the owner arriving,
leaving, changing area, coming close to this mind or stepping away
(`presence.near`), looking at it for a while (`presence.attention`) and waving
at it (`presence.gesture`, the only stream that wakes, R-5). Whom the owner's
speech is for and what they pointed at travel as notes on the speech itself
(R-3, R-4). The body exists only in the Gateway: the plot server, other houses
and visitors never see it.

The functor yields nothing without the Gateway (no Xirang deployment in this
run) or without the mind's `xirang` body in the plan, so the module cannot be
attached without a body; it also perceives nothing while the mind's body is not
attached to the Gateway.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mindform.env.base import Env, EnvContext
from mindform.perception import Modality, StreamSpec, Trust
from mindform.presence import PresenceEvent, horizontal

if TYPE_CHECKING:
    from mindform.gateway import Gateway

ELSEWHERE = "in a plot other than yours"


class PresenceEnv(Env):
    name = "presence"

    def __init__(self, gateway: Gateway, agent_id: str) -> None:
        super().__init__()
        self.gateway = gateway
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
        owner = self.gateway.owner_name
        return (
            f"Your owner {owner} can also visit Xirang in person, wearing a VR headset: then they stand among you "
            "in the plot their window looks at, without a body of their own (nobody outside the house sees them). "
            "presence.near tells you when they arrive, leave, change area, come close to you or step away; "
            "presence.attention that they have been looking at you for a few seconds; neither wakes you. "
            "presence.gesture (e.g. a wave at you) wakes you: answer it naturally, with a gesture or a few words. "
            "To look at them, use xirang.look with target 'viewer'. When they speak in person, their words may "
            "carry a note: why the words are meant for you (they looked at you and pinched, faced you, or you were "
            "the nearest) and what they pointed at while saying it — 'this', 'that one', '这个' in their words then "
            "means that pointed thing. While they are here, your observation says where they are."
        )

    def _embodied(self) -> bool:
        """Is this mind's Xirang body attached to the Gateway (presence means nothing without one)?"""
        return self.agent_id in getattr(self.gateway, "minds", {})

    def observe(self) -> str | None:
        xr = getattr(self.gateway, "xr", None)  # (a stand-in window of a plan that is only reported has none)
        body = xr.body if xr is not None else None
        if xr is None or body is None or not self._embodied():
            return None
        owner = self.gateway.owner_name
        spots = xr.spots()
        spot = spots.get(self.agent_id)
        if spot is None:
            return f"Your owner {owner} is in Xirang in person (VR headset), {ELSEWHERE}."
        parts = [f"Your owner {owner} is here in person (VR headset), {body.where}"]
        if spot.pos is not None and spot.area is not None and spot.area == body.area:
            d = max(0.5, round(horizontal(body.pos, spot.pos) * 2) / 2)
            parts.append(f"about {d:g} m from you")
        else:
            parts.append("not in your area")
        if body.facing == self.agent_id:
            parts.append("facing you")
        elif body.facing is not None and body.facing in spots:
            other = self.gateway.minds.get(body.facing)
            parts.append(f"facing {getattr(other, 'display', None) or body.facing}")
        return ", ".join(parts) + "."

    async def start(self, ctx: EnvContext) -> None:
        await super().start(ctx)
        self.gateway.presences[self.agent_id] = self

    async def stop(self) -> None:
        if self.gateway.presences.get(self.agent_id) is self:  # a successor started by hot-plug stays registered
            del self.gateway.presences[self.agent_id]

    # ---- perceptions (called by the Gateway's XR hub) ------------------------------------------
    def presence(self, ev: PresenceEvent) -> None:
        if self.ctx is None or ev.agent not in (None, self.agent_id) or not self._embodied():
            return
        owner = self.gateway.owner_name
        where = ev.where or "in the plot"
        if ev.type in ("arrived", "area_changed") and self.agent_id not in self.gateway.xr.spots():
            where = ELSEWHERE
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
