"""Seed and clear the ``test`` schema of a real database (M2-INT-08 acceptance).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Only the
``test`` schema is used.
"""

from datetime import UTC, datetime

import db_migrate
import pytest
import seed

pytestmark = pytest.mark.db


def _counts(conn) -> dict[str, int]:
    out = {}
    for table in ("rooms", "capture_sessions", "frames", "sightings"):
        (out[table],) = conn.execute(f"SELECT count(*) FROM test.{table}").fetchone()
    return out


def test_seed_twice_then_clear_session_data() -> None:
    assert db_migrate.run("test", reset=True) == 0
    plan = seed.build_plan(datetime.now(UTC))
    expected = {
        "rooms": len(plan.rooms),
        "capture_sessions": 1,
        "frames": len(plan.frames),
        "sightings": len(plan.sightings),
    }
    assert seed.run_seed("test") == 0
    assert seed.run_seed("test") == 0  # re-run replaces, never duplicates
    with db_migrate.connect(db_migrate.database_url()) as conn:
        assert _counts(conn) == expected
    assert seed.run_clear("test") == 0
    with db_migrate.connect(db_migrate.database_url()) as conn:
        assert _counts(conn) == {**expected, "capture_sessions": 0, "frames": 0, "sightings": 0}
