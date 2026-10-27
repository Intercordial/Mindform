"""Stored versions of a mind's definition (docs/design/R2.md §4, §9; spec/design.md [G-2], [G-5]).

    genome/v<n>.mf          the canonical program of version n
    genome/v<n>.meta.json   {"version", "reason", "parent"}
    genome/blobs/<sha256>   content-addressed texts (organizer policies)
    genome/current          the current version (0: the initial design, `return operator(me)`)

The directory is read-only to the mind's file access: the design environment is
the only way to change it. Versions written before R2 (`v<n>.toml`, a
difference table on the operator's configuration, with `v<n>.organizer.toml`)
are read as programs: `extend(operator(me), add=[...], remove=[...], tune={...},
organizer=organizer(policy=blob(...)))`; their `codec` field is dropped (meta
is the only encoding).
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mindform.definition.syntax import DefinitionError, parse

GENOME_DIR = "genome"
INITIAL = parse("def mind(me: Self) -> Mind:\n    return operator(me)\n").source
INITIAL_REASON = "the initial design (the operator's)"


def blob_ref(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


class DefinitionStore:
    """The versions of one mind's definition, under its ontology."""

    def __init__(self, ontology_root: Path, functor_of: Callable[[str], str] | None = None) -> None:
        """`functor_of` maps an instance name of an old genome to its functor id (the operator's
        `[envs.instances]`; by default the name is the functor id)."""
        self.dir = ontology_root / GENOME_DIR
        self.blobs = self.dir / "blobs"
        self.functor_of = functor_of or (lambda name: name)

    # ---- versions -------------------------------------------------------------------------------------
    def versions(self) -> list[int]:
        """The stored versions (new and legacy), ascending; 0 (the initial design) is not stored."""
        if not self.dir.is_dir():
            return []
        found = set()
        for p in self.dir.iterdir():
            stem, suffix = p.stem, p.suffix
            if suffix in (".mf", ".toml") and stem.startswith("v") and stem[1:].isdigit():
                found.add(int(stem[1:]))
        return sorted(n for n in found if n > 0)

    def current(self) -> int:
        pointer = self.dir / "current"
        if not pointer.exists():
            return 0
        text = pointer.read_text(encoding="utf-8").strip()
        n = int(text) if text.isdigit() else 0
        return n if n in self.versions() else 0

    def source(self, n: int) -> str:
        """The canonical program of version n (0: the initial design). Raises DefinitionError."""
        if n == 0:
            return INITIAL
        new = self.dir / f"v{n}.mf"
        if new.exists():
            return parse(new.read_text(encoding="utf-8")).source
        old = self.dir / f"v{n}.toml"
        if old.exists():
            return self._migrate(n, old)
        have = ", ".join(map(str, self.versions())) or "none"
        raise DefinitionError(f"there is no design version {n} (versions: {have})")

    def meta(self, n: int) -> dict[str, Any]:
        if n == 0:
            return {"version": 0, "reason": INITIAL_REASON, "parent": None}
        path = self.dir / f"v{n}.meta.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        old = self.dir / f"v{n}.toml"
        if old.exists():
            data = tomllib.loads(old.read_text(encoding="utf-8"))
            return {"version": n, "reason": str(data.get("reason", "")), "parent": None, "legacy": True}
        return {"version": n, "reason": "", "parent": None}

    def save(self, source: str, reason: str, parent: int | None = None) -> int:
        """Store a (checked) program as the next version and make it current."""
        program = parse(source)
        self.dir.mkdir(parents=True, exist_ok=True)
        n = max(self.versions(), default=0) + 1
        _atomic(self.dir / f"v{n}.mf", program.source + "\n")
        meta = {"version": n, "reason": reason, "parent": parent}
        _atomic(self.dir / f"v{n}.meta.json", json.dumps(meta, sort_keys=True, ensure_ascii=False) + "\n")
        _atomic(self.dir / "current", f"{n}\n")
        return n

    # ---- blobs ----------------------------------------------------------------------------------------
    def put_blob(self, text: str) -> str:
        ref = blob_ref(text)
        path = self.blobs / ref.removeprefix("sha256:")
        if not path.exists():
            self.blobs.mkdir(parents=True, exist_ok=True)
            _atomic(path, text)
        return ref

    def has_blob(self, ref: str) -> bool:
        return (self.blobs / ref.removeprefix("sha256:")).is_file()

    def blob(self, ref: str) -> str:
        path = self.blobs / ref.removeprefix("sha256:")
        if not path.is_file():
            raise DefinitionError(f"there is no blob {ref} in your design store")
        text = path.read_text(encoding="utf-8")
        if blob_ref(text) != ref:
            raise DefinitionError(f"blob {ref} is damaged (its content does not match its hash)")
        return text

    # ---- legacy genomes (M6..M8) ------------------------------------------------------------------------
    def _migrate(self, n: int, path: Path) -> str:
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise DefinitionError(f"design version {n} (an old genome) is not valid TOML: {exc}") from None
        from mindform.genome import env_name, env_names  # old environment names (`world` is `xirang` since M7)

        envs = data.get("envs", {})
        parts = []
        added = [str(e) for e in env_names(list(envs.get("added", [])))]
        if added:
            parts.append("add=[" + ", ".join(self._application(e) for e in added) + "]")
        removed = [str(e) for e in env_names(list(envs.get("removed", [])))]
        if removed:
            parts.append("remove=" + repr(removed))
        tunables = {}
        for key, value in data.get("tunables", {}).items():
            inst, dot, param = str(key).partition(".")
            tunables.setdefault(f"{env_name(inst)}{dot}{param}", value)
        if tunables:
            parts.append("tune=" + repr(dict(sorted(tunables.items()))))
        org = self.dir / f"v{n}.organizer.toml"
        if org.exists():
            parts.append(f"organizer=organizer(policy=blob({self.put_blob(org.read_text(encoding='utf-8'))!r}))")
        body = f"extend(operator(me), {', '.join(parts)})" if parts else "operator(me)"
        return parse(f"def mind(me: Self) -> Mind:\n    return {body}\n").source

    def _application(self, instance: str) -> str:
        functor = self.functor_of(instance)
        return f"{functor}()" if functor == instance else f"{functor}(name={instance!r})"
