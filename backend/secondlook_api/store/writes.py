"""Write path for analyzed frames (M2-INT-04, MASTER_SPEC §5.3 B, §7.6).

``record_analysis`` commits a frame's sightings (strict merge, store/merge.py) and its
``completed`` status in **one transaction** (§7.6.2). It writes only while the frame
is still ``queued`` or ``running``: a retry or a duplicate completion of a frame that
already reached a terminal status writes nothing (§12.2 case 3). ``record_failure``
marks ``failed`` with a reason only, never image data; a failed analysis never becomes
an empty result (§12.2 case 9).

A room deleted while its frame was being analyzed (Yosief on #129) does not lose the
frame: a sighting that names a room that no longer exists is kept with ``room_id`` null
and ``room_tentative`` false (:func:`clear_missing_rooms`), as if the room's own delete had
nulled it. In Postgres the named rooms are read ``FOR KEY SHARE`` inside the write
transaction, so a concurrent delete waits for the commit and then nulls the new rows
through ``ON DELETE SET NULL``.

``PgWriteStore`` uses the ``frames`` and ``sightings`` tables; ``MemoryWriteStore``
applies the same rule to ``MemorySessionStore`` frames, for tests and runs without a
database.
"""

import threading
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from secondlook_shared.contracts import FrameAnalysis, FrameStatus, VisionSighting

from ..sessions import MemorySessionStore
from .merge import ExistingSighting, Insert, Merge, plan_writes
from .pg import Pg

WRITABLE: frozenset[str] = frozenset({"queued", "running"})


def clear_missing_rooms(
    sightings: Iterable[VisionSighting], live_room_ids: Collection[UUID]
) -> list[VisionSighting]:
    """Sightings with any room that no longer exists set to unknown (room deleted)."""
    return [
        s
        if s.room_id is None or s.room_id in live_room_ids
        else s.model_copy(update={"room_id": None, "room_tentative": False})
        for s in sightings
    ]


class WriteStore(Protocol):
    def mark(self, frame_id: UUID, status: FrameStatus) -> None: ...
    def record_analysis(self, analysis: FrameAnalysis, processing_ms: int) -> bool: ...
    def record_failure(self, frame_id: UUID, error: str, processing_ms: int | None) -> bool: ...
    def fail_stale(self, received_before: datetime) -> int: ...
    def prune_frames(self, ended_before: datetime) -> int: ...


# Statuses a frame never leaves; only these rows may be pruned (§7.6.7).
PRUNABLE_EXCLUDED: frozenset[str] = WRITABLE


# --- In memory -----------------------------------------------------------------


@dataclass
class StoredSighting:
    sighting_id: UUID
    session_id: UUID
    frame_id: UUID
    last_frame_id: UUID
    item: str
    detail: str | None
    location: str
    location_norm: str
    room_id: UUID | None
    room_tentative: bool
    first_seen_at: datetime
    last_seen_at: datetime
    bbox: tuple[float, ...] | None = field(default=None, repr=False)

    def existing(self) -> ExistingSighting:
        return ExistingSighting(
            self.sighting_id,
            self.session_id,
            self.item,
            self.detail,
            self.room_id,
            self.location_norm,
            self.frame_id,
            self.last_frame_id,
            self.last_seen_at,
        )


class MemoryWriteStore:
    def __init__(
        self,
        sessions: MemorySessionStore,
        room_ids: Callable[[], Iterable[UUID]] | None = None,
    ) -> None:
        self.sessions = sessions
        self.room_ids = room_ids  # current rooms; None: room ids are not checked
        self._lock = threading.Lock()
        self.sightings: dict[UUID, StoredSighting] = {}
        self.errors: dict[UUID, str] = {}

    def mark(self, frame_id: UUID, status: FrameStatus) -> None:
        self.sessions.set_frame_status(frame_id, status)

    def _previous_completed(self, session_id: UUID, before: datetime) -> UUID | None:
        done = [
            f
            for f in self.sessions.frames_in(session_id)
            if f.status == "completed" and f.captured_at < before
        ]
        return max(done, key=lambda f: (f.captured_at, str(f.frame_id))).frame_id if done else None

    def record_analysis(self, analysis: FrameAnalysis, processing_ms: int) -> bool:
        with self._lock:
            frame = self.sessions.get_frame(analysis.frame_id)
            if frame is None or frame.status not in WRITABLE:
                return False
            if self.room_ids is not None:
                live = set(self.room_ids())
                analysis = analysis.model_copy(
                    update={"sightings": clear_missing_rooms(analysis.sightings, live)}
                )
            items = {s.item for s in analysis.sightings}
            existing = [
                s.existing()
                for s in self.sightings.values()
                if s.session_id == analysis.session_id and s.item in items
            ]
            plan = plan_writes(
                analysis.sightings,
                existing,
                frame_id=analysis.frame_id,
                session_id=analysis.session_id,
                captured_at=analysis.captured_at,
                previous_frame_id=self._previous_completed(
                    analysis.session_id, analysis.captured_at
                ),
            )
            for write in plan:
                if isinstance(write, Merge):
                    row = self.sightings[write.sighting_id]
                    self.sightings[row.sighting_id] = replace(
                        row,
                        last_seen_at=max(row.last_seen_at, analysis.captured_at),
                        last_frame_id=analysis.frame_id,
                        room_tentative=row.room_tentative and not write.confirms_room,
                    )
                else:
                    self._insert(analysis, write)
            self.sessions.set_frame_status(analysis.frame_id, "completed")
            return True

    def _insert(self, analysis: FrameAnalysis, write: Insert) -> None:
        s = write.sighting
        row = StoredSighting(
            sighting_id=uuid4(),
            session_id=analysis.session_id,
            frame_id=analysis.frame_id,
            last_frame_id=analysis.frame_id,
            item=s.item,
            detail=s.detail,
            location=s.location,
            location_norm=write.location_norm,
            room_id=s.room_id,
            room_tentative=s.room_tentative,
            first_seen_at=analysis.captured_at,
            last_seen_at=analysis.captured_at,
            bbox=s.bbox,
        )
        self.sightings[row.sighting_id] = row

    def record_failure(self, frame_id: UUID, error: str, processing_ms: int | None) -> bool:
        with self._lock:
            frame = self.sessions.get_frame(frame_id)
            if frame is None or frame.status not in WRITABLE:
                return False
            self.errors[frame_id] = error[:500]
            self.sessions.set_frame_status(frame_id, "failed")
            return True

    def fail_stale(self, received_before: datetime) -> int:
        with self._lock:
            stale = [
                f
                for f in self.sessions.all_frames()
                if f.status in WRITABLE and f.received_at < received_before
            ]
            for f in stale:
                self.errors[f.frame_id] = "stale: never finished"
                self.sessions.set_frame_status(f.frame_id, "failed")
            return len(stale)

    def prune_frames(self, ended_before: datetime) -> int:
        """Retention (§7.6.7): delete terminal frames of sessions that ended before
        ``ended_before`` and that no sighting references (``frame_id`` or
        ``last_frame_id``). Returns how many rows went."""
        with self._lock:
            referenced = {s.frame_id for s in self.sightings.values()}
            referenced |= {s.last_frame_id for s in self.sightings.values()}
            gone = set()
            for f in self.sessions.all_frames():
                session = self.sessions.get_session(f.session_id)
                if (
                    f.status not in PRUNABLE_EXCLUDED
                    and f.frame_id not in referenced
                    and session is not None
                    and session.ended_at is not None
                    and session.ended_at < ended_before
                ):
                    gone.add(f.frame_id)
            self.sessions.forget_frames(gone)
            for frame_id in gone:
                self.errors.pop(frame_id, None)
            return len(gone)


# --- Postgres ------------------------------------------------------------------

LOCK_FRAME_SQL = """
SELECT status::text FROM frames WHERE frame_id = %(frame_id)s FOR UPDATE
"""
PREVIOUS_COMPLETED_SQL = """
SELECT frame_id FROM frames
WHERE session_id = %(session_id)s AND status = 'completed' AND captured_at < %(captured_at)s
ORDER BY captured_at DESC, frame_id DESC
LIMIT 1
"""
# Rooms the frame names that still exist; FOR KEY SHARE makes a concurrent room delete
# wait until this write commits (then ON DELETE SET NULL clears the new rows).
LOCK_ROOMS_SQL = """
SELECT room_id FROM rooms WHERE room_id = ANY(%(room_ids)s) FOR KEY SHARE
"""
MERGE_CANDIDATES_SQL = """
SELECT sighting_id, session_id, item, detail, room_id, location_norm,
       frame_id, last_frame_id, last_seen_at
FROM sightings
WHERE session_id = %(session_id)s
  AND item = ANY(%(items)s)
  AND last_seen_at BETWEEN %(captured_at)s - interval '60 seconds'
                       AND %(captured_at)s + interval '60 seconds'
FOR UPDATE
"""
INSERT_SIGHTING_SQL = """
INSERT INTO sightings (session_id, frame_id, last_frame_id, item, detail, location,
                       location_norm, room_id, room_tentative, bbox,
                       first_seen_at, last_seen_at)
VALUES (%(session_id)s, %(frame_id)s, %(frame_id)s, %(item)s, %(detail)s, %(location)s,
        %(location_norm)s, %(room_id)s, %(room_tentative)s, %(bbox)s,
        %(captured_at)s, %(captured_at)s)
"""
MERGE_SIGHTING_SQL = """
UPDATE sightings
SET last_seen_at = greatest(last_seen_at, %(captured_at)s),
    last_frame_id = %(frame_id)s,
    room_tentative = room_tentative AND NOT %(confirms_room)s,
    updated_at = now()
WHERE sighting_id = %(sighting_id)s
"""
COMPLETE_FRAME_SQL = """
UPDATE frames
SET status = 'completed', refs_version = %(refs_version)s,
    room_match_score = %(room_match_score)s, model = %(model)s,
    processing_ms = %(processing_ms)s, error = NULL, updated_at = now()
WHERE frame_id = %(frame_id)s
"""
FAIL_FRAME_SQL = """
UPDATE frames
SET status = 'failed', error = %(error)s, processing_ms = %(processing_ms)s, updated_at = now()
WHERE frame_id = %(frame_id)s AND status IN ('queued', 'running')
"""
# Retention (§7.6.7): terminal frames of sessions that ended before the cutoff and that no
# sighting references. Frames of open sessions stay, so a phone retry still gets
# already_received and the session's counts stay put while it runs.
PRUNE_FRAMES_SQL = """
DELETE FROM frames f
USING capture_sessions c
WHERE f.session_id = c.session_id
  AND c.ended_at < %(ended_before)s
  AND f.status NOT IN ('queued', 'running')
  AND NOT EXISTS (
      SELECT 1 FROM sightings s
      WHERE s.frame_id = f.frame_id OR s.last_frame_id = f.frame_id
  )
"""
FAIL_STALE_SQL = """
UPDATE frames
SET status = 'failed', error = 'stale: never finished', updated_at = now()
WHERE status IN ('queued', 'running') AND received_at < %(received_before)s
"""
MARK_FRAME_SQL = """
UPDATE frames SET status = %(status)s::frame_status, updated_at = now()
WHERE frame_id = %(frame_id)s AND status IN ('queued', 'running')
"""


class PgWriteStore:
    def __init__(self, pg: Pg) -> None:
        self.pg = pg

    def mark(self, frame_id: UUID, status: FrameStatus) -> None:
        with self.pg.connection() as c:
            c.execute(MARK_FRAME_SQL, {"frame_id": frame_id, "status": status})

    def record_analysis(self, analysis: FrameAnalysis, processing_ms: int) -> bool:
        a = analysis
        with self.pg.connection() as c, c.transaction():
            row = c.execute(LOCK_FRAME_SQL, {"frame_id": a.frame_id}).fetchone()
            if row is None or row[0] not in WRITABLE:
                return False
            named = sorted({s.room_id for s in a.sightings if s.room_id is not None}, key=str)
            if named:
                rows = c.execute(LOCK_ROOMS_SQL, {"room_ids": named}).fetchall()
                live = {r[0] for r in rows}
                a = a.model_copy(update={"sightings": clear_missing_rooms(a.sightings, live)})
            prev = c.execute(
                PREVIOUS_COMPLETED_SQL, {"session_id": a.session_id, "captured_at": a.captured_at}
            ).fetchone()
            items = sorted({s.item for s in a.sightings})
            existing = (
                [
                    ExistingSighting(*r)
                    for r in c.execute(
                        MERGE_CANDIDATES_SQL,
                        {"session_id": a.session_id, "items": items, "captured_at": a.captured_at},
                    ).fetchall()
                ]
                if items
                else []
            )
            plan = plan_writes(
                a.sightings,
                existing,
                frame_id=a.frame_id,
                session_id=a.session_id,
                captured_at=a.captured_at,
                previous_frame_id=prev[0] if prev else None,
            )
            for write in plan:
                if isinstance(write, Merge):
                    c.execute(
                        MERGE_SIGHTING_SQL,
                        {
                            "sighting_id": write.sighting_id,
                            "captured_at": a.captured_at,
                            "frame_id": a.frame_id,
                            "confirms_room": write.confirms_room,
                        },
                    )
                else:
                    s = write.sighting
                    c.execute(
                        INSERT_SIGHTING_SQL,
                        {
                            "session_id": a.session_id,
                            "frame_id": a.frame_id,
                            "item": s.item,
                            "detail": s.detail,
                            "location": s.location,
                            "location_norm": write.location_norm,
                            "room_id": s.room_id,
                            "room_tentative": s.room_tentative,
                            "bbox": list(s.bbox) if s.bbox else None,
                            "captured_at": a.captured_at,
                        },
                    )
            c.execute(
                COMPLETE_FRAME_SQL,
                {
                    "frame_id": a.frame_id,
                    "refs_version": a.refs_version,
                    "room_match_score": a.room_match_score,
                    "model": a.model,
                    "processing_ms": processing_ms,
                },
            )
            return True

    def record_failure(self, frame_id: UUID, error: str, processing_ms: int | None) -> bool:
        with self.pg.connection() as c:
            cur = c.execute(
                FAIL_FRAME_SQL,
                {
                    "frame_id": frame_id,
                    "error": error[:500] or "failed",
                    "processing_ms": processing_ms,
                },
            )
            return cur.rowcount == 1

    def fail_stale(self, received_before: datetime) -> int:
        with self.pg.connection() as c:
            return c.execute(FAIL_STALE_SQL, {"received_before": received_before}).rowcount

    def prune_frames(self, ended_before: datetime) -> int:
        with self.pg.connection() as c:
            return c.execute(PRUNE_FRAMES_SQL, {"ended_before": ended_before}).rowcount
