"""Trial runs of a design (docs/design/R2.md §7; spec/design.md [G-6]).

trial : Fn[Fn[Self, Mind], Report] — a proposed definition is taken to its
fixed point as an isolated clone and run, next to the design in effect, on a
few probe situations: one model step each, on each design's own background
route. Nothing leaves the clone: actions are decoded and type-checked but never
executed (each gets "(trial: not executed)"), no perception is emitted, no
episode or history is written. The LLM calls are journaled under a `trial-`
wake id and charged to the budget ledger.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

from mindform.budget import Ledger
from mindform.clock import Clock
from mindform.codec import MetaCodec, apply_codec
from mindform.definition.interface import Situation, TrialReport
from mindform.env.base import ActionResult
from mindform.env.compose import Composite
from mindform.history import History
from mindform.journal import Journal
from mindform.llm.base import AssistantTurn, LLMBackend, LLMParams
from mindform.ontology import Ontology
from mindform.organizer import Organizer, Policy, WakeInput
from mindform.perception import Perception, Trust

TRIAL_BUDGET_USD = 0.10  # the cap of one trial, both sides and all situations together
NOT_EXECUTED = "(trial: not executed)"
DEFAULTS = (
    Situation("owner", "你好，在做什么？"),
    Situation("heartbeat"),
    Situation("partner", "要不要一起练歌？"),
)
_ids = itertools.count(1)


@dataclass
class Side:
    """One design in a trial: its environments (built, never started), its policy and a fresh backend."""

    label: str  # "now" | "then"
    envs: Composite
    policy: Policy
    backend: LLMBackend


def probe(s: Situation, envs: Composite, clock: Clock) -> Perception | None:
    """The perception a situation stands for, if this design has the stream it arrives on."""
    streams = envs.streams()
    if s.source == "owner" and "user.message" in streams:
        payload = {"text": s.text or DEFAULTS[0].text, "sender": "owner", "sender_name": "owner"}
        return Perception("user", "message", "message", payload, Trust.OWNER, ts=clock.now())
    if s.source == "partner" and "social.message" in streams:
        payload = {"text": s.text or DEFAULTS[2].text, "sender": "partner", "sender_name": "a partner",
                   "msg_id": "trial", "verified": True}  # fmt: skip
        return Perception("social", "message", "message", payload, Trust.KNOWN, ts=clock.now())
    if s.source == "heartbeat" and "time.heartbeat" in streams:
        return Perception("time", "heartbeat", "tick", {"text": "heartbeat", "n": 1}, Trust.SYSTEM, ts=clock.now())
    return None


def describe(s: Situation) -> str:
    if s.source == "heartbeat":
        return "a heartbeat (free time)"
    who = "your owner" if s.source == "owner" else "a partner"
    return f"{who} says {s.text!r}" if s.text else f"{who} writes"


async def _not_executed(name: str, args: dict[str, Any]) -> ActionResult:
    return ActionResult(NOT_EXECUTED)


async def run_trial(
    *,
    now: Side,
    then: Side,
    situations: list[Situation],
    ontology: Ontology,
    history: History,
    clock: Clock,
    journal: Journal,
    ledger: Ledger | None,
    mind: str,
    params: LLMParams,
    budget_usd: float = TRIAL_BUDGET_USD,
) -> TrialReport:
    from mindform.harness import run_wake  # the harness imports the kernel members

    rows: list[dict[str, Any]] = []
    notes: list[str] = ["only the background route is tried; a change of the interactive model is not exercised"]
    cost = 0.0
    trial = next(_ids)
    for i, s in enumerate(situations or list(DEFAULTS)):
        row: dict[str, Any] = {"situation": describe(s)}
        for side in (now, then):
            p = probe(s, side.envs, clock)
            if p is None:
                row[side.label] = {"error": f"this design has no way to receive this ({s.source})"}
                continue
            if cost >= budget_usd:
                row[side.label] = {"error": f"the trial's budget (${budget_usd:g}) is spent"}
                continue
            wake = WakeInput(f"trial-{trial}-{i}-{side.label}", [p])
            organizer = Organizer(ontology, side.envs, history, clock)  # fresh: no session, no churn counted
            codec = MetaCodec()
            segments = apply_codec(organizer.organize(wake, side.policy, count=False), side.envs, codec)
            out = await run_wake(
                backend=side.backend,
                segments=segments,
                act=_not_executed,
                params=params,
                journal=journal,
                ledger=ledger,
                wake_id=wake.wake_id,
                mind=mind,
                max_steps=1,
                budget_usd=max(budget_usd - cost, 0.0),
                codec=codec,
                env=side.envs,
            )
            cost += out.cost_usd
            text = " ".join(t.text for t in out.turns if isinstance(t, AssistantTurn) and t.text).strip()
            error = out.error if out.error and not out.error.startswith("step limit") else None
            row[side.label] = {
                "text": text,
                "calls": [
                    a.name + (" (refused)" if a.is_error and a.result != NOT_EXECUTED else "") for a in out.actions
                ],
                "thinking": out.thoughts[-1] if out.thoughts else "",
                "error": error,
                "cost": out.cost_usd,
            }
        rows.append(row)
    return TrialReport(tuple(rows), cost, tuple(notes))
