"""The canonical encoding and the signature domains against the Lean golden set [X-4] [I-18].

`spec/lean/Mindform/Canon.lean` is normative; `testdata/lean_golden/canon_golden.json` is what it computes
(`lake exe golden`): values as non-canonical JSON text, their canonical text and SHA-256 digest (Lean's own SHA-256),
the purposes and their domain prefixes. Python's `canon.py` must agree byte for byte.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from mindform import canon

GOLDEN = Path(__file__).resolve().parents[3] / "testdata" / "lean_golden" / "canon_golden.json"


def golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


@pytest.mark.spec("X-4")
def test_canonical_bytes_and_digests_match_lean():
    g = golden()
    assert len(g["cases"]) >= 20
    for case in g["cases"]:
        value = json.loads(case["value_json"])
        assert canon.canonical(value) == case["canonical"].encode("utf-8"), case["name"]
        assert canon.digest(value) == case["digest"], case["name"]
        # Lean's SHA-256 is the real one
        assert hashlib.sha256(case["canonical"].encode("utf-8")).hexdigest() == case["digest"], case["name"]


@pytest.mark.spec("X-4")
def test_values_without_a_canonical_encoding_are_refused_as_in_lean():
    """`J.wf` is false exactly where Python's `normalize` raises `CanonError` (numbers at 2^53, depth 33)."""
    g = golden()
    assert len(g["refused"]) >= 4
    for case in g["refused"]:
        value = json.loads(case["value_json"])
        with pytest.raises(canon.CanonError):
            canon.canonical(value)
    names = {c["name"] for c in g["cases"]}
    assert {"scalar at depth 32", "empty array at depth 32"} <= names  # the deepest values Lean and Python accept


@pytest.mark.spec("X-4")
@pytest.mark.spec("I-18")
def test_purposes_domains_and_signing_bytes_match_lean():
    g = golden()
    assert set(g["purposes"]) == canon.PURPOSES
    assert len(g["purposes"]) == len(canon.PURPOSES)
    for purpose, prefix in g["domains"].items():
        assert canon.domain(purpose) == prefix.encode("utf-8")
    sb = g["signing_bytes"]
    assert canon.signing_bytes(sb["purpose"], json.loads(sb["value_json"])) == sb["text"].encode("utf-8")
    assert g["max_safe"] == canon.MAX_SAFE
    assert g["max_depth"] == canon.MAX_DEPTH
