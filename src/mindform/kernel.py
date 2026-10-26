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
- `kernel.design v1` (`KernelDesign`): the genome and the operations on it
  (plan, bounds, adopt, dry-run, the stored versions), the members and a
  read-only view of the operator's environment lists — exactly the power of
  the design environment ([G-1], [S-5]).
- `context v1` (`ContextService`, env/context.py): ask for a reorganization of
  the context and read the current conversation session (R1); any module may
  require it, which is why the kernel (which requires nothing) provides it.

Nothing else of the mind is reachable from a member: no mutable config, no
file writes outside the genome store, no other member.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from mindform.budget import Ledger
from mindform.catalog import Functor
from mindform.clock import Clock
from mindform.env.context import CONTEXT
from mindform.genome import Genome, Tunable
from mindform.history import History
from mindform.journal import Journal
from mindform.llm.base import LLMParams
from mindform.module import Interface, Module, Signature
from mindform.ontology import Ontology
from mindform.organizer import Policy, WakeInput
from mindform.rx import Stream

if TYPE_CHECKING:
    from mindform.mind import Mind


@dataclass(frozen=True)
class DryRun:
    """What a design would be, without starting anything: the checked genome and the measures of the composition
    it yields next to the current one."""

    genome: Genome  # type-checked, values normalized
    policy: Policy | None  # the proposed organizer policy, if any
    envs: tuple[str, ...]  # the environments the design yields
    added: tuple[str, ...]
    removed: tuple[str, ...]
    unavailable: tuple[str, ...]  # planned, but their functor yields nothing in this run
    actions: tuple[int, int]  # now -> then
    chars: tuple[int, int]  # size of the rendered context, now -> then
    stable_chars: tuple[int, int]  # its stable (cached) part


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


@runtime_checkable
class KernelDesign(Protocol):
    """`kernel.design v1`: the design environment's whole power — the genome and what may be done with it."""

    genome: Genome

    def genome_versions(self) -> list[int]: ...  # the stored versions

    def genome_version(self, n: int) -> tuple[Genome, str | None]: ...  # a stored version with its organizer policy

    def env_lists(self) -> tuple[tuple[str, ...], tuple[str, ...]]: ...  # (enabled, available), read-only

    def planned_envs(self, genome: Genome | None = None) -> list[str]: ...

    def bounds(self) -> dict[str, Tunable]: ...  # every tunable of the mind, by key (a module's own are tunables())

    def adopt_genome(self, genome: Genome, organizer: str | None = None) -> Genome: ...

    def dry_run(self, genome: Genome, organizer: str | None = None) -> DryRun: ...

    def members(self) -> list[Signature]: ...


KERNEL_EVENTS = Interface("kernel.events", 1, KernelEvents)
KERNEL_SERVICES = Interface("kernel.services", 1, KernelServices)
KERNEL_DESIGN = Interface("kernel.design", 1, KernelDesign)
KERNEL_INTERFACES = (KERNEL_DESIGN, KERNEL_EVENTS, KERNEL_SERVICES)


class Kernel(Module):
    """The mind's core as a member: a facade over the mind, exposing exactly the three kernel interfaces."""

    kind = "kernel"
    name = "kernel"
    provides = (*KERNEL_INTERFACES, CONTEXT)  # context@1: what any module may ask of the context organizer

    def __init__(self, mind: Mind) -> None:
        super().__init__()
        self._mind = mind
        self.events: Stream[dict[str, Any]] = Stream()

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
        return self._mind.config.params(route)

    def current_wake(self) -> WakeInput | None:
        return self._mind.current_batch

    # ---- kernel.design -------------------------------------------------------------
    @property
    def genome(self) -> Genome:
        return self._mind.genome

    def genome_versions(self) -> list[int]:
        return self._mind.genomes.versions()

    def genome_version(self, n: int) -> tuple[Genome, str | None]:
        return self._mind.genomes.load(n)

    def env_lists(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        config = self._mind.config
        return tuple(config.envs), tuple(config.get("envs.available", []))

    def planned_envs(self, genome: Genome | None = None) -> list[str]:
        return self._mind.planned_envs(genome)

    def bounds(self) -> dict[str, Tunable]:
        return self._mind.tunables()

    def adopt_genome(self, genome: Genome, organizer: str | None = None) -> Genome:
        return self._mind.adopt_genome(genome, organizer)

    def dry_run(self, genome: Genome, organizer: str | None = None) -> DryRun:
        return self._mind.dry_run(genome, organizer)

    def members(self) -> list[Signature]:
        return self._mind.composition.signatures()


def _not_applicable(args: Any) -> Module | None:
    raise ValueError("the kernel is built by the mind, not by the catalog")


# The kernel's type, for static checks of a plan: every mind has one member of it (not a catalog functor).
KERNEL_FUNCTOR = Functor("kernel", Kernel, _not_applicable, kind="kernel")
