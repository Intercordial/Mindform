"""Filesystem locations. Override with MINDFORM_HOME / MINDFORM_RUNS / MINDFORM_MODULES."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def var_dir() -> Path:
    return Path(os.environ.get("MINDFORM_HOME", REPO_ROOT / "var"))


def runs_dir() -> Path:
    return Path(os.environ.get("MINDFORM_RUNS", REPO_ROOT / "runs"))


def minds_dir() -> Path:
    return var_dir() / "minds"


def modules_dir() -> Path:
    """The house's module packages (`var/modules/<id>/`)."""
    return Path(os.environ.get("MINDFORM_MODULES", var_dir() / "modules"))


def prefab_dir() -> Path:
    return REPO_ROOT / "prefab"


def assets_dir() -> Path:
    return Path(__file__).resolve().parent / "assets"
