"""A mind's home directory and its ontology (the mind's own files).

<home>/mind.toml        operator config (not visible to the mind's file actions)
<home>/ontology/        the mind's files; file actions are confined here
<home>/state/           environment runtime state
<home>/history/         per-wake episode records
"""

from __future__ import annotations

import os
import shutil
import tomllib
from datetime import datetime
from pathlib import Path

from mindform.paths import assets_dir, minds_dir, prefab_dir

READONLY_PATHS = frozenset({"self/identity.toml"})
ORGANIZER_PATH = "organizer.toml"


class OntologyError(Exception):
    pass


class Ontology:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def resolve(self, rel: str) -> Path:
        rel = rel.strip().lstrip("/") if rel else ""
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise OntologyError(f"path {rel!r} is outside your ontology")
        return p

    def relpath(self, p: Path) -> str:
        return p.resolve().relative_to(self.root).as_posix()

    def is_readonly(self, rel: str) -> bool:
        return self.relpath(self.resolve(rel)) in READONLY_PATHS

    def read(self, rel: str) -> str:
        p = self.resolve(rel)
        if not p.is_file():
            raise OntologyError(f"no such file: {rel}")
        return p.read_text(encoding="utf-8")

    def read_or(self, rel: str, default: str = "") -> str:
        try:
            return self.read(rel)
        except OntologyError:
            return default

    def write(self, rel: str, content: str) -> Path:
        p = self.resolve(rel)
        if self.relpath(p) in READONLY_PATHS:
            raise OntologyError(f"{rel} is read-only")
        if p == self.root or p.is_dir():
            raise OntologyError(f"{rel} is a directory")
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, p)
        return p

    def append(self, rel: str, content: str) -> Path:
        p = self.resolve(rel)
        if self.relpath(p) in READONLY_PATHS:
            raise OntologyError(f"{rel} is read-only")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(content)
        return p

    def list(self, rel: str = "") -> list[str]:
        p = self.resolve(rel)
        if not p.is_dir():
            raise OntologyError(f"no such directory: {rel or '.'}")
        out = []
        for child in sorted(p.iterdir()):
            if child.name.startswith(".") or child.name.endswith(".tmp"):
                continue
            out.append(self.relpath(child) + ("/" if child.is_dir() else ""))
        return out

    def files(self, pattern: str) -> list[Path]:
        return sorted(p for p in self.root.glob(pattern) if p.is_file() and not p.name.startswith("."))


class MindHome:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = path.name
        self.ontology = Ontology(path / "ontology")
        self.state_dir = path / "state"
        self.history_dir = path / "history"
        self.config_path = path / "mind.toml"

    @classmethod
    def named(cls, name: str, root: Path | None = None) -> MindHome:
        return cls((root or minds_dir()) / name)

    def exists(self) -> bool:
        return self.config_path.exists() and self.ontology.root.is_dir()

    def ensure_dirs(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)


def birth(
    name: str,
    *,
    prefab: str | None = None,
    owner: str = "owner",
    root: Path | None = None,
    prefab_root: Path | None = None,
    force: bool = False,
    now: datetime | None = None,
) -> MindHome:
    """Create a new mind home from a prefab directory (`prefab/<id>/ontology`)."""
    home = MindHome.named(name, root)
    if home.path.exists():
        if not force:
            raise FileExistsError(f"mind {name!r} already exists at {home.path}")
        shutil.rmtree(home.path)
    src = (prefab_root or prefab_dir()) / (prefab or name)
    if not (src / "ontology").is_dir():
        raise FileNotFoundError(f"prefab {src} has no ontology/ directory")
    meta = {}
    if (src / "prefab.toml").exists():
        meta = tomllib.loads((src / "prefab.toml").read_text(encoding="utf-8"))
    display = meta.get("display", {}).get("zh") or name
    shutil.copytree(src / "ontology", home.ontology.root)
    created = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    tpl = home.ontology.root / "self" / "identity.toml.tpl"
    if tpl.exists():
        text = tpl.read_text(encoding="utf-8")
        for k, v in {"name": name, "display_name": display, "owner": owner, "created": created}.items():
            text = text.replace("{{" + k + "}}", _toml_escape(v))
        (home.ontology.root / "self" / "identity.toml").write_text(text, encoding="utf-8")
        tpl.unlink()
    org = home.ontology.root / ORGANIZER_PATH
    if not org.exists():
        shutil.copy(assets_dir() / "organizer.default.toml", org)
    cfg = (assets_dir() / "mind.default.toml").read_text(encoding="utf-8")
    for k, v in {"name": name, "owner": owner, "display_name": display}.items():
        cfg = cfg.replace("{{" + k + "}}", _toml_escape(v))
    voice = meta.get("voice", {})
    if voice:
        cfg += "\n[voice]\n" + "".join(f'{k} = "{_toml_escape(v)}"\n' for k, v in voice.items() if isinstance(v, str))
    home.config_path.write_text(cfg, encoding="utf-8")
    home.ensure_dirs()
    return home


def _toml_escape(value: str) -> str:
    """Escape a value for use inside a TOML basic string ("...")."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
