"""The module system against the Lean golden set ([S-6], [S-14]), and the golden sets' regeneration.

`spec/lean/Mindform/Module.lean` is normative; `lake exe golden` exports what it computes into
`testdata/lean_golden/` (committed, so this runs offline). Python must agree: `modules_golden.json` is the static
check of every plan (`report.check_plan`) — the same `ok`, start order and bindings, or the same error kind and
message; and for the case names Python's own generator (`report.golden_cases`, `testdata/modules_golden.json`)
shares, the two sets say the same thing. The definition language's half is `mind_tests/test_lean_golden_definition.py`.

With `lake` on PATH the golden sets (all of them) are also regenerated and compared with the committed files (set
`MINDFORM_UPDATE_GOLDEN=1` to rewrite them); `scripts/lean_check.sh` does the same from the shell.

It lives in the house because the error classification (`report.ERROR_KINDS`) is the house's.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from mindform.catalog import Functor
from mindform.module import Interface, Module, Requirement
from mindform.paths import REPO_ROOT
from mindform.report import check_plan, golden_cases

LEAN = REPO_ROOT / "spec" / "lean"
GOLDEN_DIR = REPO_ROOT / "testdata" / "lean_golden"
MODULES = GOLDEN_DIR / "modules_golden.json"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def functor_of(row: dict[str, Any]) -> Functor:
    """A functor of the type the golden row states (never applied): the golden set is about types."""
    provides = tuple(Interface(i["name"], i["version"]) for i in row["provides"])
    requires = tuple(
        Requirement(r["name"], r["version"], optional=r.get("optional", False), many=r.get("many", False))
        for r in row["requires"]
    )
    cls = type(f"L_{row['id']}", (Module,), {"kind": row["kind"], "provides": provides, "requires": requires})
    cls.__module__ = __name__
    return Functor(row["id"], cls, lambda a: None, kind=row["kind"])


def split_bind(key: str) -> tuple[str, str]:
    inst, _, iface = key.partition(".")
    return inst, iface


def python_says(case: dict[str, Any]) -> dict[str, Any]:
    functors = {row["id"]: functor_of(row) for row in case["catalog"]}
    instances = case["plan"]["instances"]
    unknown = [f for f in instances.values() if f not in functors]
    if unknown:  # the tool-side `unknown` kind: Python looks the functor up before `check` is called
        return {"ok": False, "error_kind": "unknown"}
    plan = {inst: functors[fid] for inst, fid in instances.items()}
    binds = {split_bind(k): p for k, p in case["plan"]["binds"].items()}
    return check_plan(plan, binds)


@pytest.mark.spec("S-6")
@pytest.mark.spec("S-14")
def test_python_resolves_every_lean_module_case_identically():
    cases = load(MODULES)
    assert len(cases) >= 36
    for case in cases:
        got = python_says(case)
        exp = case["expected"]
        if not exp["ok"] and exp["error_kind"] == "unknown":
            assert got == {"ok": False, "error_kind": "unknown"}, case["name"]
        else:
            assert got == exp, case["name"]


@pytest.mark.spec("S-14")
def test_lean_and_python_golden_sets_agree_on_shared_cases():
    lean = {c["name"]: c for c in load(MODULES)}
    python = {c["name"]: c for c in golden_cases()}
    shared = sorted(set(lean) & set(python))
    assert len(shared) >= 36, "the Lean set covers Python's cases"
    for name in shared:
        assert lean[name]["plan"] == python[name]["plan"], name
        assert lean[name]["expected"] == python[name]["expected"], name
    kinds = {c["expected"]["error_kind"] for c in lean.values() if not c["expected"]["ok"]}
    assert kinds >= {"name", "reserved", "missing", "ambiguous", "version", "bind", "cycle", "unknown"}


# ---- regeneration (only with lake) --------------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("lake") is None, reason="lake (elan) is not installed")
def test_lean_golden_sets_are_the_committed_ones(tmp_path: Path):
    """`lake exe golden` regenerates `testdata/lean_golden/`; `MINDFORM_UPDATE_GOLDEN=1` rewrites it."""
    env = {k: v for k, v in os.environ.items() if k not in {"LEAN_PATH"}}
    subprocess.run(["lake", "build"], cwd=LEAN, check=True, capture_output=True, env=env)
    subprocess.run(["lake", "exe", "golden", str(tmp_path)], cwd=LEAN, check=True, capture_output=True, env=env)
    generated_files = sorted(tmp_path.glob("*.json"))
    assert {f.name for f in generated_files} >= {"modules_golden.json", "definition_golden.json"}
    for generated_file in generated_files:
        file = GOLDEN_DIR / generated_file.name
        generated = generated_file.read_text(encoding="utf-8")
        if os.environ.get("MINDFORM_UPDATE_GOLDEN") == "1":
            file.write_text(generated, encoding="utf-8")
        assert file.exists() and file.read_text(encoding="utf-8") == generated, (
            f"regenerate {file.name}: scripts/lean_check.sh --update"
        )
