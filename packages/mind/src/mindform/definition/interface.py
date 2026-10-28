"""`mind v1`: the mind's interface to itself (docs/design/R2.md §3.3; spec/definition.md [D-5], [D-6]).

The kernel serves it, and the design environment is its only consumer: the
type `Self` (`me`) is the only way to name it in a definition, and `design` is
the only functor whose parameter has that type. It is the whole power of
redesign: read the definition of the current stage (and the one pending),
check and dry-run a new one, try it on a clone, adopt it for the next stage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from mindform.definition.bounds import Bounds
from mindform.definition.runtime import Checked
from mindform.module import Interface, Signature


@dataclass(frozen=True)
class Definition:
    """One stage's design: a stored version (0 is the operator's design) and its checked plan in this run."""

    version: int
    source: str
    reason: str
    checked: Checked


@dataclass(frozen=True)
class DesignReport:
    """What a design would be next to the current one, without starting anything."""

    envs: tuple[str, ...]
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    replaced: tuple[str, ...] = ()  # members built anew (their functor, fixed arguments or bindings change)
    tuned: tuple[str, ...] = ()  # "instance.parameter old -> new", applied in place
    actions: tuple[int, int] = (0, 0)  # now -> then
    chars: tuple[int, int] = (0, 0)  # size of the rendered context, now -> then
    stable_chars: tuple[int, int] = (0, 0)
    notes: tuple[str, ...] = ()  # what this run skips, evaluation warnings, organizer warnings


@dataclass(frozen=True)
class Situation:
    """A probe for a trial: who speaks (owner | partner | heartbeat) and what they say."""

    source: str
    text: str = ""


@dataclass(frozen=True)
class TrialReport:
    rows: tuple[dict[str, Any], ...] = ()  # per situation: {"situation", "now": {...}, "then": {...}}
    cost_usd: float = 0.0
    notes: tuple[str, ...] = field(default=())


@runtime_checkable
class MindSelf(Protocol):
    """`mind v1`. Refuses every call until the mind's composition has started ([D-6])."""

    @property
    def definition(self) -> Definition: ...  # the stage in effect

    @property
    def pending(self) -> Definition | None: ...  # committed, in effect from the next wake boundary

    def design_history(self) -> list[tuple[int, str]]: ...  # (version, reason) of the stored versions

    def design_version(self, n: int) -> Definition: ...

    def operator_source(self) -> str: ...

    def bounds(self) -> Bounds: ...

    def check(self, source: str, blobs: dict[str, str] | None = None) -> Checked: ...  # strict

    def dry_run(self, checked: Checked, blobs: dict[str, str] | None = None) -> DesignReport: ...

    async def trial(
        self, checked: Checked, blobs: dict[str, str] | None, situations: list[Situation]
    ) -> TrialReport: ...

    def adopt(self, source: str, reason: str, blobs: dict[str, str] | None = None) -> int: ...

    def allow(self, kind: str) -> str | None: ...  # "commit" | "trial": None, or why not now (daily limits)

    def members(self) -> list[Signature]: ...


MIND_SELF = Interface("mind", 1, MindSelf)
