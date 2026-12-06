"""Postgres ``SessionStore`` (M2-INT-04): ``capture_sessions`` and ``frames`` rows.

Same interface as ``sessions.MemorySessionStore``; the routes do not change. The
claim is ``INSERT ... ON CONFLICT DO NOTHING`` (§7.6.1). SQL is schema-neutral
(the connection's ``search_path`` picks ``public`` or ``test``) and parameterized.
"""

from datetime import datetime
from uuid import UUID

from secondlook_shared.contracts import FrameStatus

from ..sessions import FrameRecord, SessionRecord
from .pg import Pg

CREATE_SESSION_SQL = """
INSERT INTO capture_sessions (started_at) VALUES (%(now)s)
RETURNING session_id, started_at, ended_at
"""
GET_SESSION_SQL = """
SELECT session_id, started_at, ended_at FROM capture_sessions WHERE session_id = %(session_id)s
"""
CLOSE_SESSION_SQL = """
UPDATE capture_sessions SET ended_at = greatest(%(now)s, started_at)
WHERE session_id = %(session_id)s AND ended_at IS NULL
"""
CLAIM_FRAME_SQL = """
INSERT INTO frames (frame_id, session_id, captured_at, captured_at_flagged, status, is_anchor)
VALUES (%(frame_id)s, %(session_id)s, %(captured_at)s, %(flagged)s,
        %(status)s::frame_status, %(is_anchor)s)
ON CONFLICT (frame_id) DO NOTHING
RETURNING frame_id
"""
# Never moves a frame back to 'queued' (#147): intake writes 'queued' after admitting the
# frame, off the event loop, so the worker may already have marked it running or done.
SET_FRAME_STATUS_SQL = """
UPDATE frames
SET status = CASE WHEN %(status)s::frame_status = 'queued' THEN status
                  ELSE %(status)s::frame_status END,
    is_anchor = coalesce(%(is_anchor)s, is_anchor),
    updated_at = now()
WHERE frame_id = %(frame_id)s
"""
GET_FRAME_SQL = """
SELECT frame_id, session_id, captured_at, status::text, captured_at_flagged, is_anchor, received_at
FROM frames WHERE frame_id = %(frame_id)s
"""
COUNTS_SQL = """
SELECT count(*),
       count(*) FILTER (WHERE status = 'completed'),
       count(*) FILTER (WHERE status IN ('queued', 'running'))
FROM frames WHERE session_id = %(session_id)s
"""


def _session(row) -> SessionRecord:
    return SessionRecord(session_id=row[0], started_at=row[1], ended_at=row[2])


class PgSessionStore:
    def __init__(self, pg: Pg) -> None:
        self.pg = pg

    def create_session(self, now: datetime) -> SessionRecord:
        with self.pg.connection() as c:
            return _session(c.execute(CREATE_SESSION_SQL, {"now": now}).fetchone())

    def get_session(self, session_id: UUID) -> SessionRecord | None:
        with self.pg.connection() as c:
            row = c.execute(GET_SESSION_SQL, {"session_id": session_id}).fetchone()
        return _session(row) if row else None

    def close_session(self, session_id: UUID, now: datetime) -> SessionRecord:
        with self.pg.connection() as c:
            c.execute(CLOSE_SESSION_SQL, {"session_id": session_id, "now": now})
            return _session(c.execute(GET_SESSION_SQL, {"session_id": session_id}).fetchone())

    def claim_frame(self, frame: FrameRecord) -> bool:
        params = {
            "frame_id": frame.frame_id,
            "session_id": frame.session_id,
            "captured_at": frame.captured_at,
            "flagged": frame.captured_at_flagged,
            "status": frame.status,
            "is_anchor": frame.is_anchor,
        }
        with self.pg.connection() as c:
            return c.execute(CLAIM_FRAME_SQL, params).fetchone() is not None

    def set_frame_status(
        self, frame_id: UUID, status: FrameStatus, *, is_anchor: bool | None = None
    ) -> None:
        with self.pg.connection() as c:
            c.execute(
                SET_FRAME_STATUS_SQL,
                {"frame_id": frame_id, "status": status, "is_anchor": is_anchor},
            )

    def get_frame(self, frame_id: UUID) -> FrameRecord | None:
        with self.pg.connection() as c:
            row = c.execute(GET_FRAME_SQL, {"frame_id": frame_id}).fetchone()
        if row is None:
            return None
        return FrameRecord(
            frame_id=row[0],
            session_id=row[1],
            captured_at=row[2],
            status=row[3],
            captured_at_flagged=row[4],
            is_anchor=row[5],
            received_at=row[6],
        )

    def counts(self, session_id: UUID) -> dict[str, int]:
        with self.pg.connection() as c:
            received, analyzed, pending = c.execute(
                COUNTS_SQL, {"session_id": session_id}
            ).fetchone()
        return {
            "frames_received": received,
            "frames_analyzed": analyzed,
            "frames_pending": pending,
        }
