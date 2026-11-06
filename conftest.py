"""Hooks for every test of the workspace (the packages' own fixtures are in their conftest.py)."""

from __future__ import annotations


def pytest_configure(config):
    config.addinivalue_line("markers", "spec(id): the test covers the normative spec statement `id` (see spec/)")
