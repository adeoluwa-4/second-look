"""Smoke test: every package installs and imports (M0-INT-01)."""

import importlib

import pytest


@pytest.mark.parametrize(
    "package",
    ["secondlook_shared", "secondlook_vision", "secondlook_text", "secondlook_api"],
)
def test_package_imports(package: str) -> None:
    assert importlib.import_module(package) is not None
