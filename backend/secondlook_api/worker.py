"""Frame worker loop (M2-INT-04): queue → ``vision.analyze_frame`` → write path.

Started in the app lifespan with :func:`run_dispatcher` (cap, in-flight limit and
per-call deadline from Settings) and a short shutdown grace (#66, Ade on #78).

For each dispatched frame: mark ``running``; call the vision provider in a thread;
re-validate the result against the request (§7.5: same ``frame_id`` and
``session_id``); retry once on an error while the bytes are still in memory (§7.6.3);
then commit sightings and ``completed`` in one transaction, or mark ``failed``. A
deadline or shutdown cancellation also marks ``failed`` (never an empty result). The
bytes are released by the queue after the call either way (§10).
"""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from secondlook_shared.contracts import FrameAnalysis

from .logs import get_logger
from .providers import VisionProvider
from .queue import QueuedFrame, run_dispatcher
from .store.writes import WriteStore

logger = get_logger()

SHUTDOWN_GRACE_S = 5.0  # frames are disposable; the host may kill the process sooner
ANALYZE_ATTEMPTS = 2  # first call plus one retry while bytes are in memory (§7.6.3)


class MismatchedAnalysis(ValueError):
    """The worker answered for a different frame or session."""


def _check(analysis: FrameAnalysis, frame: QueuedFrame) -> FrameAnalysis:
    analysis = FrameAnalysis.model_validate(analysis.model_dump())  # §7.5 re-validate
    if analysis.frame_id != frame.frame_id or analysis.session_id != frame.session_id:
        raise MismatchedAnalysis("frame_id/session_id differ from the request")
    return analysis


def make_handler(
    vision: VisionProvider, writes: WriteStore, refs_version: Callable[[], int]
) -> Callable[[QueuedFrame], Awaitable[bool]]:
    async def handle(frame: QueuedFrame) -> bool:
        start = time.perf_counter()

        def elapsed() -> int:
            return int((time.perf_counter() - start) * 1000)

        try:
            await run_in_threadpool(writes.mark, frame.frame_id, "running")
            error = "analysis failed"
            for _ in range(ANALYZE_ATTEMPTS):
                if frame.image is None:
                    break
                try:
                    analysis = await run_in_threadpool(
                        vision.analyze_frame,
                        frame.image,
                        frame.frame_id,
                        frame.session_id,
                        frame.captured_at,
                        refs_version(),
                    )
                    analysis = _check(analysis, frame)
                except Exception as exc:  # noqa: BLE001 -- worker error: retry once, then failed
                    error = type(exc).__name__
                    continue
                if analysis.status == "failed":
                    error = analysis.error or "vision reported failed"
                    break
                return await run_in_threadpool(writes.record_analysis, analysis, elapsed())
            await run_in_threadpool(writes.record_failure, frame.frame_id, error, elapsed())
            return False
        except asyncio.CancelledError:
            # Deadline or shutdown: the frame is failed, not empty. Quick sync write.
            with contextlib.suppress(Exception):
                writes.record_failure(frame.frame_id, "cancelled", elapsed())
            raise

    return handle


def make_on_expired(writes: WriteStore) -> Callable[[QueuedFrame], Awaitable[None]]:
    async def on_expired(frame: QueuedFrame) -> None:
        await run_in_threadpool(writes.mark, frame.frame_id, "expired")

    return on_expired


@contextlib.asynccontextmanager
async def worker_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the dispatcher while the app serves; stop it with a short grace."""
    s = app.state
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_dispatcher(
            s.frame_queue,
            make_handler(s.vision, s.write_store, s.refs_version),
            on_expired=make_on_expired(s.write_store),
            stop=stop,
            worker_timeout_s=s.settings.worker_timeout_s,
            shutdown_timeout_s=SHUTDOWN_GRACE_S,
        )
    )
    try:
        yield
    finally:
        stop.set()
        try:
            await asyncio.wait_for(task, SHUTDOWN_GRACE_S + 1)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
