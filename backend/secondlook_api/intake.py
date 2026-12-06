"""Frame intake: ``POST /vision/frames`` and ``GET /vision/status`` (M2-INT-02).

MASTER_SPEC §5.3 B, §7.1 (limits, time rules), §7.2 routes 11-12, §7.6.1 (claim),
§10 (images in memory only), §11 (202 statuses are not errors).

Order of checks for one upload (multipart ``session_id, frame_id, captured_at, image``):

1. Fields well-formed: ``frame_id`` UUID v4, ``captured_at`` ISO 8601 with an offset
   and not more than 5 min in the future → else 400 ``INVALID_INPUT``.
2. Image at most 300 KB → else 413 ``PAYLOAD_TOO_LARGE``. The whole body is capped
   first by ``body_limit.BodyLimit``, before multipart parsing, so an oversized upload
   is never spooled to disk; JPEG by its magic bytes
   (not the declared type) → else 415 ``INVALID_MEDIA``.
3. Session known → else 404. Frame already claimed → 202 ``already_received`` (a
   retry of a frame we have, even after stop). Session closed → 409 ``SESSION_CLOSED``.
4. Claim the frame atomically, then screen it, one frame at a time per session
   (#64 requirements from the #73 review):
   - older than a frame already screened in the session (a late retry): normal; not
     screened, 202 ``skipped_duplicate``, never 415;
   - rejected → 202 ``skipped_blurry`` / ``skipped_duplicate`` with ``is_anchor``
     false (a blurry frame in a due anchor slot is not an anchor);
   - undecodable bytes (screening raises ``ValueError``) → 415 ``INVALID_MEDIA``;
   - any other screening error → the claim is released and the error becomes 500
     ``INTERNAL``, so a retry of the same frame is screened again instead of
     answering ``already_received`` for a frame that is in no queue;
   - selected → bounded queue → 202 ``queued`` or ``dropped_queue_full`` (frames the
     queue pushes out are marked too).

A ``captured_at`` earlier than session start minus 2 min is accepted and flagged.
Image bytes are never logged or stored; they live only in the queued frame.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import TypeAdapter, ValidationError
from secondlook_shared.contracts import FrameAccepted, ScreeningDecision

from .auth import protected_router
from .errors import ApiError
from .queue import FrameQueue, QueuedFrame, VisionStatus
from .sessions import FrameRecord, SessionStore, store_of

router = protected_router(tags=["frames"])

MAX_FRAME_BYTES = 300 * 1024  # §7.1
FUTURE_LIMIT = timedelta(minutes=5)  # §7.1: reject frames > 5 min in the future
EARLY_FLAG = timedelta(minutes=2)  # §7.1: flag times before session start minus 2 min
ANCHOR_INTERVAL = timedelta(seconds=10)  # FR-5 fixed anchor
JPEG_MAGIC = b"\xff\xd8\xff"

# §7.4 boundary: screen(image, captured_at, state) -> ScreeningDecision, one state per
# session, frames in capture order. Vision's implementation is PR #73
# (secondlook_vision.screening); until it is importable a stand-in with the same
# boundary is used.
ScreenFn = Callable[[bytes, datetime, Any], ScreeningDecision]


@dataclass
class StubScreeningState:
    last_anchor: datetime | None = None


def stub_screen(
    image: bytes, captured_at: datetime, state: StubScreeningState
) -> ScreeningDecision:
    """STAND-IN for Vision's ``screen`` (#73): selects every frame, one anchor per 10 s."""
    if state.last_anchor is None or captured_at - state.last_anchor >= ANCHOR_INTERVAL:
        state.last_anchor = captured_at
        return ScreeningDecision(selected=True, reason="anchor", is_anchor=True)
    return ScreeningDecision(selected=True, reason="changed", is_anchor=False)


def default_screening() -> tuple[ScreenFn, Callable[[], Any]]:
    """Vision's screening when installed (#73), else the stand-in."""
    try:
        from secondlook_vision.screening import ScreeningState, screen
    except ImportError:  # #73 not merged, or opencv not installed
        return stub_screen, StubScreeningState
    return screen, ScreeningState


class OutOfOrder(Exception):
    """The frame is older than one already screened in its session (a late retry)."""


class UndecodableImage(Exception):
    pass


@dataclass
class _SessionScreen:
    state: Any
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_capture: datetime | None = None


class SessionScreening:
    """One screening state per session; a session's frames are screened one at a
    time and in capture order. Other sessions are not blocked."""

    def __init__(self, screen_fn: ScreenFn, new_state: Callable[[], Any]) -> None:
        self._screen = screen_fn
        self._new_state = new_state
        self._lock = threading.Lock()
        self._sessions: dict[UUID, _SessionScreen] = {}

    def screen(self, session_id: UUID, image: bytes, captured_at: datetime) -> ScreeningDecision:
        with self._lock:
            entry = self._sessions.get(session_id)
            if entry is None:
                entry = self._sessions[session_id] = _SessionScreen(self._new_state())
        with entry.lock:
            if entry.last_capture is not None and captured_at < entry.last_capture:
                raise OutOfOrder
            try:
                decision = self._screen(image, captured_at, entry.state)
            except ValueError as exc:
                # Order is checked above, so a ValueError here means undecodable bytes.
                raise UndecodableImage(type(exc).__name__) from None
            entry.last_capture = captured_at
            return decision

    def forget(self, session_id: UUID) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)


_datetime = TypeAdapter(datetime)


def _parse_frame_id(raw: str) -> UUID:
    try:
        value = UUID(raw)
    except ValueError:
        raise ApiError("INVALID_INPUT", "frame_id: must be a UUID") from None
    if value.version != 4:
        raise ApiError("INVALID_INPUT", "frame_id: must be a UUID v4")
    return value


def _parse_session_id(raw: str) -> UUID:
    try:
        return UUID(raw)
    except ValueError:
        raise ApiError("INVALID_INPUT", "session_id: must be a UUID") from None


def _parse_captured_at(raw: str, now: datetime) -> datetime:
    try:
        value = _datetime.validate_python(raw)
    except ValidationError:
        raise ApiError("INVALID_INPUT", "captured_at: must be ISO 8601") from None
    if value.utcoffset() is None:
        raise ApiError("INVALID_INPUT", "captured_at: needs a time zone offset")
    if value - now > FUTURE_LIMIT:
        raise ApiError("INVALID_INPUT", "captured_at: more than 5 minutes in the future")
    return value


async def _read_limited(image: UploadFile) -> bytes:
    data = await image.read(MAX_FRAME_BYTES + 1)
    if len(data) > MAX_FRAME_BYTES:
        raise ApiError("PAYLOAD_TOO_LARGE", "image: larger than 300 KB")
    if not data.startswith(JPEG_MAGIC):
        raise ApiError("INVALID_MEDIA", "image: must be a JPEG")
    return data


def queue_of(request: Request) -> FrameQueue:
    return request.app.state.frame_queue


@router.post("/vision/frames", status_code=202, response_model=FrameAccepted)
async def upload_frame(
    request: Request,
    session_id: Annotated[str, Form()],
    frame_id: Annotated[str, Form()],
    captured_at: Annotated[str, Form()],
    image: Annotated[UploadFile, File()],
) -> FrameAccepted:
    now = datetime.now(UTC)
    fid = _parse_frame_id(frame_id)
    sid = _parse_session_id(session_id)
    taken = _parse_captured_at(captured_at, now)
    data = await _read_limited(image)

    store: SessionStore = store_of(request)
    # Store calls run in the threadpool: the Postgres store is synchronous and must not
    # block the event loop (#147), so /health and other uploads keep answering.
    session = await run_in_threadpool(store.get_session, sid)
    if session is None:
        raise ApiError("NOT_FOUND", "unknown session")
    existing = await run_in_threadpool(store.get_frame, fid)
    if existing is not None:
        return FrameAccepted(frame_id=fid, status="already_received", is_anchor=existing.is_anchor)
    if not session.is_open:
        raise ApiError("SESSION_CLOSED", "session is stopped")

    record = FrameRecord(
        frame_id=fid,
        session_id=sid,
        captured_at=taken,
        status="queued",
        captured_at_flagged=taken < session.started_at - EARLY_FLAG,
    )
    if not await run_in_threadpool(
        store.claim_frame, record
    ):  # lost a race with a concurrent retry
        claimed = await run_in_threadpool(store.get_frame, fid)
        return FrameAccepted(
            frame_id=fid, status="already_received", is_anchor=bool(claimed and claimed.is_anchor)
        )

    screening: SessionScreening = request.app.state.screening
    try:
        decision = await run_in_threadpool(screening.screen, sid, data, taken)
    except OutOfOrder:
        await run_in_threadpool(store.set_frame_status, fid, "skipped_duplicate", is_anchor=False)
        return FrameAccepted(frame_id=fid, status="skipped_duplicate", is_anchor=False)
    except UndecodableImage:
        await run_in_threadpool(store.set_frame_status, fid, "failed", is_anchor=False)
        raise ApiError("INVALID_MEDIA", "image: cannot be decoded") from None
    except Exception:
        await run_in_threadpool(
            store.release_frame, fid
        )  # nothing was queued: let a retry try again
        raise
    if not decision.selected:
        status = "skipped_blurry" if decision.reason == "blurry" else "skipped_duplicate"
        await run_in_threadpool(store.set_frame_status, fid, status, is_anchor=False)
        return FrameAccepted(frame_id=fid, status=status, is_anchor=False)

    admission = queue_of(request).admit(
        QueuedFrame(
            frame_id=fid,
            session_id=sid,
            captured_at=taken,
            is_anchor=decision.is_anchor,
            reason=decision.reason,  # type: ignore[arg-type]  # selected: anchor | changed
            image=data,
        )
    )
    for evicted in admission.evicted:
        await run_in_threadpool(
            store.set_frame_status, evicted.frame_id, "dropped_queue_full", is_anchor=False
        )
    kept_anchor = decision.is_anchor and admission.status == "queued"
    await run_in_threadpool(store.set_frame_status, fid, admission.status, is_anchor=kept_anchor)
    return FrameAccepted(frame_id=fid, status=admission.status, is_anchor=kept_anchor)


@router.get("/vision/status", response_model=VisionStatus)
def vision_status(request: Request) -> VisionStatus:
    return queue_of(request).status()
