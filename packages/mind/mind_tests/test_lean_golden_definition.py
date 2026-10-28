"""The definition language against the Lean golden set ([D-2], [D-4]).

`spec/lean/Mindform/Definition.lean` is normative; `lake exe golden` exports what it computes into
`testdata/lean_golden/definition_golden.json` (committed, so this runs offline). Python must agree: every program,
parsed, checked and evaluated by `mindform.definition` under the exported catalog and the operator's design, gives
the same plan (`Plan.to_json`), or is refused when Lean refuses. The module system's half (and the regeneration of
the golden sets with `lake`) is `house_tests/test_lean_golden_modules.py`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mindform.definition.check import Globals, check
from mindform.definition.eval import evaluate, operator_from
from mindform.definition.syntax import DefinitionError, parse
from mindform.definition.types import ParamSpec
from mindform.module import Requirement
from mindform.paths import REPO_ROOT

DEFINITION = REPO_ROOT / "testdata" / "lean_golden" / "definition_golden.json"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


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
