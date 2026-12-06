"""Capture sessions (M2-INT-02, MASTER_SPEC §5.3 B, §7.2 routes 8-10, §7.6.1).

``SessionStore`` is the storage interface the routes use. ``MemorySessionStore``
keeps sessions and frame claims in process memory (one backend container,
INTEGRATION_DESIGN §7.5); the Postgres version (``capture_sessions`` and ``frames``
tables of db/migrations/0001_init.sql, ``INSERT ... ON CONFLICT DO NOTHING``)
replaces it in M2-INT-04 without changing the routes.
"""

import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID, uuid4

from fastapi import Request
from pydantic import AwareDatetime, BaseModel
from secondlook_shared.contracts import FrameStatus

from .auth import protected_router
from .errors import ApiError

router = protected_router(tags=["sessions"])

# Statuses after which a frame is done (§7.6.2 terminal; skips and drops end at intake).
ANALYZED: frozenset[str] = frozenset({"completed"})
PENDING: frozenset[str] = frozenset({"queued", "running"})


@dataclass(frozen=True)
class SessionRecord:
    session_id: UUID
    started_at: datetime
    ended_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.ended_at is None


@dataclass
class FrameRecord:
    frame_id: UUID
    session_id: UUID
    captured_at: datetime
    status: FrameStatus
    captured_at_flagged: bool = False
    is_anchor: bool = False
    received_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class SessionStore(Protocol):
    def create_session(self, now: datetime) -> SessionRecord: ...
    def get_session(self, session_id: UUID) -> SessionRecord | None: ...
    def close_session(self, session_id: UUID, now: datetime) -> SessionRecord: ...
    def claim_frame(self, frame: FrameRecord) -> bool: ...
    def release_frame(self, frame_id: UUID) -> None: ...
    def set_frame_status(
        self, frame_id: UUID, status: FrameStatus, *, is_anchor: bool | None = None
    ) -> None: ...
    def get_frame(self, frame_id: UUID) -> FrameRecord | None: ...
    def counts(self, session_id: UUID) -> dict[str, int]: ...


class MemorySessionStore:
    """Thread-safe in-memory store. ``claim_frame`` is atomic: of two concurrent
    uploads of the same ``frame_id`` exactly one claims it (§7.6.1)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[UUID, SessionRecord] = {}
        self._frames: dict[UUID, FrameRecord] = {}

    def create_session(self, now: datetime) -> SessionRecord:
        record = SessionRecord(session_id=uuid4(), started_at=now)
        with self._lock:
            self._sessions[record.session_id] = record
        return record

    def get_session(self, session_id: UUID) -> SessionRecord | None:
        with self._lock:
            return self._sessions.get(session_id)

    def close_session(self, session_id: UUID, now: datetime) -> SessionRecord:
        with self._lock:
            record = self._sessions[session_id]
            if record.is_open:
                record = replace(record, ended_at=max(now, record.started_at))
                self._sessions[session_id] = record
            return record

    def claim_frame(self, frame: FrameRecord) -> bool:
        with self._lock:
            if frame.frame_id in self._frames:
                return False
            self._frames[frame.frame_id] = frame
            return True

    def release_frame(self, frame_id: UUID) -> None:
        """Undo a claim whose screening failed unexpectedly, so a retry is processed."""
        with self._lock:
            self._frames.pop(frame_id, None)

    def set_frame_status(
        self, frame_id: UUID, status: FrameStatus, *, is_anchor: bool | None = None
    ) -> None:
        with self._lock:
            frame = self._frames[frame_id]
            if status != "queued":  # never back to queued (#147): the worker may be ahead
                frame.status = status
            if is_anchor is not None:
                frame.is_anchor = is_anchor

    def get_frame(self, frame_id: UUID) -> FrameRecord | None:
        with self._lock:
            return self._frames.get(frame_id)

    def all_frames(self) -> list[FrameRecord]:
        with self._lock:
            return list(self._frames.values())

    def forget_frames(self, frame_ids: set[UUID]) -> None:
        """Delete frame rows (retention, §7.6.7); the write store decides which."""
        with self._lock:
            for frame_id in frame_ids:
                self._frames.pop(frame_id, None)

    def frames_in(self, session_id: UUID) -> list[FrameRecord]:
        with self._lock:
            return [f for f in self._frames.values() if f.session_id == session_id]

    def counts(self, session_id: UUID) -> dict[str, int]:
        with self._lock:
            frames = [f for f in self._frames.values() if f.session_id == session_id]
        return {
            "frames_received": len(frames),
            "frames_analyzed": sum(f.status in ANALYZED for f in frames),
            "frames_pending": sum(f.status in PENDING for f in frames),
        }


# --- Response bodies -----------------------------------------------------------


class SessionStarted(BaseModel):
    session_id: UUID
    started_at: AwareDatetime


class SessionStopped(BaseModel):
    session_id: UUID
    ended_at: AwareDatetime
    frames_received: int
    frames_analyzed: int


class SessionInfo(BaseModel):
    """§7.2 route 10 ("session status + counts"). ``frames_pending`` = queued or running."""

    session_id: UUID
    status: Literal["open", "closed"]
    started_at: AwareDatetime
    ended_at: AwareDatetime | None
    frames_received: int
    frames_analyzed: int
    frames_pending: int


def store_of(request: Request) -> SessionStore:
    return request.app.state.session_store


def _now() -> datetime:
    return datetime.now(UTC)


def _require(store: SessionStore, session_id: UUID) -> SessionRecord:
    record = store.get_session(session_id)
    if record is None:
        raise ApiError("NOT_FOUND", "unknown session")
    return record


@router.post("/vision/sessions", response_model=SessionStarted)
def start_session(request: Request) -> SessionStarted:
    record = store_of(request).create_session(_now())
    return SessionStarted(session_id=record.session_id, started_at=record.started_at)


@router.post("/vision/sessions/{session_id}/stop", response_model=SessionStopped)
def stop_session(session_id: UUID, request: Request) -> SessionStopped:
    """Idempotent: stopping a closed session returns its original end time. Frames
    already queued still finish (§5.3 B)."""
    store = store_of(request)
    _require(store, session_id)
    record = store.close_session(session_id, _now())
    counts = store.counts(session_id)
    return SessionStopped(
        session_id=session_id,
        ended_at=record.ended_at,
        frames_received=counts["frames_received"],
        frames_analyzed=counts["frames_analyzed"],
    )


@router.get("/vision/sessions/{session_id}", response_model=SessionInfo)
def get_session(session_id: UUID, request: Request) -> SessionInfo:
    store = store_of(request)
    record = _require(store, session_id)
    return SessionInfo(
        session_id=session_id,
        status="open" if record.is_open else "closed",
        started_at=record.started_at,
        ended_at=record.ended_at,
        **store.counts(session_id),
    )
