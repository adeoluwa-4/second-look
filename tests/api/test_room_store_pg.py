"""Postgres room store (#125), offline: a fake connection that interprets exactly the store's
SQL against in-memory tables, with transactions that roll back on error. The store's SQL
is also parsed with pglast and checked against db/migrations. No database.

The same behaviour suite runs against ``MemoryRoomStore`` and ``PgRoomStore``, so the
routes see one behaviour. Live versions: tests/db/test_room_store_live.py.
"""

import contextlib
import copy
import itertools
import json
import re
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from pglast import parse_sql
from pglast.parser import parse_sql_json
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.routes.rooms import MemoryRoomStore, RoomNameTaken
from secondlook_api.store import rooms as R
from secondlook_api.store.pg import StorageUnavailable
from secondlook_shared.config import load_settings

VEC = [0.5] * 384


class FakeCursor:
    def __init__(self, rows: list[tuple]) -> None:
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeConn:
    """rooms / room_references / reference_state in memory; transactions snapshot the
    tables and restore them when the block raises (like a Postgres rollback)."""

    def __init__(self) -> None:
        self.rooms: dict[UUID, str] = {}  # insertion order = created_at order
        self.refs: list[dict] = []
        self.refs_version = 0
        self.tx_ids = itertools.count(1)
        self.tx: int | None = None
        self.log: list[tuple[int | None, str]] = []  # (transaction id, statement name)
        self.fail_on: str | None = None  # statement name that raises a driver error

    @contextlib.contextmanager
    def transaction(self):
        assert self.tx is None, "nested transaction"
        saved = copy.deepcopy((self.rooms, self.refs, self.refs_version))
        self.tx = next(self.tx_ids)
        try:
            yield
        except BaseException:
            self.rooms, self.refs, self.refs_version = saved
            raise
        finally:
            self.tx = None

    def _count(self, room_id: UUID) -> int:
        return sum(1 for r in self.refs if r["room_id"] == room_id)

    def execute(self, sql: str, params: dict) -> FakeCursor:
        name = R.SQL_NAMES[sql]
        self.log.append((self.tx, name))
        if name == self.fail_on:
            raise psycopg.OperationalError("injected")
        p = params
        if name in {
            "name_lock",
            "other_names",
            "insert_room",
            "lock_room",
            "rename_room",
            "delete_room",
            "insert_ref",
            "delete_refs",
            "bump_refs_version",
        }:
            assert self.tx is not None, f"{name} must run inside a transaction"
        if name == "list_rooms":
            return FakeCursor([(i, n, self._count(i)) for i, n in self.rooms.items()])
        if name == "get_room":
            i = p["room_id"]
            return FakeCursor([(i, self.rooms[i], self._count(i))] if i in self.rooms else [])
        if name == "room_ids":
            return FakeCursor([(i,) for i in self.rooms])
        if name == "name_lock":
            assert p["key"] == R.ROOM_NAME_LOCK_KEY
            return FakeCursor([(None,)])
        if name == "other_names":
            return FakeCursor(list(self.rooms.items()))
        if name == "insert_room":
            i = uuid4()
            self.rooms[i] = p["name"]
            return FakeCursor([(i,)])
        if name == "lock_room":
            return FakeCursor([(p["room_id"],)] if p["room_id"] in self.rooms else [])
        if name == "rename_room":
            self.rooms[p["room_id"]] = p["name"]
            return FakeCursor([])
        if name == "count_refs":
            return FakeCursor([(self._count(p["room_id"]),)])
        if name == "delete_room":
            i = p["room_id"]
            self.rooms.pop(i)
            self.refs = [r for r in self.refs if r["room_id"] != i]  # ON DELETE CASCADE
            return FakeCursor([(i,)])
        if name == "insert_ref":
            e = p["embedding"]
            # The migration's CHECK: one dimension, 384 values, no NULL.
            if len(e) != 384 or any(x is None for x in e):
                raise psycopg.errors.CheckViolation("room_references_embedding_check")
            assert all(type(x) is float for x in e), "plain Python floats only"
            self.refs.append(dict(p))
            return FakeCursor([])
        if name == "delete_refs":
            self.refs = [r for r in self.refs if r["room_id"] != p["room_id"]]
            return FakeCursor([])
        if name == "bump_refs_version":
            self.refs_version += 1
            return FakeCursor([(self.refs_version,)])
        if name == "refs_version":
            return FakeCursor([(self.refs_version,)])
        raise AssertionError(name)

    def statements_in(self, tx: int) -> list[str]:
        return [n for t, n in self.log if t == tx]


class FakePg:
    """``store.pg.Pg`` without a database: same error mapping."""

    def __init__(self) -> None:
        self.conn = FakeConn()

    @contextlib.contextmanager
    def connection(self):
        try:
            yield self.conn
        except (OSError, psycopg.Error) as exc:
            raise StorageUnavailable(type(exc).__name__) from None


def pg_store() -> R.PgRoomStore:
    return R.PgRoomStore(FakePg(), embed_model="mock")


@pytest.fixture(params=["memory", "postgres"])
def store(request):
    return MemoryRoomStore() if request.param == "memory" else pg_store()


# ---------------------------------------------------------------- shared behaviour


def test_crud_and_case_insensitive_names(store) -> None:
    kitchen = store.create_room("Kitchen")
    bedroom = store.create_room("Bedroom")
    assert [r.name for r in store.list_rooms()] == ["Kitchen", "Bedroom"]
    assert store.room_ids() == [kitchen.room_id, bedroom.room_id]
    assert store.get_room(kitchen.room_id).reference_count == 0
    with pytest.raises(RoomNameTaken):
        store.create_room("kitchen")
    with pytest.raises(RoomNameTaken):
        store.rename_room(bedroom.room_id, "KITCHEN")
    assert store.rename_room(kitchen.room_id, "kitchen").name == "kitchen"  # own name, new case
    assert store.rename_room(uuid4(), "Hall") is None
    assert store.delete_room(bedroom.room_id) is True
    assert store.delete_room(bedroom.room_id) is False
    assert store.get_room(bedroom.room_id) is None
    assert [r.name for r in store.list_rooms()] == ["kitchen"]


def test_references_bump_refs_version(store) -> None:
    room = store.create_room("Kitchen")
    other = store.create_room("Hall")
    assert store.refs_version == 0
    record, version = store.add_references(room.room_id, [VEC, VEC])
    assert (record.reference_count, version, store.refs_version) == (2, 1, 1)
    record, version = store.add_references(room.room_id, [VEC])
    assert (record.reference_count, version) == (3, 2)
    assert store.get_room(room.room_id).reference_count == 3
    record, version = store.clear_references(room.room_id)
    assert (record.reference_count, version) == (0, 3)
    assert store.add_references(uuid4(), [VEC]) is None
    assert store.clear_references(uuid4()) is None
    assert store.refs_version == 3
    # Deleting a room without vectors leaves the version alone; with vectors it bumps.
    assert store.delete_room(other.room_id)
    assert store.refs_version == 3
    store.add_references(room.room_id, [VEC])
    assert store.delete_room(room.room_id)
    assert store.refs_version == 5


# ---------------------------------------------------------------- Postgres specifics


def test_vectors_and_version_change_in_one_transaction() -> None:
    store = pg_store()
    conn = store.pg.conn
    room = store.create_room("Kitchen")
    conn.log.clear()
    store.add_references(room.room_id, [VEC, VEC])
    (tx,) = {t for t, _ in conn.log}
    assert tx is not None
    assert conn.statements_in(tx) == [
        "lock_room",
        "insert_ref",
        "insert_ref",
        "bump_refs_version",
        "get_room",
    ]
    conn.log.clear()
    store.clear_references(room.room_id)
    (tx,) = {t for t, _ in conn.log}
    assert conn.statements_in(tx) == ["lock_room", "delete_refs", "bump_refs_version", "get_room"]


def test_failed_bump_rolls_back_the_vectors() -> None:
    store = pg_store()
    conn = store.pg.conn
    room = store.create_room("Kitchen")
    conn.fail_on = "bump_refs_version"
    with pytest.raises(StorageUnavailable):
        store.add_references(room.room_id, [VEC])
    conn.fail_on = None
    assert store.get_room(room.room_id).reference_count == 0
    assert store.refs_version == 0


def test_bad_vector_rolls_back_the_whole_batch() -> None:
    store = pg_store()
    room = store.create_room("Kitchen")
    with pytest.raises(StorageUnavailable):
        store.add_references(room.room_id, [VEC, [0.1] * 383])
    assert store.get_room(room.room_id).reference_count == 0
    assert store.refs_version == 0


def test_failed_delete_bump_keeps_room_and_vectors() -> None:
    store = pg_store()
    conn = store.pg.conn
    room = store.create_room("Kitchen")
    store.add_references(room.room_id, [VEC])
    conn.fail_on = "bump_refs_version"
    with pytest.raises(StorageUnavailable):
        store.delete_room(room.room_id)
    conn.fail_on = None
    assert store.get_room(room.room_id).reference_count == 1
    assert store.refs_version == 1


def test_name_check_runs_under_the_lock() -> None:
    store = pg_store()
    conn = store.pg.conn
    store.create_room("Kitchen")
    room = store.create_room("Hall")
    conn.log.clear()
    store.rename_room(room.room_id, "Hallway")
    names = [n for _, n in conn.log]
    assert names.index("name_lock") < names.index("lock_room") < names.index("other_names")
    conn.log.clear()
    with pytest.raises(RoomNameTaken):
        store.create_room("HALLWAY")
    assert [n for _, n in conn.log] == ["name_lock", "other_names"]  # rolled back, no insert


def test_numpy_vectors_are_stored_as_plain_floats() -> None:
    np = pytest.importorskip("numpy")
    store = pg_store()
    room = store.create_room("Kitchen")
    record, _ = store.add_references(room.room_id, [np.full(384, 0.25, dtype=np.float32)])
    assert record.reference_count == 1
    stored = store.pg.conn.refs[0]
    assert stored["model"] == "mock" and stored["embedding"][0] == 0.25


def test_storage_error_is_a_503_through_the_routes() -> None:
    app = create_app(load_settings(demo_token="t"))
    store = pg_store()
    app.state.room_store = store
    store.pg.conn.fail_on = "list_rooms"
    r = TestClient(app).get(f"{API_PREFIX}/rooms", headers={"Authorization": "Bearer t"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "STORAGE_UNAVAILABLE"


def test_routes_on_the_postgres_store() -> None:
    app = create_app(load_settings(demo_token="t"))
    store = pg_store()
    app.state.room_store = store
    client = TestClient(app)
    auth = {"Authorization": "Bearer t"}
    room = client.post(f"{API_PREFIX}/rooms", json={"name": "Kitchen"}, headers=auth).json()
    app.state.vision.embed_images = lambda photos: [VEC for _ in photos]
    jpeg = b"\xff\xd8\xff" + b"0" * 100
    r = client.post(
        f"{API_PREFIX}/rooms/{room['room_id']}/reference-frames",
        files=[
            ("images", ("a.jpg", jpeg, "image/jpeg")),
            ("images", ("b.jpg", jpeg, "image/jpeg")),
        ],
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "room_id": room["room_id"],
        "added": 2,
        "reference_count": 2,
        "refs_version": 1,
    }
    listed = client.get(f"{API_PREFIX}/rooms", headers=auth).json()
    assert listed == [{"room_id": room["room_id"], "name": "Kitchen", "reference_count": 2}]
    assert app.state.refs_version() == 1


def test_app_selects_the_postgres_store_when_database_url_is_set() -> None:
    url = "postgresql://fake:fake@localhost:1/fake"  # never connected: stores open lazily
    app = create_app(load_settings(demo_token="t", database_url=url))
    assert isinstance(app.state.room_store, R.PgRoomStore)
    assert app.state.room_store.pg is app.state.session_store.pg  # one shared connection
    assert app.state.room_store.embed_model == "mock"
    app = create_app(load_settings(demo_token="t", database_url=url, vision_provider="modal"))
    assert app.state.room_store.embed_model == R.DINOV2_MODEL
    assert isinstance(create_app(load_settings(demo_token="t")).state.room_store, MemoryRoomStore)


# ---------------------------------------------------------------- SQL against the migration

ROOT = Path(__file__).resolve().parents[2]
INIT = min((ROOT / "db" / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql"))


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _migration_columns() -> dict[str, set[str]]:
    cols: dict[str, set[str]] = {}
    for stmt in json.loads(parse_sql_json(INIT.read_text(encoding="utf-8")))["stmts"]:
        create = stmt["stmt"].get("CreateStmt")
        if create:
            cols[create["relation"]["relname"]] = {
                e["ColumnDef"]["colname"] for e in create.get("tableElts", []) if "ColumnDef" in e
            }
    return cols


def _parseable(sql: str) -> str:
    return re.sub(r"%\((\w+)\)s", "NULL", sql)


@pytest.mark.parametrize("name", sorted(R.SQL_NAMES.values()))
def test_sql_parses_and_uses_migration_columns(name: str) -> None:
    sql = next(k for k, v in R.SQL_NAMES.items() if v == name)
    parse_sql(_parseable(sql))
    tree = json.loads(parse_sql_json(_parseable(sql)))
    cols = _migration_columns()
    tables = {n["relname"] for n in _walk(tree) if "relname" in n}
    assert tables <= set(cols), tables - set(cols)
    known = set().union(*(cols[t] for t in tables)) if tables else set()
    for node in _walk(tree):
        ref = node.get("ColumnRef")
        if ref:
            parts = [f["String"]["sval"] for f in ref["fields"] if "String" in f]
            if parts:
                assert parts[-1] in known, f"{parts[-1]} not a column of {sorted(tables)}"


def test_sql_is_schema_neutral_and_parameterized() -> None:
    assert len(R.SQL_NAMES) == len(set(R.SQL_NAMES.values()))
    for sql in R.SQL_NAMES:
        assert "public." not in sql and "test." not in sql
        assert "{" not in sql
