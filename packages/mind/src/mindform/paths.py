"""Filesystem locations. Override with MINDFORM_ROOT / _HOME / _RUNS / _MODULES / _LIBRARY."""

from __future__ import annotations

import os
from pathlib import Path

# the repository (var/ and runs/ live there by default): MINDFORM_ROOT, else where this file
# sits in it (packages/mind/src/mindform/paths.py)
REPO_ROOT = Path(os.environ.get("MINDFORM_ROOT") or Path(__file__).resolve().parents[4])


def var_dir() -> Path:
    return Path(os.environ.get("MINDFORM_HOME", REPO_ROOT / "var"))


def runs_dir() -> Path:
    return Path(os.environ.get("MINDFORM_RUNS", REPO_ROOT / "runs"))


def minds_dir() -> Path:
    return var_dir() / "minds"


def modules_dir() -> Path:
    """The house's module packages (`var/modules/<id>/`)."""
    return Path(os.environ.get("MINDFORM_MODULES", var_dir() / "modules"))


def library_dir() -> Path:
    """The library environment's corpus (`catalog.json` and the texts): MINDFORM_LIBRARY, else `library/`. This
    repository has no corpus of its own (the house's lives in House); its tests use `testdata/library`."""
    return Path(os.environ.get("MINDFORM_LIBRARY", REPO_ROOT / "library"))


def prefab_dir() -> Path:
    return REPO_ROOT / "prefab"


def assets_dir() -> Path:
    return Path(__file__).resolve().parent / "assets"
