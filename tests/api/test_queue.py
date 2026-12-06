"""Bounded frame queue, token-bucket cap, expiry, drop policy, /vision/status (M2-INT-03).

MASTER_SPEC §5.3 B, §5.5, §6.3, FR-5, O5/O6. Pure logic with a fake clock: no GPU, DB or Modal.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from secondlook_api.logs import JsonFormatter
from secondlook_api.queue import (
    FrameQueue,
    QueuedFrame,
    TokenBucket,
    run_dispatcher,
)
from secondlook_shared.config import SettingsError, load_settings

T0 = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
SESSION = UUID("00000000-0000-4000-8000-000000000001")


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def frame(
    reason: str = "changed",
    *,
    i: int = 0,
    session: UUID = SESSION,
    captured_at: datetime | None = None,
) -> QueuedFrame:
    return QueuedFrame(
        frame_id=uuid4(),
        session_id=session,
        captured_at=captured_at or T0 + timedelta(seconds=i),
        is_anchor=reason == "anchor",
        reason=reason,  # type: ignore[arg-type]
        image=b"\xff\xd8fake",
    )


def make_queue(clock: Clock, **kw) -> FrameQueue:
    opts = {"cap_per_min": 10, "max_depth": 3, "expiry_s": 90.0, "full_policy": "drop_oldest"}
    opts.update(kw)
    return FrameQueue(clock=clock, **opts)


# ---------------------------------------------------------------- token bucket


def test_token_bucket_spaces_calls_at_the_cap() -> None:
    clock = Clock(0.0)
    b = TokenBucket(rate_per_min=10, burst=1, now=clock())
    assert b.try_take(clock())
    assert not b.try_take(clock())
    assert b.wait_s(clock()) == pytest.approx(6.0)
    clock.advance(5.9)
    assert not b.try_take(clock())
    clock.advance(0.1)
    assert b.try_take(clock())


def test_token_bucket_burst_is_bounded() -> None:
    b = TokenBucket(rate_per_min=10, burst=2, now=0.0)
    # A long idle period never stores more than `burst` tokens.
    now = 3600.0
    assert b.try_take(now) and b.try_take(now)
    assert not b.try_take(now)


@pytest.mark.parametrize("cap", [10, 5, 3])
def test_cap_respected_in_every_60s_window(cap: int) -> None:
    """Saturated queue for 10 minutes: no 60 s window holds more than `cap` calls."""
    clock = Clock(0.0)
    q = make_queue(clock, cap_per_min=cap, max_depth=1000, expiry_s=10_000.0)
    for i in range(500):
        q.admit(frame(i=i))
    calls: list[float] = []
    while clock() < 600.0:
        d = q.take_next()
        if d.frame is not None:
            calls.append(clock())
            q.finish(d.frame, completed=True)
        clock.advance(0.25)
    assert len(calls) >= cap * 10 - 1
    for start in calls:
        in_window = [c for c in calls if start <= c < start + 60.0]
        assert len(in_window) <= cap


# ---------------------------------------------------------------- admission and drop policy


def test_admit_until_full() -> None:
    q = make_queue(Clock())
    for i in range(3):
        a = q.admit(frame(i=i))
        assert a.status == "queued" and a.evicted == ()
    assert q.status().queue_depth == 3


def test_full_queue_evicts_redundant_anchor_for_a_clear_new_view() -> None:
    q = make_queue(Clock())
    anchor_old = frame("anchor", i=0)
    changed = frame("changed", i=1)
    anchor_new = frame("anchor", i=2)
    for f in (anchor_old, changed, anchor_new):
        q.admit(f)
    incoming = frame("changed", i=3)
    a = q.admit(incoming)
    assert a.status == "queued"
    assert a.evicted == (anchor_old,)  # oldest redundant view goes first
    assert anchor_old.image is None  # bytes released
    assert q.queued_ids() == [changed.frame_id, anchor_new.frame_id, incoming.frame_id]


def test_full_queue_of_new_views_drops_an_incoming_anchor() -> None:
    q = make_queue(Clock())
    olds = [frame("changed", i=i) for i in range(3)]
    for f in olds:
        q.admit(f)
    incoming = frame("anchor", i=3)
    a = q.admit(incoming)
    assert a.status == "dropped_queue_full"
    assert a.evicted == ()
    assert incoming.image is None
    assert q.queued_ids() == [f.frame_id for f in olds]


def test_equal_priority_drop_oldest_policy() -> None:
    q = make_queue(Clock(), full_policy="drop_oldest")
    olds = [frame("changed", i=i) for i in range(3)]
    for f in olds:
        q.admit(f)
    incoming = frame("changed", i=3)
    a = q.admit(incoming)
    assert a.status == "queued" and a.evicted == (olds[0],)
    assert q.queued_ids()[-1] == incoming.frame_id


def test_equal_priority_drop_new_policy() -> None:
    q = make_queue(Clock(), full_policy="drop_new")
    olds = [frame("changed", i=i) for i in range(3)]
    for f in olds:
        q.admit(f)
    incoming = frame("changed", i=3)
    a = q.admit(incoming)
    assert a.status == "dropped_queue_full" and a.evicted == ()
    assert q.queued_ids() == [f.frame_id for f in olds]


def test_anchors_only_queue_with_incoming_anchor_follows_policy() -> None:
    q = make_queue(Clock(), full_policy="drop_oldest")
    olds = [frame("anchor", i=i) for i in range(3)]
    for f in olds:
        q.admit(f)
    a = q.admit(frame("anchor", i=3))
    assert a.status == "queued" and a.evicted == (olds[0],)


def test_duplicate_frame_id_is_not_queued_twice() -> None:
    q = make_queue(Clock())
    f = frame()
    q.admit(f)
    with pytest.raises(ValueError, match="already queued"):
        q.admit(f)


def test_rejects_unselected_reason() -> None:
    q = make_queue(Clock())
    with pytest.raises(ValueError, match="reason"):
        q.admit(frame("duplicate"))


# ---------------------------------------------------------------- dispatch order and expiry


def test_dispatch_is_fifo() -> None:
    clock = Clock()
    q = make_queue(clock, cap_per_min=60, max_in_flight=3)
    fs = [frame("anchor", i=0), frame("changed", i=1), frame("anchor", i=2)]
    for f in fs:
        q.admit(f)
    order = []
    for _ in range(3):
        d = q.take_next()
        assert d.frame is not None
        order.append(d.frame.frame_id)
        clock.advance(1.0)
    assert order == [f.frame_id for f in fs]


def test_take_next_reports_wait_when_capped_and_none_when_empty() -> None:
    clock = Clock()
    q = make_queue(clock)
    d = q.take_next()
    assert d.frame is None and d.wait_s is None and d.expired == ()
    q.admit(frame(i=0))
    q.admit(frame(i=1))
    assert q.take_next().frame is not None
    d = q.take_next()
    assert d.frame is None and d.wait_s == pytest.approx(6.0)


def test_frames_expire_in_the_queue_and_release_bytes() -> None:
    clock = Clock()
    q = make_queue(clock, expiry_s=90.0)
    old = frame(i=0)
    q.admit(old)
    clock.advance(60.0)
    young = frame(i=1)
    q.admit(young)
    clock.advance(30.1)  # old waited 90.1 s, young 30.1 s
    d = q.take_next()
    assert d.expired == (old,)
    assert old.image is None
    assert d.frame is young


def test_expiry_happens_even_while_capped() -> None:
    clock = Clock()
    q = make_queue(clock, cap_per_min=1, expiry_s=10.0)
    q.admit(frame(i=0))
    q.admit(frame(i=1))
    assert q.take_next().frame is not None
    clock.advance(11.0)
    d = q.take_next()
    assert d.frame is None and len(d.expired) == 1
    assert q.status().queue_depth == 0


def test_in_flight_cap_is_checked_before_a_token_is_taken() -> None:
    clock = Clock()
    q = make_queue(clock, cap_per_min=60, max_in_flight=1)
    a, b = frame(i=0), frame(i=1)
    q.admit(a)
    q.admit(b)
    assert q.take_next().frame is a
    clock.advance(5.0)  # a token is due, but the only slot is busy
    d = q.take_next()
    assert d.frame is None and d.wait_s == float("inf")
    assert q.status().calls_last_min == 1
    q.finish(a, completed=False)
    assert q.take_next().frame is b  # the token was not used up while waiting


def test_expiry_and_status_while_every_slot_is_busy() -> None:
    clock = Clock()
    q = make_queue(clock, cap_per_min=60, max_depth=5, expiry_s=10.0, max_in_flight=2)
    running = [frame(i=0), frame(i=1)]
    for f in running:
        q.admit(f)
    assert q.take_next().frame is running[0]
    clock.advance(1.0)
    assert q.take_next().frame is running[1]
    waiting = [frame(i=2), frame(i=3)]
    for f in waiting:
        q.admit(f)
    s = q.status()
    assert (s.running, s.queue_depth) == (2, 2)
    clock.advance(11.0)
    d = q.take_next()
    assert d.frame is None and d.expired == tuple(waiting)
    assert all(f.image is None for f in waiting)
    s = q.status()
    assert (s.running, s.queue_depth, s.calls_last_min) == (2, 0, 2)
    assert all(f.image is not None for f in running)  # still with the worker


# ---------------------------------------------------------------- status and still_processing


def test_status_counts() -> None:
    clock = Clock()
    q = make_queue(clock, cap_per_min=60, max_depth=10)
    a, b, c = frame(i=0), frame(i=5), frame(i=2)
    for f in (a, b, c):
        q.admit(f)
    s = q.status()
    assert (s.queue_depth, s.running, s.calls_last_min) == (3, 0, 0)
    assert s.latest_completed_captured_at is None

    ra = q.take_next().frame
    clock.advance(1.0)
    rb = q.take_next().frame
    assert ra is a and rb is b
    s = q.status()
    assert (s.queue_depth, s.running, s.calls_last_min) == (1, 2, 2)

    q.finish(rb, completed=True)
    q.finish(ra, completed=False)  # failed: does not move latest_completed
    s = q.status()
    assert s.running == 0
    assert s.latest_completed_captured_at == b.captured_at
    assert a.image is None and b.image is None

    clock.advance(1.0)
    rc = q.take_next().frame
    q.finish(rc, completed=True)  # completed late with an older captured_at
    assert q.status().latest_completed_captured_at == b.captured_at  # never moves backwards

    clock.advance(60.0)
    assert q.status().calls_last_min == 0


def test_status_json_matches_route_12_fields() -> None:
    q = make_queue(Clock())
    assert set(q.status().model_dump(mode="json")) == {
        "queue_depth",
        "running",
        "calls_last_min",
        "latest_completed_captured_at",
    }


def test_pending_for_session_counts_queued_and_running() -> None:
    clock = Clock()
    q = make_queue(clock, cap_per_min=60, max_depth=10)
    other = UUID("00000000-0000-4000-8000-000000000002")
    q.admit(frame(i=0))
    q.admit(frame(i=1, session=other))
    q.admit(frame(i=2))
    running = q.take_next().frame
    assert q.pending_for_session(SESSION) == 2
    assert q.pending_for_session(other) == 1
    q.finish(running, completed=True)
    assert q.pending_for_session(SESSION) == 1


def test_finish_unknown_frame_raises() -> None:
    q = make_queue(Clock())
    with pytest.raises(ValueError, match="not running"):
        q.finish(frame(), completed=True)


# ---------------------------------------------------------------- settings


def test_queue_settings_defaults_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    s = load_settings()
    assert s.queue_max_depth == 10
    assert s.queue_expiry_s == 90.0
    assert s.queue_full_policy == "drop_oldest"
    assert s.queue_max_in_flight == 2
    assert s.worker_timeout_s == 60.0
    q = FrameQueue.from_settings(s, clock=Clock())
    assert q.max_depth == 10 and q.cap_per_min == s.qwen_cap_per_min
    assert q.max_in_flight == 2

    monkeypatch.setenv("QUEUE_MAX_IN_FLIGHT", "0")
    with pytest.raises(SettingsError, match="QUEUE_MAX_IN_FLIGHT"):
        load_settings()
    monkeypatch.setenv("QUEUE_MAX_IN_FLIGHT", "2")
    monkeypatch.setenv("WORKER_TIMEOUT_S", "0")
    with pytest.raises(SettingsError, match="WORKER_TIMEOUT_S"):
        load_settings()
    monkeypatch.setenv("WORKER_TIMEOUT_S", "60")

    monkeypatch.setenv("QUEUE_FULL_POLICY", "drop_new")
    monkeypatch.setenv("QUEUE_MAX_DEPTH", "4")
    s = load_settings()
    assert s.queue_full_policy == "drop_new" and s.queue_max_depth == 4

    monkeypatch.setenv("QUEUE_MAX_DEPTH", "0")
    with pytest.raises(SettingsError, match="QUEUE_MAX_DEPTH"):
        load_settings()
    monkeypatch.setenv("QUEUE_MAX_DEPTH", "4")
    monkeypatch.setenv("QUEUE_FULL_POLICY", "random")
    with pytest.raises(SettingsError, match="QUEUE_FULL_POLICY"):
        load_settings()


# ---------------------------------------------------------------- dispatcher


def test_dispatcher_runs_frames_under_cap_and_reports_expiry() -> None:
    async def scenario() -> None:
        clock = Clock(0.0)
        q = make_queue(clock, cap_per_min=10, max_depth=10, expiry_s=8.0)
        fs = [frame(i=i) for i in range(3)]
        for f in fs:
            q.admit(f)
        handled: list[tuple[UUID, float]] = []
        expired: list[UUID] = []
        stop = asyncio.Event()

        async def handle(f: QueuedFrame) -> bool:
            handled.append((f.frame_id, clock()))
            return True

        async def on_expired(f: QueuedFrame) -> None:
            expired.append(f.frame_id)

        async def fake_sleep(s: float) -> None:
            clock.advance(s)
            if clock() > 30:
                stop.set()
            await asyncio.sleep(0)

        await run_dispatcher(q, handle, on_expired=on_expired, sleep=fake_sleep, stop=stop)
        # 10/min: first at t=0, second at t=6; the third waited > 8 s and expired.
        assert [h[0] for h in handled] == [fs[0].frame_id, fs[1].frame_id]
        assert handled[1][1] - handled[0][1] == pytest.approx(6.0, abs=0.3)
        assert expired == [fs[2].frame_id]
        s = q.status()
        assert s.running == 0 and s.queue_depth == 0
        assert s.latest_completed_captured_at == fs[1].captured_at

    asyncio.run(scenario())


def test_dispatcher_marks_worker_exception_failed_and_keeps_going(caplog) -> None:
    async def scenario() -> None:
        clock = Clock(0.0)
        q = make_queue(clock, cap_per_min=60, max_depth=10)
        a, b = frame(i=0), frame(i=1)
        q.admit(a)
        q.admit(b)
        results: list[UUID] = []
        stop = asyncio.Event()

        async def handle(f: QueuedFrame) -> bool:
            if f is a:
                raise RuntimeError("worker crashed")
            results.append(f.frame_id)
            return True

        async def fake_sleep(s: float) -> None:
            clock.advance(s)
            if clock() > 5:
                stop.set()
            await asyncio.sleep(0)

        await run_dispatcher(q, handle, sleep=fake_sleep, stop=stop)
        assert results == [b.frame_id]
        assert a.image is None
        assert q.status().latest_completed_captured_at == b.captured_at
        assert q.status().running == 0

    with caplog.at_level("WARNING", logger="secondlook_api"):
        asyncio.run(scenario())
    (warning,) = [r for r in caplog.records if r.getMessage() == "frame failed in worker"]
    logged = json.loads(JsonFormatter().format(warning))
    assert logged["logger"] == "secondlook_api.queue"
    assert logged["session_id"] == str(SESSION)
    assert logged["error_type"] == "RuntimeError"
    assert UUID(logged["frame_id"])


def test_dispatcher_times_out_a_worker_that_never_returns() -> None:
    async def scenario() -> None:
        clock = Clock(0.0)
        q = make_queue(clock, cap_per_min=600, max_depth=10, max_in_flight=2)
        fs = [frame(i=i) for i in range(4)]
        for f in fs:
            q.admit(f)
        never = asyncio.Event()
        stop = asyncio.Event()
        peak = 0

        async def handle(f: QueuedFrame) -> bool:
            nonlocal peak
            peak = max(peak, q.status().running)
            await never.wait()  # the worker never answers
            return True

        async def fake_sleep(s: float) -> None:
            clock.advance(s)
            await asyncio.sleep(0.01)  # real time, so the worker deadline can pass
            if q.status().queue_depth == 0 and q.status().running == 0:
                stop.set()

        await asyncio.wait_for(
            run_dispatcher(q, handle, sleep=fake_sleep, stop=stop, worker_timeout_s=0.05), 5
        )
        assert peak <= 2  # never more calls at once than slots
        assert all(f.image is None for f in fs)  # every timed-out frame released its bytes
        s = q.status()
        assert (s.running, s.queue_depth, s.calls_last_min) == (0, 0, 4)
        assert s.latest_completed_captured_at is None  # timeouts are failures

    asyncio.run(scenario())


def test_shutdown_cancels_stuck_workers_and_releases_queued_frames() -> None:
    async def scenario() -> None:
        clock = Clock(0.0)
        q = make_queue(clock, cap_per_min=60, max_depth=10, max_in_flight=2)
        fs = [frame(i=i) for i in range(4)]
        for f in fs:
            q.admit(f)
        stop = asyncio.Event()
        expired: list[UUID] = []

        async def handle(f: QueuedFrame) -> bool:
            await asyncio.Event().wait()  # stuck
            return True

        async def on_expired(f: QueuedFrame) -> None:
            expired.append(f.frame_id)

        async def fake_sleep(s: float) -> None:
            clock.advance(s)
            await asyncio.sleep(0)
            if q.status().running == 2:
                stop.set()

        await asyncio.wait_for(
            run_dispatcher(
                q,
                handle,
                on_expired=on_expired,
                sleep=fake_sleep,
                stop=stop,
                worker_timeout_s=60.0,
                shutdown_timeout_s=0.05,
            ),
            5,
        )
        assert expired == [fs[2].frame_id, fs[3].frame_id]  # never ran: reported, not left queued
        assert all(f.image is None for f in fs)
        s = q.status()
        assert (s.running, s.queue_depth) == (0, 0)

    asyncio.run(scenario())


def test_cancelling_the_dispatcher_runs_the_same_wind_down() -> None:
    """Ade on #78: a cancelled dispatcher task (not ``stop``) must still report queued
    frames, release bytes and cancel running worker calls."""

    async def scenario() -> None:
        clock = Clock(0.0)
        q = make_queue(clock, cap_per_min=60, max_depth=10, max_in_flight=1)
        fs = [frame(i=i) for i in range(3)]
        for f in fs:
            q.admit(f)
        expired: list[UUID] = []
        started = asyncio.Event()
        worker_tasks: list[asyncio.Task] = []

        async def handle(f: QueuedFrame) -> bool:
            worker_tasks.append(asyncio.current_task())
            started.set()
            await asyncio.Event().wait()  # stuck
            return True

        async def on_expired(f: QueuedFrame) -> None:
            expired.append(f.frame_id)

        async def fake_sleep(s: float) -> None:
            clock.advance(s)
            await asyncio.sleep(0)

        task = asyncio.create_task(
            run_dispatcher(q, handle, on_expired=on_expired, sleep=fake_sleep, stop=asyncio.Event())
        )
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert expired == [fs[1].frame_id, fs[2].frame_id]
        assert all(f.image is None for f in fs)
        s = q.status()
        assert (s.running, s.queue_depth) == (0, 0)
        assert all(t.done() for t in worker_tasks)

    asyncio.run(scenario())


def test_on_expired_errors_are_logged_and_the_rest_still_released(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def scenario() -> None:
        clock = Clock(0.0)
        q = make_queue(clock, cap_per_min=60, max_depth=10, expiry_s=5.0)
        fs = [frame(i=i) for i in range(2)]
        for f in fs:
            q.admit(f)
        clock.advance(6.0)
        stop = asyncio.Event()

        async def on_expired(f: QueuedFrame) -> None:
            raise RuntimeError("db down")

        async def fake_sleep(s: float) -> None:
            clock.advance(s)
            stop.set()
            await asyncio.sleep(0)

        async def handle(f: QueuedFrame) -> bool:
            return True

        await run_dispatcher(q, handle, on_expired=on_expired, sleep=fake_sleep, stop=stop)
        assert all(f.image is None for f in fs)

    with caplog.at_level("WARNING", logger="secondlook_api"):
        asyncio.run(scenario())
    warnings = [r for r in caplog.records if r.getMessage() == "could not record expired frame"]
    assert len(warnings) == 2
    for warning in warnings:
        logged = json.loads(JsonFormatter().format(warning))
        assert logged["logger"] == "secondlook_api.queue"
        assert logged["session_id"] == str(SESSION)
        assert logged["error_type"] == "RuntimeError"
        assert UUID(logged["frame_id"])
