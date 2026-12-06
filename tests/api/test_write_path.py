"""Write path (M2-INT-04, MASTER_SPEC §7.6, §12.2 cases 2-5 and 9). Mocks only.

The merge rule is tested pure (store/merge.py) and through ``MemoryWriteStore``; the
worker loop runs in the app lifespan with a scripted vision provider. The Postgres
store is checked offline here (SQL parses; terminal frames write nothing) and live in
tests/db/test_write_path_live.py (``db`` marker).
"""

import asyncio
import base64
import io
import json
import logging
import time
import types
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pglast
import pytest
from fastapi.testclient import TestClient
from secondlook_api import providers, worker
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.intake import SessionScreening, StubScreeningState, stub_screen
from secondlook_api.logs import LOGGER_NAME, JsonFormatter
from secondlook_api.queue import FrameQueue, QueuedFrame
from secondlook_api.sessions import FrameRecord, MemorySessionStore
from secondlook_api.store import frames as frames_sql
from secondlook_api.store import writes as writes_sql
from secondlook_api.store.merge import (
    ExistingSighting,
    Insert,
    Merge,
    location_norm,
    plan_writes,
)
from secondlook_api.store.pg import StorageUnavailable
from secondlook_api.store.writes import MemoryWriteStore, PgWriteStore
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import FrameAnalysis, VisionSighting

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
JPEG = b"\xff\xd8\xff\xe0synthetic"
T0 = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
LIVING, KITCHEN = uuid4(), uuid4()


def vs(item="keys", location="on the couch", room=LIVING, detail=None) -> VisionSighting:
    return VisionSighting(item=item, detail=detail, room_id=room, location=location)


def analysis(frame: FrameRecord, *sightings: VisionSighting, status="completed") -> FrameAnalysis:
    return FrameAnalysis(
        frame_id=frame.frame_id,
        session_id=frame.session_id,
        captured_at=frame.captured_at,
        status=status,
        room_match_score=0.8,
        refs_version=0,
        model="scripted",
        sightings=list(sightings),
        error="worker said no" if status == "failed" else None,
    )


# ---------------------------------------------------------------- pure merge rule

SID, PREV, NEW = uuid4(), uuid4(), uuid4()


def old(**kw) -> ExistingSighting:
    base = {
        "sighting_id": uuid4(),
        "session_id": SID,
        "item": "keys",
        "detail": None,
        "room_id": LIVING,
        "location_norm": "on the couch",
        "frame_id": PREV,
        "last_frame_id": PREV,
        "last_seen_at": T0,
    }
    base.update(kw)
    return ExistingSighting(**base)


def plan(new, existing, *, at=T0 + timedelta(seconds=2), prev=PREV):
    return plan_writes(
        new, existing, frame_id=NEW, session_id=SID, captured_at=at, previous_frame_id=prev
    )


def test_same_glance_in_consecutive_frames_merges() -> None:
    row = old()
    assert plan([vs(location="On  the Couch")], [row]) == [
        Merge(row.sighting_id, confirms_room=True)
    ]


@pytest.mark.parametrize(
    ("change", "new"),
    [
        ({"session_id": uuid4()}, vs()),
        ({"item": "wallet"}, vs()),
        ({}, vs(room=KITCHEN)),
        ({"room_id": None}, vs(room=None)),  # unknown room never merges
        ({}, vs(location="on the shelf")),
        ({}, vs(detail="silver ring")),
        ({"last_seen_at": T0 - timedelta(seconds=61)}, vs()),
        ({"last_frame_id": uuid4()}, vs()),  # not the previous analyzed frame
        ({"frame_id": NEW, "last_frame_id": NEW}, vs()),  # same frame
    ],
)
def test_any_failed_condition_inserts(change: dict, new: VisionSighting) -> None:
    out = plan([new], [old(**change)])
    assert len(out) == 1 and isinstance(out[0], Insert)


def test_no_previous_frame_inserts() -> None:
    assert isinstance(plan([vs()], [old()], prev=None)[0], Insert)


def test_case2_two_same_label_items_in_one_frame_are_two_rows() -> None:
    out = plan([vs(location="on the couch"), vs(location="on the couch")], [old()])
    assert isinstance(out[0], Merge) and isinstance(out[1], Insert)  # a row merges once
    fresh = plan([vs(), vs()], [])
    assert [type(w) for w in fresh] == [Insert, Insert]


def test_glance_gap_splits_a_return_after_25_seconds() -> None:
    """yosief2007 (r4815673515): same item and place 25 s apart are two glances."""
    assert isinstance(plan([vs()], [old()], at=T0 + timedelta(seconds=25))[0], Insert)
    assert isinstance(plan([vs()], [old()], at=T0 + timedelta(seconds=13))[0], Insert)


def test_still_item_seen_at_each_10_second_anchor_stays_one_row() -> None:
    row = old()
    assert plan([vs()], [row], at=T0 + timedelta(seconds=10)) == [
        Merge(row.sighting_id, confirms_room=True)
    ]


def test_location_norm() -> None:
    assert location_norm("  On the   Couch ") == "on the couch"


# ---------------------------------------------------------------- memory store (§12.2)


class Scene:
    def __init__(self) -> None:
        self.sessions = MemorySessionStore()
        self.writes = MemoryWriteStore(self.sessions)
        self.session = self.sessions.create_session(T0 - timedelta(minutes=1))

    def frame(self, seconds: float) -> FrameRecord:
        f = FrameRecord(
            frame_id=uuid4(),
            session_id=self.session.session_id,
            captured_at=T0 + timedelta(seconds=seconds),
            status="queued",
        )
        assert self.sessions.claim_frame(f)
        return f

    def rows(self, item="keys"):
        return sorted(
            (s for s in self.writes.sightings.values() if s.item == item),
            key=lambda s: s.first_seen_at,
        )


def test_consecutive_frames_merge_and_first_seen_never_changes() -> None:
    s = Scene()
    a, b = s.frame(0), s.frame(2)
    assert s.writes.record_analysis(analysis(a, vs()), 5)
    assert s.writes.record_analysis(analysis(b, vs()), 5)
    (row,) = s.rows()
    assert (row.first_seen_at, row.last_seen_at) == (a.captured_at, b.captured_at)
    assert row.frame_id == a.frame_id and row.last_frame_id == b.frame_id
    assert s.sessions.get_frame(b.frame_id).status == "completed"


@pytest.mark.parametrize(
    ("room", "tentative", "initial_tentative", "expected", "count"),
    [
        (LIVING, False, True, False, 1),
        (LIVING, True, True, True, 1),
        (KITCHEN, False, True, True, 2),
        (LIVING, True, False, False, 1),
    ],
)
def test_memory_merge_preserves_or_confirms_room(
    room, tentative, initial_tentative, expected, count
):
    scene = Scene()
    first, later = scene.frame(0), scene.frame(2)
    initial = vs().model_copy(update={"room_tentative": initial_tentative})
    new = VisionSighting(
        item="keys", location=initial.location, room_id=room, room_tentative=tentative
    )

    assert scene.writes.record_analysis(analysis(first, initial), 5)
    assert scene.writes.record_analysis(analysis(later, new), 5)

    rows = scene.rows()
    assert len(rows) == count
    assert rows[0].frame_id == first.frame_id
    assert rows[0].room_id == LIVING
    assert rows[0].room_tentative is expected


def test_case3_retry_of_the_same_frame_adds_no_rows() -> None:
    s = Scene()
    a = s.frame(0)
    assert s.writes.record_analysis(analysis(a, vs(), vs(item="wallet")), 5)
    before = dict(s.writes.sightings)
    assert s.writes.record_analysis(analysis(a, vs(), vs(item="wallet")), 5) is False
    assert s.writes.record_failure(a.frame_id, "late crash", 5) is False
    assert s.writes.sightings == before and s.sessions.get_frame(a.frame_id).status == "completed"


def test_case4_older_frame_completing_late_keeps_last_seen() -> None:
    s = Scene()
    a, late, b = s.frame(0), s.frame(4), s.frame(8)
    s.writes.record_analysis(analysis(a, vs()), 5)
    s.writes.record_analysis(analysis(b, vs()), 5)  # a is the previous analyzed frame: merge
    (row,) = s.rows()
    assert row.last_seen_at == b.captured_at
    s.writes.record_analysis(analysis(late, vs()), 5)
    first = s.writes.sightings[row.sighting_id]
    assert first.last_seen_at == b.captured_at and first.first_seen_at == a.captured_at
    assert len(s.rows()) == 2  # the late frame is kept as its own sighting


def test_case5_item_moves_couch_to_shelf_keeps_history() -> None:
    s = Scene()
    a, b, c = s.frame(0), s.frame(2), s.frame(4)
    s.writes.record_analysis(analysis(a, vs(location="on the couch")), 5)
    s.writes.record_analysis(analysis(b, vs(location="on the shelf")), 5)
    s.writes.record_analysis(analysis(c, vs(location="on the shelf")), 5)
    couch, shelf = s.rows()
    assert couch.location == "on the couch" and couch.last_seen_at == a.captured_at
    assert shelf.location == "on the shelf" and shelf.last_seen_at == c.captured_at


def test_case2_same_label_twice_in_one_frame() -> None:
    s = Scene()
    a = s.frame(0)
    s.writes.record_analysis(
        analysis(a, vs(location="on the couch"), vs(location="on the table")), 5
    )
    assert len(s.rows()) == 2


def test_case9_failure_is_failed_not_empty() -> None:
    s = Scene()
    a, b = s.frame(0), s.frame(2)
    assert s.writes.record_failure(a.frame_id, "RuntimeError", 7)
    assert s.sessions.get_frame(a.frame_id).status == "failed" and s.writes.sightings == {}
    # An empty completed result is different: completed with no rows.
    assert s.writes.record_analysis(analysis(b), 5)
    assert s.sessions.get_frame(b.frame_id).status == "completed"


def test_skipped_frame_between_breaks_continuity() -> None:
    s = Scene()
    a, gap, b = s.frame(0), s.frame(2), s.frame(4)
    s.writes.record_analysis(analysis(a, vs()), 5)
    s.writes.record_analysis(analysis(gap), 5)  # analyzed, item not seen
    s.writes.record_analysis(analysis(b, vs()), 5)
    assert len(s.rows()) == 2


# ---------------------------------------------------------------- worker loop


class ScriptedVision:
    def __init__(self, script=None, delay=0.0) -> None:
        self.script = list(script or [])
        self.delay = delay
        self.calls = 0

    def analyze_frame(self, image, frame_id, session_id, captured_at, refs_version):
        self.calls += 1
        time.sleep(self.delay)
        step = self.script.pop(0) if self.script else "keys"
        if isinstance(step, Exception):
            raise step
        if step == "wrong-id":
            frame_id = uuid4()
        sightings = [] if step in ("empty", "failed") else [vs(room=None)]
        return FrameAnalysis(
            frame_id=frame_id,
            session_id=session_id,
            captured_at=captured_at,
            status="failed" if step == "failed" else "completed",
            room_match_score=None,
            refs_version=refs_version,
            model="scripted",
            sightings=sightings,
            error="model error" if step == "failed" else None,
        )

    def embed_images(self, images):
        return [[0.0] * 384 for _ in images]


def run_frames(script, *, n=1, delay=0.0, **settings):
    """Start the app (lifespan runs the dispatcher), upload n frames, wait for them."""
    app = create_app(load_settings(demo_token=TOKEN, qwen_cap_per_min=600, **settings))
    app.state.screening = SessionScreening(stub_screen, StubScreeningState)
    vision = ScriptedVision(script, delay)
    app.state.vision = vision
    store = app.state.session_store
    with TestClient(app) as client:
        sid = client.post(f"{API_PREFIX}/vision/sessions", headers=AUTH).json()["session_id"]
        ids = []
        for i in range(n):
            fid = str(uuid4())
            ids.append(UUID(fid))
            r = client.post(
                f"{API_PREFIX}/vision/frames",
                data={
                    "session_id": sid,
                    "frame_id": fid,
                    "captured_at": (datetime.now(UTC) - timedelta(seconds=30 - i)).isoformat(),
                },
                files={"image": ("f.jpg", JPEG + bytes([i]), "image/jpeg")},
                headers=AUTH,
            )
            assert r.json()["status"] == "queued", r.text
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if all(store.get_frame(f).status not in ("queued", "running") for f in ids):
                break
            time.sleep(0.02)
        statuses = [store.get_frame(f).status for f in ids]
        info = client.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    return statuses, app.state.write_store, vision, info


def test_worker_completes_frames_and_writes_sightings() -> None:
    statuses, writes, vision, info = run_frames(["keys", "keys", "empty"], n=3)
    assert statuses == ["completed"] * 3 and vision.calls == 3
    assert len(writes.sightings) == 2  # room unknown never merges
    assert info["frames_analyzed"] == 3 and info["frames_pending"] == 0


def test_worker_retries_once_while_bytes_are_in_memory() -> None:
    statuses, writes, vision, _ = run_frames([RuntimeError("cold"), "keys"])
    assert statuses == ["completed"] and vision.calls == 2 and len(writes.sightings) == 1


def test_worker_failing_twice_is_failed_not_empty() -> None:
    statuses, writes, vision, _ = run_frames([RuntimeError("a"), RuntimeError("b")])
    assert statuses == ["failed"] and vision.calls == 2 and writes.sightings == {}
    assert next(iter(writes.errors.values())) == "RuntimeError"


@pytest.mark.parametrize(
    ("script", "outcome", "error_type", "calls"),
    [
        (["keys"], "completed", None, 1),
        (
            [RuntimeError("vision private text"), RuntimeError("vision private text")],
            "failed",
            "RuntimeError",
            2,
        ),
        (["failed"], "failed", "VisionReportedFailure", 1),
        (["keys"], "not_written", None, 1),
        (["keys"], "cancelled", None, 0),
    ],
)
def test_frame_log_is_structured_and_contains_no_media(
    caplog, monkeypatch, script, outcome, error_type, calls
):
    vision = ScriptedVision(script)
    scene = Scene()
    rec = scene.frame(0)
    frame = QueuedFrame(rec.frame_id, rec.session_id, rec.captured_at, True, "anchor", JPEG)

    async def run():
        handle = worker.make_handler(vision, scene.writes, lambda: 0)
        if outcome == "not_written":
            monkeypatch.setattr(scene.writes, "record_analysis", lambda *args: False)
        if outcome != "cancelled":
            assert await handle(frame) is (outcome == "completed")
            return

        entered = asyncio.Event()

        async def pause_analysis(fn, *args):
            if fn == vision.analyze_frame:
                entered.set()
                await asyncio.Future()
            return fn(*args)

        monkeypatch.setattr(worker, "run_in_threadpool", pause_analysis)
        task = asyncio.create_task(handle(frame))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        asyncio.run(run())

    assert vision.calls == calls
    records = [record for record in caplog.records if record.getMessage() == "frame"]
    assert len(records) == 1
    rendered = JsonFormatter().format(records[0])
    entry = json.loads(rendered)
    assert entry["level"] == "INFO"
    assert entry["frame_id"] == str(frame.frame_id)
    assert entry["session_id"] == str(frame.session_id)
    assert entry["stage"] == "analyze"
    assert entry["outcome"] == outcome
    assert isinstance(entry["duration_ms"], int) and entry["duration_ms"] >= 0
    assert entry.get("error_type") == error_type
    for private in (
        "synthetic",
        base64.b64encode(JPEG).decode(),
        "vision private text",
        "model error",
    ):
        assert private not in rendered


def test_worker_does_not_retry_a_timeout() -> None:
    statuses, _, vision, _ = run_frames([providers.VisionCallTimeout("slow"), "keys"])
    assert statuses == ["failed"] and vision.calls == 1


@pytest.mark.parametrize(
    ("fail_at", "calls", "status"), [(0.25, 2, "completed"), (0.375, 1, "failed")]
)
def test_retry_only_if_a_whole_call_still_fits(monkeypatch, fail_at, calls, status) -> None:
    """Yosief on #111, combined with this handler: a non-timeout failure late in the
    budget starts no second call that could outlive the queue slot. On a fake clock
    (the handler's ``time.perf_counter``), so machine load cannot change the result:
    deadline 1.0 s, call 0.5 s, cancel margin 0.25 s; a retry needs 0.75 s left."""
    clock = [0.0]
    monkeypatch.setattr(worker, "time", types.SimpleNamespace(perf_counter=lambda: clock[0]))
    monkeypatch.setattr(providers, "CANCEL_MARGIN_S", 0.25)

    class ClockVision(ScriptedVision):
        def analyze_frame(self, *args):
            clock[0] += fail_at  # the call takes fail_at seconds on the fake clock
            return super().analyze_frame(*args)

    async def scenario():
        sessions = MemorySessionStore()
        writes = MemoryWriteStore(sessions)
        session = sessions.create_session(T0)
        rec = FrameRecord(uuid4(), session.session_id, T0, "queued")
        sessions.claim_frame(rec)
        vision = ClockVision([RuntimeError("crash"), "keys"])
        handle = worker.make_handler(
            vision, writes, lambda: 0, worker_timeout_s=1.0, call_timeout_s=0.5
        )
        await handle(
            QueuedFrame(rec.frame_id, rec.session_id, rec.captured_at, True, "anchor", JPEG)
        )
        return sessions.get_frame(rec.frame_id).status, vision.calls

    assert asyncio.run(scenario()) == (status, calls)


def test_worker_reported_failure_is_failed() -> None:
    statuses, writes, vision, _ = run_frames(["failed"])
    assert statuses == ["failed"] and vision.calls == 1
    assert next(iter(writes.errors.values())) == "model error"


def test_worker_rejects_an_analysis_for_another_frame_without_retrying() -> None:
    statuses, writes, vision, _ = run_frames(["wrong-id", "keys"])
    assert statuses == ["failed"] and writes.sightings == {}
    assert vision.calls == 1  # deterministic mismatch: no second GPU call (Ade on #102)


class FlakyWrites(MemoryWriteStore):
    """Fails the first ``n`` calls of ``record_analysis`` / ``record_failure``."""

    analysis_failures = 0
    failure_failures = 0

    def record_analysis(self, analysis, processing_ms):
        if FlakyWrites.analysis_failures:
            FlakyWrites.analysis_failures -= 1
            raise StorageUnavailable("OperationalError")
        return super().record_analysis(analysis, processing_ms)

    def record_failure(self, frame_id, error, processing_ms):
        if FlakyWrites.failure_failures:
            FlakyWrites.failure_failures -= 1
            raise StorageUnavailable("OperationalError")
        return super().record_failure(frame_id, error, processing_ms)


def run_with_flaky_writes(analysis_failures: int, failure_failures: int):
    FlakyWrites.analysis_failures = analysis_failures
    FlakyWrites.failure_failures = failure_failures

    async def scenario():
        sessions = MemorySessionStore()
        writes = FlakyWrites(sessions)
        session = sessions.create_session(T0)
        rec = FrameRecord(uuid4(), session.session_id, T0, "queued")
        sessions.claim_frame(rec)
        handle = worker.make_handler(ScriptedVision(["keys"]), writes, lambda: 0)
        frame = QueuedFrame(rec.frame_id, rec.session_id, rec.captured_at, True, "anchor", JPEG)
        ok = await handle(frame)
        return ok, sessions, writes, rec, session.session_id

    return asyncio.run(scenario())


def test_transient_write_failure_is_retried_and_pending_clears(monkeypatch) -> None:
    """yosief2007 (r4815673512): inference succeeds, the write fails once."""
    monkeypatch.setattr(worker, "WRITE_RETRY_S", 0.01)
    ok, sessions, writes, rec, sid = run_with_flaky_writes(1, 0)
    assert ok and sessions.get_frame(rec.frame_id).status == "completed"
    assert len(writes.sightings) == 1 and sessions.counts(sid)["frames_pending"] == 0


def test_persistent_write_failure_marks_the_frame_failed(monkeypatch) -> None:
    monkeypatch.setattr(worker, "WRITE_RETRY_S", 0.01)
    ok, sessions, writes, rec, sid = run_with_flaky_writes(2, 0)
    assert not ok and sessions.get_frame(rec.frame_id).status == "failed"
    assert writes.errors[rec.frame_id] == "write failed: StorageUnavailable"
    assert sessions.counts(sid)["frames_pending"] == 0


def test_frame_left_running_by_an_outage_is_swept_to_failed(monkeypatch) -> None:
    monkeypatch.setattr(worker, "WRITE_RETRY_S", 0.01)
    _ok, sessions, writes, rec, sid = run_with_flaky_writes(2, 2)
    assert sessions.get_frame(rec.frame_id).status == "running"  # nothing could be written
    fresh = FrameRecord(uuid4(), sid, T0, "queued")
    sessions.claim_frame(fresh)
    sessions.get_frame(rec.frame_id).received_at -= timedelta(minutes=10)
    swept = asyncio.run(worker.sweep_stale(writes, timedelta(minutes=3)))
    assert swept == 1 and sessions.get_frame(rec.frame_id).status == "failed"
    assert sessions.get_frame(fresh.frame_id).status == "queued"  # a live frame is untouched
    assert sessions.counts(sid)["frames_pending"] == 1


def test_sweep_log_keeps_its_count_through_the_json_formatter(monkeypatch) -> None:
    """The sweep's ``count`` is allow-listed, so the formatted line says how many."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    log = logging.getLogger(LOGGER_NAME)
    log.addHandler(handler)
    monkeypatch.setattr(log, "level", logging.INFO)

    async def run() -> None:
        stop = asyncio.Event()

        async def sweep_once(_writes, _age) -> int:
            stop.set()  # one round only
            return 3

        monkeypatch.setattr(worker, "sweep_stale", sweep_once)
        await worker._sweep_forever(None, timedelta(minutes=3), stop)

    try:
        asyncio.run(run())
    finally:
        log.removeHandler(handler)
    lines = [json.loads(line) for line in stream.getvalue().splitlines() if line]
    swept = [e for e in lines if e["msg"] == "stale frames marked failed"]
    assert len(swept) == 1 and swept[0]["count"] == 3


def test_stale_age_covers_queue_expiry_and_worker_deadline() -> None:
    s = load_settings(queue_expiry_s=90, worker_timeout_s=60)
    assert worker.stale_after(s) == timedelta(seconds=180)


def test_worker_deadline_is_failed() -> None:
    statuses, writes, _, _ = run_frames(["keys"], delay=0.5, worker_timeout_s=0.1)
    assert statuses == ["failed"] and writes.sightings == {}


def test_shutdown_marks_queued_frames_expired() -> None:
    async def scenario() -> list[str]:
        sessions = MemorySessionStore()
        writes = MemoryWriteStore(sessions)
        session = sessions.create_session(T0)
        queue = FrameQueue(cap_per_min=1, max_depth=10, expiry_s=90, full_policy="drop_oldest")
        frames = []
        for i in range(3):
            rec = FrameRecord(uuid4(), session.session_id, T0 + timedelta(seconds=i), "queued")
            sessions.claim_frame(rec)
            frames.append(rec)
            queue.admit(
                QueuedFrame(rec.frame_id, rec.session_id, rec.captured_at, False, "changed", JPEG)
            )
        stop = asyncio.Event()
        task = asyncio.create_task(
            worker.run_dispatcher(
                queue,
                worker.make_handler(ScriptedVision(), writes, lambda: 0),
                on_expired=worker.make_on_expired(writes),
                stop=stop,
                shutdown_timeout_s=1,
            )
        )
        await asyncio.sleep(0.3)  # cap 1/min: one frame runs, two wait
        stop.set()
        await task
        return [sessions.get_frame(f.frame_id).status for f in frames]

    assert sorted(asyncio.run(scenario())) == ["completed", "expired", "expired"]


# ---------------------------------------------------------------- Postgres store offline


def _params(sql: str) -> str:
    import re

    return re.sub(r"%\(\w+\)s", "$1", sql)


@pytest.mark.parametrize(
    "sql",
    [
        getattr(mod, name)
        for mod in (frames_sql, writes_sql)
        for name in dir(mod)
        if name.endswith("_SQL")
    ],
)
def test_store_sql_parses(sql: str) -> None:
    pglast.parse_sql(_params(sql))


class FakeConn:
    def __init__(self, status):
        self.status, self.sql = status, []

    def transaction(self):
        import contextlib

        return contextlib.nullcontext()

    def execute(self, query, params=None):
        self.sql.append(query)
        return self

    def fetchone(self):
        return (self.status,) if self.status else None


class FakePg:
    def __init__(self, conn):
        self.conn = conn

    def connection(self):
        import contextlib

        return contextlib.nullcontext(self.conn)


@pytest.mark.parametrize("status", ["completed", "failed", "expired", None])
def test_pg_store_writes_nothing_for_terminal_or_unknown_frames(status) -> None:
    conn = FakeConn(status)
    s = Scene()
    f = s.frame(0)
    assert PgWriteStore(FakePg(conn)).record_analysis(analysis(f, vs()), 5) is False
    assert conn.sql == [writes_sql.LOCK_FRAME_SQL]


def test_storage_down_on_intake_is_503() -> None:
    app = create_app(load_settings(demo_token=TOKEN))

    class Down(MemorySessionStore):
        def create_session(self, now):
            raise StorageUnavailable("OperationalError")

    app.state.session_store = Down()
    r = TestClient(app).post(f"{API_PREFIX}/vision/sessions", headers=AUTH)
    assert r.status_code == 503 and r.json()["error"]["code"] == "STORAGE_UNAVAILABLE"


# ------------------------------------------- room deleted during analysis (Yosief, #129)


def test_clear_missing_rooms_keeps_live_and_unknown_rooms() -> None:
    gone = uuid4()
    tentative = VisionSighting(item="ring", room_id=gone, room_tentative=True, location="sink")
    out = writes_sql.clear_missing_rooms(
        [vs(room=LIVING), vs(item="wallet", room=None), vs(item="mug", room=gone), tentative],
        {LIVING},
    )
    assert [(s.item, s.room_id, s.room_tentative) for s in out] == [
        ("keys", LIVING, False),
        ("wallet", None, False),
        ("mug", None, False),
        ("ring", None, False),
    ]


def test_memory_store_keeps_sightings_of_a_room_deleted_mid_analysis() -> None:
    live = {LIVING}
    s = Scene()
    s.writes = MemoryWriteStore(s.sessions, room_ids=lambda: live)
    f = s.frame(0)
    # KITCHEN was deleted after the worker matched against it.
    assert s.writes.record_analysis(
        analysis(f, vs(room=KITCHEN), vs(item="wallet", room=None), vs(item="mug")), 5
    )
    assert s.sessions.get_frame(f.frame_id).status == "completed"
    got = {r.item: (r.room_id, r.room_tentative) for r in s.writes.sightings.values()}
    assert got == {"keys": (None, False), "wallet": (None, False), "mug": (LIVING, False)}


class ScriptedConn:
    """Answers the write transaction's reads: frame running, only ``live`` rooms exist."""

    def __init__(self, live) -> None:
        self.live, self.calls, self._rows = set(live), [], []

    def transaction(self):
        import contextlib

        return contextlib.nullcontext()

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if query == writes_sql.LOCK_FRAME_SQL:
            self._rows = [("running",)]
        elif query == writes_sql.LOCK_ROOMS_SQL:
            self._rows = [(r,) for r in params["room_ids"] if r in self.live]
        else:
            self._rows = []
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


def test_pg_store_locks_named_rooms_and_nulls_a_deleted_one() -> None:
    conn = ScriptedConn(live={LIVING})
    f = Scene().frame(0)
    a = analysis(f, vs(room=KITCHEN), vs(item="wallet", room=None), vs(item="mug"))
    assert PgWriteStore(FakePg(conn)).record_analysis(a, 5) is True
    queries = [q for q, _ in conn.calls]
    lock = queries.index(writes_sql.LOCK_ROOMS_SQL)
    assert queries[0] == writes_sql.LOCK_FRAME_SQL and lock < queries.index(
        writes_sql.INSERT_SIGHTING_SQL
    )
    assert sorted(conn.calls[lock][1]["room_ids"], key=str) == sorted([KITCHEN, LIVING], key=str)
    inserted = {
        p["item"]: (p["room_id"], p["room_tentative"])
        for q, p in conn.calls
        if q == writes_sql.INSERT_SIGHTING_SQL
    }
    assert inserted == {"keys": (None, False), "wallet": (None, False), "mug": (LIVING, False)}
    assert queries[-1] == writes_sql.COMPLETE_FRAME_SQL


def test_pg_store_skips_the_room_lock_when_no_room_is_named() -> None:
    conn = ScriptedConn(live=set())
    f = Scene().frame(0)
    assert PgWriteStore(FakePg(conn)).record_analysis(analysis(f, vs(room=None)), 5)
    assert writes_sql.LOCK_ROOMS_SQL not in [q for q, _ in conn.calls]


def test_app_memory_write_store_checks_the_room_store() -> None:
    app = create_app(load_settings(demo_token=TOKEN))
    assert app.state.write_store.room_ids == app.state.room_store.room_ids


# ---------------------------------------------------------------- retention (§7.6.7, #146)


def _retention_scene():
    """A session ended at T0 with one frame of each kind, and an open session."""
    s = Scene()
    keys_frame, merged_frame, empty, failed, running = (s.frame(i * 2) for i in range(5))
    assert s.writes.record_analysis(analysis(keys_frame, vs()), 5)
    assert s.writes.record_analysis(analysis(merged_frame, vs()), 5)  # last_frame_id only
    assert s.writes.record_analysis(analysis(empty), 5)  # completed, no sightings
    assert s.writes.record_failure(failed.frame_id, "model error", 5)
    s.writes.mark(running.frame_id, "running")
    s.sessions.close_session(s.session.session_id, T0)
    other = s.sessions.create_session(T0)
    open_frame = FrameRecord(uuid4(), other.session_id, T0 + timedelta(seconds=1), "queued")
    assert s.sessions.claim_frame(open_frame)
    s.sessions.set_frame_status(open_frame.frame_id, "skipped_blurry")
    return s, keys_frame, merged_frame, empty, failed, running, open_frame


def test_prune_drops_only_unreferenced_terminal_frames_of_ended_sessions() -> None:
    s, keys_frame, merged_frame, empty, failed, running, open_frame = _retention_scene()
    assert s.writes.prune_frames(T0 + timedelta(minutes=1)) == 2
    gone = {f.frame_id for f in (empty, failed)}
    assert all(s.sessions.get_frame(f) is None for f in gone)
    assert not gone & set(s.writes.errors)
    # Kept: referenced by sighting.frame_id / last_frame_id, still running, open session.
    for kept in (keys_frame, merged_frame, running, open_frame):
        assert s.sessions.get_frame(kept.frame_id) is not None
    (row,) = s.rows()
    assert (row.frame_id, row.last_frame_id) == (keys_frame.frame_id, merged_frame.frame_id)
    assert s.writes.prune_frames(T0 + timedelta(minutes=1)) == 0  # idempotent


def test_prune_waits_for_the_retry_window_after_the_session_ends() -> None:
    s, *_ = _retention_scene()
    assert s.writes.prune_frames(T0) == 0  # ended at T0: not strictly before the cutoff
    assert s.writes.prune_frames(T0 - timedelta(minutes=5)) == 0


def test_sweeper_prunes_with_the_stale_age() -> None:
    import dataclasses

    s, _keys, _merged, empty, *_ = _retention_scene()
    # T0 is a fixed test time; move the end into the real past for the sweeper's "now".
    sid = s.session.session_id
    record = s.sessions.get_session(sid)
    past = datetime.now(UTC) - timedelta(minutes=10)
    s.sessions._sessions[sid] = dataclasses.replace(record, ended_at=past)
    assert asyncio.run(worker.prune_frames(s.writes, timedelta(minutes=3))) == 2
    assert s.sessions.get_frame(empty.frame_id) is None


def test_pg_prune_sql_shape() -> None:
    sql = " ".join(writes_sql.PRUNE_FRAMES_SQL.split())
    assert "c.ended_at < %(ended_before)s" in sql
    assert "f.status NOT IN ('queued', 'running')" in sql
    assert "s.frame_id = f.frame_id OR s.last_frame_id = f.frame_id" in sql
