"""Answer latency with and without frame load (M4-INT-01 prep, #130).

    DEMO_TOKEN=... python scripts/latency_under_load.py --url https://<app>.modal.run
    python scripts/latency_under_load.py --dry-run          # offline, in-process

Two phases of ``--requests`` typed questions each (``POST /api/v1/assistant/query``),
one after another:

1. **idle**: no frames.
2. **loaded**: while a background thread posts a frame every ``1 / --fps`` seconds to a
   capture session (``POST /api/v1/vision/sessions``, ``POST /api/v1/vision/frames``,
   then ``POST /api/v1/vision/sessions/{id}/stop``).

The first ``--warmup`` answers of each phase are not counted (a cold container would
dominate them; M4-INT-01 measures a warm answer). It prints p50, p95 and max for each
phase, then PASS if the loaded p95 is at most ``--target-s`` (2 s, tracker row M4-INT-01),
else FAIL. Exit 1 on FAIL, on a failed request, or if frame load could not be applied
(``--no-frames`` measures the idle phase only).

**What a run leaves behind** (on the deployed service): each question adds conversation,
search and ``messages`` rows, and the loaded phase adds one capture session with its
frames. Frames are synthetic noise images (no real camera data) and are analyzed like any
other, so the loaded phase spends GPU calls within the backend's ``QWEN_CAP_PER_MIN``.
Run it on the test deployment or before ``reset.py --session-data``.
Noise frames pass screening as "changed" every time, so the loaded phase dispatches
frames to the GPU up to the cap (Qwen should return empty sightings for them). Warm the
vision worker before the run and keep ``--requests`` / ``--fps`` inside the spend plan.
The real run waits for checkpoint C4 (M3-ALL-02 live walkthrough), per the tracker.

The base URL defaults to ``SECONDLOOK_API_URL``. The token comes from ``DEMO_TOKEN`` in
the environment; it is sent only as the bearer header and never printed. Redirects are not
followed (the transport is ``smoke_deployed.py``'s).

``--dry-run`` builds the app in-process (FastAPI TestClient) with mock providers, a fake
search store and in-memory conversations: no network, no database, no Modal. Frame routes
that are not in the app yet are reported as SKIP.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import logging
import os
import statistics
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
API = "/api/v1"
QUESTION = "Where are my keys?"
TARGET_S = 2.0  # M4-INT-01: warm answer in 2 s or less under load
DRY_TOKEN = "dry-run-token"

# (method, url, headers, body) -> (status, body bytes)
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def _load_smoke():
    spec = importlib.util.spec_from_file_location(
        "smoke_deployed", SCRIPTS_DIR / "smoke_deployed.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- measurement


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (q in 0-100) of a non-empty list."""
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * q // 100))  # ceil(n * q / 100), at least 1
    return ordered[int(rank) - 1]


@dataclass
class Phase:
    name: str
    latencies: list[float] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if not self.latencies:
            return f"{self.name}: no answers counted"
        return (
            f"{self.name}: n={len(self.latencies)} p50={percentile(self.latencies, 50):.2f}s "
            f"p95={percentile(self.latencies, 95):.2f}s max={max(self.latencies):.2f}s "
            f"mean={statistics.fmean(self.latencies):.2f}s"
        )


def ask(base: str, send: Transport, token: str, text: str = QUESTION) -> tuple[float, str | None]:
    """One question. Returns (seconds, error or None)."""
    body = json.dumps({"text": text, "input_mode": "typed"}).encode()
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    start = time.perf_counter()
    status, raw = send("POST", f"{base}{API}/assistant/query", headers, body)
    elapsed = time.perf_counter() - start
    if status != 200:
        return elapsed, f"HTTP {status}"
    try:
        data = json.loads(raw)
    except ValueError:
        return elapsed, "response is not JSON"
    if not isinstance(data, dict) or not data.get("answer"):
        return elapsed, "no answer in the response"
    return elapsed, None


def run_phase(
    name: str,
    base: str,
    send: Transport,
    token: str,
    requests: int,
    warmup: int,
    pause_s: float,
    sleep: Callable[[float], None] = time.sleep,
) -> Phase:
    phase = Phase(name)
    for i in range(warmup + requests):
        seconds, error = ask(base, send, token)
        if error is not None:
            phase.errors.append(f"request {i + 1}: {error}")
        elif i >= warmup:
            phase.latencies.append(seconds)
        if pause_s > 0:
            sleep(pause_s)
    return phase


# ---------------------------------------------------------------- frame load


def synthetic_jpeg(seed: int) -> bytes:
    """A 640x480 noise JPEG, different per seed (so screening sees a changed view)."""
    try:
        import cv2
        import numpy as np
    except ImportError as exc:  # the [vision] extra
        raise SystemExit(f'frame load needs opencv and numpy: pip install -e ".[vision]" ({exc})')
    rng = np.random.default_rng(seed)
    image = rng.integers(0, 256, size=(480, 640, 3), dtype=np.uint8)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        raise SystemExit("could not encode a synthetic JPEG")
    return encoded.tobytes()


def multipart(fields: dict[str, str], file_field: str, file_bytes: bytes) -> tuple[bytes, str]:
    boundary = f"----secondlook{uuid.uuid4().hex}"
    parts = []
    for key, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="frame.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'
        ).encode()
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class FrameLoad:
    """Posts frames at ``fps`` to a new capture session on a background thread."""

    def __init__(
        self,
        base: str,
        send: Transport,
        token: str,
        fps: float,
        image_for: Callable[[int], bytes] | None = None,
    ) -> None:
        self.base, self.send, self.token, self.fps = base, send, token, fps
        self.image_for = image_for or synthetic_jpeg  # looked up now, so tests can swap it
        self._first: bytes | None = None
        self.session_id: str | None = None
        self.sent = 0
        self.accepted = 0
        self.errors: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _auth(self) -> dict[str, str]:
        return {"Accept": "application/json", "Authorization": f"Bearer {self.token}"}

    def start(self) -> str | None:
        """Open the session and start posting. Returns a SKIP/FAIL reason, or None.

        The first frame is built here, before any request, so a missing opencv/numpy
        (or any image error) fails the run at once instead of killing the thread."""
        try:
            self._first = self.image_for(0)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 -- reported as the run's FAIL
            return f"FAIL frames: cannot build a frame image: {exc or type(exc).__name__}"
        status, raw = self.send(
            "POST",
            f"{self.base}{API}/vision/sessions",
            self._auth() | {"Content-Type": "application/json"},
            b"{}",
        )
        if status in (404, 405):
            return "SKIP frames: capture routes not deployed yet"
        if status != 200:
            return f"FAIL frames: starting a session gave HTTP {status}"
        try:
            self.session_id = str(json.loads(raw)["session_id"])
        except (ValueError, KeyError, TypeError):
            return "FAIL frames: session response has no session_id"
        self._thread = threading.Thread(target=self._loop, name="frame-load", daemon=True)
        self._thread.start()
        return None

    def post_one(self) -> None:
        body, content_type = multipart(
            {
                "session_id": self.session_id or "",
                "frame_id": str(uuid.uuid4()),
                "captured_at": datetime.now(UTC).isoformat(),
            },
            "image",
            self._first
            if self.sent == 0 and self._first is not None
            else self.image_for(self.sent),
        )
        self.sent += 1
        status, _ = self.send(
            "POST",
            f"{self.base}{API}/vision/frames",
            self._auth() | {"Content-Type": content_type},
            body,
        )
        if status == 202:
            self.accepted += 1
        else:
            self.errors.append(f"frame {self.sent}: HTTP {status}")

    def _loop(self) -> None:
        interval = 1.0 / self.fps
        next_at = time.monotonic()
        while True:  # at least one frame, even if stop() comes before the first post
            try:
                self.post_one()
            except OSError as exc:  # network error; never includes headers
                self.errors.append(f"frame {self.sent}: {type(exc).__name__}")
            except (Exception, SystemExit) as exc:  # noqa: BLE001 -- never die silently
                self.errors.append(f"frame {self.sent + 1}: {exc or type(exc).__name__}")
                return
            next_at += interval
            if self._stop.wait(max(0.0, next_at - time.monotonic())):
                return

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=30)
        if self.session_id is not None:
            with contextlib.suppress(OSError):
                self.send(
                    "POST",
                    f"{self.base}{API}/vision/sessions/{self.session_id}/stop",
                    self._auth(),
                    None,
                )


# ---------------------------------------------------------------- dry run


def dry_run_transport() -> tuple[Transport, str]:
    """In-process app: mock providers, a fake search, memory conversations. No network."""
    from fastapi.testclient import TestClient
    from secondlook_api.app import create_app
    from secondlook_api.store.conversations import MemoryConversationStore
    from secondlook_api.store.search import SearchResult
    from secondlook_shared.config import load_settings

    class FakeSearch:
        def find_item(self, conversation_id, item, attributes):
            return SearchResult("no_match", item=item)

        def reject_match(self, conversation_id):
            return SearchResult("needs_item")

    settings = load_settings(
        demo_token=DRY_TOKEN,
        vision_provider="mock",
        text_provider="mock",
        stt_provider="mock",
        database_url=None,
    )
    app = create_app(settings)
    logging.getLogger("secondlook_api").setLevel(logging.WARNING)  # keep the report readable
    search, conversations = FakeSearch(), MemoryConversationStore()
    app.state.query_stores = lambda: contextlib.nullcontext((search, conversations))
    client = TestClient(app)
    lock = threading.Lock()  # one in-process request at a time

    def send(method, url, headers, body):
        path = url.removeprefix("http://dry-run")
        with lock:
            r = client.request(method, path, headers=headers, content=body)
        return r.status_code, r.content

    return send, "http://dry-run"


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None, send: Transport | None = None) -> int:
    parser = argparse.ArgumentParser(description="Answer latency with and without frame load.")
    parser.add_argument("--url", default=os.environ.get("SECONDLOOK_API_URL"))
    parser.add_argument("--requests", type=int, default=20, help="counted questions per phase")
    parser.add_argument("--warmup", type=int, default=2, help="uncounted questions per phase")
    parser.add_argument("--pause-s", type=float, default=1.0, help="pause between questions")
    parser.add_argument("--fps", type=float, default=1.0, help="frames per second under load")
    parser.add_argument("--target-s", type=float, default=TARGET_S)
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds per request")
    parser.add_argument("--no-frames", action="store_true", help="idle phase only")
    parser.add_argument("--dry-run", action="store_true", help="in-process app, no network")
    args = parser.parse_args(argv)
    if args.requests < 1 or args.warmup < 0 or args.fps <= 0:
        parser.error("--requests must be >= 1, --warmup >= 0 and --fps > 0")

    smoke = _load_smoke()
    if args.dry_run:
        dry_send, base = dry_run_transport()
        send = send or dry_send
        token = DRY_TOKEN
    else:
        if not args.url:
            parser.error("--url or SECONDLOOK_API_URL is required (or use --dry-run)")
        if (problem := smoke.validate_url(args.url)) is not None:
            parser.error(problem)
        token = os.environ.get("DEMO_TOKEN", "").strip()
        if not token:
            parser.error("set DEMO_TOKEN in the environment (it is never printed)")
        base = args.url.rstrip("/")
        send = send or smoke.urllib_transport(args.timeout)

    failed = False
    phases = []

    def phase(name: str) -> Phase:
        try:
            p = run_phase(name, base, send, token, args.requests, args.warmup, args.pause_s)
        except OSError as exc:
            p = Phase(name, errors=[type(exc).__name__])
        print(p.summary())
        for error in p.errors[:5]:
            print(f"FAIL {name} {error}")
        phases.append(p)
        return p

    idle = phase("idle")
    failed |= bool(idle.errors)
    loaded = None
    if args.no_frames:
        print("SKIP loaded: --no-frames")
    else:
        load = FrameLoad(base, send, token, args.fps)
        reason = load.start()
        if reason is not None:
            print(reason)
            failed |= reason.startswith("FAIL")
            if reason.startswith("SKIP") and not args.dry_run:
                failed = True  # no load applied: the M4-INT-01 number is missing
        else:
            try:
                loaded = phase("loaded")
            finally:
                load.stop()
            print(f"frames: sent={load.sent} accepted={load.accepted} fps={args.fps:g}")
            for error in load.errors[:5]:
                print(f"FAIL frames {error}")
            failed |= bool(loaded.errors) or bool(load.errors)
            if load.sent == 0 or load.accepted < load.sent:
                # No frame load (or part of it refused): the loaded number is not under load.
                print(f"FAIL frames: {load.accepted} of {load.sent} accepted")
                failed = True

    # Without frame load (--no-frames, or a dry run before the capture routes exist) the
    # idle phase is judged instead, and says so.
    judged = loaded if loaded is not None else (idle if args.no_frames or args.dry_run else None)
    if judged is not None and judged.latencies:
        p95 = percentile(judged.latencies, 95)
        verdict = "PASS" if p95 <= args.target_s else "FAIL"
        failed |= verdict == "FAIL"
        print(f"{verdict} {judged.name} p95 {p95:.2f}s vs target {args.target_s:g}s (M4-INT-01)")
    else:
        failed = True
        print("FAIL no loaded measurement")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
