"""Postgres room store against a real database (#125).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Resets and
uses the ``test`` schema only. The offline versions are in tests/api/test_room_store_pg.py.
"""

import threading
from uuid import uuid4

import db_migrate
import pytest
from pydantic import SecretStr
from secondlook_api.routes.rooms import RoomNameTaken
from secondlook_api.store.pg import Pg, StorageUnavailable
from secondlook_api.store.rooms import PgRoomStore

pytestmark = pytest.mark.db

VEC = [0.25] * 384


def _pg() -> Pg:
    return Pg(SecretStr(db_migrate.database_url()), schema="test")


@pytest.fixture
def store():
    assert db_migrate.run("test", reset=True) == 0
    pg = _pg()
    yield PgRoomStore(pg, embed_model="live-test")
    pg.close()


def _rows(store, sql, params=None):
    with store.pg.connection() as c:
        return c.execute(sql, params or {}).fetchall()


def test_references_and_refs_version_are_written_together(store) -> None:
    room = store.create_room("Kitchen")
    record, version = store.add_references(room.room_id, [VEC, VEC])
    assert (record.reference_count, version, store.refs_version) == (2, 1, 1)
    rows = _rows(store, "SELECT cardinality(embedding), model FROM room_references")
    assert rows == [(384, "live-test"), (384, "live-test")]
    assert _rows(store, "SELECT refs_version FROM reference_state") == [(1,)]

    record, version = store.clear_references(room.room_id)
    assert (record.reference_count, version) == (0, 2)
    assert _rows(store, "SELECT count(*) FROM room_references") == [(0,)]


def test_a_rejected_vector_rolls_back_the_batch_and_the_version(store) -> None:
    room = store.create_room("Kitchen")
    with pytest.raises(StorageUnavailable):
        store.add_references(room.room_id, [VEC, [0.1] * 383])  # violates the CHECK
    assert _rows(store, "SELECT count(*) FROM room_references") == [(0,)]
    assert store.refs_version == 0
    # The connection is usable again afterwards.
    assert store.add_references(room.room_id, [VEC])[1] == 1


def test_delete_room_cascades_nulls_sightings_and_bumps(store) -> None:
    room = store.create_room("Living room")
    store.add_references(room.room_id, [VEC])
    with store.pg.connection() as c:
        session = c.execute(
            "INSERT INTO capture_sessions (started_at) VALUES (now()) RETURNING session_id"
        ).fetchone()[0]
        frame = c.execute(
            "INSERT INTO frames (frame_id, session_id, captured_at, status, is_anchor)"
            " VALUES (%s, %s, now(), 'completed', false) RETURNING frame_id",
            (uuid4(), session),
        ).fetchone()[0]
        c.execute(
            "INSERT INTO sightings (session_id, frame_id, last_frame_id, item, location,"
            " location_norm, room_id, first_seen_at, last_seen_at)"
            " VALUES (%s, %s, %s, 'keys', 'on the couch', 'on the couch', %s, now(), now())",
            (session, frame, frame, room.room_id),
        )
    assert store.delete_room(room.room_id)
    assert store.refs_version == 2
    assert _rows(store, "SELECT count(*) FROM room_references") == [(0,)]
    assert _rows(store, "SELECT room_id FROM sightings") == [(None,)]


def test_names_are_unique_ignoring_case_across_connections(store) -> None:
    store.create_room("Kitchen")
    with pytest.raises(RoomNameTaken):
        store.create_room("KITCHEN")

    # Two connections create the same new name at once: exactly one wins.
    stores = [PgRoomStore(_pg(), embed_model="live-test") for _ in range(2)]
    results: list[str] = []
    barrier = threading.Barrier(2)

    def create(s: PgRoomStore) -> None:
        barrier.wait()
        try:
            s.create_room("Hallway")
            results.append("created")
        except RoomNameTaken:
            results.append("taken")

    threads = [threading.Thread(target=create, args=(s,)) for s in stores]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    for s in stores:
        s.pg.close()
    assert sorted(results) == ["created", "taken"]
    assert [r.name for r in store.list_rooms()] == ["Kitchen", "Hallway"]


def test_unknown_room(store) -> None:
    assert store.get_room(uuid4()) is None
    assert store.add_references(uuid4(), [VEC]) is None
    assert store.clear_references(uuid4()) is None
    assert store.rename_room(uuid4(), "Hall") is None
    assert store.delete_room(uuid4()) is False
    assert store.refs_version == 0
