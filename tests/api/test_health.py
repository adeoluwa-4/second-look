"""GET /health live state (#142): bounded DB ping and Modal warm/cold, offline with fakes.

No database, no Modal: the probes get fake databases and a fake ``lookup``.
"""

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient
from secondlook_api import health as h
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.store.db import Database
from secondlook_api.store.search import StorageUnavailable
from secondlook_shared.config import load_settings

TOKEN = "fake-demo-token-for-tests"
FAKE_DB_URL = "postgresql://postgres.fake:fake-db-password@localhost:5432/postgres"


class FakeDatabase:
    def __init__(self, delay_s=0.0, error=None) -> None:
        self.delay_s, self.error, self.pings = delay_s, error, 0

    def ping(self, timeout_s):
        self.pings += 1
        time.sleep(self.delay_s)
        if self.error:
            raise self.error


def stats_lookup(runners=None, error=None, delay_s=0.0):
    calls = []

    def lookup(app_name, class_name, method):
        calls.append((app_name, class_name, method))

        def get_current_stats():
            time.sleep(delay_s)
            if error:
                raise error
            return SimpleNamespace(num_total_runners=runners)

        return SimpleNamespace(get_current_stats=get_current_stats)

    lookup.calls = calls
    return lookup


def _app(database=None, lookup=None, **settings):
    s = load_settings(demo_token=TOKEN, **settings)
    app = create_app(s)
    app.state.health_probes = h.HealthProbes.from_settings(
        s, database or FakeDatabase(), lookup=lookup
    )
    return TestClient(app)


def _health(client) -> dict:
    r = client.get(f"{API_PREFIX}/health")
    assert r.status_code == 200
    return r.json()


def test_db_ping_ok_reports_round_trip() -> None:
    body = _health(_app(database_url=FAKE_DB_URL))
    assert body["db"] == "configured" and body["db_ping"] == "ok"
    assert isinstance(body["db_ping_ms"], int) and body["db_ping_ms"] >= 0


def test_db_ping_unreachable_hides_details() -> None:
    db = FakeDatabase(
        error=StorageUnavailable("postgresql://u:fake-db-password@x/OperationalError")
    )
    r = _app(db, database_url=FAKE_DB_URL).get(f"{API_PREFIX}/health")
    assert r.json()["db_ping"] == "unreachable" and r.json()["db_ping_ms"] is None
    assert "fake-db-password" not in r.text and "postgresql://" not in r.text


def test_hung_db_ping_answers_within_about_a_second() -> None:
    client = _app(FakeDatabase(delay_s=3.0), database_url=FAKE_DB_URL)
    start = time.perf_counter()
    body = _health(client)
    assert time.perf_counter() - start < 2.0
    assert body["db_ping"] == "timeout"


def test_no_database_configured_is_not_pinged() -> None:
    db = FakeDatabase()
    body = _health(_app(db))
    assert body["db_ping"] == "not_configured" and db.pings == 0


@pytest.mark.parametrize(("runners", "state"), [(1, "warm"), (2, "warm"), (0, "cold")])
def test_vision_warm_or_cold_from_runner_count(modal_secrets, runners, state) -> None:
    lookup = stats_lookup(runners=runners)
    body = _health(_app(lookup=lookup, vision_provider="modal"))
    assert body["workers"]["vision"] == "modal" and body["workers"]["vision_state"] == state
    # The class's service function, never a method call on the worker.
    assert lookup.calls == [("second-look-vision", "VisionWorker", "analyze_frame")]


def test_vision_probe_failure_or_hang_is_unknown(modal_secrets) -> None:
    failing = stats_lookup(error=RuntimeError("auth token missing"))
    body = _health(_app(lookup=failing, vision_provider="modal"))
    assert body["workers"]["vision_state"] == "unknown"
    hanging = stats_lookup(runners=1, delay_s=3.0)
    start = time.perf_counter()
    body = _health(_app(lookup=hanging, vision_provider="modal"))
    assert body["workers"]["vision_state"] == "unknown"
    assert time.perf_counter() - start < 2.0


def test_db_and_vision_probes_run_together(modal_secrets) -> None:
    # Both hang: the route still answers in about one timeout, not two.
    client = _app(
        FakeDatabase(delay_s=3.0),
        stats_lookup(runners=1, delay_s=3.0),
        vision_provider="modal",
        database_url=FAKE_DB_URL,
    )
    start = time.perf_counter()
    body = _health(client)
    assert time.perf_counter() - start < 1.8
    assert body["db_ping"] == "timeout" and body["workers"]["vision_state"] == "unknown"


def test_text_state_probes_the_parser_worker() -> None:
    assert _health(_app())["workers"]["text_state"] == "mock"
    lookup = stats_lookup(runners=0)
    body = _health(_app(lookup=lookup, text_provider="modal", database_url=FAKE_DB_URL))
    assert body["workers"]["text_state"] == "cold"
    assert lookup.calls == [("second-look-text", "TextWorker", "complete_json")]


class NotFoundError(Exception):
    """Stands in for modal.exception.NotFoundError (matched by name)."""


def test_undeployed_worker_is_not_deployed(modal_secrets) -> None:
    # The parser worker may stay undeployed for the demo (#139).
    lookup = stats_lookup(error=NotFoundError("App 'second-look-text' not found"))
    body = _health(
        _app(
            lookup=lookup,
            text_provider="modal",
            vision_provider="modal",
            database_url=FAKE_DB_URL,
        )
    )
    assert body["workers"]["text_state"] == "not_deployed"
    assert body["workers"]["vision_state"] == "not_deployed"
    assert "second-look-text" not in str(body)  # the error text is never reported


def test_results_are_cached_so_public_calls_do_not_hammer() -> None:
    db = FakeDatabase()
    client = _app(db, database_url=FAKE_DB_URL)
    for _ in range(5):
        _health(client)
    assert db.pings == 1


def test_bounded_runs_one_call_at_a_time_and_recovers() -> None:
    gate = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        gate.wait(5)
        return "done"

    probe = h._Bounded(slow, timeout_s=0.1, cache_s=0.0, on_timeout="timeout")
    assert probe() == "timeout" and probe() == "timeout"
    assert len(calls) == 1  # the second request waited on the same call
    gate.set()
    time.sleep(0.1)
    assert probe() == "done"


def test_database_ping_without_url_is_storage_unavailable() -> None:
    db = Database(load_settings())
    with pytest.raises(StorageUnavailable):
        db.ping(0.5)


def test_database_ping_cancellation_cannot_reach_assistant_transaction(monkeypatch) -> None:
    cancel_started = threading.Event()
    finish_cancel = threading.Event()
    connections = []

    class Connection:
        closed = broken = False

        def execute(self, query):
            assert query == "SELECT 1"
            assert cancel_started.wait(2)
            return SimpleNamespace(fetchone=lambda: (1,))

        def cancel_safe(self, *, timeout):
            cancel_started.set()
            finish_cancel.wait(5)

        def transaction(self):
            return nullcontext()

        def close(self):
            self.closed = True

    def connect(*args, **kwargs):
        conn = Connection()
        connections.append(conn)
        return conn

    monkeypatch.setattr("secondlook_api.store.db.psycopg.connect", connect)
    db = Database(load_settings(database_url=FAKE_DB_URL))
    with ThreadPoolExecutor(max_workers=1) as executor:
        ping = executor.submit(db.ping, 0.01)
        try:
            assert cancel_started.wait(2)
            with db.stores():
                assert len(connections) == 2
                assert db._conn is connections[1]
        finally:
            finish_cancel.set()
        ping.result(timeout=2)

    assert connections[0].closed
    assert not connections[1].closed
    db.close()


def test_default_lookup_uses_a_method_of_the_class_never_a_call(monkeypatch) -> None:
    """modal.Function.from_name refuses "VisionWorker.*"; the class's method handle is used."""
    seen = []

    class FakeMethod:
        def get_current_stats(self):
            seen.append("stats")
            return SimpleNamespace(num_total_runners=1)

        def remote(self, *a, **k):  # pragma: no cover - must never run
            raise AssertionError("health must not call the worker")

        spawn = remote

    class FakeCls:
        @staticmethod
        def from_name(app_name, class_name):
            seen.append((app_name, class_name))
            return lambda: SimpleNamespace(analyze_frame=FakeMethod())

    def no_function_lookup(*a, **k):  # pragma: no cover - must never run
        raise AssertionError("Function.from_name rejects class names")

    fake_modal = SimpleNamespace(
        Cls=FakeCls, Function=SimpleNamespace(from_name=no_function_lookup)
    )
    monkeypatch.setitem(sys.modules, "modal", fake_modal)
    assert h.modal_warm_probe("second-look-vision", "VisionWorker", "analyze_frame")() == "warm"
    assert seen == [("second-look-vision", "VisionWorker"), "stats"]
