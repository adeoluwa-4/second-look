"""Shared helpers for the migration tests (M1-INT-03). Offline unless marked ``db``."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"

# scripts/ is not a package; make db_migrate and reset importable like `python scripts/x.py`.
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def pytest_collection_modifyitems(config, items):
    # Opt-in by the process environment only: a developer's .env alone never makes
    # pytest connect to (and reset) a database.
    if os.environ.get("DATABASE_URL"):
        return
    skip = pytest.mark.skip(reason="needs DATABASE_URL in the environment (test schema)")
    for item in items:
        if item.get_closest_marker("db") is not None:
            item.add_marker(skip)
