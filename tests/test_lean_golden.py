"""The module system and the definition language against the Lean golden sets ([S-6], [S-14], [D-2], [D-4]).

`spec/lean/Mindform/Module.lean` and `spec/lean/Mindform/Definition.lean` are normative; `lake exe golden`
exports what they compute into `testdata/lean_golden/` (committed, so this runs offline). Python must agree:

* `modules_golden.json` — the static check of every plan (`report.check_plan`): the same `ok`, start order,
  bindings, or the same error kind and message; and for the case names Python's own generator
  (`report.golden_cases`, `testdata/modules_golden.json`) shares, the two sets say the same thing.
* `definition_golden.json` — every program, parsed, checked and evaluated by `mindform.definition` under the
  exported catalog and the operator's design, gives the same plan (`Plan.to_json`), or is refused when Lean refuses.

With `lake` on PATH the golden sets are also regenerated and compared with the committed files (set
`MINDFORM_UPDATE_GOLDEN=1` to rewrite them).

Self-contained on purpose (it reads the golden files and imports `mindform.*` only): after the workspace move
it belongs to the package that owns `mindform.report` and `mindform.definition`.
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
from mindform.definition.check import Globals, check
from mindform.definition.eval import evaluate, operator_from
from mindform.definition.syntax import DefinitionError, parse
from mindform.definition.types import ParamSpec
from mindform.module import Interface, Module, Requirement
from mindform.report import check_plan, golden_cases

ROOT = Path(__file__).resolve().parents[1]
LEAN = ROOT / "spec" / "lean"
GOLDEN_DIR = ROOT / "testdata" / "lean_golden"
MODULES = GOLDEN_DIR / "modules_golden.json"
DEFINITION = GOLDEN_DIR / "definition_golden.json"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# ---- the module system ------------------------------------------------------------------------------------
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


@pytest.mark.spec("S-14")
def test_python_resolves_every_lean_module_case_identically():
    cases = load(MODULES)
    assert len(cases) >= 36
    for case in cases:
        got = python_says(case)
        exp = case["expected"]
        if exp["error_kind"] == "unknown" if not exp["ok"] else False:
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


# ---- the definition language ----------------------------------------------------------------------------
def globals_of(golden: dict[str, Any]) -> Globals:
    rows = [
        (
            row["id"],
            row["kind"],
            tuple(
                Requirement(r["name"], r["version"], optional=r["optional"], many=r["many"]) for r in row["requires"]
            ),
            [(i["name"], i["version"]) for i in row["provides"]],
        )
        for row in golden["catalog"]
    ]
    params = {
        row["id"]: {name: ParamSpec(name, kind) for name, kind in row["params"].items()}
        for row in golden["catalog"]
        if row["params"]
    }
    return Globals.build(rows, [(k["name"], k["version"]) for k in golden["kernel"]], params)


@pytest.mark.spec("D-4")
def test_python_evaluates_every_lean_definition_case_identically():
    golden = load(DEFINITION)
    g = globals_of(golden)
    operator = operator_from(check(parse(golden["operator"]), g), g)
    assert len(golden["cases"]) >= 20
    plans = errors = 0
    for case in golden["cases"]:
        expected = case["expected"]
        try:
            plan = evaluate(check(parse(case["source"]), g), g, operator)
        except DefinitionError as exc:
            assert "error" in expected, f"{case['name']}: Python refused ({exc}) but Lean evaluated"
            errors += 1
            continue
        assert "plan" in expected, f"{case['name']}: Python evaluated but Lean refused ({expected.get('message')})"
        assert json.loads(plan.to_json()) == expected["plan"], case["name"]
        plans += 1
    assert plans >= 10 and errors >= 8


@pytest.mark.spec("D-2")
def test_lean_definition_cases_cover_the_binding_forms():
    cases = {c["name"]: c for c in load(DEFINITION)["cases"]}
    v0 = cases["v0_operator"]["expected"]["plan"]
    assert v0["members"]["design"]["binds"] == {"mind": "kernel"}  # the knot: `me` is the kernel's `mind`
    assert v0["routes"] == {"background": "llm", "interactive": "llm"}
    shared = cases["compose_shared_identity_and_higher_order"]["expected"]["plan"]["members"]
    assert shared["social"]["binds"] == {"identity": "identity"} == shared["xirang"]["binds"]  # sharing is reference
    assert shared["organizer"]["args"]["policy"].startswith("sha256:")
    readd = cases["extend_readd_enabled_env_is_one_member"]["expected"]["plan"]["members"]
    assert list(readd) == list(v0["members"])  # re-adding an enabled environment is one member


# ---- regeneration (only with lake) --------------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("lake") is None, reason="lake (elan) is not installed")
def test_lean_golden_sets_are_the_committed_ones(tmp_path: Path):
    """`lake exe golden` regenerates `testdata/lean_golden/`; `MINDFORM_UPDATE_GOLDEN=1` rewrites it."""
    env = {k: v for k, v in os.environ.items() if k not in {"LEAN_PATH"}}
    subprocess.run(["lake", "build"], cwd=LEAN, check=True, capture_output=True, env=env)
    subprocess.run(["lake", "exe", "golden", str(tmp_path)], cwd=LEAN, check=True, capture_output=True, env=env)
    for file in (MODULES, DEFINITION):
        generated = (tmp_path / file.name).read_text(encoding="utf-8")
        if os.environ.get("MINDFORM_UPDATE_GOLDEN") == "1":
            file.write_text(generated, encoding="utf-8")
        assert file.read_text(encoding="utf-8") == generated, f"regenerate {file.name}: scripts/lean_check.sh --update"
