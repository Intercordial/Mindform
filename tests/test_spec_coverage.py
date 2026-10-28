"""Every normative statement has a conformance test, in the package that owns it (spec/README.md).

Each package's `spec/*.md` holds its statements and its tests directory the tests that mark them. A statement its
package cannot test yet (only a downstream package can) is listed in `spec/covered-downstream.txt`; that list is a
ratchet: it names exactly the statements without a test of their own package, each of them covered by a package
downstream, and it never grows beyond what it was when the packages were split (`BASELINE`).
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {  # package -> (its directory, its tests), in dependency order
    "kit": ("packages/kit", "kit_tests"),
    "mind": ("packages/mind", "mind_tests"),
    "xirang": ("packages/xirang", "xirang_tests"),
    "house": ("apps/house", "house_tests"),
}
DOWNSTREAM_OF = {  # package -> the packages that depend on it (only they can test what it cannot)
    "kit": ("mind", "xirang", "house"),
    "mind": ("house",),
    "xirang": ("house",),
    "house": (),
}
# the covered-downstream lists at the split (2026-10-28): a list may lose entries, never gain one beyond these
BASELINE = {
    "kit": {
        "E-5",
        "E-7",
        "E-8",
        "E-9",
        "E-10",
        "E-11",
        "P-1",
        "P-2",
        "P-3",
        "P-5",
        "P-6",
        "S-1",
        "S-2",
        "S-3",
        "S-4",
        "S-5",
        "S-6",
        "S-7",
        "S-8",
        "S-9",
        "S-10",
        "S-11",
        "S-12",
        "S-13",
        "S-14",
        "S-15",
    },
    "mind": {"L-7"},
    "xirang": {"X-1", "X-3", "X-5", "X-40", "X-41", "X-42", "X-43"},
    "house": set(),
}
ID = re.compile(r"\*\*\[([A-Z]-\d+)\]\*\*")
MARK = re.compile(r"""pytest\.mark\.spec\(\s*["']([A-Z]-\d+)["']""")
DOWNSTREAM = "covered-downstream.txt"
# `(Lean: Mindform.A, Mindform.B.c)` at the end of a statement names the Lean declarations it is specified by, at
# least one of them a theorem; `(Lean-def: ...)` names definitions only (the statement has no theorem yet)
LEAN_LINK = re.compile(r"\(Lean(?:, [^:]*)?:\s*([^)]*)\)")
LEAN_DEF_LINK = re.compile(r"\(Lean-def:\s*([^)]*)\)")
LEAN_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_']*(\.[A-Za-z_][A-Za-z0-9_']*)*$")
LEAN_DIR = ROOT / "spec" / "lean"
DECLARATION = r"^\s*(theorem|def|structure|inductive|abbrev)\s+(?:[A-Za-z_][A-Za-z0-9_']*\.)*{name}\b"


def spec_files(pkg: str) -> list[Path]:
    return sorted((ROOT / PACKAGES[pkg][0] / "spec").glob("*.md"))  # drafts (spec/draft/) are not normative


def spec_ids(pkg: str) -> set[str]:
    return {i for p in spec_files(pkg) for i in ID.findall(p.read_text(encoding="utf-8"))}


def covered(pkg: str) -> set[str]:
    base, tests = PACKAGES[pkg]
    return {i for p in (ROOT / base / tests).rglob("test_*.py") for i in MARK.findall(p.read_text(encoding="utf-8"))}


def downstream_list(pkg: str) -> set[str]:
    path = ROOT / PACKAGES[pkg][0] / "spec" / DOWNSTREAM
    if not path.exists():
        return set()
    lines = (line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line}


def all_ids() -> set[str]:
    return set().union(*(spec_ids(p) for p in PACKAGES))


def all_covered() -> set[str]:
    return set().union(*(covered(p) for p in PACKAGES))


def key(i: str) -> tuple[str, int]:
    return i[0], int(i[2:])


def test_spec_ids_are_unique_across_the_workspace():
    seen: dict[str, str] = {}
    dupes = []
    for pkg in PACKAGES:
        for p in spec_files(pkg):
            for i in ID.findall(p.read_text(encoding="utf-8")):
                if i in seen:
                    dupes.append(f"{i} ({seen[i]}, {p.relative_to(ROOT)})")
                seen[i] = str(p.relative_to(ROOT))
    assert not dupes, f"spec ids defined more than once: {dupes}"


def test_every_package_has_a_spec():
    assert all(spec_ids(p) for p in PACKAGES) and len(all_ids()) >= 150


def test_every_spec_statement_has_a_conformance_test():
    missing = sorted(all_ids() - all_covered(), key=key)
    assert not missing, f"spec statements without a test: {missing}"


def test_no_test_references_an_unknown_spec_id():
    unknown = sorted(all_covered() - all_ids(), key=key)
    assert not unknown, f"tests reference ids that are not in any spec: {unknown}"


@pytest.mark.parametrize("pkg", list(PACKAGES))
def test_a_package_covers_its_own_statements(pkg):
    """The statements a package's tests do not cover are exactly its `covered-downstream.txt`: a new statement
    needs a test of its own package, and one that gained such a test leaves the list."""
    own = spec_ids(pkg) - covered(pkg)
    listed = downstream_list(pkg)
    assert not (own - listed), f"{pkg}: statements without a test of their own package: {sorted(own - listed, key=key)}"
    assert not (listed - own), (
        f"{pkg}: tested in the package now, remove from {DOWNSTREAM}: {sorted(listed - own, key=key)}"
    )
    assert listed <= spec_ids(pkg), f"{pkg}: {DOWNSTREAM} names statements of other packages"
    grown = sorted(listed - BASELINE[pkg], key=key)
    assert not grown, f"{pkg}: {DOWNSTREAM} may only shrink; new entries need a test of their own package: {grown}"
    below = set().union(*(covered(p) for p in DOWNSTREAM_OF[pkg])) if DOWNSTREAM_OF[pkg] else set()
    orphans = sorted(listed - below, key=key)
    assert not orphans, f"{pkg}: listed as covered downstream, but no downstream package tests them: {orphans}"


# ---- the Lean specification (spec/lean) ---------------------------------------------------------------------
def lean_links(pattern: re.Pattern[str] = LEAN_LINK) -> dict[str, list[tuple[str, str]]]:
    """Lean name -> the (spec file, statement id) pairs that link to it."""
    out: dict[str, list[tuple[str, str]]] = {}
    for pkg in PACKAGES:
        for p in spec_files(pkg):
            rel = str(p.relative_to(ROOT))
            for item in re.split(r"\n(?=\s*- \*\*\[)|\n\n", p.read_text(encoding="utf-8")):
                ids = ID.findall(item)
                for m in pattern.finditer(item):
                    for name in (n.strip() for n in m.group(1).split(",")):
                        out.setdefault(name, []).append((rel, ids[0] if ids else "?"))
    return out


def lean_link_groups() -> list[tuple[str, str, list[str]]]:
    """Every `(Lean: ...)` link: (spec file, statement id, the names it lists)."""
    out: list[tuple[str, str, list[str]]] = []
    for pkg in PACKAGES:
        for p in spec_files(pkg):
            rel = str(p.relative_to(ROOT))
            for item in re.split(r"\n(?=\s*- \*\*\[)|\n\n", p.read_text(encoding="utf-8")):
                ids = ID.findall(item)
                for m in LEAN_LINK.finditer(item):
                    out.append((rel, ids[0] if ids else "?", [n.strip() for n in m.group(1).split(",")]))
    return out


def lean_declarations() -> dict[str, set[str]]:
    """The last path component of every declaration in spec/lean -> the keywords declaring it (`def Plan.order`
    declares `order`; names in `where` blocks and namespaces are indented or dotted, which is why the match is
    loose on both)."""
    names: dict[str, set[str]] = {}
    pattern = re.compile(DECLARATION.format(name=r"([A-Za-z_][A-Za-z0-9_']*)"), re.M)
    for p in LEAN_DIR.rglob("*.lean"):
        if ".lake" in p.parts:
            continue
        for m in pattern.finditer(p.read_text(encoding="utf-8")):
            names.setdefault(m.group(2), set()).add(m.group(1))
    return names


def test_every_lean_link_names_a_declaration_of_the_lean_spec():
    """A `(Lean: A, B)` or `(Lean-def: A)` link at the end of a statement names declarations that exist in
    `spec/lean/**/*.lean` (by their last path component; `lake build` is the real check, run by
    `scripts/lean_check.sh`)."""
    links = lean_links()
    assert len(links) >= 30, "the module system, the definition language, canon and the registry are linked"
    links.update(lean_links(LEAN_DEF_LINK))
    malformed = sorted(n for n in links if not LEAN_NAME.match(n))
    assert not malformed, f"malformed Lean names: {malformed}"
    declared = lean_declarations()
    missing = sorted((n, links[n]) for n in links if n.rsplit(".", 1)[-1] not in declared)
    assert not missing, f"Lean links to declarations that spec/lean does not have: {missing}"


def test_every_lean_link_names_a_theorem():
    """A `(Lean: ...)` link says Lean *proves* something about the statement: at least one of its names is a
    `theorem`. A statement Lean only defines links with `(Lean-def: ...)`, and a `Lean-def` link names no theorem
    (it would be a `Lean:` link)."""
    declared = lean_declarations()
    groups = lean_link_groups()
    assert len(groups) >= 25
    no_theorem = [
        (rel, sid, names)
        for rel, sid, names in groups
        if not any("theorem" in declared.get(n.rsplit(".", 1)[-1], set()) for n in names)
    ]
    assert not no_theorem, f"Lean links without a theorem (use Lean-def for definitions only): {no_theorem}"
    def_links = lean_links(LEAN_DEF_LINK)
    with_theorem = sorted(n for n in def_links if declared.get(n.rsplit(".", 1)[-1], set()) == {"theorem"})
    assert not with_theorem, f"Lean-def links that name theorems (make them Lean: links): {with_theorem}"
