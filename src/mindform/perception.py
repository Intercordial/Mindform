"""Perceptions: everything that reaches a mind from outside, including wake-ups."""

from __future__ import annotations

import itertools
import os
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Trust(StrEnum):
    SYSTEM = "system"  # the mind's own environments (time, self)
    OWNER = "owner"  # the human the mind belongs to
    KNOWN = "known"  # known peers (partner minds)
    STRANGER = "stranger"  # unknown senders
    SUSPICIOUS = "suspicious"  # failed verification, forged, malformed


class Modality(StrEnum):
    TEXT = "text"
    EVENT = "event"
    AUDIO = "audio"
    IMAGE = "image"


_counter = itertools.count()
_prefix = f"{os.getpid():x}"


def new_id(prefix: str = "p") -> str:
    """Process-unique, monotonically ordered id (never used inside cached segments)."""
    return f"{prefix}-{int(time.time() * 1000):x}-{_prefix}-{next(_counter):x}"


@dataclass(frozen=True)
class Perception:
    source: str  # environment name, e.g. "time"
    stream: str  # stream name within the environment, e.g. "heartbeat"
    kind: str  # semantic type, e.g. "tick", "message", "alarm"
    payload: dict[str, Any]
    trust: Trust = Trust.SYSTEM
    modality: Modality = Modality.TEXT
    ts: float = field(default_factory=time.time)
    id: str = field(default_factory=new_id)

    @property
    def text(self) -> str:
        return str(self.payload.get("text", ""))

    @property
    def sender(self) -> str | None:
        return self.payload.get("sender")

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "stream": self.stream,
            "kind": self.kind,
            "modality": str(self.modality),
            "payload": self.payload,
            "ts": self.ts,
            "trust": str(self.trust),
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Perception:
        return cls(
            source=d["source"],
            stream=d["stream"],
            kind=d["kind"],
            payload=d["payload"],
            trust=Trust(d["trust"]),
            modality=Modality(d.get("modality", "text")),
            ts=d["ts"],
            id=d["id"],
        )


@dataclass(frozen=True)
class StreamSpec:
    """Declares a perception stream of an environment.

    overflow: buffer policy applied while the mind is busy ("latest", "keep_all:200", ...).
    wake: whether a perception on this stream may trigger a wake (else it waits for the next one).
    interactive: a conversation stream; owner perceptions on it route the wake to the interactive model.
    """

    name: str
    modality: Modality = Modality.TEXT
    overflow: str = "keep_all"
    wake: bool = True
    interactive: bool = False
    description: str = ""
