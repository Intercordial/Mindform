"""SPLIT-1 acceptance: the repository as four packages with enforced boundaries (docs/design/SPLIT.md §7).

    uv run python scripts/accept_split1.py               # everything below (offline, free; ~10 min)
    uv run python scripts/accept_split1.py --quick       # checks 1-3 and 5 only (no earlier acceptances)

Logs go to runs/accept_split1/<stamp>/ (one file per subprocess).

Checks:
  1. the workspace checks: tests/test_boundaries.py (who may import whom, lazy imports included; declared
     dependencies; mindform a namespace package) and tests/test_spec_coverage.py (every statement covered, each
     package's own or on its covered-downstream list, which may only shrink)
  2. each package alone: its tests in an environment with nothing but the package and its dependencies
     (`uv run --isolated --package <dist>`): kit, mind, xirang, house
  3. the whole suite (`uv run pytest`) and ruff (check and format) on the packages, tests and scripts
  4. the earlier acceptances with the fake backend: m0..m8, m11, r1, r2, xr (xr without the browser run)
  5. web: `npm test` and `npm run build` (it reads world/plots and the standard vocabulary at their new places);
     skipped with a note when web/node_modules is missing
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PACKAGES = [  # distribution, its tests
    ("mindform-kit", "packages/kit/kit_tests"),
    ("mindform-mind", "packages/mind/mind_tests"),
    ("xirang", "packages/xirang/xirang_tests"),
    ("mindform-house", "apps/house/house_tests"),
]
LINT = ["packages", "apps", "tests", "scripts", "conftest.py"]
EARLIER = ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m11", "r1", "r2", "xr"]


class Acceptance:
    def __init__(self, quick: bool) -> None:
        self.quick = quick
        self.runs = REPO / "runs" / "accept_split1" / time.strftime("%Y%m%d-%H%M%S")
        self.runs.mkdir(parents=True, exist_ok=True)
        self.results: list[tuple[str, bool | None, str]] = []

    def run(self, log: str, cmd: list[str], cwd: Path = REPO, timeout: float = 1800) -> tuple[int, str]:
        """Run a subprocess, log its output; returns (exit code, the last line of its output)."""
        try:
            p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
            code, out = p.returncode, p.stdout + p.stderr
        except subprocess.TimeoutExpired as e:
            code, out = -1, f"timed out after {timeout:.0f} s\n{e.stdout or ''}{e.stderr or ''}"
        (self.runs / f"{log}.log").write_text(" ".join(cmd) + "\n\n" + out, encoding="utf-8")
        lines = [line for line in out.strip().splitlines() if line.strip()]
        return code, lines[-1].strip() if lines else ""

    def check(self, name: str, ok: bool | None, detail: str) -> None:
        self.results.append((name, ok, detail))
        mark = "PASS" if ok else "SKIP" if ok is None else "FAIL"
        print(f"[{mark}] {name}: {detail}", flush=True)

    def workspace(self) -> None:
        code, tail = self.run("1-workspace", ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "tests"])
        self.check("1 boundaries and spec coverage", code == 0, tail)

    def alone(self) -> None:
        for dist, tests in PACKAGES:
            cmd = ["uv", "run", "-q", "--isolated", "--package", dist, "--with", "pytest", "--with", "pytest-asyncio",
                   "pytest", "-q", "-p", "no:cacheprovider", tests]  # fmt: skip
            code, tail = self.run(f"2-{dist}", cmd)
            self.check(f"2 {dist} alone", code == 0, tail)

    def whole(self) -> None:
        code, tail = self.run("3-pytest", ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider"])
        lint, _ = self.run("3-ruff-check", ["uv", "run", "ruff", "check", *LINT])
        fmt, _ = self.run("3-ruff-format", ["uv", "run", "ruff", "format", "--check", *LINT])
        self.check("3 the whole suite and ruff", code == 0 and lint == 0 and fmt == 0,
                   f"pytest: {tail}; ruff check exit {lint}, format exit {fmt}")  # fmt: skip

    def earlier(self) -> None:
        for name in EARLIER:
            cmd = ["uv", "run", "python", f"scripts/accept_{name}.py"] + (["--no-browser"] if name == "xr" else [])
            code, tail = self.run(f"4-accept_{name}", cmd)
            self.check(f"4 accept_{name} (fake)", code == 0, tail)

    def web(self) -> None:
        web = REPO / "web"
        if not (web / "node_modules").exists() or shutil.which("npm") is None:
            self.check("5 web", None, "web/node_modules or npm missing (cd web && npm install)")
            return
        test, test_tail = self.run("5-npm-test", ["npm", "test"], cwd=web)
        build, build_tail = self.run("5-npm-build", ["npm", "run", "build"], cwd=web)
        self.check(
            "5 web: npm test, npm run build", test == 0 and build == 0, f"test: {test_tail}; build: {build_tail}"
        )

    def main(self) -> int:
        self.workspace()
        self.alone()
        self.whole()
        if not self.quick:
            self.earlier()
        self.web()
        failed = [n for n, ok, _ in self.results if ok is False]
        print(f"\n{'ALL PASS' if not failed else 'FAILED: ' + ', '.join(failed)}  (logs: {self.runs})")
        return 1 if failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--quick", action="store_true", help="skip the earlier acceptances")
    sys.exit(Acceptance(ap.parse_args().quick).main())
