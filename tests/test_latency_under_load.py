"""scripts/latency_under_load.py (M4-INT-01 prep, #130), offline: the dry run uses an
in-process app, and the rest uses a fake transport. No real URL, no Modal call."""

import importlib.util
import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("latency", ROOT / "scripts/latency_under_load.py")
lt = importlib.util.module_from_spec(_spec)
sys.modules["latency"] = lt  # dataclasses look up their module while the class is built
_spec.loader.exec_module(lt)

REAL_JPEG = lt.synthetic_jpeg  # saved before the autouse fixture replaces it
BASE = "https://example.invalid"
TOKEN = "tok-SECRET-789"
ANSWER = {"outcome": "no_match", "answer": "I haven't seen your keys yet."}


class FakeTransport:
    """Routes by (method, path); records calls; thread-safe."""

    def __init__(self, routes, delay=None) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, dict, bytes | None]] = []
        self._lock = threading.Lock()

    def __call__(self, method, url, headers, body):
        path = url.removeprefix(BASE)
        with self._lock:
            self.calls.append((method, path, headers, body))
        for (m, prefix), (status, payload) in self.routes.items():
            if m == method and path.startswith(prefix):
                if isinstance(payload, Exception):
                    raise payload
                return status, json.dumps(payload).encode()
        return 404, b"{}"

    def paths(self, method=None) -> list[str]:
        return [p for m, p, _, _ in self.calls if method is None or m == method]


ROUTES = {
    ("POST", "/api/v1/assistant/query"): (200, ANSWER),
    ("POST", "/api/v1/vision/sessions/"): (200, {"session_id": "s1"}),  # .../stop
    ("POST", "/api/v1/vision/sessions"): (200, {"session_id": "s1"}),
    ("POST", "/api/v1/vision/frames"): (202, {"status": "accepted"}),
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", TOKEN)
    monkeypatch.delenv("SECONDLOOK_API_URL", raising=False)
    # Small fake frames; the real ones need opencv.
    monkeypatch.setattr(lt, "synthetic_jpeg", lambda seed: b"\xff\xd8" + bytes([seed % 256]))


def _main(*extra, send) -> int:
    argv = ["--url", BASE, "--requests", "3", "--warmup", "1", "--pause-s", "0", *extra]
    return lt.main(argv, send=send)


def test_percentile_nearest_rank() -> None:
    values = [float(v) for v in range(1, 21)]  # 1..20
    assert lt.percentile(values, 50) == 10.0
    assert lt.percentile(values, 95) == 19.0
    assert lt.percentile([3.0], 95) == 3.0


def test_both_phases_and_frame_load(capsys) -> None:
    fake = FakeTransport(ROUTES)
    assert _main("--fps", "50", send=fake) == 0
    out = capsys.readouterr().out
    assert "idle: n=3" in out and "loaded: n=3" in out
    assert "PASS loaded p95" in out and "vs target 2s (M4-INT-01)" in out
    posts = fake.paths("POST")
    assert posts.count("/api/v1/assistant/query") == 8  # (1 warm-up + 3) x 2 phases
    assert "/api/v1/vision/sessions" in posts
    assert posts[-1] == "/api/v1/vision/sessions/s1/stop"
    assert "/api/v1/vision/frames" in posts
    assert TOKEN not in out


def test_frames_are_multipart_with_the_session(capsys) -> None:
    fake = FakeTransport(ROUTES)
    _main("--fps", "50", send=fake)
    (_, _, headers, body) = next(c for c in fake.calls if c[1] == "/api/v1/vision/frames")
    assert headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'name="session_id"\r\n\r\ns1\r\n' in body
    assert b'name="image"; filename="frame.jpg"' in body and b"\xff\xd8" in body
    assert headers["Authorization"] == f"Bearer {TOKEN}"


def test_slow_loaded_answers_fail_the_target(monkeypatch, capsys) -> None:
    clock = iter(float(t) for t in range(0, 1000, 3))  # every request "takes" 3 s
    monkeypatch.setattr(lt.time, "perf_counter", lambda: next(clock))
    assert _main("--fps", "50", send=FakeTransport(ROUTES)) == 1
    assert "FAIL loaded p95 3.00s vs target 2s" in capsys.readouterr().out


def test_failed_query_fails_the_run(capsys) -> None:
    routes = {**ROUTES, ("POST", "/api/v1/assistant/query"): (503, {})}
    assert _main("--no-frames", send=FakeTransport(routes)) == 1
    assert "FAIL idle request 1: HTTP 503" in capsys.readouterr().out


def test_missing_capture_routes_fail_a_real_run(capsys) -> None:
    routes = {("POST", "/api/v1/assistant/query"): (200, ANSWER)}
    assert _main(send=FakeTransport(routes)) == 1
    out = capsys.readouterr().out
    assert "SKIP frames: capture routes not deployed yet" in out
    assert "FAIL no loaded measurement" in out


def test_frame_image_failure_fails_fast_before_any_session(monkeypatch, capsys) -> None:
    """Missing opencv/numpy: start() fails at once; no silent thread, no PASS."""

    def no_opencv(seed: int) -> bytes:
        raise SystemExit("frame load needs opencv and numpy")

    monkeypatch.setattr(lt, "synthetic_jpeg", no_opencv)
    fake = FakeTransport(ROUTES)
    assert _main("--fps", "50", send=fake) == 1
    out = capsys.readouterr().out
    assert "FAIL frames: cannot build a frame image: frame load needs opencv" in out
    assert "FAIL no loaded measurement" in out and "PASS loaded" not in out
    assert "/api/v1/vision/sessions" not in fake.paths()  # nothing opened to clean up


def test_frame_image_failure_mid_run_is_reported() -> None:
    """A later image error stops the thread with an error instead of killing it silently."""

    def first_only(seed: int) -> bytes:
        if seed:
            raise RuntimeError("encoder broke")
        return b"\xff\xd8\x00"

    load = lt.FrameLoad(BASE, FakeTransport(ROUTES), TOKEN, 50, image_for=first_only)
    assert load.start() is None
    load._thread.join(timeout=5)
    assert not load._thread.is_alive()  # it stopped on the error, not on stop()
    load.stop()
    assert (load.sent, load.accepted) == (1, 1)
    assert load.errors == ["frame 2: encoder broke"]


def test_refused_frames_fail_the_run(capsys) -> None:
    routes = {**ROUTES, ("POST", "/api/v1/vision/frames"): (413, {})}
    assert _main("--fps", "50", send=FakeTransport(routes)) == 1
    out = capsys.readouterr().out
    assert "FAIL frames: 0 of " in out and " accepted" in out


def test_no_frames_judges_the_idle_phase(capsys) -> None:
    fake = FakeTransport(ROUTES)
    assert _main("--no-frames", send=fake) == 0
    out = capsys.readouterr().out
    assert "SKIP loaded: --no-frames" in out and "PASS idle p95" in out
    assert "/api/v1/vision/frames" not in fake.paths()


def test_token_comes_from_the_environment_only(monkeypatch) -> None:
    monkeypatch.delenv("DEMO_TOKEN")
    with pytest.raises(SystemExit):
        _main(send=FakeTransport(ROUTES))


def test_url_is_required_and_validated(monkeypatch) -> None:
    with pytest.raises(SystemExit):
        lt.main(["--requests", "1"], send=FakeTransport(ROUTES))
    with pytest.raises(SystemExit):
        lt.main(["--url", "http://example.invalid"], send=FakeTransport(ROUTES))
    monkeypatch.setenv("SECONDLOOK_API_URL", BASE)
    assert (
        lt.main(
            ["--requests", "1", "--warmup", "0", "--pause-s", "0", "--no-frames"],
            send=FakeTransport(ROUTES),
        )
        == 0
    )


def test_dry_run_in_process(monkeypatch, capsys) -> None:
    # The real app with mock providers: both phases, real synthetic JPEGs through the
    # real intake (the fake frames above would be 415). No network, no database.
    pytest.importorskip("cv2")
    monkeypatch.setattr(lt, "synthetic_jpeg", REAL_JPEG)
    rc = lt.main(["--dry-run", "--requests", "3", "--warmup", "1", "--pause-s", "0", "--fps", "50"])
    out = capsys.readouterr().out
    assert "idle: n=3" in out and "loaded: n=3" in out
    assert rc == 0, out
    assert lt.DRY_TOKEN not in out


def test_synthetic_frames_are_distinct_jpegs() -> None:
    pytest.importorskip("cv2")
    a, b = REAL_JPEG(0), REAL_JPEG(1)
    assert a[:2] == bytes([0xFF, 0xD8]) and a != b
    assert len(a) < 2_000_000  # far under the intake size limit
