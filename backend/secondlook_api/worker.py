"""Frame worker loop (M2-INT-04): queue → ``vision.analyze_frame`` → write path.

Started in the app lifespan with :func:`run_dispatcher` (cap, in-flight limit and
per-call deadline from Settings) and a short shutdown grace (#66, Ade on #78).

For each dispatched frame: mark ``running``; call the vision provider in a thread;
re-validate the result against the request (§7.5: same ``frame_id`` and
``session_id``); retry once on an error while the bytes are still in memory (§7.6.3),
but only through ``providers.may_retry`` (#111): never after a timeout, and only while a
whole call plus its cancel still fits before the worker deadline (Yosief on #111);
then commit sightings and ``completed`` in one transaction, or mark ``failed``. A
deadline or shutdown cancellation also marks ``failed`` (never an empty result). The
bytes are released by the queue after the call either way (§10).
"""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from secondlook_shared.contracts import FrameAnalysis

from . import providers
from .logs import get_logger
from .providers import VisionProvider
from .queue import QueuedFrame, run_dispatcher
from .store.writes import WriteStore

logger = get_logger()

SHUTDOWN_GRACE_S = 5.0  # frames are disposable; the host may kill the process sooner
ANALYZE_ATTEMPTS = 2  # first call plus one retry while bytes are in memory (§7.6.3)
WRITE_ATTEMPTS = 2  # a store write is retried once
WRITE_RETRY_S = 0.5
SWEEP_EVERY_S = 60.0
SWEEP_MARGIN_S = 30.0


class MismatchedAnalysis(ValueError):
    """The worker answered for a different frame or session."""


def _check(analysis: FrameAnalysis, frame: QueuedFrame) -> FrameAnalysis:
    analysis = FrameAnalysis.model_validate(analysis.model_dump())  # §7.5 re-validate
    if analysis.frame_id != frame.frame_id or analysis.session_id != frame.session_id:
        raise MismatchedAnalysis("frame_id/session_id differ from the request")
    return analysis


async def _persist[T](fn: Callable[..., T], *args: object) -> T:
    """A store write, retried once after a short pause (yosief2007 on #102)."""
    for attempt in range(1, WRITE_ATTEMPTS + 1):
        try:
            return await run_in_threadpool(fn, *args)
        except Exception:
            if attempt == WRITE_ATTEMPTS:
                raise
            await asyncio.sleep(WRITE_RETRY_S)
    raise AssertionError("unreachable")


def _fail_quietly(writes: WriteStore, frame_id, reason: str, ms: int) -> None:
    with contextlib.suppress(Exception):
        writes.record_failure(frame_id, reason, ms)


def make_handler(
    vision: VisionProvider,
    writes: WriteStore,
    refs_version: Callable[[], int],
    *,
    worker_timeout_s: float | None = None,
    call_timeout_s: float | None = None,
) -> Callable[[QueuedFrame], Awaitable[bool]]:
    """``worker_timeout_s`` / ``call_timeout_s`` budget the retry (``providers.may_retry``);
    without them only :func:`providers.is_retriable` is checked."""

    def may_retry(exc: Exception, elapsed_s: float) -> bool:
        if worker_timeout_s is None or call_timeout_s is None:
            return providers.is_retriable(exc)
        return providers.may_retry(
            exc, elapsed_s, worker_timeout_s, call_timeout_s, providers.CANCEL_MARGIN_S
        )

    async def handle(frame: QueuedFrame) -> bool:
        start = time.perf_counter()
        frame_id, session_id = str(frame.frame_id), str(frame.session_id)
        outcome = "failed"
        error_type = "AnalysisFailure"

        def elapsed() -> int:
            return int((time.perf_counter() - start) * 1000)

        try:
            try:
                await run_in_threadpool(writes.mark, frame.frame_id, "running")
            except Exception:  # noqa: BLE001 -- still analyze; the final write accepts queued too
                logger.warning(
                    "could not mark running", extra={"frame_id": frame_id, "session_id": session_id}
                )
            error = "analysis failed"
            analysis: FrameAnalysis | None = None
            for _ in range(ANALYZE_ATTEMPTS):
                if frame.image is None:
                    break
                try:
                    result = await run_in_threadpool(
                        vision.analyze_frame,
                        frame.image,
                        frame.frame_id,
                        frame.session_id,
                        frame.captured_at,
                        refs_version(),
                    )
                    result = _check(result, frame)
                except MismatchedAnalysis:
                    error = error_type = (
                        "MismatchedAnalysis"  # deterministic: no second GPU call (Ade)
                    )
                    break
                except Exception as exc:  # noqa: BLE001 -- worker error: retry once, then failed
                    error = error_type = type(exc).__name__
                    if may_retry(exc, time.perf_counter() - start):
                        continue
                    break
                if result.status == "failed":
                    error = result.error or "vision reported failed"
                    error_type = "VisionReportedFailure"
                    break
                analysis = result
                break
            if analysis is not None:
                try:
                    written = await _persist(writes.record_analysis, analysis, elapsed())
                    outcome = "completed" if written else "not_written"
                    return written
                except Exception as exc:  # noqa: BLE001 -- storage down: fall through to failed
                    error_type = type(exc).__name__
                    error = f"write failed: {error_type}"
            try:
                await _persist(writes.record_failure, frame.frame_id, error, elapsed())
            except Exception:  # noqa: BLE001 -- the stale-frame sweep marks it later
                logger.warning(
                    "could not record failure",
                    extra={"frame_id": frame_id, "session_id": session_id},
                )
            return False
        except asyncio.CancelledError:
            outcome = "cancelled"
            # Deadline or shutdown: the frame is failed, not empty. Written from a thread
            # without waiting, so the event loop never blocks on the store lock (Ade).
            asyncio.get_running_loop().run_in_executor(
                None, _fail_quietly, writes, frame.frame_id, "cancelled", elapsed()
            )
            raise
        finally:
            logger.info(
                "frame",
                extra={
                    "session_id": session_id,
                    "frame_id": frame_id,
                    "stage": "analyze",
                    "duration_ms": elapsed(),
                    "outcome": outcome,
                    "error_type": error_type if outcome == "failed" else None,
                },
            )

    return handle


def make_on_expired(writes: WriteStore) -> Callable[[QueuedFrame], Awaitable[None]]:
    async def on_expired(frame: QueuedFrame) -> None:
        await run_in_threadpool(writes.mark, frame.frame_id, "expired")

    return on_expired


def stale_after(settings) -> timedelta:
    """A frame still queued or running after this long cannot be live: the queue
    expires it after ``QUEUE_EXPIRY_S`` and a call is cut at ``WORKER_TIMEOUT_S``."""
    return timedelta(seconds=settings.queue_expiry_s + settings.worker_timeout_s + SWEEP_MARGIN_S)


async def sweep_stale(writes: WriteStore, age: timedelta) -> int:
    """Mark frames stuck in ``queued``/``running`` past ``age`` as failed (yosief2007 on
    #102): a write that failed twice, or a restart. Safe with several containers, since
    only frames no container can still be working on are touched."""
    return await run_in_threadpool(writes.fail_stale, datetime.now(UTC) - age)


async def prune_frames(writes: WriteStore, age: timedelta) -> int:
    """Retention (§7.6.7): drop terminal frame rows that no sighting references, for
    sessions that ended more than ``age`` ago (after the retry window: nothing can still
    be queued, running or retried for them)."""
    return await run_in_threadpool(writes.prune_frames, datetime.now(UTC) - age)


async def _sweep_forever(writes: WriteStore, age: timedelta, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            n = await sweep_stale(writes, age)
            if n:
                logger.warning("stale frames marked failed", extra={"count": n})
        except Exception as exc:  # noqa: BLE001 -- storage down: try again next round
            logger.warning("stale-frame sweep failed", extra={"error_type": type(exc).__name__})
        try:
            pruned = await prune_frames(writes, age)
            if pruned:
                logger.info("frame rows pruned", extra={"count": pruned})
        except Exception as exc:  # noqa: BLE001 -- storage down: try again next round
            logger.warning("frame prune failed", extra={"error_type": type(exc).__name__})
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), SWEEP_EVERY_S)


@contextlib.asynccontextmanager
async def worker_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the dispatcher while the app serves; stop it with a short grace."""
    s = app.state
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_dispatcher(
            s.frame_queue,
            make_handler(
                s.vision,
                s.write_store,
                s.refs_version,
                worker_timeout_s=s.settings.worker_timeout_s,
                call_timeout_s=s.settings.vision_call_timeout_s,
            ),
            on_expired=make_on_expired(s.write_store),
            stop=stop,
            worker_timeout_s=s.settings.worker_timeout_s,
            shutdown_timeout_s=SHUTDOWN_GRACE_S,
        )
    )
    sweeper = asyncio.create_task(_sweep_forever(s.write_store, stale_after(s.settings), stop))
    try:
        yield
    finally:
        stop.set()
        sweeper.cancel()
        try:
            await asyncio.wait_for(task, SHUTDOWN_GRACE_S + 1)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
