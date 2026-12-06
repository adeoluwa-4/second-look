"""Postgres ``RoomStore`` (M2-INT-01 follow-up, #125; MASTER_SPEC §5.3 A, §7.4).

Same behaviour as ``routes.rooms.MemoryRoomStore``, so the routes don't change:

- Rooms CRUD on ``rooms``. A name that matches another room ignoring case raises
  ``RoomNameTaken``. The check and the write run in one transaction under a
  transaction-level advisory lock, so two requests (or two backend containers) can't
  both pass the check. Names compare with ``str.casefold`` as in the memory store.
- ``add_references`` inserts one ``room_references`` row per vector (384 floats,
  ``model``) and bumps ``reference_state.refs_version`` **in the same transaction**, as
  does ``clear_references``. A worker reading the references in one snapshot therefore
  sees the vectors and the version that go together (Ali on the refresh race, #58/#119).
- ``delete_room`` deletes the room; ``ON DELETE CASCADE`` removes its vectors and
  ``ON DELETE SET NULL`` nulls its sightings. If it had vectors, ``refs_version`` is
  bumped in the same transaction (the matcher must drop them), as in the memory store.

Room listing returns counts (``RoomRecord.stored_count``), never the vectors.

The connection is ``store.pg.Pg`` (shared with the capture stores; #106 merges it with
``store.db.Database``). Driver and network errors become ``StorageUnavailable`` (503).
SQL is schema-neutral (the connection's ``search_path`` picks ``public`` or ``test``)
and parameterized.
"""

from uuid import UUID

from ..routes.rooms import RoomNameTaken, RoomRecord, _same_name
from .pg import Pg

# room_references.model for real embeddings: the Vision embedder's model
# (vision/secondlook_vision/rooms.py, not imported here: it loads torch).
DINOV2_MODEL = "facebook/dinov2-small"

# One fixed key for pg_advisory_xact_lock: serializes room name checks across
# connections and containers. Released at commit or rollback.
ROOM_NAME_LOCK_KEY = 0x5EC0_100C  # "second look" rooms

LIST_ROOMS_SQL = """
SELECT r.room_id, r.name, count(rr.ref_id)
FROM rooms r LEFT JOIN room_references rr ON rr.room_id = r.room_id
GROUP BY r.room_id, r.name, r.created_at
ORDER BY r.created_at, r.room_id
"""
GET_ROOM_SQL = """
SELECT r.room_id, r.name, count(rr.ref_id)
FROM rooms r LEFT JOIN room_references rr ON rr.room_id = r.room_id
WHERE r.room_id = %(room_id)s
GROUP BY r.room_id, r.name
"""
ROOM_IDS_SQL = "SELECT room_id FROM rooms ORDER BY created_at, room_id"
NAME_LOCK_SQL = "SELECT pg_advisory_xact_lock(%(key)s)"
OTHER_NAMES_SQL = "SELECT room_id, name FROM rooms"
INSERT_ROOM_SQL = "INSERT INTO rooms (name) VALUES (%(name)s) RETURNING room_id"
LOCK_ROOM_SQL = "SELECT room_id FROM rooms WHERE room_id = %(room_id)s FOR UPDATE"
RENAME_ROOM_SQL = """
UPDATE rooms SET name = %(name)s, updated_at = now() WHERE room_id = %(room_id)s
"""
COUNT_REFS_SQL = "SELECT count(*) FROM room_references WHERE room_id = %(room_id)s"
DELETE_ROOM_SQL = "DELETE FROM rooms WHERE room_id = %(room_id)s RETURNING room_id"
INSERT_REF_SQL = """
INSERT INTO room_references (room_id, embedding, model)
VALUES (%(room_id)s, %(embedding)s, %(model)s)
"""
DELETE_REFS_SQL = "DELETE FROM room_references WHERE room_id = %(room_id)s"
BUMP_REFS_VERSION_SQL = """
INSERT INTO reference_state (singleton, refs_version) VALUES (true, 1)
ON CONFLICT (singleton) DO UPDATE
SET refs_version = reference_state.refs_version + 1, updated_at = now()
RETURNING refs_version
"""
REFS_VERSION_SQL = "SELECT refs_version FROM reference_state WHERE singleton"

SQL_NAMES: dict[str, str] = {
    LIST_ROOMS_SQL: "list_rooms",
    GET_ROOM_SQL: "get_room",
    ROOM_IDS_SQL: "room_ids",
    NAME_LOCK_SQL: "name_lock",
    OTHER_NAMES_SQL: "other_names",
    INSERT_ROOM_SQL: "insert_room",
    LOCK_ROOM_SQL: "lock_room",
    RENAME_ROOM_SQL: "rename_room",
    COUNT_REFS_SQL: "count_refs",
    DELETE_ROOM_SQL: "delete_room",
    INSERT_REF_SQL: "insert_ref",
    DELETE_REFS_SQL: "delete_refs",
    BUMP_REFS_VERSION_SQL: "bump_refs_version",
    REFS_VERSION_SQL: "refs_version",
}


def _record(row) -> RoomRecord:
    return RoomRecord(room_id=row[0], name=row[1], stored_count=int(row[2]))


class PgRoomStore:
    """``RoomStore`` on Postgres. ``embed_model`` is written to ``room_references.model``
    (``"mock"`` with the mock vision provider)."""

    def __init__(self, pg: Pg, embed_model: str) -> None:
        self.pg = pg
        self.embed_model = embed_model

    @property
    def refs_version(self) -> int:
        with self.pg.connection() as c:
            row = c.execute(REFS_VERSION_SQL, {}).fetchone()
        return int(row[0]) if row else 0

    def list_rooms(self) -> list[RoomRecord]:
        with self.pg.connection() as c:
            return [_record(r) for r in c.execute(LIST_ROOMS_SQL, {}).fetchall()]

    def get_room(self, room_id: UUID) -> RoomRecord | None:
        with self.pg.connection() as c:
            row = c.execute(GET_ROOM_SQL, {"room_id": room_id}).fetchone()
        return _record(row) if row else None

    def room_ids(self) -> list[UUID]:
        with self.pg.connection() as c:
            return [r[0] for r in c.execute(ROOM_IDS_SQL, {}).fetchall()]

    @staticmethod
    def _check_free(c, name: str, room_id: UUID | None = None) -> None:
        """Inside a transaction holding the name lock: compare with every other room."""
        for other_id, other_name in c.execute(OTHER_NAMES_SQL, {}).fetchall():
            if other_id != room_id and _same_name(other_name, name):
                raise RoomNameTaken(name)

    def create_room(self, name: str) -> RoomRecord:
        with self.pg.connection() as c, c.transaction():
            c.execute(NAME_LOCK_SQL, {"key": ROOM_NAME_LOCK_KEY})
            self._check_free(c, name)
            room_id = c.execute(INSERT_ROOM_SQL, {"name": name}).fetchone()[0]
        return RoomRecord(room_id=room_id, name=name, stored_count=0)

    def rename_room(self, room_id: UUID, name: str) -> RoomRecord | None:
        with self.pg.connection() as c, c.transaction():
            c.execute(NAME_LOCK_SQL, {"key": ROOM_NAME_LOCK_KEY})  # name lock, then row lock
            if c.execute(LOCK_ROOM_SQL, {"room_id": room_id}).fetchone() is None:
                return None
            self._check_free(c, name, room_id)
            c.execute(RENAME_ROOM_SQL, {"room_id": room_id, "name": name})
            count = c.execute(COUNT_REFS_SQL, {"room_id": room_id}).fetchone()[0]
        return RoomRecord(room_id=room_id, name=name, stored_count=int(count))

    def delete_room(self, room_id: UUID) -> bool:
        with self.pg.connection() as c, c.transaction():
            if c.execute(LOCK_ROOM_SQL, {"room_id": room_id}).fetchone() is None:
                return False
            had_refs = c.execute(COUNT_REFS_SQL, {"room_id": room_id}).fetchone()[0] > 0
            c.execute(DELETE_ROOM_SQL, {"room_id": room_id})
            if had_refs:  # the matcher must drop this room's vectors
                c.execute(BUMP_REFS_VERSION_SQL, {})
        return True

    def add_references(
        self, room_id: UUID, vectors: list[list[float]]
    ) -> tuple[RoomRecord, int] | None:
        with self.pg.connection() as c, c.transaction():
            if c.execute(LOCK_ROOM_SQL, {"room_id": room_id}).fetchone() is None:
                return None  # deleted while embedding
            for vector in vectors:
                c.execute(
                    INSERT_REF_SQL,
                    {
                        "room_id": room_id,
                        "embedding": [float(x) for x in vector],  # plain floats, not numpy
                        "model": self.embed_model,
                    },
                )
            version = c.execute(BUMP_REFS_VERSION_SQL, {}).fetchone()[0]
            row = c.execute(GET_ROOM_SQL, {"room_id": room_id}).fetchone()
        return _record(row), int(version)

    def clear_references(self, room_id: UUID) -> tuple[RoomRecord, int] | None:
        with self.pg.connection() as c, c.transaction():
            if c.execute(LOCK_ROOM_SQL, {"room_id": room_id}).fetchone() is None:
                return None
            c.execute(DELETE_REFS_SQL, {"room_id": room_id})
            version = c.execute(BUMP_REFS_VERSION_SQL, {}).fetchone()[0]
            row = c.execute(GET_ROOM_SQL, {"room_id": room_id}).fetchone()
        return _record(row), int(version)
