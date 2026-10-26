"""The kernel: the mind's fixed core as a member of its own composition.

The mind is the evaluator of a composition (kernel ⊕ organizer ⊕ codec ⊕ llm… ⊕
router ⊕ harness ⊕ env…). The kernel is the one member the mind constructs
itself, and it is what the other members may know of the mind: it provides the
`kernel v1` interface, whose protocol (`KernelProto`) is exactly the power of
the design environment ([G-1], [S-5]) — the mind's services (clock, ontology,
history, journal, ledger, config, events), its genome and the operations on it
(plan, check, adopt, dry-run), and the wake in progress. Nothing else of the
mind is reachable from a member.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from mindform.budget import Ledger
from mindform.catalog import Functor
from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.genome import Genome, GenomeStore, Tunable
from mindform.history import History
from mindform.journal import Journal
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
class KernelProto(Protocol):
    """What a member may know of its mind. The design environment's whole power is this interface."""

    mind: str  # the mind's name (the kernel's own `name` is its instance name, "kernel")
    clock: Clock
    ontology: Ontology
    history: History
    journal: Journal
    ledger: Ledger | None
    config: MindConfig
    events: Stream[dict[str, Any]]  # status / thought / action events (presentation layers mirror them)
    genome: Genome
    genomes: GenomeStore  # the versions (rollback reads them)

    def planned_envs(self, genome: Genome | None = None) -> list[str]: ...

    def bounds(self) -> dict[str, Tunable]: ...  # every tunable of the mind, by key (a module's own are tunables())

    def adopt_genome(self, genome: Genome, organizer: str | None = None) -> Genome: ...

    def dry_run(self, genome: Genome, organizer: str | None = None) -> DryRun: ...

    def current_wake(self) -> WakeInput | None: ...

    def members(self) -> list[Signature]: ...


KERNEL = Interface("kernel", 1, KernelProto)


class Kernel(Module):
    """The mind's core as a member: a facade over the mind, exposing exactly `KernelProto`."""

    kind = "kernel"
    name = "kernel"
    provides = (KERNEL,)

    def __init__(self, mind: Mind) -> None:
        super().__init__()
        self._mind = mind
        self.events: Stream[dict[str, Any]] = Stream()

    # ---- services -----------------------------------------------------------------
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

    @property
    def config(self) -> MindConfig:
        return self._mind.config

    # ---- the genome -------------------------------------------------------------
    @property
    def genome(self) -> Genome:
        return self._mind.genome

    @property
    def genomes(self) -> GenomeStore:
        return self._mind.genomes

    def planned_envs(self, genome: Genome | None = None) -> list[str]:
        return self._mind.planned_envs(genome)

    def bounds(self) -> dict[str, Tunable]:
        return self._mind.tunables()

    def adopt_genome(self, genome: Genome, organizer: str | None = None) -> Genome:
        return self._mind.adopt_genome(genome, organizer)

    def dry_run(self, genome: Genome, organizer: str | None = None) -> DryRun:
        return self._mind.dry_run(genome, organizer)

    # ---- the composition ------------------------------------------------------------
    def current_wake(self) -> WakeInput | None:
        return self._mind.current_batch

    def members(self) -> list[Signature]:
        return self._mind.composition.signatures()


def _not_applicable(args: Any) -> Module | None:
    raise ValueError("the kernel is built by the mind, not by the catalog")


# The kernel's type, for static checks of a plan: every mind has one member of it (not a catalog functor).
KERNEL_FUNCTOR = Functor("kernel", Kernel, _not_applicable, kind="kernel")
