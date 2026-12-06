"""Write path against Postgres (M2-INT-04, §12.2 cases 2-5 and 9).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Resets and
uses the ``test`` schema only. The offline versions are in tests/api/test_write_path.py.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import db_migrate
import pytest
from pydantic import SecretStr
from secondlook_api.sessions import FrameRecord
from secondlook_api.store.frames import PgSessionStore
from secondlook_api.store.pg import Pg
from secondlook_api.store.writes import PgWriteStore
from secondlook_shared.contracts import FrameAnalysis, VisionSighting

pytestmark = pytest.mark.db

T0 = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)


@pytest.fixture
def stores():
    assert db_migrate.run("test", reset=True) == 0
    pg = Pg(SecretStr(db_migrate.database_url()), schema="test")
    with pg.connection() as c:
        room = c.execute("INSERT INTO rooms (name) VALUES ('Living room') RETURNING room_id")
        room_id = room.fetchone()[0]
    sessions, writes = PgSessionStore(pg), PgWriteStore(pg)
    session = sessions.create_session(T0 - timedelta(minutes=1))
    yield pg, sessions, writes, session.session_id, room_id
    pg.close()


def frame(sessions, session_id, seconds):
    f = FrameRecord(uuid4(), session_id, T0 + timedelta(seconds=seconds), "queued")
    assert sessions.claim_frame(f) and not sessions.claim_frame(f)  # §7.6.1 claim
    return f


def done(f, *sightings, status="completed"):
    return FrameAnalysis(
        frame_id=f.frame_id,
        session_id=f.session_id,
        captured_at=f.captured_at,
        status=status,
        room_match_score=0.7,
        refs_version=0,
        model="live-test",
        sightings=list(sightings),
    )


def rows(pg):
    with pg.connection() as c:
        return c.execute(
            "SELECT location, first_seen_at, last_seen_at FROM sightings ORDER BY first_seen_at, location"
        ).fetchall()


def test_cases_2_to_5_and_9(stores) -> None:
    pg, sessions, writes, sid, room = stores

    def keys(location="on the couch"):
        return VisionSighting(item="keys", room_id=room, location=location)

    a, late, b = frame(sessions, sid, 0), frame(sessions, sid, 4), frame(sessions, sid, 8)
    # Case 2: two same-label items in one frame are two rows.
    assert writes.record_analysis(done(a, keys(), keys("on the table")), 5)
    assert len(rows(pg)) == 2
    # Consecutive frame, same place: merges (last_seen moves, first_seen stays).
    assert writes.record_analysis(done(b, keys()), 5)
    couch = [r for r in rows(pg) if r[0] == "on the couch"]
    assert couch == [("on the couch", a.captured_at, b.captured_at)]
    # Case 3: retrying a completed frame writes nothing.
    assert writes.record_analysis(done(b, keys()), 5) is False
    assert len(rows(pg)) == 2
    # Case 4: an older frame completing late leaves last_seen_at unchanged.
    assert writes.record_analysis(done(late, keys()), 5)
    assert ("on the couch", a.captured_at, b.captured_at) in rows(pg)
    # Case 5: moved couch -> shelf keeps history.
    c = frame(sessions, sid, 10)
    assert writes.record_analysis(done(c, keys("on the shelf")), 5)
    locations = [r[0] for r in rows(pg)]
    assert "on the couch" in locations and "on the shelf" in locations
    # Case 9: a worker crash is failed, not an empty completed frame.
    d = frame(sessions, sid, 12)
    assert writes.record_failure(d.frame_id, "RuntimeError", 9)
    assert sessions.get_frame(d.frame_id).status == "failed"
    assert sessions.counts(sid) == {"frames_received": 5, "frames_analyzed": 4, "frames_pending": 0}
    # Stale sweep (yosief2007 on #102): only frames older than the cutoff are touched.
    e = frame(sessions, sid, 14)
    assert writes.fail_stale(datetime.now(UTC) - timedelta(hours=1)) == 0
    assert writes.fail_stale(datetime.now(UTC) + timedelta(seconds=1)) == 1
    assert sessions.get_frame(e.frame_id).status == "failed"


@pytest.mark.parametrize(
    ("same_room", "tentative", "expected", "count"),
    [(True, False, False, 1), (True, True, True, 1), (False, False, True, 2)],
)
def test_pg_merge_confirms_only_a_matching_room(stores, same_room, tentative, expected, count):
    pg, sessions, writes, sid, room = stores
    later_room = room
    if not same_room:
        with pg.connection() as conn:
            later_room = conn.execute(
                "INSERT INTO rooms (name) VALUES ('Kitchen') RETURNING room_id"
            ).fetchone()[0]
    first, later = frame(sessions, sid, 0), frame(sessions, sid, 2)
    initial = VisionSighting(
        item="keys", location="on the couch", room_id=room, room_tentative=True
    )
    new = VisionSighting(
        item="keys", location="on the couch", room_id=later_room, room_tentative=tentative
    )

    assert writes.record_analysis(done(first, initial), 5)
    assert writes.record_analysis(done(later, new), 5)
    with pg.connection() as conn:
        entries = conn.execute(
            "SELECT frame_id, room_id, room_tentative FROM sightings ORDER BY first_seen_at"
        ).fetchall()

    assert len(entries) == count
    assert entries[0] == (first.frame_id, room, expected)


def test_room_deleted_during_analysis_keeps_the_frame(stores) -> None:
    """Yosief on #129: a result naming a room deleted after analysis started still
    completes; that sighting's room is unset and other sightings are kept."""
    pg, sessions, writes, sid, room = stores
    f = frame(sessions, sid, 0)
    with pg.connection() as c:
        c.execute("DELETE FROM rooms WHERE room_id = %(r)s", {"r": room})
    keys = VisionSighting(item="keys", room_id=room, room_tentative=True, location="on the couch")
    wallet = VisionSighting(item="wallet", room_id=None, location="by the door")
    assert writes.record_analysis(done(f, keys, wallet), 5)
    with pg.connection() as c:
        got = c.execute(
            "SELECT item, room_id, room_tentative FROM sightings ORDER BY item"
        ).fetchall()
        status = c.execute(
            "SELECT status::text FROM frames WHERE frame_id = %(f)s", {"f": f.frame_id}
        ).fetchone()[0]
    assert got == [("keys", None, False), ("wallet", None, False)]
    assert status == "completed"


def test_prune_frames_keeps_referenced_and_open_session_frames(stores) -> None:
    """§7.6.7 retention (#146): only terminal, unreferenced frames of ended sessions go."""
    _pg, sessions, writes, sid, room = stores
    keys = VisionSighting(item="keys", room_id=room, location="on the couch")
    kept, merged, empty, failed, running = (frame(sessions, sid, i * 2) for i in range(5))
    assert writes.record_analysis(done(kept, keys), 5)
    assert writes.record_analysis(done(merged, keys), 5)  # referenced as last_frame_id
    assert writes.record_analysis(done(empty), 5)
    assert writes.record_failure(failed.frame_id, "model error", 5)
    writes.mark(running.frame_id, "running")
    other = sessions.create_session(T0)
    open_frame = frame(sessions, other.session_id, 1)
    sessions.set_frame_status(open_frame.frame_id, "skipped_blurry")
    sessions.close_session(sid, T0 + timedelta(seconds=30))

    assert writes.prune_frames(T0) == 0  # ended after the cutoff: still in the retry window
    assert writes.prune_frames(T0 + timedelta(minutes=10)) == 2
    for f in (empty, failed):
        assert sessions.get_frame(f.frame_id) is None
    for f in (kept, merged, running, open_frame):
        assert sessions.get_frame(f.frame_id) is not None
    assert writes.prune_frames(T0 + timedelta(minutes=10)) == 0


def test_set_frame_status_never_moves_a_frame_back_to_queued(stores) -> None:
    """#147 (Ade on #160): intake's post-admit 'queued' write keeps a later status and
    still records is_anchor; any other status is written as usual."""
    _pg, sessions, _writes, sid, _room = stores
    done_frame, fresh = frame(sessions, sid, 0), frame(sessions, sid, 2)
    sessions.set_frame_status(done_frame.frame_id, "completed")
    sessions.set_frame_status(done_frame.frame_id, "queued", is_anchor=True)
    got = sessions.get_frame(done_frame.frame_id)
    assert (got.status, got.is_anchor) == ("completed", True)
    sessions.set_frame_status(fresh.frame_id, "skipped_blurry", is_anchor=False)
    assert sessions.get_frame(fresh.frame_id).status == "skipped_blurry"
