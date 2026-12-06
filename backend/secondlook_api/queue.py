"""Bounded frame queue with a token-bucket cap (M2-INT-03).

MASTER_SPEC §5.3 B, §6.3, FR-5: frames that screening selects wait here for the
vision worker. The queue enforces the per-minute Qwen call cap
(``QWEN_CAP_PER_MIN``), holds at most ``QUEUE_MAX_DEPTH`` frames, expires frames
that waited longer than ``QUEUE_EXPIRY_S`` and, when full, drops redundant
views first (O6: a clear new view beats a duplicate anchor).

Depth, expiry and the equal-priority policy are open decision O5 (Vision,
M2-VIS-06, #60); the Settings defaults are provisional starting values.

Image bytes live only in memory (§10). Every frame that leaves the queue
(dispatched and finished, evicted, dropped or expired) has its bytes released.
The caller records the frame's status (§7.6); this module touches no database.
State is per process: the backend runs as one container (INTEGRATION_DESIGN
§7.5), and losing queued frames on restart is acceptable (frames are disposable).
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from secondlook_shared.config import QueueFullPolicy, Settings

logger = logging.getLogger("secondlook.queue")

Clock = Callable[[], float]

# Reasons screening gives for a selected frame (ScreeningDecision.reason).
SelectedReason = Literal["anchor", "changed"]
# Higher survives longer when the queue is full: an anchor-only view is redundant
# next to a clear changed view (O6).
_PRIORITY: dict[str, int] = {"anchor": 0, "changed": 1}

CALL_WINDOW_S = 60.0


@dataclass(eq=False)
class QueuedFrame:
    """A selected frame waiting for, or running in, the vision worker."""

    frame_id: UUID
    session_id: UUID
    captured_at: datetime
    is_anchor: bool
    reason: SelectedReason
    image: bytes | None = field(repr=False)
    enqueued_at: float = 0.0

    def release(self) -> None:
        """Drop the image bytes (§10: released after skip, expiry, completion or failure)."""
        self.image = None


@dataclass(frozen=True)
class Admission:
    """Intake outcome for the new frame plus any frames it pushed out."""

    status: Literal["queued", "dropped_queue_full"]
    evicted: tuple[QueuedFrame, ...] = ()


@dataclass(frozen=True)
class Dispatch:
    """Result of ``take_next``: a frame to run now (if any), frames that expired,
    and how long to wait for the next token when capped (None when empty)."""

    frame: QueuedFrame | None
    expired: tuple[QueuedFrame, ...] = ()
    wait_s: float | None = None


class VisionStatus(BaseModel):
    """Body of ``GET /vision/status`` (§7.2 route 12)."""

    queue_depth: int
    running: int
    calls_last_min: int
    latest_completed_captured_at: datetime | None


class TokenBucket:
    """``rate_per_min`` tokens per minute, holding at most ``burst``.

    With ``burst=1`` calls are spaced ``60 / rate_per_min`` seconds apart, so no
    60 s window holds more than ``rate_per_min`` calls.
    """

    def __init__(self, rate_per_min: int, burst: int = 1, now: float = 0.0) -> None:
        if rate_per_min < 1 or burst < 1:
            raise ValueError("rate_per_min and burst must be at least 1")
        self.rate_per_s = rate_per_min / 60.0
        self.burst = burst
        self.tokens = float(burst)
        self.updated = now

    def _refill(self, now: float) -> None:
        if now > self.updated:
            self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.rate_per_s)
            self.updated = now

    def try_take(self, now: float) -> bool:
        self._refill(now)
        # Small epsilon: float refill must not deny a token that is due.
        if self.tokens >= 1.0 - 1e-9:
            self.tokens = max(0.0, self.tokens - 1.0)
            return True
        return False

    def wait_s(self, now: float) -> float:
        self._refill(now)
        return max(0.0, (1.0 - self.tokens) / self.rate_per_s)


class FrameQueue:
    """FIFO queue of selected frames. Not thread-safe; use from one event loop."""

    def __init__(
        self,
        *,
        cap_per_min: int,
        max_depth: int,
        expiry_s: float,
        full_policy: QueueFullPolicy,
        clock: Clock = time.monotonic,
        burst: int = 1,
    ) -> None:
        if max_depth < 1 or expiry_s <= 0:
            raise ValueError("max_depth must be >= 1 and expiry_s > 0")
        self.cap_per_min = cap_per_min
        self.max_depth = max_depth
        self.expiry_s = expiry_s
        self.full_policy = full_policy
        self._clock = clock
        self._bucket = TokenBucket(cap_per_min, burst=burst, now=clock())
        self._queued: list[QueuedFrame] = []
        self._running: dict[UUID, QueuedFrame] = {}
        self._calls: deque[float] = deque()
        self._latest_completed: datetime | None = None

    @classmethod
    def from_settings(cls, settings: Settings, clock: Clock = time.monotonic) -> "FrameQueue":
        return cls(
            cap_per_min=settings.qwen_cap_per_min,
            max_depth=settings.queue_max_depth,
            expiry_s=settings.queue_expiry_s,
            full_policy=settings.queue_full_policy,
            clock=clock,
        )

    # ------------------------------------------------------------ intake

    def admit(self, frame: QueuedFrame) -> Admission:
        """Queue a selected frame. When full, the lowest-priority group loses its
        oldest frame; an incoming frame of lower priority than everything queued
        is dropped; equal priority follows ``full_policy``."""
        if frame.reason not in _PRIORITY:
            raise ValueError(f"reason must be one of {sorted(_PRIORITY)} for a selected frame")
        if (
            any(f.frame_id == frame.frame_id for f in self._queued)
            or frame.frame_id in self._running
        ):
            raise ValueError("frame already queued or running")
        frame.enqueued_at = self._clock()

        if len(self._queued) < self.max_depth:
            self._queued.append(frame)
            return Admission("queued")

        incoming = _PRIORITY[frame.reason]
        lowest = min(_PRIORITY[f.reason] for f in self._queued)
        if incoming < lowest or (incoming == lowest and self.full_policy == "drop_new"):
            frame.release()
            return Admission("dropped_queue_full")
        victim = next(
            f for f in self._queued if _PRIORITY[f.reason] == lowest
        )  # oldest of that group
        self._queued.remove(victim)
        victim.release()
        self._queued.append(frame)
        return Admission("queued", evicted=(victim,))

    # ------------------------------------------------------------ dispatch

    def take_next(self) -> Dispatch:
        """Expire stale frames, then hand out the oldest frame if the cap allows."""
        now = self._clock()
        expired = tuple(f for f in self._queued if now - f.enqueued_at > self.expiry_s)
        if expired:
            self._queued = [f for f in self._queued if f not in expired]
            for f in expired:
                f.release()
        if not self._queued:
            return Dispatch(None, expired, None)
        if not self._bucket.try_take(now):
            return Dispatch(None, expired, self._bucket.wait_s(now))
        frame = self._queued.pop(0)
        self._running[frame.frame_id] = frame
        self._calls.append(now)
        return Dispatch(frame, expired, 0.0)

    def finish(self, frame: QueuedFrame, *, completed: bool) -> None:
        """Mark a dispatched frame done (``completed`` or ``failed``) and release its bytes."""
        if self._running.pop(frame.frame_id, None) is None:
            raise ValueError("frame is not running")
        frame.release()
        if completed and (
            self._latest_completed is None or frame.captured_at > self._latest_completed
        ):
            self._latest_completed = frame.captured_at

    # ------------------------------------------------------------ reporting

    def queued_ids(self) -> list[UUID]:
        return [f.frame_id for f in self._queued]

    def pending_for_session(self, session_id: UUID) -> int:
        """Queued plus running frames of one session (feeds ``still_processing``)."""
        return sum(f.session_id == session_id for f in self._queued) + sum(
            f.session_id == session_id for f in self._running.values()
        )

    def status(self) -> VisionStatus:
        now = self._clock()
        while self._calls and now - self._calls[0] >= CALL_WINDOW_S:
            self._calls.popleft()
        return VisionStatus(
            queue_depth=len(self._queued),
            running=len(self._running),
            calls_last_min=len(self._calls),
            latest_completed_captured_at=self._latest_completed,
        )


# Worker call for one frame: True = completed, False = failed. Raising counts as failed.
FrameHandler = Callable[[QueuedFrame], Awaitable[bool]]
ExpiredHandler = Callable[[QueuedFrame], Awaitable[None]]


async def run_dispatcher(
    queue: FrameQueue,
    handle: FrameHandler,
    *,
    on_expired: ExpiredHandler | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    stop: asyncio.Event,
    idle_s: float = 0.25,
) -> None:
    """Feed the worker until ``stop`` is set, then wait for running frames.

    Each dispatched frame runs as its own task, so a slow worker call does not
    hold back the next frame the cap allows.
    """
    tasks: set[asyncio.Task[None]] = set()

    async def run_one(frame: QueuedFrame) -> None:
        completed = False
        try:
            completed = await handle(frame)
        except Exception as exc:  # noqa: BLE001 -- worker failure is recorded as failed, never empty
            logger.warning(
                "frame failed in worker",
                extra={"frame_id": str(frame.frame_id), "error_type": type(exc).__name__},
            )
        finally:
            queue.finish(frame, completed=bool(completed))

    while not stop.is_set():
        d = queue.take_next()
        for f in d.expired:
            if on_expired is not None:
                with contextlib.suppress(Exception):
                    await on_expired(f)
        if d.frame is not None:
            task = asyncio.create_task(run_one(d.frame))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            await sleep(0)
            continue
        await sleep(idle_s if d.wait_s is None else min(max(d.wait_s, 0.01), idle_s))
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
