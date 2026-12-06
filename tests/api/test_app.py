"""Backend skeleton (M1-INT-04): health, auth, error envelope, request_id, logging."""

import json
import logging
import os
from uuid import UUID

import pytest

# The backend needs the api extra (fastapi, and httpx for the test client). On a
# `.[dev]`-only install these tests skip instead of failing collection. CI installs
# `.[dev,api,vision]`, so there a missing extra must fail loudly, never skip.
if os.environ.get("CI") == "true":  # GitHub Actions sets CI=true
    import fastapi  # noqa: F401
    import starlette.testclient  # noqa: F401
else:
    pytest.importorskip("fastapi")
    pytest.importorskip("starlette.testclient")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.auth import protected_router
from secondlook_api.logs import LOGGER_NAME, JsonFormatter
from secondlook_api.store.search import StorageUnavailable
from secondlook_shared.config import SettingsError, get_settings, load_settings
from secondlook_shared.contracts import CONTRACT_VERSION, ErrorEnvelope

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
FAKE_DB_URL = "postgresql://postgres.fake:fake-db-password@localhost:5432/postgres"
BODY_MARKER = "BODY-MARKER-must-not-be-logged"


class Echo(BaseModel):
    name: str
    count: int


def _test_routes() -> FastAPI:
    """Protected routes used only by these tests, built the way real routes are."""
    router = protected_router()

    @router.get("/_test/ping")
    def ping() -> dict[str, str]:
        return {"pong": "ok"}

    @router.post("/_test/echo")
    def echo(body: Echo) -> dict[str, int]:
        return {"count": body.count}

    @router.get("/_test/boom")
    def boom() -> None:
        raise RuntimeError(f"failure that mentions {BODY_MARKER}")

    return router


def _app(**overrides) -> FastAPI:
    settings = load_settings(**{"demo_token": TOKEN, **overrides})
    app = create_app(settings)
    app.include_router(_test_routes(), prefix=API_PREFIX)
    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


@pytest.fixture
def logs(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)
    return caplog


def _envelope(resp, code: str, status: int) -> dict:
    assert resp.status_code == status
    body = resp.json()
    ErrorEnvelope.model_validate(body)  # exact §7.1 shape, no extra keys
    assert body["error"]["code"] == code
    assert body["error"]["request_id"] == resp.headers["X-Request-ID"]
    return body["error"]


def _log_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    fmt = JsonFormatter()
    return [fmt.format(r) for r in caplog.records if r.name.startswith(LOGGER_NAME)]


# --- Health ------------------------------------------------------------------


def test_health_needs_no_token(client: TestClient) -> None:
    resp = client.get(f"{API_PREFIX}/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "db": "not_configured",
        "db_ping": "not_configured",
        "db_ping_ms": None,
        "workers": {
            "vision": "mock",
            "text": "mock",
            "stt": "mock",
            "vision_state": "mock",
            "text_state": "mock",
        },
        "contract_version": CONTRACT_VERSION,
        "config": {"cap_per_min": 10, "vision_model": "Qwen/Qwen3-VL-4B-Instruct"},
    }


def test_health_reports_modes_never_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable_worker(*_args: str) -> None:
        raise ConnectionError("synthetic worker lookup failure")

    def unavailable_database(*_args) -> None:
        raise StorageUnavailable("postgresql://user:fake-db-password@localhost/db")

    monkeypatch.setattr("secondlook_api.health.modal_stats_handle", unavailable_worker)
    monkeypatch.setattr("secondlook_api.store.db.Database.ping", unavailable_database)
    app = create_app(
        load_settings(
            vision_provider="modal",
            text_provider="modal",
            stt_provider="mock",
            database_url=FAKE_DB_URL,
            demo_token=TOKEN,
        )
    )
    resp = TestClient(app).get(f"{API_PREFIX}/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["db"] == "configured"
    assert {k: body["workers"][k] for k in ("vision", "text", "stt")} == {
        "vision": "modal",
        "text": "modal",
        "stt": "mock",
    }
    assert body["db_ping"] == "unreachable" and body["db_ping_ms"] is None
    assert body["workers"]["vision_state"] == "unknown"
    assert body["workers"]["text_state"] == "unknown"
    assert TOKEN not in resp.text and "fake-db-password" not in resp.text


# --- Auth --------------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": f"Bearer {TOKEN}x"},
        {"Authorization": "Bearer "},
    ],
)
def test_protected_route_rejects_bad_token(client: TestClient, headers: dict) -> None:
    resp = client.get(f"{API_PREFIX}/_test/ping", headers=headers)
    _envelope(resp, "UNAUTHORIZED", 401)
    assert resp.headers["WWW-Authenticate"] == "Bearer"


def test_protected_route_accepts_right_token(client: TestClient) -> None:
    resp = client.get(f"{API_PREFIX}/_test/ping", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"pong": "ok"}


def test_no_token_configured_fails_closed() -> None:
    app = create_app(load_settings())  # mock mode, DEMO_TOKEN unset
    app.include_router(_test_routes(), prefix=API_PREFIX)
    resp = TestClient(app).get(f"{API_PREFIX}/_test/ping", headers={"Authorization": "Bearer "})
    _envelope(resp, "UNAUTHORIZED", 401)


# --- Startup -----------------------------------------------------------------


def test_dev_token_refused_when_any_provider_is_modal() -> None:
    # Refused when settings load (#143), so create_app never sees them.
    with pytest.raises(SettingsError, match="DEMO_TOKEN") as exc:
        load_settings(text_provider="modal", database_url=FAKE_DB_URL, demo_token="dev-only")
    assert "dev-only" not in str(exc.value)


def test_dev_token_allowed_on_mocks() -> None:
    create_app(load_settings(demo_token="dev-only"))


def test_create_app_reads_settings_once_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "modal")  # modal without DATABASE_URL/DEMO_TOKEN
    with pytest.raises(SettingsError):
        create_app()
    get_settings.cache_clear()


# --- Error envelope ----------------------------------------------------------


def test_unknown_route_is_404_envelope(client: TestClient) -> None:
    resp = client.get(f"{API_PREFIX}/no-such-route", headers=AUTH)
    _envelope(resp, "NOT_FOUND", 404)


def test_validation_error_is_invalid_input_envelope(client: TestClient) -> None:
    resp = client.post(
        f"{API_PREFIX}/_test/echo", headers=AUTH, json={"name": BODY_MARKER, "count": "many"}
    )
    err = _envelope(resp, "INVALID_INPUT", 400)
    assert "count" in err["message"]
    assert BODY_MARKER not in resp.text and "many" not in err["message"]


def test_malformed_json_is_invalid_input_envelope(client: TestClient) -> None:
    resp = client.post(
        f"{API_PREFIX}/_test/echo",
        headers={**AUTH, "Content-Type": "application/json"},
        content=b"{not json",
    )
    _envelope(resp, "INVALID_INPUT", 400)


def test_unexpected_error_is_500_envelope(client: TestClient) -> None:
    resp = client.get(f"{API_PREFIX}/_test/boom", headers=AUTH)
    err = _envelope(resp, "INTERNAL", 500)
    assert BODY_MARKER not in err["message"]


def test_wrong_method_uses_envelope(client: TestClient) -> None:
    resp = client.delete(f"{API_PREFIX}/health")
    assert resp.status_code == 405
    ErrorEnvelope.model_validate(resp.json())


# --- request_id --------------------------------------------------------------


def test_request_id_generated_when_absent(client: TestClient) -> None:
    resp = client.get(f"{API_PREFIX}/health")
    assert UUID(resp.headers["X-Request-ID"]).version == 4


def test_request_id_propagated_from_caller(client: TestClient) -> None:
    rid = "3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e"
    resp = client.get(f"{API_PREFIX}/_test/ping", headers={**AUTH, "X-Request-ID": rid})
    assert resp.headers["X-Request-ID"] == rid
    resp = client.get(f"{API_PREFIX}/nope", headers={"X-Request-ID": rid})
    assert resp.json()["error"]["request_id"] == rid


def test_non_uuid_request_id_replaced(client: TestClient) -> None:
    resp = client.get(f"{API_PREFIX}/health", headers={"X-Request-ID": "<script>"})
    assert UUID(resp.headers["X-Request-ID"])


# --- Logging -----------------------------------------------------------------


def test_access_log_has_request_id_and_fields(client: TestClient, logs) -> None:
    resp = client.get(f"{API_PREFIX}/_test/ping", headers=AUTH)
    entries = [json.loads(line) for line in _log_lines(logs)]
    access = [e for e in entries if e["msg"] == "request"]
    assert len(access) == 1
    entry = access[0]
    assert entry["request_id"] == resp.headers["X-Request-ID"]
    assert entry["method"] == "GET"
    assert entry["path"] == f"{API_PREFIX}/_test/ping"
    assert entry["status"] == 200
    assert isinstance(entry["duration_ms"], float)


def test_logs_never_contain_token_body_or_bytes(client: TestClient, logs) -> None:
    raw = b"\xff\xd8\xff" + BODY_MARKER.encode()  # JPEG-like bytes
    client.post(f"{API_PREFIX}/_test/echo", headers=AUTH, json={"name": BODY_MARKER, "count": 1})
    client.post(f"{API_PREFIX}/_test/echo", headers=AUTH, json={"name": BODY_MARKER, "count": "x"})
    client.post(f"{API_PREFIX}/_test/echo", headers=AUTH, content=raw)
    client.get(f"{API_PREFIX}/_test/ping?q={BODY_MARKER}", headers=AUTH)
    client.get(f"{API_PREFIX}/_test/ping", headers={"Authorization": "Bearer wrong-token"})
    client.get(f"{API_PREFIX}/_test/boom", headers=AUTH)

    lines = _log_lines(logs)
    assert len(lines) >= 6
    text = "\n".join(lines) + "\n".join(r.getMessage() for r in logs.records)
    for secret in (TOKEN, "wrong-token", BODY_MARKER, "Authorization", "\\xff"):
        assert secret not in text
    assert any('"error_type": "RuntimeError"' in line for line in lines)
    assert all('"request_id"' in line for line in lines)
