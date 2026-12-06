"""Per-token rate limiting on /assistant/query and /rooms* (MASTER_SPEC §7.1, §10, #199)."""

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

if os.environ.get("CI") == "true":
    import fastapi  # noqa: F401
    import starlette.testclient  # noqa: F401
else:
    pytest.importorskip("fastapi")
    pytest.importorskip("starlette.testclient")

from fastapi.testclient import TestClient
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.auth import TokenRateLimiter
from secondlook_api.intake import SessionScreening, StubScreeningState, stub_screen
from secondlook_shared.config import SettingsError, get_settings, load_settings
from secondlook_shared.contracts import ErrorEnvelope

TOKEN = "fake-demo-token-for-rate-limit-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BAD_AUTH = {"Authorization": "Bearer wrong-token"}
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _client(rate_limit_per_min: int, clock: FakeClock | None = None) -> TestClient:
    settings = load_settings(demo_token=TOKEN, rate_limit_per_min=rate_limit_per_min)
    app = create_app(settings)
    app.state.screening = SessionScreening(stub_screen, StubScreeningState)
    if clock is not None:
        app.state.rate_limiter = TokenRateLimiter(rate_limit_per_min, clock=clock)
    return TestClient(app, raise_server_exceptions=False)


def _assert_rate_limited(resp) -> None:
    assert resp.status_code == 429
    body = resp.json()
    ErrorEnvelope.model_validate(body)
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["request_id"] == resp.headers["X-Request-ID"]
    retry_after = int(resp.headers["Retry-After"])
    assert 1 <= retry_after <= 60


def test_query_rate_limit_and_sliding_window() -> None:
    clock = FakeClock()
    client = _client(2, clock=clock)
    payload = {"text": "Where are my keys?", "input_mode": "typed"}

    assert client.post(f"{API_PREFIX}/assistant/query", json=payload, headers=AUTH).status_code == 200
    clock.advance(10.0)
    assert client.post(f"{API_PREFIX}/assistant/query", json=payload, headers=AUTH).status_code == 200

    # Third request inside 60 s window hits 429 with Retry-After (~50 s until oldest expires).
    blocked = client.post(f"{API_PREFIX}/assistant/query", json=payload, headers=AUTH)
    _assert_rate_limited(blocked)
    assert blocked.headers["Retry-After"] == "50"

    # A rejected 429 does not consume a slot; once the oldest entry expires at +60 s, 1 slot opens.
    clock.advance(50.0)
    assert client.post(f"{API_PREFIX}/assistant/query", json=payload, headers=AUTH).status_code == 200
    _assert_rate_limited(client.post(f"{API_PREFIX}/assistant/query", json=payload, headers=AUTH))


def test_query_and_rooms_budgets_are_independent() -> None:
    clock = FakeClock()
    client = _client(2, clock=clock)

    # Exhaust query budget.
    for _ in range(2):
        r = client.post(
            f"{API_PREFIX}/assistant/query",
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers=AUTH,
        )
        assert r.status_code == 200
    _assert_rate_limited(
        client.post(
            f"{API_PREFIX}/assistant/query",
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers=AUTH,
        )
    )

    # Rooms budget is untouched.
    created = client.post(f"{API_PREFIX}/rooms", json={"name": "Kitchen"}, headers=AUTH)
    assert created.status_code == 200
    room_id = created.json()["room_id"]
    assert client.patch(f"{API_PREFIX}/rooms/{room_id}", json={"name": "Den"}, headers=AUTH).status_code == 200
    _assert_rate_limited(client.get(f"{API_PREFIX}/rooms", headers=AUTH))
    _assert_rate_limited(
        client.post(
            f"{API_PREFIX}/rooms/{room_id}/reference-frames",
            files={"images": ("ref.jpg", JPEG_BYTES, "image/jpeg")},
            headers=AUTH,
        )
    )
    _assert_rate_limited(client.delete(f"{API_PREFIX}/rooms/{room_id}", headers=AUTH))


def test_frames_sessions_status_and_health_are_not_limited() -> None:
    clock = FakeClock()
    client = _client(1, clock=clock)

    # Exhaust both query and rooms budgets.
    assert (
        client.post(
            f"{API_PREFIX}/assistant/query",
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers=AUTH,
        ).status_code
        == 200
    )
    _assert_rate_limited(
        client.post(
            f"{API_PREFIX}/assistant/query",
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers=AUTH,
        )
    )
    assert client.get(f"{API_PREFIX}/rooms", headers=AUTH).status_code == 200
    _assert_rate_limited(client.get(f"{API_PREFIX}/rooms", headers=AUTH))

    # Health, sessions, frames, and vision status remain unlimited.
    for _ in range(5):
        assert client.get(f"{API_PREFIX}/health").status_code == 200
        assert client.get(f"{API_PREFIX}/vision/status", headers=AUTH).status_code == 200

    started = client.post(f"{API_PREFIX}/vision/sessions", json={}, headers=AUTH)
    assert started.status_code == 200
    session_id = started.json()["session_id"]

    for _ in range(4):
        frame = client.post(
            f"{API_PREFIX}/vision/frames",
            data={
                "session_id": session_id,
                "frame_id": str(uuid4()),
                "captured_at": datetime.now(UTC).isoformat(),
            },
            files={"image": ("frame.jpg", JPEG_BYTES, "image/jpeg")},
            headers=AUTH,
        )
        assert frame.status_code == 202
        assert client.get(f"{API_PREFIX}/vision/sessions/{session_id}", headers=AUTH).status_code == 200

    assert client.post(f"{API_PREFIX}/vision/sessions/{session_id}/stop", headers=AUTH).status_code == 200


def test_401_does_not_consume_budget() -> None:
    clock = FakeClock()
    client = _client(1, clock=clock)

    for headers in ({}, BAD_AUTH, BAD_AUTH):
        r_query = client.post(
            f"{API_PREFIX}/assistant/query",
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers=headers,
        )
        assert r_query.status_code == 401
        assert r_query.json()["error"]["code"] == "UNAUTHORIZED"

        r_rooms = client.get(f"{API_PREFIX}/rooms", headers=headers)
        assert r_rooms.status_code == 401
        assert r_rooms.json()["error"]["code"] == "UNAUTHORIZED"

    # Valid token still has its full budget of 1 per group.
    assert (
        client.post(
            f"{API_PREFIX}/assistant/query",
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers=AUTH,
        ).status_code
        == 200
    )
    assert client.get(f"{API_PREFIX}/rooms", headers=AUTH).status_code == 200


def test_zero_disables_rate_limit() -> None:
    client = _client(0)
    for _ in range(10):
        assert (
            client.post(
                f"{API_PREFIX}/assistant/query",
                json={"text": "Where are my keys?", "input_mode": "typed"},
                headers=AUTH,
            ).status_code
            == 200
        )
        assert client.get(f"{API_PREFIX}/rooms", headers=AUTH).status_code == 200


def test_negative_rate_limit_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "-5")
    get_settings.cache_clear()
    try:
        with pytest.raises(SettingsError, match="RATE_LIMIT_PER_MIN"):
            create_app()
    finally:
        get_settings.cache_clear()
