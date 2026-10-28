"""The package boundaries (docs/design/SPLIT.md): who may import whom.

kit <- mind, kit <- xirang, and the house over all three; mind and Xirang never import each other. Every import is
read from the source (`ast`), including the ones inside functions and `TYPE_CHECKING` blocks, so a lazy import
cannot cross a boundary either. Third-party imports in a package's source must be its declared dependencies (its
tests may also use what those bring along), and the workspace dependencies declared in each `pyproject.toml` are
exactly the allowed ones.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {  # package -> (directory, distribution, tests package)
    "kit": ("packages/kit", "mindform-kit", "kit_tests"),
    "mind": ("packages/mind", "mindform-mind", "mind_tests"),
    "xirang": ("packages/xirang", "xirang", "xirang_tests"),
    "house": ("apps/house", "mindform-house", "house_tests"),
}
ALLOWED = {"kit": set(), "mind": {"kit"}, "xirang": {"kit"}, "house": {"kit", "mind", "xirang"}}
DISTRIBUTION_OF = {"nacl": "pynacl", "tomli_w": "tomli-w"}  # import name -> distribution, where they differ
FIRST_PARTY = ("mindform", "xirang")
DEV = {"pytest"}  # what tests may import besides their package's dependencies


def src(pkg: str) -> Path:
    return ROOT / PACKAGES[pkg][0] / "src"


def modules() -> dict[str, str]:
    """Dotted module name -> the package whose source defines it."""
    out: dict[str, str] = {}
    for pkg in PACKAGES:
        for p in src(pkg).rglob("*.py"):
            out[".".join(p.relative_to(src(pkg)).with_suffix("").parts).removesuffix(".__init__")] = pkg
    return out


MODULES = modules()
TEST_PACKAGES = {PACKAGES[p][2]: p for p in PACKAGES}


def imports(path: Path, package: str) -> list[tuple[int, str]]:
    """(line, absolute dotted name) of every import in the file, wherever it is."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1])
                module = f"{base}.{node.module}" if node.module else base
            else:
                module = node.module or ""
            out.append((node.lineno, module))
            out += [(node.lineno, f"{module}.{a.name}") for a in node.names]
    return out


def owner(name: str) -> str | None:
    while name:
        if name in MODULES:
            return MODULES[name]
        name = name.rpartition(".")[0]
    return None


def declared(pkg: str) -> set[str]:
    data = tomllib.loads((ROOT / PACKAGES[pkg][0] / "pyproject.toml").read_text(encoding="utf-8"))
    names = set()
    for dep in data["project"].get("dependencies", []):
        name = dep.split(";")[0]
        for sep in "<>=!~[ ":
            name = name.split(sep)[0]
        names.add(name.strip().lower())
    return names


def installed_with(pkg: str) -> set[str]:
    """The distributions a package's environment has: its dependencies and those of its upstream packages, with
    everything they require in turn (what its tests may import)."""
    todo = set(declared(pkg)).union(*(declared(p) for p in ALLOWED[pkg]))
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            requires = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue
        for req in requires:
            if "extra ==" not in req:
                todo.add(re.split(r"[\s;<>=!~\[(]", req, maxsplit=1)[0].lower())
    return seen


def files(pkg: str, tests: bool) -> list[tuple[Path, str]]:
    """(file, its dotted package) of a package's source or tests."""
    base = ROOT / PACKAGES[pkg][0] / PACKAGES[pkg][2] if tests else src(pkg)
    top = base.parent if tests else base
    return [(p, ".".join(p.relative_to(top).parent.parts)) for p in sorted(base.rglob("*.py"))]


def crossings(pkg: str, tests: bool) -> list[str]:
    bad = []
    stdlib = sys.stdlib_module_names
    deps = installed_with(pkg) if tests else declared(pkg)
    workspace = {PACKAGES[p][1] for p in PACKAGES}
    for path, package in files(pkg, tests):
        rel = path.relative_to(ROOT)
        for line, name in imports(path, package):
            top = name.split(".")[0]
            if top in FIRST_PARTY:
                other = owner(name)
                if other is None:
                    if not any(m.startswith(name + ".") for m in MODULES):  # `import mindform` (the namespace) is fine
                        bad.append(f"{rel}:{line}: {name} is not in any package")
                elif other != pkg and other not in ALLOWED[pkg]:
                    bad.append(f"{rel}:{line}: {pkg} may not import {name} ({other})")
            elif top in TEST_PACKAGES:
                other = TEST_PACKAGES[top]
                if not tests:
                    bad.append(f"{rel}:{line}: source imports the tests {name}")
                elif other != pkg and other not in ALLOWED[pkg]:
                    bad.append(f"{rel}:{line}: {pkg}'s tests may not import {name} ({other}'s tests)")
            elif top not in stdlib and top != "__future__" and not (tests and top in DEV):  # third party
                dist = DISTRIBUTION_OF.get(top, top).replace("_", "-").lower()
                if dist not in deps and dist not in workspace:
                    bad.append(f"{rel}:{line}: {top} is not a dependency of {PACKAGES[pkg][1]}")
    return bad


@pytest.mark.parametrize("pkg", list(PACKAGES))
def test_sources_import_only_what_their_package_may(pkg):
    bad = crossings(pkg, tests=False)
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("pkg", list(PACKAGES))
def test_tests_import_only_their_package_and_its_dependencies(pkg):
    bad = crossings(pkg, tests=True)
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("pkg", list(PACKAGES))
def test_declared_workspace_dependencies_are_the_allowed_ones(pkg):
    workspace = {PACKAGES[p][1]: p for p in PACKAGES}
    got = {workspace[d] for d in declared(pkg) if d in workspace}
    assert got == ALLOWED[pkg]


def test_no_module_is_defined_by_two_packages():
    seen: dict[str, str] = {}
    twice = []
    for pkg in PACKAGES:
        for p in src(pkg).rglob("*.py"):
            name = ".".join(p.relative_to(src(pkg)).with_suffix("").parts)
            if name in seen and name != "mindform.__init__":
                twice.append(f"{name}: {seen[name]} and {pkg}")
            seen[name] = pkg
    assert not twice, twice


def test_shared_directories_are_namespace_packages():
    """kit, mind and house each add modules to `mindform` (and to `mindform/env/`): a directory that two packages
    both have must have no `__init__.py` in either, or one package would hide the other's modules."""
    dirs: dict[str, set[str]] = {}
    for pkg in PACKAGES:
        for d in [src(pkg), *(p for p in src(pkg).rglob("*") if p.is_dir() and p.name != "__pycache__")]:
            if d != src(pkg):
                dirs.setdefault(str(d.relative_to(src(pkg))), set()).add(pkg)
    shared = {d: pkgs for d, pkgs in dirs.items() if len(pkgs) > 1}
    assert "mindform" in shared and "mindform/env" in shared
    bad = [f"{p}: {d}/__init__.py" for d, pkgs in shared.items() for p in pkgs if (src(p) / d / "__init__.py").exists()]
    assert not bad, bad
