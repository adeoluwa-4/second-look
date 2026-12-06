"""The phone flow end to end over HTTP: room setup, capture, questions (#149, MASTER_SPEC §5.3).

``test_walkthrough`` covers §12.2 through FastAPI's TestClient. This test closes the gap a
real phone would hit first: it runs the app's own TypeScript client (``app/src/api/client.ts``)
and upload policy (``app/src/camera/uploadPolicy.ts``: CaptureLoop at 1 s, at most 2 uploads in
flight, retries of the same frame_id) under Node, against the real backend served by uvicorn on
localhost. Paths, headers, JSON bodies and multipart field names are therefore the app's, not a
test's copy of them. ``phone_client_driver.ts`` is the phone half; it shims only React Native's
FormData file part ({uri, name, type}).

Only the models are fakes, as in ``test_walkthrough`` (whose scripted models this reuses): the
vision worker is the real ``VisionPipeline`` with an embedder and Qwen client keyed by frame
bytes, mocked at the Modal boundary. Screening, frame queue, dispatcher, write path, search
ranking, rules parser and composer are the real ones. Storage is in memory. No database, GPU,
camera or network beyond 127.0.0.1.

Needs Node 22.6 or later (``--experimental-strip-types``, as ``npm test`` in app/); skipped
without it.
"""

import contextlib
import json
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from uuid import UUID

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.intake import OutOfOrder
from secondlook_api.store.conversations import MemoryConversationStore
from secondlook_shared.config import load_settings
from secondlook_vision.worker import VisionPipeline
from test_walkthrough import (
    AMBIGUOUS,
    KITCHEN_NEW_ANGLE,
    KITCHEN_OTHER_ANGLE,
    LIVING_VIEW,
    TOKEN,
    MockVision,
    Models,
    WrittenSearchStore,
    vec,
)

REPO = Path(__file__).resolve().parents[2]
DRIVER = Path(__file__).with_name("phone_client_driver.ts")

# Five reference views per room (§5.3 A), matched by direction only.
KITCHEN_REFS = [vec(1.0, 0.0), vec(0.97, -0.1), vec(0.95, 0.12), vec(0.99, -0.05), vec(0.9, 0.05)]
LIVING_REFS = [vec(0.0, 1.0), vec(-0.1, 0.97), vec(0.12, 0.95), vec(-0.05, 0.99), vec(0.05, 0.9)]
LIVING_OTHER = vec(0.1, 1.0)

KEYS = {"item": "keys", "detail": "blue tag", "location": "on the counter beside the fruit bowl"}
WALLET = {"item": "wallet", "detail": "brown leather", "location": "on the counter"}
REMOTE_BLACK = {
    "item": "remote",
    "detail": "black with a red button",
    "location": "on the coffee table",
}
REMOTE_SILVER = {"item": "remote", "detail": "silver", "location": "on the round side table"}
GLASSES = {
    "item": "glasses",
    "detail": "with red frames",
    "location": "on the ledge by the doorway",
}
MUG = {"item": "mug", "detail": "blue", "location": "on the bookshelf"}


def _node() -> str | None:
    node = shutil.which("node")
    if node is None:
        return None
    out = subprocess.run([node, "--version"], capture_output=True, text=True, check=False)
    m = re.match(r"v(\d+)\.(\d+)", out.stdout.strip())
    return node if m and (int(m[1]), int(m[2])) >= (22, 6) else None


NODE = _node()
pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node 22.6+ for the app's client")


class Server:
    """The app on uvicorn in a thread, on a free localhost port, lifespan included."""

    def __init__(self, app) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        config = uvicorn.Config(app, log_level="warning", lifespan="on", access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True
        )

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.02)
        return self

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(10)
        self.sock.close()


def _blurry_jpeg() -> bytes:
    flat = np.full((480, 640), 128, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", flat, [cv2.IMWRITE_JPEG_QUALITY, 80])
    assert ok
    return buf.tobytes()


def _oversized_jpegs() -> tuple[bytes, bytes]:
    """A JPEG just over 300 KB (inside the multipart allowance) and one far over it."""
    noise = np.random.default_rng(7).integers(0, 256, (720, 960), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", noise, [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert ok and len(buf) > 400 * 1024
    far = buf.tobytes()
    near = far[: 300 * 1024 - 2] + b"\xff\xd9" + bytes(4096)  # 304 KB
    return near, far


def _backend():
    """Backend app with the scripted models. Counts frames that reached screening after a
    later frame of their session (OutOfOrder: answered 202 skipped_duplicate)."""
    app = create_app(load_settings(demo_token=TOKEN, qwen_cap_per_min=600))
    models = Models()
    rooms = app.state.room_store
    pipeline = VisionPipeline(
        models,
        models,
        lambda: (rooms.refs_version, {r.room_id: list(r.references) for r in rooms.list_rooms()}),
    )
    app.state.vision = MockVision(models, pipeline)
    search = WrittenSearchStore(app.state.write_store, rooms)
    conversations = MemoryConversationStore()
    app.state.query_stores = lambda: contextlib.nullcontext((search, conversations))
    screen, app.state.overtaken = app.state.screening.screen, []

    def counted(session_id, image, captured_at):
        try:
            return screen(session_id, image, captured_at)
        except OutOfOrder:
            app.state.overtaken.append(captured_at)
            raise

    app.state.screening.screen = counted
    return app, models


QUESTIONS = [
    ("Where are my keys?", "a"),
    ("I found my keys, but where's my wallet?", "a"),
    ("Where are my red glasses?", "a"),
    ("Where is the remote?", "b"),
    ("Those aren't mine", "b"),
    ("Those aren't mine", "b"),
    ("Where did I put the thing I open the door with?", "c"),
    ("Yes", "c"),
    ("Where's my billfold?", "d"),
    ("Where is my phone?", "e"),
    ("Who is this?", "f"),
]


def _walk(cache: Path):
    """One phone walk (rooms, capture, questions) against a fresh backend."""
    app, models = _backend()
    n = 0

    def cached(data: bytes) -> str:
        nonlocal n
        n += 1
        path = cache / f"{n:03d}.jpg"
        path.write_bytes(data)
        return path.as_uri()  # the phone's file:// URI

    plan_frames, previous = [], None
    for name, vector, items, fault in FRAMES:
        if vector == "same":
            data = previous  # the previous frame's bytes: a duplicate
        elif vector == "blurry":
            data = _blurry_jpeg()
        else:
            data = models.jpeg(vector, items)
        previous = data
        entry = {"name": name, "uri": cached(data)}
        if fault:
            entry["fault"] = fault
        plan_frames.append(entry)

    with Server(app) as server:
        plan = {
            "base_url": f"http://127.0.0.1:{server.port}{API_PREFIX}",
            "token": TOKEN,
            "rooms": {
                "Kitchen": [cached(models.jpeg(v)) for v in KITCHEN_REFS],
                "Living room": [cached(models.jpeg(v)) for v in LIVING_REFS],
            },
            "over_limit": [cached(models.jpeg(vec(0.7, 0.7))) for _ in range(21)],
            "full_batch": [cached(models.jpeg(vec(0.7, -0.7))) for _ in range(20)],
            "frames": plan_frames,
            "oversized": [cached(b) for b in _oversized_jpegs()],
            "late": cached(models.jpeg(LIVING_VIEW)),
            "questions": [{"say": s, "conversation": c} for s, c in QUESTIONS]
            + [{"say": "Where are my keys?", "conversation": "g", "input_mode": "native_text"}],
        }
        plan_path = cache.parent / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        run = subprocess.run(
            [NODE, "--experimental-strip-types", "--no-warnings", str(DRIVER), str(plan_path)],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=REPO,
            check=False,
        )
    assert run.returncode == 0, run.stderr
    return app, json.loads(run.stdout.strip().splitlines()[-1])


# (name, view, items, injected network fault on the first attempt)
FRAMES = [
    ("kitchen keys (first view: tentative)", KITCHEN_NEW_ANGLE, [KEYS], None),
    ("same view again", "same", [], None),
    ("motion blur", "blurry", [], None),
    ("kitchen wallet", KITCHEN_OTHER_ANGLE, [WALLET], "network_before"),
    ("living room, nothing", LIVING_VIEW, [], None),
    ("living room remotes", LIVING_OTHER, [REMOTE_BLACK, REMOTE_SILVER], None),
    ("doorway glasses", AMBIGUOUS, [GLASSES], "response_lost"),
    ("living room mug", LIVING_VIEW, [MUG], None),
]


def test_phone_flow_rooms_capture_and_questions_through_the_app_client(tmp_path):
    # With two uploads in flight, a stalled upload can reach the server after the next frame;
    # screening then answers it skipped_duplicate (out of capture order), as on a phone. That
    # depends on the host's scheduling, not on the code under test, so such a walk is run
    # again once on a fresh backend before the checks below.
    for attempt in range(2):
        cache = tmp_path / f"walk{attempt}" / "cache"
        cache.mkdir(parents=True)
        app, out = _walk(cache)
        if not app.state.overtaken:
            break
    assert not app.state.overtaken, "uploads overtook each other on both walks"

    # Frames over 300 KB: a 4xx the phone does not retry, whether the body was read (just over
    # the cap) or refused from its Content-Length (far over it).
    assert [(o["code"], o["result"], o["attempts"]) for o in out["oversized"]] == [
        ("PAYLOAD_TOO_LARGE", {"kind": "rejected", "httpStatus": 413}, 1)
    ] * 2
    # §10: every cached photo and frame was deleted after its upload, whatever the outcome.
    assert list(cache.iterdir()) == []

    # Every request carried the bearer token; multipart went without a hand-set Content-Type
    # (fetch sets the boundary), JSON bodies with application/json.
    assert {r["auth"] for r in out["requests"]} == {f"Bearer {TOKEN}", "Bearer not-the-token"}
    for r in out["requests"]:
        if r["method"] != "POST":
            continue
        if r["path"].endswith(("/reference-frames", "/vision/frames", "/stop")):
            assert r["contentType"] is None, r
        else:  # /rooms, /vision/sessions ({}), /assistant/query
            assert r["contentType"] == "application/json", r

    # A. Rooms: five references each; the spare room (20-photo batch) is gone.
    assert sorted((r["name"], r["reference_count"]) for r in out["rooms"]) == [
        ("Kitchen", 5),
        ("Living room", 5),
    ]
    kitchen = UUID(out["room_ids"]["Kitchen"])
    living = UUID(out["room_ids"]["Living room"])

    # B. Capture: the 202 statuses the phone saw, then the server's final frame statuses.
    cap = out["capture"]
    seen = {f["name"]: f for f in cap["frames"]}
    assert len(seen) == len(FRAMES)
    assert {name: f["status"] for name, f in seen.items()} == {
        "kitchen keys (first view: tentative)": "queued",
        "same view again": "skipped_duplicate",
        "motion blur": "skipped_blurry",
        "kitchen wallet": "queued",  # after one network failure, same frame_id
        "living room, nothing": "queued",
        "living room remotes": "queued",
        "doorway glasses": "already_received",  # the 202 was lost; the retry was not re-analyzed
        "living room mug": "queued",
    }
    assert seen["kitchen wallet"]["attempts"] == 2
    assert seen["doorway glasses"]["attempts"] == 2
    assert seen["kitchen keys (first view: tentative)"]["attempts"] == 1
    # About one frame a second (CaptureLoop timer), not a burst.
    assert cap["capture_ms"] >= (len(FRAMES) - 1) * 1000

    store = app.state.session_store
    final = {name: store.get_frame(UUID(f["frame_id"])) for name, f in seen.items()}
    assert {name: r.status for name, r in final.items()} == {
        "kitchen keys (first view: tentative)": "completed",
        "same view again": "skipped_duplicate",
        "motion blur": "skipped_blurry",
        "kitchen wallet": "completed",
        "living room, nothing": "completed",
        "living room remotes": "completed",
        "doorway glasses": "completed",
        "living room mug": "completed",
    }
    assert final["kitchen keys (first view: tentative)"].is_anchor is True  # first frame anchors
    assert final["same view again"].is_anchor is False
    # Analyzed once each, including the frame whose 202 was lost.
    calls = app.state.vision.calls
    assert calls[UUID(seen["doorway glasses"]["frame_id"])] == 1
    assert calls[UUID(seen["kitchen wallet"]["frame_id"])] == 1
    # Stop may return before the last queued frame is analyzed; that work still finishes
    # (§5.3 B). Oversized and late frames never got in.
    assert cap["stopped"]["frames_received"] == len(FRAMES)
    assert cap["stopped"]["frames_analyzed"] <= 6
    session = cap["session"]
    assert (session["status"], session["frames_pending"], session["frames_analyzed"]) == (
        "closed",
        0,
        6,
    )
    assert session["frames_received"] == len(FRAMES)

    # Sightings landed, with the rooms the references decide.
    rows = {(s.item, s.detail): s for s in app.state.write_store.sightings.values()}
    assert set(rows) == {
        ("keys", "blue tag"),
        ("wallet", "brown leather"),
        ("remote", "black with a red button"),
        ("remote", "silver"),
        ("glasses", "with red frames"),
        ("mug", "blue"),
    }
    assert (rows["keys", "blue tag"].room_id, rows["keys", "blue tag"].room_tentative) == (
        kitchen,
        True,
    )
    wallet_row = rows["wallet", "brown leather"]
    assert (wallet_row.room_id, wallet_row.room_tentative) == (kitchen, False)
    assert rows["remote", "silver"].room_id == living
    assert rows["remote", "black with a red button"].room_id == living
    assert rows["glasses", "with red frames"].room_id is None  # ambiguous view: unknown room
    assert rows["mug", "blue"].room_id == living

    # C. Questions (§13.1), as the Ask screen sends them.
    a = out["answers"]
    say = [(x["say"], x["outcome"], x["answer"]) for x in a]
    keys, wallet, glasses, remote1, remote2, remote3, door, yes, billfold, phone_q, who, spoken = a
    assert keys["outcome"] == "answered"
    assert "on the counter beside the fruit bowl, probably in the Kitchen," in keys["answer"], say
    assert wallet["outcome"] == "answered" and wallet["item"] == "wallet"
    assert "brown leather wallet on the counter in the Kitchen" in wallet["answer"], say
    assert "probably" not in wallet["answer"]
    assert glasses["attributes"] == ["red"]
    assert "on the ledge by the doorway" in glasses["answer"]
    assert " in the " not in glasses["answer"] and "probably" not in glasses["answer"]
    assert remote1["outcome"] == "answered" and remote1["has_more_matches"] is True
    assert remote2["outcome"] == "answered" and remote2["has_more_matches"] is False
    assert remote1["sources"][0]["id"] != remote2["sources"][0]["id"]
    assert {remote1["conversation_id"], remote2["conversation_id"]} == {remote3["conversation_id"]}
    assert "Living room" in remote1["answer"] and "Living room" in remote2["answer"]
    assert remote3["outcome"] == "no_match" and remote3["answer"] == "I don't have another match."
    assert door["outcome"] == "needs_clarification" and door["answer"] == "Do you mean the keys?"
    assert yes["outcome"] == "answered" and "keys" in yes["answer"]
    assert billfold["outcome"] == "needs_clarification"
    assert billfold["answer"] == "Do you mean the wallet?"
    assert phone_q["outcome"] == "no_match" and phone_q["answer"] == "I haven't seen the phone yet."
    assert who["outcome"] == "unsupported"
    assert spoken["input_mode"] == "native_text" and spoken["answer"] == keys["answer"]
    assert all(x["still_processing"] is False for x in a)
