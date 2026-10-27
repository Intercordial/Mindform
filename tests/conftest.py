from __future__ import annotations

import os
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
        "markers",
        "browser: drives the built web page in headless Chromium (opt-in: MINDFORM_BROWSER=1 or -m browser; "
        "skipped without node, build or browser)",
    )


def pytest_collection_modifyitems(config, items):
    """The browser test is slow (minutes) and needs node and Chromium: it runs only when asked for, with
    MINDFORM_BROWSER=1 or a -m expression that names the marker (`-m browser`; `-m "not browser"` deselects it)."""
    if os.environ.get("MINDFORM_BROWSER") == "1" or "browser" in (config.option.markexpr or ""):
        return
    skip = pytest.mark.skip(reason="browser test: opt in with MINDFORM_BROWSER=1 or -m browser")
    for item in items:
        if item.get_closest_marker("browser") is not None:
            item.add_marker(skip)


def stub_actions(req) -> list[str]:
    """The qualified actions a request offers: the meta codec's stubs segment (the tool array is only `call`)."""
    from mindform.llm.fake import offered

    return sorted(w.replace("__", ".", 1) for w in offered(req))


def stub_envs(req) -> set[str]:
    return {q.partition(".")[0] for q in stub_actions(req)}
