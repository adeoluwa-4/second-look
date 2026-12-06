"""Capture sessions and frame intake (M2-INT-02, MASTER_SPEC §7.1, §7.2 routes 8-12, §7.6.1, §11).

Mocks only: in-memory session store, stand-in or stubbed screening, no GPU or DB.
"""

import contextlib
import threading
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid1, uuid4

import pytest
import starlette.formparsers as starlette_formparsers
from fastapi.testclient import TestClient
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.intake import (
    MAX_FRAME_BYTES,
    OutOfOrder,
    SessionScreening,
    StubScreeningState,
    default_screening,
    stub_screen,
)
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import ScreeningDecision

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
JPEG = b"\xff\xd8\xff\xe0" + b"synthetic-not-a-photo" * 10


def make_client(**overrides) -> TestClient:
    app = create_app(load_settings(demo_token=TOKEN, **overrides))
    # Route tests use the stand-in so synthetic bytes are not decoded; Vision's screen
    # (#73) is exercised through the same SessionScreening boundary below.
    app.state.screening = SessionScreening(stub_screen, StubScreeningState)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client() -> TestClient:
    return make_client()


def start(client: TestClient) -> str:
    r = client.post(f"{API_PREFIX}/vision/sessions", json={}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def upload(
    client: TestClient,
    session_id: str,
    *,
    frame_id: str | None = None,
    captured_at: datetime | str | None = None,
    image: bytes = JPEG,
    content_type: str = "image/jpeg",
):
    when = captured_at if captured_at is not None else datetime.now(UTC)
    data = {
        "session_id": session_id,
        "frame_id": frame_id or str(uuid4()),
        "captured_at": when if isinstance(when, str) else when.isoformat(),
    }
    return client.post(
        f"{API_PREFIX}/vision/frames",
        data=data,
        files={"image": ("frame.jpg", image, content_type)},
        headers=AUTH,
    )


def code(r) -> str:
    return r.json()["error"]["code"]


# ---------------------------------------------------------------- sessions


def test_session_start_info_stop(client: TestClient) -> None:
    sid = start(client)
    info = client.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    assert info["status"] == "open" and info["ended_at"] is None
    assert info["frames_received"] == 0

    assert upload(client, sid).status_code == 202
    stopped = client.post(f"{API_PREFIX}/vision/sessions/{sid}/stop", headers=AUTH)
    assert stopped.status_code == 200
    body = stopped.json()
    assert set(body) == {"session_id", "ended_at", "frames_received", "frames_analyzed"}
    assert body["frames_received"] == 1 and body["frames_analyzed"] == 0

    info = client.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    assert info["status"] == "closed" and info["ended_at"] == body["ended_at"]
    assert info["frames_pending"] == 1  # queued work still finishes after stop


def test_stop_is_idempotent(client: TestClient) -> None:
    sid = start(client)
    first = client.post(f"{API_PREFIX}/vision/sessions/{sid}/stop", headers=AUTH).json()
    second = client.post(f"{API_PREFIX}/vision/sessions/{sid}/stop", headers=AUTH).json()
    assert first["ended_at"] == second["ended_at"]


@pytest.mark.parametrize("path", ["/vision/sessions/{id}", "/vision/sessions/{id}/stop"])
def test_unknown_session_is_404(client: TestClient, path: str) -> None:
    url = API_PREFIX + path.format(id=uuid4())
    r = client.post(url, headers=AUTH) if url.endswith("stop") else client.get(url, headers=AUTH)
    assert r.status_code == 404 and code(r) == "NOT_FOUND"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/vision/sessions"),
        ("get", f"/vision/sessions/{uuid4()}"),
        ("post", "/vision/frames"),
        ("get", "/vision/status"),
    ],
)
def test_routes_need_the_token(client: TestClient, method: str, path: str) -> None:
    r = getattr(client, method)(API_PREFIX + path)
    assert r.status_code == 401 and code(r) == "UNAUTHORIZED"


# ---------------------------------------------------------------- intake statuses


def test_first_frame_is_queued_as_anchor(client: TestClient) -> None:
    sid = start(client)
    fid = str(uuid4())
    r = upload(client, sid, frame_id=fid)
    assert r.status_code == 202
    assert r.json() == {"frame_id": fid, "status": "queued", "is_anchor": True}


def test_duplicate_frame_id_is_already_received_with_no_new_work(client: TestClient) -> None:
    sid = start(client)
    fid = str(uuid4())
    upload(client, sid, frame_id=fid)
    r = upload(client, sid, frame_id=fid)
    assert r.status_code == 202 and r.json()["status"] == "already_received"
    status = client.get(f"{API_PREFIX}/vision/status", headers=AUTH).json()
    assert status["queue_depth"] == 1
    info = client.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    assert info["frames_received"] == 1


def test_retry_after_stop_is_already_received_not_409(client: TestClient) -> None:
    sid = start(client)
    fid = str(uuid4())
    upload(client, sid, frame_id=fid)
    client.post(f"{API_PREFIX}/vision/sessions/{sid}/stop", headers=AUTH)
    r = upload(client, sid, frame_id=fid)
    assert r.status_code == 202 and r.json()["status"] == "already_received"


def test_new_frame_after_stop_is_409(client: TestClient) -> None:
    sid = start(client)
    client.post(f"{API_PREFIX}/vision/sessions/{sid}/stop", headers=AUTH)
    r = upload(client, sid)
    assert r.status_code == 409 and code(r) == "SESSION_CLOSED"


def test_unknown_session_frame_is_404(client: TestClient) -> None:
    r = upload(client, str(uuid4()))
    assert r.status_code == 404 and code(r) == "NOT_FOUND"


def test_queue_full_evicts_the_anchor_for_a_new_view_and_status_counts() -> None:
    client = make_client(queue_max_depth=2, queue_full_policy="drop_new")
    sid = start(client)
    t0 = datetime.now(UTC) - timedelta(minutes=1)
    ids = [str(uuid4()) for _ in range(4)]
    out = [
        upload(client, sid, frame_id=ids[i], captured_at=t0 + timedelta(seconds=i)).json()
        for i in range(4)
    ]
    # Stand-in screening: frame 0 is the anchor, the rest are changed views.
    assert [o["status"] for o in out] == ["queued", "queued", "queued", "dropped_queue_full"]
    store = client.app.state.session_store
    assert store.get_frame(UUID(ids[0])).status == "dropped_queue_full"  # anchor evicted (O6)
    assert store.get_frame(UUID(ids[0])).is_anchor is False
    assert out[3]["is_anchor"] is False
    status = client.get(f"{API_PREFIX}/vision/status", headers=AUTH).json()
    assert status == {
        "queue_depth": 2,
        "running": 0,
        "calls_last_min": 0,
        "latest_completed_captured_at": None,
    }


# ---------------------------------------------------------------- validation (§7.1)


def test_future_time_is_rejected(client: TestClient) -> None:
    sid = start(client)
    r = upload(client, sid, captured_at=datetime.now(UTC) + timedelta(minutes=6))
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"
    assert "future" in r.json()["error"]["message"]


def test_slightly_future_time_is_accepted(client: TestClient) -> None:
    sid = start(client)
    assert (
        upload(client, sid, captured_at=datetime.now(UTC) + timedelta(minutes=4)).status_code == 202
    )


def test_early_time_is_accepted_and_flagged(client: TestClient) -> None:
    sid = start(client)
    fid = str(uuid4())
    r = upload(client, sid, frame_id=fid, captured_at=datetime.now(UTC) - timedelta(minutes=10))
    assert r.status_code == 202
    frame = client.app.state.session_store.get_frame(UUID(fid))
    assert frame.captured_at_flagged


@pytest.mark.parametrize(
    "captured_at", ["2026-12-05T10:00:00", "yesterday", "", "2026-13-40T10:00:00Z"]
)
def test_bad_captured_at_is_400(client: TestClient, captured_at: str) -> None:
    sid = start(client)
    r = upload(client, sid, captured_at=captured_at)
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"


@pytest.mark.parametrize("frame_id", ["not-a-uuid", str(uuid1())])
def test_frame_id_must_be_uuid4(client: TestClient, frame_id: str) -> None:
    sid = start(client)
    r = upload(client, sid, frame_id=frame_id)
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"


def test_non_jpeg_is_415_even_if_declared_jpeg(client: TestClient) -> None:
    sid = start(client)
    r = upload(client, sid, image=b"\x89PNG\r\n\x1a\n" + b"x" * 50, content_type="image/jpeg")
    assert r.status_code == 415 and code(r) == "INVALID_MEDIA"


def test_too_large_is_413(client: TestClient) -> None:
    sid = start(client)
    r = upload(client, sid, image=JPEG[:4] + b"x" * MAX_FRAME_BYTES)
    assert r.status_code == 413 and code(r) == "PAYLOAD_TOO_LARGE"


class _SpoolSpy:
    """Records every temporary file Starlette's multipart parser creates and whether it
    rolled over to disk."""

    def __init__(self) -> None:
        self.created = 0
        self.rolled = 0

    def factory(self):
        spy = self
        base = starlette_formparsers.SpooledTemporaryFile

        class Spied(base):  # type: ignore[misc, valid-type]
            def __init__(self, *args, **kwargs) -> None:
                spy.created += 1
                super().__init__(*args, **kwargs)

            def rollover(self) -> None:
                spy.rolled += 1
                super().rollover()

        return Spied


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_body_is_413_before_parsing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, chunked: bool
) -> None:
    # Yosief on #79: the 413 came after Starlette had spooled the upload to disk (§10).
    spy = _SpoolSpy()
    monkeypatch.setattr(starlette_formparsers, "SpooledTemporaryFile", spy.factory())
    sid = start(client)
    big = JPEG[:4] + b"x" * (2 * 1024 * 1024)  # past Starlette's 1 MB spool size
    boundary = "b0undary"
    body = (
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="image"; filename="frame.jpg"\r\n'
            "Content-Type: image/jpeg\r\n\r\n"
        ).encode()
        + big
        + f"\r\n--{boundary}--\r\n".encode()
    )
    headers = {**AUTH, "Content-Type": f"multipart/form-data; boundary={boundary}"}
    if chunked:  # no Content-Length: the limit is enforced while reading
        content = (body[i : i + 64 * 1024] for i in range(0, len(body), 64 * 1024))
    else:
        content = body
    r = client.post(f"{API_PREFIX}/vision/frames", content=content, headers=headers)
    assert r.status_code == 413 and code(r) == "PAYLOAD_TOO_LARGE"
    assert r.headers["X-Request-ID"] == r.json()["error"]["request_id"]
    assert spy.created == 0 and spy.rolled == 0
    assert client.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).status_code == 200


def test_frame_within_the_body_limit_is_never_spooled_to_disk(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = _SpoolSpy()
    monkeypatch.setattr(starlette_formparsers, "SpooledTemporaryFile", spy.factory())
    sid = start(client)
    r = upload(client, sid, image=JPEG[:4] + b"x" * (MAX_FRAME_BYTES - 4))
    assert r.status_code == 202
    assert spy.created == 1 and spy.rolled == 0


def test_exactly_300kb_is_accepted(client: TestClient) -> None:
    sid = start(client)
    r = upload(client, sid, image=JPEG[:4] + b"x" * (MAX_FRAME_BYTES - 4))
    assert r.status_code == 202


def test_missing_image_is_400(client: TestClient) -> None:
    sid = start(client)
    r = client.post(
        f"{API_PREFIX}/vision/frames",
        data={
            "session_id": sid,
            "frame_id": str(uuid4()),
            "captured_at": datetime.now(UTC).isoformat(),
        },
        headers=AUTH,
    )
    assert r.status_code == 400 and code(r) == "INVALID_INPUT"


def test_errors_never_echo_image_bytes(client: TestClient) -> None:
    sid = start(client)
    r = upload(client, sid, image=b"SECRET-BYTES-MARKER" * 3)
    assert "SECRET-BYTES-MARKER" not in r.text


# ---------------------------------------------------------------- screening rules (#64 / #73)


class ScriptedScreen:
    """Returns queued decisions; records calls and concurrency."""

    def __init__(self, decisions: list[ScreeningDecision | Exception]) -> None:
        self.decisions = list(decisions)
        self.calls: list[datetime] = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def __call__(self, image: bytes, captured_at: datetime, state) -> ScreeningDecision:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append(captured_at)
            d = (
                self.decisions.pop(0)
                if self.decisions
                else ScreeningDecision(selected=True, reason="changed", is_anchor=False)
            )
            if isinstance(d, Exception):
                raise d
            return d
        finally:
            with self._lock:
                self.active -= 1


def client_with(screen: ScriptedScreen) -> TestClient:
    c = make_client()
    c.app.state.screening = SessionScreening(screen, StubScreeningState)
    return c


def test_blurry_skip_never_reports_anchor() -> None:
    screen = ScriptedScreen([ScreeningDecision(selected=False, reason="blurry", is_anchor=True)])
    c = client_with(screen)
    sid = start(c)
    fid = str(uuid4())
    r = upload(c, sid, frame_id=fid)
    assert r.json() == {"frame_id": fid, "status": "skipped_blurry", "is_anchor": False}
    assert c.app.state.session_store.get_frame(UUID(fid)).is_anchor is False
    assert c.get(f"{API_PREFIX}/vision/status", headers=AUTH).json()["queue_depth"] == 0


def test_duplicate_skip() -> None:
    c = client_with(
        ScriptedScreen([ScreeningDecision(selected=False, reason="duplicate", is_anchor=False)])
    )
    sid = start(c)
    assert upload(c, sid).json()["status"] == "skipped_duplicate"


def test_late_frame_is_accepted_without_screening() -> None:
    screen = ScriptedScreen([])
    c = client_with(screen)
    sid = start(c)
    t = datetime.now(UTC) - timedelta(seconds=30)
    assert upload(c, sid, captured_at=t).json()["status"] == "queued"
    late = upload(c, sid, captured_at=t - timedelta(seconds=5))
    assert late.status_code == 202
    assert late.json()["status"] == "skipped_duplicate" and late.json()["is_anchor"] is False
    assert screen.calls == [t]  # the late frame never reached screen()
    # The next in-order frame is screened again.
    assert upload(c, sid, captured_at=t + timedelta(seconds=1)).json()["status"] == "queued"


def test_unexpected_screening_error_releases_the_claim_for_a_retry() -> None:
    # Yosief on #79: a 500 used to leave the frame claimed and "pending" with an empty
    # queue, and the retry answered already_received.
    c = client_with(ScriptedScreen([RuntimeError("screening bug")]))
    sid = start(c)
    fid = str(uuid4())
    t = datetime.now(UTC)
    r = upload(c, sid, frame_id=fid, captured_at=t)
    assert r.status_code == 500 and code(r) == "INTERNAL"
    assert c.app.state.session_store.get_frame(UUID(fid)) is None
    info = c.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    assert info["frames_pending"] == 0
    retry = upload(c, sid, frame_id=fid, captured_at=t)
    assert retry.status_code == 202 and retry.json()["status"] == "queued"
    assert c.get(f"{API_PREFIX}/vision/status", headers=AUTH).json()["queue_depth"] == 1
    info = c.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    assert info["frames_pending"] == 1


def test_undecodable_image_is_415() -> None:
    c = client_with(ScriptedScreen([ValueError("image must contain decodable bytes")]))
    sid = start(c)
    r = upload(c, sid)
    assert r.status_code == 415 and code(r) == "INVALID_MEDIA"


def test_sessions_have_separate_order() -> None:
    screen = ScriptedScreen([])
    c = client_with(screen)
    a, b = start(c), start(c)
    t = datetime.now(UTC) - timedelta(seconds=30)
    upload(c, a, captured_at=t)
    # Older than session a's frame, but b has its own order.
    assert upload(c, b, captured_at=t - timedelta(seconds=10)).json()["status"] == "queued"


def test_one_session_is_screened_one_frame_at_a_time() -> None:
    import time

    class Slow(ScriptedScreen):
        def __call__(self, image, captured_at, state):
            with self._lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            time.sleep(0.02)
            with self._lock:
                self.active -= 1
            return ScreeningDecision(selected=True, reason="changed", is_anchor=False)

    screen = Slow([])
    screening = SessionScreening(screen, StubScreeningState)
    sid = uuid4()
    t0 = datetime.now(UTC)
    threads = [
        threading.Thread(target=lambda i=i: _swallow(screening, sid, t0 + timedelta(seconds=i)))
        for i in range(6)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert screen.max_active == 1


def _swallow(screening: SessionScreening, sid: UUID, when: datetime) -> None:
    with contextlib.suppress(OutOfOrder):
        screening.screen(sid, JPEG, when)


def test_concurrent_uploads_of_one_frame_claim_once(client: TestClient) -> None:
    sid = start(client)
    fid = str(uuid4())
    results: list[str] = []

    def send() -> None:
        results.append(upload(client, sid, frame_id=fid).json()["status"])

    threads = [threading.Thread(target=send) for _ in range(5)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(results).count("queued") == 1
    assert results.count("already_received") == 4


def test_stub_screen_anchors_every_10_seconds() -> None:
    state = StubScreeningState()
    t = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    flags = [
        stub_screen(JPEG, t + timedelta(seconds=s), state).is_anchor for s in (0, 3, 9, 10, 15, 21)
    ]
    assert flags == [True, False, False, True, False, True]


def test_default_screening_uses_vision_when_installed_else_stand_in() -> None:
    screen, new_state = default_screening()
    try:
        from secondlook_vision.screening import ScreeningState
        from secondlook_vision.screening import screen as vision_screen
    except ImportError:
        assert (screen, new_state) == (stub_screen, StubScreeningState)
    else:
        assert (screen, new_state) == (vision_screen, ScreeningState)


# ---------------------------------------------------------------- store off the event loop (#147)


def test_slow_store_does_not_block_health() -> None:
    """The Postgres store is synchronous; intake runs it in the threadpool, so a slow
    store call during an upload never stalls the event loop (a concurrent /health)."""
    import time

    from secondlook_api.sessions import MemorySessionStore

    entered, release = threading.Event(), threading.Event()

    class SlowStore(MemorySessionStore):
        def get_session(self, session_id):
            if not entered.is_set():
                entered.set()
                release.wait(5)  # stands in for a slow database round trip
            return super().get_session(session_id)

    app = create_app(load_settings(demo_token=TOKEN))
    app.state.screening = SessionScreening(stub_screen, StubScreeningState)
    app.state.session_store = SlowStore()
    with TestClient(app) as c:
        sid = start(c)
        result: dict = {}
        t = threading.Thread(target=lambda: result.update(r=upload(c, sid)))
        t.start()
        try:
            assert entered.wait(5), "upload never reached the store"
            began = time.monotonic()
            health = c.get(f"{API_PREFIX}/health")
            waited = time.monotonic() - began
        finally:
            release.set()
            t.join(10)
    assert health.status_code == 200
    assert waited < 4, "health waited for the slow store: the event loop was blocked"
    assert result["r"].status_code == 202


def test_intake_never_moves_a_frame_back_to_queued() -> None:
    """Intake writes the admitted frame's status after the queue may already have handed
    it to the worker (#147): 'queued' must not overwrite running or a final status."""
    from secondlook_api.sessions import FrameRecord, MemorySessionStore

    store = MemorySessionStore()
    session = store.create_session(datetime.now(UTC))
    f = FrameRecord(uuid4(), session.session_id, datetime.now(UTC), "queued")
    assert store.claim_frame(f)
    for later in ("running", "completed"):
        store.set_frame_status(f.frame_id, later)
        store.set_frame_status(f.frame_id, "queued", is_anchor=True)
        got = store.get_frame(f.frame_id)
        assert got.status == later and got.is_anchor is True


def test_pg_set_status_sql_keeps_the_status_for_queued() -> None:
    from secondlook_api.store import frames

    sql = " ".join(frames.SET_FRAME_STATUS_SQL.split())
    assert "CASE WHEN %(status)s::frame_status = 'queued' THEN status" in sql
