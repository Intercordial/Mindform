from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import mindform.organizer as organizer_mod
from mindform.budget import Ledger
from mindform.journal import Journal
from mindform.ontology import MindHome, birth

TESTDATA = Path(__file__).resolve().parents[1] / "testdata"
REAL_ASSETS = Path(__file__).resolve().parents[1] / "src" / "mindform" / "assets"


TEST_CONSTITUTION = "# Test constitution\n\nYou act only through tools. Plain text is private.\n"


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    """Never touch the real var/ or runs/ from tests; use a fixed test constitution."""
    monkeypatch.setenv("MINDFORM_HOME", str(tmp_path / "var"))
    monkeypatch.setenv("MINDFORM_RUNS", str(tmp_path / "runs"))
    assets = tmp_path / "assets"
    shutil.copytree(REAL_ASSETS, assets, dirs_exist_ok=True)
    (assets / "constitution.md").write_text(TEST_CONSTITUTION, encoding="utf-8")
    monkeypatch.setattr(organizer_mod, "assets_dir", lambda: assets)
    yield


@pytest.fixture
def home(tmp_path) -> MindHome:
    return birth("testmind", owner="Tester", root=tmp_path / "var" / "minds", prefab_root=TESTDATA / "prefab")


@pytest.fixture
def journal(tmp_path) -> Journal:
    return Journal("testmind", root=tmp_path / "runs")


@pytest.fixture
def ledger(tmp_path) -> Ledger:
    return Ledger(tmp_path / "var" / "ledger.jsonl", cap_usd=1.0)


def pytest_configure(config):
    config.addinivalue_line("markers", "spec(id): the test covers the normative spec statement `id` (see spec/)")
    config.addinivalue_line(
        "markers", "browser: drives the built web page in headless Chromium (skipped without node, build or browser)"
    )
