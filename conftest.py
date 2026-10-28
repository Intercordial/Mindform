"""Hooks for every test of the workspace (the packages' own fixtures are in their conftest.py)."""

from __future__ import annotations

import os

import pytest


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
