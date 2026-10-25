"""Every normative statement in spec/ must be covered by at least one test marked with its id."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ID = re.compile(r"\*\*\[([A-Z]-\d+)\]\*\*")
MARK = re.compile(r"""pytest\.mark\.spec\(\s*["']([A-Z]-\d+)["']""")


def spec_ids() -> set[str]:
    ids: set[str] = set()
    for p in (ROOT / "spec").glob("*.md"):
        ids |= set(ID.findall(p.read_text(encoding="utf-8")))
    return ids


def covered_ids() -> set[str]:
    ids: set[str] = set()
    for p in (ROOT / "tests").rglob("test_*.py"):
        ids |= set(MARK.findall(p.read_text(encoding="utf-8")))
    return ids


def test_spec_ids_are_unique():
    seen: dict[str, str] = {}
    dupes = []
    for p in sorted((ROOT / "spec").glob("*.md")):
        if p.name == "README.md":  # explains the id format with an example
            continue
        for i in ID.findall(p.read_text(encoding="utf-8")):
            if i in seen:
                dupes.append(f"{i} ({seen[i]}, {p.name})")
            seen[i] = p.name
    assert not dupes, f"spec ids defined more than once: {dupes}"


def test_spec_has_ids():
    assert len(spec_ids()) >= 30


def test_every_spec_statement_has_a_conformance_test():
    missing = sorted(spec_ids() - covered_ids(), key=lambda s: (s[0], int(s[2:])))
    assert not missing, f"spec statements without a test: {missing}"


def test_no_test_references_an_unknown_spec_id():
    unknown = sorted(covered_ids() - spec_ids())
    assert not unknown, f"tests reference ids that are not in spec/: {unknown}"
