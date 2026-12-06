"""MASTER_SPEC §12.2 cases 1-10, walked through in-process with mock vision (#148).

The in-process half of checkpoint C4, like ``test_typed_recall``: rooms and reference photos
go in through ``/rooms``, frames through ``/vision/sessions`` and ``/vision/frames``, then the
real screening (``secondlook_vision.screening``), frame queue, dispatcher and worker handler
run, and questions go through ``/assistant/query``. No GPU, phone, database or network.

Only the models are fakes. The vision worker is the real ``VisionPipeline`` (room matching with
recent-view agreement, description parsing, room join) with a scripted embedder and a scripted
Qwen client, both keyed by the frame's bytes; its reference source reads the app's room store,
so the vectors it matches are the ones the reference-photo route stored. Storage is the
in-memory write store; a small search store over it uses search.py's own ``rank``,
``next_offer`` and ``item_forms`` (the SQL is covered by tests/api/test_search.py).

Frames are small random-noise JPEGs: sharp, and different from each other, so the real
screening selects every one of them (anchor or changed). They are two seconds apart, inside
the 12-second glance gap, so consecutive views of an item merge as on the phone.
"""

import contextlib
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("fastapi")  # the api extra; CI installs it
cv2 = pytest.importorskip("cv2")  # the vision extra (real screening); CI installs it
np = pytest.importorskip("numpy")

from fastapi.testclient import TestClient
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.store.conversations import MemoryConversationStore
from secondlook_api.store.search import (
    Candidate,
    SearchResult,
    StorageUnavailable,
    item_forms,
    next_offer,
    rank,
)
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import AssistantResponse, SightingView
from secondlook_text.compose import NO_MORE_MATCHES
from secondlook_vision.screening import screen
from secondlook_vision.worker import VisionPipeline

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WAIT_S = 10.0


def vec(x: float, y: float) -> list[float]:
    """A 384-float embedding (DINOv2 size) whose direction is set by the first two values."""
    return [x, y] + [0.0] * 382


# Room views. Reference photos and frames are matched by direction only.
KITCHEN_REFS = [vec(1.0, 0.0), vec(0.97, -0.1)]
LIVING_REFS = [vec(0.0, 1.0), vec(-0.1, 0.97)]
KITCHEN_NEW_ANGLE = vec(1.0, 0.25)  # not one of the reference photos
KITCHEN_OTHER_ANGLE = vec(0.95, -0.3)
LIVING_VIEW = vec(0.2, 1.0)
AMBIGUOUS = vec(1.0, 1.0)  # as close to both rooms: no clear lead


class Models:
    """The scripted embedder and Qwen client. A frame's bytes select what they return."""

    def __init__(self) -> None:
        self.vectors: dict[bytes, list[float]] = {}
        self.items: dict[bytes, list[dict]] = {}
        self.crash: set[bytes] = set()
        self.gates: dict[bytes, threading.Event] = {}
        self._seed = 0

    def jpeg(self, vector: list[float], items=(), *, crash=False, gate=None) -> bytes:
        self._seed += 1
        noise = np.random.default_rng(self._seed).integers(0, 256, (96, 128), dtype=np.uint8)
        ok, buf = cv2.imencode(".jpg", noise, [cv2.IMWRITE_JPEG_QUALITY, 80])
        assert ok
        data = buf.tobytes()
        self.vectors[data] = vector
        self.items[data] = [dict(i) for i in items]
        if crash:
            self.crash.add(data)
        if gate is not None:
            self.gates[data] = gate
        return data

    def embed_images(self, images):
        return [self.vectors[image] for image in images]

    def complete_json(self, image, prompt, schema):
        return json.dumps({"sightings": self.items[image]})


class MockVision:
    """The vision provider the app calls: the real pipeline over the scripted models."""

    def __init__(self, models: Models, pipeline: VisionPipeline) -> None:
        self.models, self.pipeline = models, pipeline
        self.results: dict[UUID, object] = {}
        self.calls: dict[UUID, int] = {}

    def analyze_frame(self, image, frame_id, session_id, captured_at, refs_version):
        self.calls[frame_id] = self.calls.get(frame_id, 0) + 1
        gate = self.models.gates.get(image)
        if gate is not None:
            assert gate.wait(WAIT_S), "gated frame was never released"
        if image in self.models.crash:
            raise RuntimeError("worker crashed")  # the Modal call fails (case 9)
        result = self.pipeline.analyze_frame(image, frame_id, session_id, captured_at, refs_version)
        self.results[frame_id] = result
        return result

    def embed_images(self, images):
        return self.pipeline.embed_images(images)


class WrittenSearchStore:
    """The SearchStore contract (§7.7) over the sightings the write path stored."""

    def __init__(self, writes, rooms) -> None:
        self.writes, self.rooms = writes, rooms
        self.active: dict[UUID, dict] = {}

    def _candidates(self) -> list[Candidate]:
        names = {r.room_id: r.name for r in self.rooms.list_rooms()}
        return [
            Candidate(
                SightingView(
                    sighting_id=s.sighting_id,
                    item=s.item,
                    detail=s.detail,
                    room_name=names.get(s.room_id),
                    room_tentative=s.room_tentative,
                    location=s.location,
                    first_seen_at=s.first_seen_at,
                    seen_at=s.last_seen_at,
                )
            )
            for s in list(self.writes.sightings.values())
        ]

    def find_item(self, conversation_id, item, attributes):
        forms = set(item_forms(item))
        ranked = rank([c for c in self._candidates() if c.view.item in forms], attributes)
        views = {c.view.sighting_id: c.view for c in ranked}
        order = [c.view.sighting_id for c in ranked]
        offer = next_offer(order, [], views)
        self.active[conversation_id] = {
            "item": item,
            "order": order,
            "offered": [offer.sighting_id] if offer.sighting_id else [],
            "views": views,
        }
        if offer.sighting_id is None:
            return SearchResult("no_match", item=item)
        return SearchResult("answered", views[offer.sighting_id], offer.has_more, None, item)

    def reject_match(self, conversation_id):
        search = self.active.get(conversation_id)
        if search is None or not search["order"]:
            return SearchResult("needs_item")
        offer = next_offer(search["order"], search["offered"], search["views"])
        if offer.sighting_id is None:
            return SearchResult("exhausted", item=search["item"])
        search["offered"].append(offer.sighting_id)
        view = search["views"][offer.sighting_id]
        return SearchResult("answered", view, offer.has_more, None, search["item"])


class Walk:
    """One app, its client and the scripted models, for one walkthrough case."""

    def __init__(self) -> None:
        self.app = create_app(load_settings(demo_token=TOKEN, qwen_cap_per_min=600))
        assert self.app.state.screening._screen is screen  # the real screening, not the stand-in
        self.models = Models()
        rooms = self.app.state.room_store
        pipeline = VisionPipeline(
            self.models,
            self.models,
            lambda: (
                rooms.refs_version,
                {r.room_id: list(r.references) for r in rooms.list_rooms()},
            ),
        )
        self.vision = MockVision(self.models, pipeline)
        self.app.state.vision = self.vision  # before the lifespan starts the dispatcher
        self.search = WrittenSearchStore(self.app.state.write_store, rooms)
        self.conversations = MemoryConversationStore()
        self.app.state.query_stores = lambda: contextlib.nullcontext(
            (self.search, self.conversations)
        )
        self.base = datetime.now(UTC) - timedelta(minutes=10)
        self.client = TestClient(self.app)

    def __enter__(self):
        self.client.__enter__()
        return self

    def __exit__(self, *exc) -> None:
        self.client.__exit__(*exc)

    # ---- setup
    def room(self, name: str, views: list[list[float]]) -> UUID:
        r = self.client.post(f"{API_PREFIX}/rooms", json={"name": name}, headers=AUTH)
        assert r.status_code == 200, r.text
        room_id = r.json()["room_id"]
        photos = [
            ("images", (f"{i}.jpg", self.models.jpeg(v), "image/jpeg")) for i, v in enumerate(views)
        ]
        r = self.client.post(
            f"{API_PREFIX}/rooms/{room_id}/reference-frames", files=photos, headers=AUTH
        )
        assert r.status_code == 200 and r.json()["reference_count"] == len(views), r.text
        return UUID(room_id)

    def session(self) -> str:
        r = self.client.post(f"{API_PREFIX}/vision/sessions", headers=AUTH)
        assert r.status_code == 200, r.text
        return r.json()["session_id"]

    # ---- capture
    def post_frame(self, sid: str, fid: UUID, at_s: float, image: bytes) -> dict:
        r = self.client.post(
            f"{API_PREFIX}/vision/frames",
            data={
                "session_id": sid,
                "frame_id": str(fid),
                "captured_at": (self.base + timedelta(seconds=at_s)).isoformat(),
            },
            files={"image": ("f.jpg", image, "image/jpeg")},
            headers=AUTH,
        )
        assert r.status_code == 202, r.text
        return r.json()

    def frame(self, sid: str, at_s: float, view, *items, crash=False, gate=None) -> UUID:
        fid = uuid4()
        image = self.models.jpeg(view, items, crash=crash, gate=gate)
        body = self.post_frame(sid, fid, at_s, image)
        assert body["status"] == "queued", body  # the real screening selected it
        return fid

    def wait(self, *fids: UUID) -> list[str]:
        store = self.app.state.session_store
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            statuses = [store.get_frame(f).status for f in fids]
            if all(s not in ("queued", "running") for s in statuses):
                return statuses
            time.sleep(0.02)
        raise AssertionError(f"frames still pending: {statuses}")

    def at(self, seconds: float) -> datetime:
        return self.base + timedelta(seconds=seconds)

    # ---- results
    def rows(self, item: str) -> list:
        return sorted(
            (s for s in self.app.state.write_store.sightings.values() if s.item == item),
            key=lambda s: s.first_seen_at,
        )

    def ask(self, text: str, conversation_id=None, input_mode="typed") -> dict:
        body = {"text": text, "input_mode": input_mode}
        if conversation_id is not None:
            body["conversation_id"] = conversation_id
        r = self.client.post(f"{API_PREFIX}/assistant/query", json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        AssistantResponse.model_validate(r.json())
        return r.json()


def keys(location="on the counter beside the fruit bowl", detail="blue tag") -> dict:
    return {"item": "keys", "detail": detail, "location": location}


@pytest.fixture
def walk():
    with Walk() as w:
        yield w


# ---------------------------------------------------------------------------- cases


def test_case1_return_visit_from_a_new_angle_is_the_same_room_and_ambiguous_is_unknown(walk):
    kitchen = walk.room("Kitchen", KITCHEN_REFS)
    walk.room("Living room", LIVING_REFS)
    sid = walk.session()
    first = walk.frame(sid, 0, KITCHEN_NEW_ANGLE, keys())
    walk.wait(first)
    # A return visit to the kitchen, from another angle, in a later session.
    sid2 = walk.session()
    again = walk.frame(sid2, 30, KITCHEN_OTHER_ANGLE, keys())
    wallet = {"item": "wallet", "detail": "brown leather", "location": "on the counter"}
    agreed = walk.frame(sid2, 32, KITCHEN_NEW_ANGLE, wallet)
    unclear = walk.frame(
        sid2, 34, AMBIGUOUS, {"item": "mug", "detail": None, "location": "on the stool"}
    )
    assert walk.wait(again, agreed, unclear) == ["completed"] * 3

    r = walk.vision.results
    assert r[first].sightings[0].room_id == kitchen  # first clear view: tentative
    assert r[first].sightings[0].room_tentative is True
    assert r[again].sightings[0].room_id == kitchen
    assert (r[agreed].sightings[0].room_id, r[agreed].sightings[0].room_tentative) == (
        kitchen,
        False,
    )
    assert r[unclear].sightings[0].room_id is None  # ambiguous room: unknown, never a guess
    assert r[unclear].room_match_score is not None

    (row,) = [r for r in walk.rows("keys") if r.session_id == UUID(sid2)]
    assert row.room_id == kitchen  # the return visit stored the same room_id
    # The keys were seen on a first, still tentative view; the wallet once two views agreed.
    keys_answer = walk.ask("Where are my keys?")["answer"]
    assert "on the counter beside the fruit bowl, probably in the Kitchen," in keys_answer
    wallet_answer = walk.ask("Where is my wallet?")["answer"]
    assert "on the counter in the Kitchen" in wallet_answer and "probably" not in wallet_answer
    assert "on the stool" in walk.ask("Where is my mug?")["answer"]
    assert walk.rows("mug")[0].room_id is None


def test_case2_one_frame_two_items_with_the_same_label_are_two_sightings(walk):
    walk.room("Living room", LIVING_REFS)
    sid = walk.session()
    fid = walk.frame(
        sid,
        0,
        LIVING_VIEW,
        {"item": "remote", "detail": "black with a red button", "location": "on the coffee table"},
        {"item": "remote", "detail": "silver", "location": "on the round side table"},
    )
    assert walk.wait(fid) == ["completed"]
    assert {r.location for r in walk.rows("remote")} == {
        "on the coffee table",
        "on the round side table",
    }


def test_case3_retry_of_the_same_frame_adds_no_rows(walk):
    walk.room("Kitchen", KITCHEN_REFS)
    sid = walk.session()
    image = walk.models.jpeg(
        KITCHEN_NEW_ANGLE,
        [keys(), {"item": "wallet", "detail": "brown leather", "location": "on the counter"}],
    )
    fid = uuid4()
    assert walk.post_frame(sid, fid, 0, image)["status"] == "queued"
    assert walk.wait(fid) == ["completed"]
    before = {s.sighting_id: s for s in walk.app.state.write_store.sightings.values()}
    assert len(before) == 2
    # The phone retries the same frame (lost 202): received once, analyzed once.
    assert walk.post_frame(sid, fid, 0, image)["status"] == "already_received"
    time.sleep(0.2)
    assert walk.app.state.write_store.sightings == before
    assert walk.vision.calls[fid] == 1


def test_case4_older_frame_completing_late_leaves_last_seen_unchanged(walk):
    walk.room("Living room", LIVING_REFS)
    sid = walk.session()
    couch = keys("on the couch", "red tag")
    a = walk.frame(sid, 0, LIVING_VIEW, couch)
    walk.wait(a)
    gate = threading.Event()
    late = walk.frame(sid, 2, LIVING_VIEW, couch, gate=gate)  # held in the worker
    b = walk.frame(sid, 4, LIVING_VIEW, couch)
    assert walk.wait(b) == ["completed"]
    (row,) = walk.rows("keys")
    assert row.last_seen_at == walk.at(4)
    gate.set()
    assert walk.wait(late) == ["completed"]
    merged = walk.app.state.write_store.sightings[row.sighting_id]
    assert (merged.first_seen_at, merged.last_seen_at) == (walk.at(0), walk.at(4))
    answer = walk.ask("Where are my keys?")
    assert answer["sources"][0]["seen_at"] == walk.at(4).isoformat().replace("+00:00", "Z")


def test_case5_item_moves_couch_to_shelf_two_sightings_history_kept(walk):
    walk.room("Living room", LIVING_REFS)
    sid = walk.session()
    fids = [
        walk.frame(sid, 0, LIVING_VIEW, keys("on the couch", "red tag")),
        walk.frame(sid, 2, LIVING_VIEW, keys("on the shelf", "red tag")),
        walk.frame(sid, 4, LIVING_VIEW, keys("on the shelf", "red tag")),
    ]
    assert walk.wait(*fids) == ["completed"] * 3
    couch, shelf = walk.rows("keys")
    assert (couch.location, couch.last_seen_at) == ("on the couch", walk.at(0))
    assert (shelf.location, shelf.last_seen_at) == ("on the shelf", walk.at(4))
    answer = walk.ask("Where are my keys?")
    assert "on the shelf in the Living room" in answer["answer"]


@pytest.mark.parametrize("final_rejection", ["Those aren't mine", "Show me the next one"])
def test_case6_those_arent_mine_gives_the_next_distinct_match_then_exhaustion(walk, final_rejection):
    walk.room("Kitchen", KITCHEN_REFS)
    walk.room("Living room", LIVING_REFS)
    sid = walk.session()
    fids = [
        walk.frame(sid, 0, KITCHEN_NEW_ANGLE, keys()),
        walk.frame(sid, 30, LIVING_VIEW, keys("on the couch", "red tag")),
    ]
    assert walk.wait(*fids) == ["completed"] * 2

    first = walk.ask("Where are my keys?")
    assert first["outcome"] == "answered" and first["has_more_matches"] is True
    assert "on the couch" in first["answer"]  # most recent first
    cid = first["conversation_id"]
    second = walk.ask("Those aren't mine", cid)
    assert second["outcome"] == "answered" and second["has_more_matches"] is False
    assert "on the counter beside the fruit bowl" in second["answer"]
    assert second["sources"][0]["id"] != first["sources"][0]["id"]
    third = walk.ask(final_rejection, cid)
    assert third["outcome"] == "no_match" and third["answer"].startswith(NO_MORE_MATCHES)


def test_case7_typed_and_spoken_questions_get_the_identical_answer(walk):
    walk.room("Kitchen", KITCHEN_REFS)
    sid = walk.session()
    assert walk.wait(walk.frame(sid, 0, KITCHEN_NEW_ANGLE, keys())) == ["completed"]
    typed = walk.ask("Where are my keys?", input_mode="typed")
    spoken = walk.ask("Where are my keys?", input_mode="native_text")
    assert typed["answer"] == spoken["answer"] and typed["outcome"] == "answered"
    assert (typed["input_mode"], spoken["input_mode"]) == ("typed", "native_text")


def test_case8_storage_down_is_storage_unavailable_and_empty_history_is_no_match(walk):
    assert walk.ask("Where are my keys?")["outcome"] == "no_match"  # nothing captured yet

    @contextlib.contextmanager
    def down():
        raise StorageUnavailable("OperationalError")
        yield  # pragma: no cover

    walk.app.state.query_stores = down
    answer = walk.ask("Where are my keys?")
    assert answer["outcome"] == "storage_unavailable" and answer["sources"] == []


def test_case9_worker_crash_is_failed_not_empty(walk):
    walk.room("Kitchen", KITCHEN_REFS)
    sid = walk.session()
    crashed = walk.frame(sid, 0, KITCHEN_NEW_ANGLE, keys(), crash=True)
    empty = walk.frame(sid, 2, KITCHEN_NEW_ANGLE)  # analyzed, nothing seen
    assert walk.wait(crashed, empty) == ["failed", "completed"]
    assert walk.vision.calls[crashed] == 2  # retried once while the bytes were in memory
    assert walk.rows("keys") == []
    info = walk.client.get(f"{API_PREFIX}/vision/sessions/{sid}", headers=AUTH).json()
    assert info["frames_pending"] == 0
    assert walk.ask("Where are my keys?")["outcome"] == "no_match"


def _spoken_time(seen_at: datetime) -> str:
    """The time as the composer says it (household time; "yesterday" across midnight)."""
    zone = ZoneInfo(load_settings().household_tz)
    seen = seen_at.astimezone(zone)
    clock = f"{seen.hour % 12 or 12}:{seen.minute:02d} {'AM' if seen.hour < 12 else 'PM'}"
    days = (datetime.now(zone).date() - seen.date()).days
    return f"yesterday at {clock}" if days == 1 else f"at {clock}"


def test_case10_doorway_item_has_no_room_and_the_answer_names_none(walk):
    walk.room("Kitchen", KITCHEN_REFS)
    walk.room("Living room", LIVING_REFS)
    sid = walk.session()
    glasses = {
        "item": "glasses",
        "detail": "dark framed",
        "location": "on the ledge beside the doorway",
    }
    fid = walk.frame(sid, 0, AMBIGUOUS, glasses)
    assert walk.wait(fid) == ["completed"]
    (row,) = walk.rows("glasses")
    assert row.room_id is None and row.room_tentative is False
    answer = walk.ask("Where are my glasses?")
    assert answer["outcome"] == "answered"
    text = answer["answer"]
    # §12.2 case 10 and §8: the answer gives the landmark and leaves the unknown room out,
    # with its connecting words. Exact sentence, as the composer words it.
    assert text == (
        f"I last saw the dark framed glasses on the ledge beside the doorway "
        f"{_spoken_time(row.last_seen_at)}."
    )
    assert "on the ledge beside the doorway" in text
    # No room phrase for any room: neither "in the <room>" nor "probably in the <room>".
    for name in ("Kitchen", "Living room"):
        assert f"in the {name}" not in text and f"probably in the {name}" not in text
        assert name.lower() not in text.lower()
    assert " in the " not in text and "probably" not in text
