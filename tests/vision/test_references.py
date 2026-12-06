import sys
import types
from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import UUID

import pytest
from secondlook_vision.references import PostgresReferenceSource
from secondlook_vision.worker import VisionPipeline

DSN = "postgresql://worker:secret@db.example/postgres"
KITCHEN = UUID("00000000-0000-4000-8000-0000000000a1")
BEDROOM = UUID("00000000-0000-4000-8000-0000000000a2")


class FakeCursor:
    def __init__(self, results, error=None):
        self.results = dict(results)
        self.error = error
        self.executed: list[str] = []
        self._rows: list = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql):
        self.executed.append(sql)
        if self.error is not None:
            raise self.error
        key = "version" if "reference_state" in sql else "references"
        self._rows = self.results[key]

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.read_only = False
        self.isolation_level = None
        self.closed = False
        self.transactions = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False

    def transaction(self):
        self.transactions += 1
        return nullcontext()

    def cursor(self):
        return self._cursor


@pytest.fixture
def database(monkeypatch):
    """A stand-in ``psycopg`` module; tests set ``results`` or ``error`` before the call."""
    state = types.SimpleNamespace(results={}, error=None, connects=[], connections=[])

    def connect(dsn, **kwargs):
        state.connects.append((dsn, kwargs))
        conn = FakeConnection(FakeCursor(state.results, state.error))
        state.connections.append(conn)
        return conn

    fake = types.ModuleType("psycopg")
    fake.connect = connect
    fake.IsolationLevel = types.SimpleNamespace(REPEATABLE_READ="repeatable read")
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    return state


def test_reads_version_and_groups_vectors_by_room(database):
    database.results = {
        "version": [(7,)],
        "references": [
            (BEDROOM, [0.0, 1.0]),
            (KITCHEN, [1.0, 0.0]),
            (KITCHEN, [0.5, 0.5]),
        ],
    }

    version, references = PostgresReferenceSource(DSN)()

    assert version == 7
    assert references == {BEDROOM: [[0.0, 1.0]], KITCHEN: [[1.0, 0.0], [0.5, 0.5]]}
    assert all(
        isinstance(v, float) for vectors in references.values() for vec in vectors for v in vec
    )


def test_one_read_only_transaction_on_a_short_lived_connection(database):
    database.results = {"version": [(1,)], "references": []}
    source = PostgresReferenceSource(DSN)

    source()
    source()

    assert database.connects == [(DSN, {"connect_timeout": 5})] * 2
    for conn in database.connections:
        assert conn.read_only is True
        assert conn.isolation_level == "repeatable read"
        assert conn.transactions == 1
        assert conn.closed
        assert conn._cursor.executed == [
            "SELECT refs_version FROM reference_state WHERE singleton",
            "SELECT room_id, embedding FROM room_references ORDER BY room_id, created_at",
        ]


def test_empty_tables_give_version_zero_and_no_rooms(database):
    database.results = {"version": [], "references": []}

    assert PostgresReferenceSource(DSN)() == (0, {})


def test_dsn_is_not_shown():
    assert "secret" not in repr(PostgresReferenceSource(DSN))


def test_database_error_is_raised_and_fails_the_frame(database):
    class OperationalError(Exception):
        pass

    database.error = OperationalError("connection refused")
    source = PostgresReferenceSource(DSN)
    with pytest.raises(OperationalError):
        source()

    class Embedder:
        def embed_images(self, images):
            return [[1.0, 0.0] for _ in images]

    class Client:
        def complete_json(self, image, prompt, schema):
            return '{"sightings":[]}'

    result = VisionPipeline(Embedder(), Client(), source).analyze_frame(
        b"frame",
        UUID("00000000-0000-4000-8000-0000000000c1"),
        UUID("00000000-0000-4000-8000-0000000000b1"),
        datetime(2026, 12, 6, tzinfo=UTC),
        3,
    )
    assert result.status == "failed"
    assert result.error == "room references unavailable"
    assert result.sightings == []
