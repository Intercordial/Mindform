"""The genome: the typed, versioned part of a mind's design that the mind may change (docs/design/M6.md §4.4).

    Mind = Kernel(Genome)

The kernel (constitution, harness, trust gate, budget, model routes, keys,
sandbox policy, the operator's `available` environments) is fixed by the
operator. The genome holds what the mind may redesign itself:

- `organizer`: its context organizer policy (ontology/organizer.toml);
- environment changes relative to the operator's list (`envs_added` from the
  operator's `available`, `envs_removed` except pinned ones);
- `tunables`: bounded parameters that environments declare;
- `codec`: how actions are encoded on the wire: always "meta" since R2 (a stored "native" is read as "meta").

Versions are kept in ontology/genome/ (v<n>.toml plus a copy of the organizer
policy), read-only to the mind's file access: the design environment is the
only way to change them. Legacy environment names in a stored genome are
migrated when it is read (`world` is `xirang` since M7), as in mind.toml.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import tomli_w

if TYPE_CHECKING:
    from mindform.catalog import Catalog, Functor

CODECS = ("meta",)
LEGACY_ENVS = {"world": "xirang"}  # old environment (functor and instance) name -> its successor (mind.toml too)


def env_name(name: Any) -> Any:
    """The current name of an environment named in an old configuration or genome (anything else unchanged)."""
    return LEGACY_ENVS.get(name, name) if isinstance(name, str) else name


def env_names(names: Any) -> Any:
    """A list of environment names with the legacy ones renamed (a later duplicate dropped); other values as given
    (the code that reads them reports what is malformed)."""
    if not isinstance(names, list | tuple):
        return names
    out: list[Any] = []
    for n in map(env_name, names):
        if n not in out:
            out.append(n)
    return out if isinstance(names, list) else tuple(out)


PINNED = ("time", "user", "self", "design")  # never removed by the mind (design keeps redesign reachable)
GENOME_DIR = "genome"


class GenomeError(ValueError):
    pass


@dataclass(frozen=True)
class Tunable:
    """A parameter an environment lets the mind tune within bounds."""

    env: str
    name: str
    default: int | float
    minimum: int | float
    maximum: int | float
    description: str = ""

    @property
    def key(self) -> str:
        return f"{self.env}.{self.name}"

    def check(self, value: Any) -> int | float:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise GenomeError(f"{self.key} must be a number")
        if not self.minimum <= value <= self.maximum:
            raise GenomeError(f"{self.key} must be between {self.minimum} and {self.maximum}")
        return type(self.default)(value)


@dataclass(frozen=True)
class Genome:
    version: int = 0
    envs_added: tuple[str, ...] = ()
    envs_removed: tuple[str, ...] = ()
    tunables: dict[str, int | float] = field(default_factory=dict)
    codec: str = "meta"
    reason: str = ""

    def __post_init__(self) -> None:  # legacy environment names (and their tunables) migrated
        object.__setattr__(self, "envs_added", tuple(env_names(tuple(self.envs_added))))
        object.__setattr__(self, "envs_removed", tuple(env_names(tuple(self.envs_removed))))
        if any(k.partition(".")[0] in LEGACY_ENVS for k in self.tunables if isinstance(k, str)):
            moved = {}
            for k, v in self.tunables.items():
                env, dot, rest = k.partition(".") if isinstance(k, str) else (k, "", "")
                new = f"{LEGACY_ENVS.get(env, env)}{dot}{rest}" if isinstance(k, str) else k
                if new not in moved or new == k:
                    moved[new] = v
            object.__setattr__(self, "tunables", moved)

    def to_toml(self) -> str:
        data: dict[str, Any] = {
            "version": self.version,
            "codec": self.codec,
            "reason": self.reason,
            "envs": {"added": list(self.envs_added), "removed": list(self.envs_removed)},
            "tunables": dict(sorted(self.tunables.items())),
        }
        return tomli_w.dumps(data)

    @classmethod
    def from_toml(cls, text: str) -> Genome:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise GenomeError(f"not valid TOML: {exc}") from None
        envs = data.get("envs", {})
        return cls(
            version=int(data.get("version", 0)),
            envs_added=tuple(envs.get("added", ())),
            envs_removed=tuple(envs.get("removed", ())),
            tunables=dict(data.get("tunables", {})),
            codec="meta",  # the only encoding since R2; older genomes may say "native"
            reason=str(data.get("reason", "")),
        )

    def effective_envs(self, enabled: list[str], available: list[str]) -> list[str]:
        """The environments this genome yields from the operator's `enabled` and `available` lists."""
        allowed = [*enabled, *(a for a in available if a not in enabled)]
        out = [e for e in enabled if e not in self.envs_removed or e in PINNED]
        out += [e for e in self.envs_added if e in allowed and e not in out]
        return out

    def checked(
        self,
        enabled: list[str],
        available: list[str],
        tunables: dict[str, Tunable],
        *,
        catalog: Catalog | None = None,
        instances: dict[str, str] | None = None,
        binds: dict[tuple[str, str], str] | None = None,
        plan: dict[str, Functor] | None = None,
    ) -> Genome:
        """Type-check against the kernel's bounds; returns the genome with normalized values.

        With a `catalog`, the environments this genome yields are also checked statically as a composition
        (names, dependencies, versions, explicit `binds`, DAG) from the functors' types, before anything is
        instantiated: adding `social` without `identity` fails here. `instances` maps instance names to functor
        ids: renamed instances (`[envs.instances]`) and, from a mind, its whole plan (the kernel members); the
        kernel itself is always a member. Names the catalog does not know (extra modules) are left out. A mind
        passes its full typed `plan` instead (`Mind.static_plan(genome)`: the catalog's functors, the kernel and
        its pre-built members), so the proposal is checked against exactly what the wake boundary composes.
        """
        allowed = set(enabled) | set(available)
        for e in self.envs_added:
            if e not in allowed:
                have = ", ".join(sorted(allowed))
                raise GenomeError(f"environment {e!r} is not available to you (available: {have})")
        for e in self.envs_removed:
            if e in PINNED:
                raise GenomeError(f"environment {e!r} is part of your kernel and cannot be removed")
        if set(self.envs_added) & set(self.envs_removed):
            raise GenomeError("an environment cannot be both added and removed")
        if self.codec not in CODECS:
            raise GenomeError(f"codec must be one of {', '.join(CODECS)}")
        values = {}
        for key, value in self.tunables.items():
            if key not in tunables:
                raise GenomeError(f"unknown tunable {key!r} (tunables: {', '.join(sorted(tunables)) or 'none'})")
            values[key] = tunables[key].check(value)
        if plan is None and catalog is not None:
            from mindform.kernel import KERNEL_FUNCTOR

            table = dict(instances or {})
            for n in self.effective_envs(enabled, available):
                table.setdefault(n, n)
            plan = {n: catalog.get(f) for n, f in table.items() if f in catalog}
            plan.setdefault("kernel", KERNEL_FUNCTOR)
        if plan is not None:
            from mindform.env.compose import Composite

            try:
                Composite.check(plan, binds)
            except ValueError as exc:  # CompositionError
                raise GenomeError(f"the environments do not compose: {exc}") from None
        return replace(self, tunables=values)


class GenomeStore:
    """Versions of a mind's genome in ontology/genome/."""

    def __init__(self, ontology_root: Path) -> None:
        self.dir = ontology_root / GENOME_DIR
        self.organizer = ontology_root / "organizer.toml"

    def versions(self) -> list[int]:
        if not self.dir.is_dir():
            return []
        return sorted(int(p.stem[1:]) for p in self.dir.glob("v*.toml") if p.stem[1:].isdigit())

    def current(self) -> Genome:
        pointer = self.dir / "current"
        if pointer.exists():
            n = int(pointer.read_text(encoding="utf-8").strip() or 0)
            if n and (self.dir / f"v{n}.toml").exists():
                return Genome.from_toml((self.dir / f"v{n}.toml").read_text(encoding="utf-8"))
        return Genome()

    def load(self, version: int) -> tuple[Genome, str | None]:
        """A stored version with its organizer policy; version 0 is the initial (operator's) design."""
        if version == 0:
            return Genome(reason="the initial design"), self.baseline()
        path = self.dir / f"v{version}.toml"
        if not path.exists():
            raise GenomeError(f"no genome version {version} (versions: {', '.join(map(str, self.versions()))})")
        org = self.dir / f"v{version}.organizer.toml"
        return Genome.from_toml(path.read_text(encoding="utf-8")), (
            org.read_text(encoding="utf-8") if org.exists() else None
        )

    def save_baseline(self, organizer: str | None) -> None:
        """The organizer policy in force before the first design change (what rolling back to 'initial' restores)."""
        if organizer is not None and not (self.dir / "v0.organizer.toml").exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "v0.organizer.toml").write_text(organizer, encoding="utf-8")

    def baseline(self) -> str | None:
        path = self.dir / "v0.organizer.toml"
        return path.read_text(encoding="utf-8") if path.exists() else None

    def save(self, genome: Genome, organizer: str | None) -> Genome:
        """Store `genome` as the next version (with the organizer policy it comes with) and make it current."""
        self.dir.mkdir(parents=True, exist_ok=True)
        n = max(self.versions(), default=0) + 1
        genome = replace(genome, version=n)
        (self.dir / f"v{n}.toml").write_text(genome.to_toml(), encoding="utf-8")
        if organizer is not None:
            (self.dir / f"v{n}.organizer.toml").write_text(organizer, encoding="utf-8")
        tmp = self.dir / "current.tmp"
        tmp.write_text(str(n), encoding="utf-8")
        tmp.replace(self.dir / "current")
        return genome
