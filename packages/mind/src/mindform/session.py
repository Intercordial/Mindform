"""Conversation sessions: the interactive route's context, continued across activations.

A session starts with the organizer's full context (the same first request as a one-shot activation). Later
activations append to its transcript: [EffortTurn] + UserTurn(delta), where the delta carries the perceptions and
the dynamic segments that changed (organizer.session_delta). Earlier messages are never edited, so the provider's
prefix cache keeps serving them. Sessions live in memory only: a restart reorganizes.

When a session is reorganized (dropped, and the next activation starts a new one from the files) is the
organizer policy's `[session]` table plus the checks of `reorganize_reason`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from typing import Any

from mindform.env.base import Tier
from mindform.llm.base import LLMParams, Segment, ToolSpec, Turn
from mindform.perception import new_id


@dataclass(frozen=True)
class SessionPolicy:
    """The `[session]` table of organizer.toml (bounds are checked by the organizer's parser)."""

    enabled: bool = True  # false: every interactive activation organizes from scratch (the M6 behaviour)
    idle_minutes: int = 55  # reorganize after this gap since the last activation (the 1h cache is cold after 60)
    max_tokens: int = 60000  # reorganize once a request's input reached this many tokens
    new_day: bool = True  # the first activation on a new local day reorganizes
    flush: bool = True  # before a size-triggered reorganization, one activation to save what matters


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def segment_digest(seg: Segment) -> str:
    return digest(seg.content + "".join(img.get("data", "") for img in seg.images))


def tools_digest(tools: list[ToolSpec]) -> str:
    return digest(json.dumps([[t.name, t.description, t.input_schema] for t in tools], sort_keys=True))


def stable_digest(segments: list[Segment]) -> str:
    return digest(json.dumps([[s.key, s.content] for s in segments if s.tier == Tier.STABLE], sort_keys=True))


@dataclass
class Session:
    id: str
    backend: str
    codec: str
    params: LLMParams  # top-level parameters pinned at the start (effort, thinking display, speed)
    segments: list[Segment]  # organize() + apply_codec() at the start; frozen
    tools_digest: str  # the tools (names, descriptions, schemas) at the start
    stable_digest: str  # the stable-tier segments at the start
    policy_digest: str  # the text of organizer.toml
    day: str  # local date at the start
    turns: list[Turn] = field(default_factory=list)
    activations: int = 0
    started: float = 0.0
    last_active: float = 0.0
    last_input_tokens: int = 0
    base_tokens: int = 0  # input tokens of the session's first request (what a fresh session costs)
    shown: dict[str, str] = field(default_factory=dict)  # dynamic segment key -> digest last shown
    current_effort: str | None = None  # the effort in force (the pinned one, or the last EffortTurn's)
    ended_early: str | None = None  # the last activation stopped on an error: reorganize before continuing

    @classmethod
    def begin(
        cls,
        *,
        backend: str,
        codec: str,
        params: LLMParams,
        segments: list[Segment],
        tools: list[ToolSpec],
        policy_text: str,
        day: str,
        now: float,
    ) -> Session:
        return cls(
            id=new_id("s"),
            backend=backend,
            codec=codec,
            params=params,
            segments=segments,
            tools_digest=tools_digest(tools),
            stable_digest=stable_digest(segments),
            policy_digest=digest(policy_text),
            day=day,
            started=now,
            last_active=now,
            shown={s.key: segment_digest(s) for s in segments if s.tier == Tier.DYNAMIC},
            current_effort=params.effort,
        )

    @property
    def effort(self) -> str | None:
        """The pinned top-level effort (changes go through EffortTurns)."""
        return self.params.effort

    def pin(self, params: LLMParams) -> LLMParams:
        """An activation's parameters with the session's top-level ones (max_tokens follows the route)."""
        return replace(
            params, effort=self.params.effort, thinking_display=self.params.thinking_display, speed=self.params.speed
        )

    def oversized(self, policy: SessionPolicy) -> bool:
        """The last request reached `max_tokens`, and a fresh session would be smaller (otherwise reorganizing
        would not help, and every activation would flush)."""
        return self.last_input_tokens >= policy.max_tokens > self.base_tokens

    def info(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "activations": self.activations,
            "started": self.started,
            "last_active": self.last_active,
            "last_input_tokens": self.last_input_tokens,
            "turns": len(self.turns),
        }


def reorganize_reason(
    current: Session | None, fresh: Session, policy: SessionPolicy, requested: str | None
) -> str | None:
    """Why the next interactive activation must start a new session, or None to continue `current`.

    `fresh` is the session this activation would start (organized from the files just now). The first reason that
    applies is returned; the order is that of docs/design/R1.md section 4.2."""
    if current is None:
        return "no session (the first conversation since the start)"
    if requested:
        return f"requested: {requested}"
    if current.ended_early:
        return f"the last activation ended early ({current.ended_early})"
    if fresh.backend != current.backend:
        return f"the model changed ({current.backend} -> {fresh.backend})"
    if fresh.codec != current.codec:
        return f"the action encoding changed ({current.codec} -> {fresh.codec})"
    if fresh.tools_digest != current.tools_digest:
        return "my tools changed"
    if fresh.policy_digest != current.policy_digest:
        return "organizer.toml changed"
    if fresh.stable_digest != current.stable_digest:
        return "my stable context changed (constitution, identity, soul, charter or module notes)"
    idle = fresh.started - current.last_active
    if idle >= policy.idle_minutes * 60:
        return f"idle for {int(idle // 60)} minutes"
    if policy.new_day and fresh.day != current.day:
        return f"a new day ({fresh.day})"
    if current.oversized(policy):
        return f"the context reached {current.last_input_tokens} tokens (limit {policy.max_tokens})"
    return None
