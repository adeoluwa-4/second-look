"""Apply the migration to the ``test`` schema of a real database (M1-INT-03 acceptance).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. It drops
and rebuilds the ``test`` schema only; ``public`` is never touched.
"""

import db_migrate
import pytest

pytestmark = pytest.mark.db

EXPECTED = {
    "capture_sessions",
    "conversations",
    "frames",
    "messages",
    "reference_state",
    "room_references",
    "rooms",
    "schema_migrations",
    "searches",
    "sightings",
}


def test_reset_then_apply_twice_on_test_schema() -> None:
    assert db_migrate.run("test", reset=True) == 0
    assert db_migrate.run("test") == 0  # second apply is a clean no-op
    with db_migrate.connect(db_migrate.database_url()) as conn:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'test'"
            )
        }
        assert tables == EXPECTED
        binary = conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'test' AND data_type IN ('bytea', 'oid')"
        ).fetchall()
        assert binary == []
        (versions,) = conn.execute("SELECT count(*) FROM test.schema_migrations").fetchone()
        assert versions == len(db_migrate.migration_files())
