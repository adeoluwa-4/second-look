"""Read-only room reference source for the vision worker (#58).

``PostgresReferenceSource`` is the ``reference_source`` that ``VisionPipeline`` calls when a
frame asks for a newer ``refs_version``. Tables are from db/migrations/0001_init.sql; the
backend stays the only writer. The DSN and the vectors are never logged.
"""

from uuid import UUID

CONNECT_TIMEOUT_S = 5

_VERSION_SQL = "SELECT refs_version FROM reference_state WHERE singleton"
_REFERENCES_SQL = "SELECT room_id, embedding FROM room_references ORDER BY room_id, created_at"


class PostgresReferenceSource:
    """Return ``(refs_version, {room_id: [vector, ...]})`` from one read-only transaction.

    Opens a short-lived connection per call, which happens only when ``refs_version`` goes up.
    Database errors propagate, so the pipeline fails that frame with "room references
    unavailable".
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def __repr__(self) -> str:
        return f"{type(self).__name__}(dsn=<hidden>)"

    def _connect(self):
        import psycopg

        conn = psycopg.connect(self._dsn, connect_timeout=CONNECT_TIMEOUT_S)
        # Both reads see one snapshot, so the version matches the vectors read with it.
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        return conn

    def __call__(self) -> tuple[int, dict[UUID, list[list[float]]]]:
        if not self._dsn:
            raise RuntimeError("VISION_DB_URL is not set")
        with self._connect() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(_VERSION_SQL)
            row = cur.fetchone()
            version = int(row[0]) if row else 0
            cur.execute(_REFERENCES_SQL)
            references: dict[UUID, list[list[float]]] = {}
            for room_id, embedding in cur.fetchall():
                references.setdefault(room_id, []).append([float(v) for v in embedding])
        return version, references
