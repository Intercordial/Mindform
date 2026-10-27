"""The kernel: the mind's fixed core as a member of its own composition.

The mind is the evaluator of a composition (kernel ⊕ organizer ⊕ codec ⊕ llm… ⊕
router ⊕ harness ⊕ env…). The kernel is the one member the mind constructs
itself, and it is what the other members may know of the mind. It provides
four interfaces, each the power one kind of member needs and nothing more:

- `kernel.events v1` (`KernelEvents`): the mind's status / thought / action
  events, for presentation layers that mirror them (the world's body);
- `kernel.services v1` (`KernelServices`): the mind's name, clock, ontology,
  history, journal, ledger, read access to its settings and the wake in
  progress — what the organizer and the harness need to run a wake;
- `mind v1` (`MindSelf`, definition/interface.py): the mind's interface to
  itself — the definition in effect and the one pending, the stored versions,
  the operator's design and bounds, check / dry-run / trial / adopt. Only
  `design(me)` binds it, and it refuses every call until the composition has
  started ([D-5], [D-6]): exactly the power of the design environment.
- `context v1` (`ContextService`, env/context.py): ask for a reorganization of
  the context and read the current conversation session (R1); any module may
  require it, which is why the kernel (which requires nothing) provides it.

Nothing else of the mind is reachable from a member: no mutable config, no
file writes outside the genome store, no other member.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from mindform.budget import Ledger
from mindform.catalog import Functor
from mindform.clock import Clock
from mindform.definition.bounds import Bounds
from mindform.definition.interface import MIND_SELF, Definition, DesignReport, Situation, TrialReport
from mindform.definition.runtime import Checked
from mindform.definition.syntax import DefinitionError
from mindform.env.context import CONTEXT
from mindform.history import History
from mindform.journal import Journal
from mindform.llm.base import LLMParams
from mindform.module import Interface, Module, Signature
from mindform.ontology import Ontology
from mindform.organizer import WakeInput
from mindform.rx import Stream

if TYPE_CHECKING:
    from mindform.mind import Mind


@runtime_checkable
class KernelEvents(Protocol):
    """`kernel.events v1`: the mind's status / thought / action events (presentation layers mirror them)."""

    events: Stream[dict[str, Any]]


@runtime_checkable
class KernelServices(Protocol):
    """`kernel.services v1`: the mind's services, what running a wake needs (the organizer and the harness)."""

    mind: str  # the mind's name (the kernel's own `name` is its instance name, "kernel")
    clock: Clock
    ontology: Ontology
    history: History
    journal: Journal
    ledger: Ledger | None

    def setting(self, key: str, default: Any = None) -> Any: ...  # read access to the operator's configuration

    def params(self, route: str) -> LLMParams: ...  # the LLM parameters of a route

    def current_wake(self) -> WakeInput | None: ...


KERNEL_EVENTS = Interface("kernel.events", 1, KernelEvents)
KERNEL_SERVICES = Interface("kernel.services", 1, KernelServices)
KERNEL_INTERFACES = (KERNEL_EVENTS, KERNEL_SERVICES, MIND_SELF)  # MIND_SELF: the mind's own interface (R2)


class Kernel(Module):
    """The mind's core as a member: a facade over the mind, exposing exactly the four kernel interfaces."""

    kind = "kernel"
    name = "kernel"
    provides = (*KERNEL_INTERFACES, CONTEXT)  # context@1: what any module may ask of the context organizer

    def __init__(self, mind: Mind) -> None:
        super().__init__()
        self._mind = mind
        self.events: Stream[dict[str, Any]] = Stream()
        self.ready = False  # set by the mind once its composition has started: `me` may be used from then on

    # ---- context@1 (the organizer keeps the conversation session; R1) ---------------------
    def request_reorganize(self, reason: str) -> None:
        self._mind.organizer.request_reorganize(reason)

    def session_info(self) -> dict[str, Any] | None:
        return self._mind.organizer.session_info()

    # ---- kernel.services -------------------------------------------------------------
    @property
    def mind(self) -> str:
        return self._mind.name

    @property
    def clock(self) -> Clock:
        return self._mind.clock

    @property
    def ontology(self) -> Ontology:
        return self._mind.home.ontology

    @property
    def history(self) -> History:
        return self._mind.history

    @property
    def journal(self) -> Journal:
        return self._mind.journal

    @property
    def ledger(self) -> Ledger | None:
        return self._mind.ledger

    def setting(self, key: str, default: Any = None) -> Any:
        return self._mind.config.get(key, default)

    def params(self, route: str) -> LLMParams:
        """The operator's parameters of a route, lowered where the stage in effect says so (route parameters of the
        definition, within the bounds: [D-8])."""
        base = self._mind.config.params(route)
        over = self._mind.designer.applied.definition.checked.run.params.get(route) or {}
        return replace(base, **{k: v for k, v in over.items() if k in ("effort", "max_tokens", "thinking_display")})

    def current_wake(self) -> WakeInput | None:
        return self._mind.current_batch

    # ---- mind v1: the mind's interface to itself (R2; only `design(me)` binds it) ------------------
    def _me(self):
        if not self.ready:  # safe recursion ([D-6]): the knot is tied only once the composition has started
            raise DefinitionError("the mind has not started yet; its own interface is not available")
        return self._mind.designer

    @property
    def definition(self) -> Definition:
        return self._me().applied.definition

    @property
    def pending(self) -> Definition | None:
        return self._me().pending

    def design_history(self) -> list[tuple[int, str]]:
        return self._me().history()

    def design_version(self, n: int) -> Definition:
        return self._me().version(n)

    def operator_source(self) -> str:
        return self._me().space().operator_source()

    def bounds(self) -> Bounds:
        return self._me().space().bounds()

    def check(self, source: str, blobs: dict[str, str] | None = None) -> Checked:
        return self._me().check(source, blobs)

    def dry_run(self, checked: Checked, blobs: dict[str, str] | None = None) -> DesignReport:
        return self._me().dry_run(checked, blobs)

    async def trial(self, checked: Checked, blobs: dict[str, str] | None, situations: list[Situation]) -> TrialReport:
        return await self._me().trial(checked, blobs, situations)

    def adopt(self, source: str, reason: str, blobs: dict[str, str] | None = None) -> int:
        return self._me().adopt(source, reason, blobs)

    def allow(self, kind: str) -> str | None:
        return self._me().allow(kind)

    def members(self) -> list[Signature]:
        self._me()
        return self._mind.composition.signatures()


def _not_applicable(args: Any) -> Module | None:
    raise ValueError("the kernel is built by the mind, not by the catalog")


# The kernel's type, for static checks of a plan: every mind has one member of it (not a catalog functor).
KERNEL_FUNCTOR = Functor("kernel", Kernel, _not_applicable, kind="kernel")
