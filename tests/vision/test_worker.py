import json
import logging
from datetime import UTC, datetime
from importlib.resources import files
from uuid import UUID

import pytest
from secondlook_shared.contracts import FrameAnalysis
from secondlook_vision.describe import QWEN_MODEL, VisionOutputTruncated
from secondlook_vision.references import PostgresReferenceSource
from secondlook_vision.worker import VisionPipeline

KITCHEN = UUID("00000000-0000-4000-8000-0000000000a1")
BEDROOM = UUID("00000000-0000-4000-8000-0000000000a2")
SESSION_A = UUID("00000000-0000-4000-8000-0000000000b1")
SESSION_B = UUID("00000000-0000-4000-8000-0000000000b2")
FRAME_ID = UUID("00000000-0000-4000-8000-0000000000c1")
NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


def vec(x: float, y: float) -> list[float]:
    """A 384-float embedding (DINOv2 size) whose direction is set by the first two values."""
    return [x, y] + [0.0] * 382


REFERENCES = {KITCHEN: [vec(1.0, 0.0)], BEDROOM: [vec(0.0, 1.0)]}

KITCHEN_VIEW = b"kitchen view"
BEDROOM_VIEW = b"bedroom view"
VECTORS = {KITCHEN_VIEW: vec(1.0, 0.02), BEDROOM_VIEW: vec(0.02, 1.0)}
DESK_KEYS = {"item": "keys", "detail": "blue tag", "location": "on the desk"}


class FakeEmbedder:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[list[bytes]] = []

    def embed_images(self, images):
        self.calls.append(list(images))
        if self.error is not None:
            raise self.error
        return [VECTORS.get(image, vec(0.0, 0.0)) for image in images]


class FakeClient:
    def __init__(self, *sightings, raw: str | None = None) -> None:
        self.raw = raw if raw is not None else json.dumps({"sightings": list(sightings)})

    def complete_json(self, image, prompt, schema):
        return self.raw


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeReferences:
    def __init__(self, version: int = 1, references=None) -> None:
        self.version = version
        self.references = REFERENCES if references is None else references
        self.reads = 0

    def __call__(self):
        self.reads += 1
        return self.version, self.references


def pipeline(client=None, embedder=None, references=None, clock=None):
    return VisionPipeline(
        embedder or FakeEmbedder(),
        client or FakeClient(DESK_KEYS),
        references or FakeReferences(),
        clock=clock or FakeClock(),
    )


def analyze(worker, image=KITCHEN_VIEW, session_id=SESSION_A, refs_version=1):
    result = worker.analyze_frame(image, FRAME_ID, session_id, NOW, refs_version)
    assert FrameAnalysis.model_validate_json(result.model_dump_json()) == result
    assert (result.frame_id, result.session_id, result.captured_at) == (FRAME_ID, session_id, NOW)
    assert result.model == QWEN_MODEL
    return result


def rooms(result):
    return [(s.room_id, s.room_tentative) for s in result.sightings]


def test_room_is_joined_onto_sightings_tentative_until_agreed():
    worker = pipeline(
        FakeClient(DESK_KEYS, {"item": "mug", "detail": None, "location": "on the shelf"})
    )

    first = analyze(worker)
    assert first.status == "completed"
    assert first.room_match_score == pytest.approx(1.0, abs=0.01)
    assert rooms(first) == [(KITCHEN, True), (KITCHEN, True)]

    assert rooms(analyze(worker)) == [(KITCHEN, False), (KITCHEN, False)]


def test_failed_description_stays_failed_with_room_score():
    result = analyze(pipeline(FakeClient(raw="{")))

    assert result.status == "failed"
    assert result.error == "invalid vision model output"
    assert result.sightings == []
    assert result.room_match_score == pytest.approx(1.0, abs=0.01)


def test_embedding_failure_is_a_failed_frame():
    client = FakeClient(DESK_KEYS)
    client.complete_json = None  # the description must not run
    result = analyze(pipeline(client, FakeEmbedder(RuntimeError("cuda oom"))))

    assert result.status == "failed"
    assert result.error == "room embedding failed"
    assert result.sightings == []
    assert result.room_match_score is None
    assert "cuda oom" not in result.model_dump_json()


def test_refs_version_reloads_on_increase_and_never_rolls_back():
    references = FakeReferences(version=1)
    worker = pipeline(references=references)

    assert analyze(worker, refs_version=1).refs_version == 1
    assert analyze(worker, refs_version=1).refs_version == 1
    assert references.reads == 1

    references.version, references.references = 3, {BEDROOM: [vec(1.0, 0.0)]}
    result = analyze(worker, refs_version=3)
    assert references.reads == 2
    assert result.refs_version == 3
    # New references and a fresh matcher: the kitchen view now matches the new room.
    assert rooms(result) == [(BEDROOM, True)]

    assert analyze(worker, refs_version=2).refs_version == 3
    assert references.reads == 2

    # A source that answers with an older version never replaces newer references.
    references.version, references.references = 2, REFERENCES
    lagging = analyze(worker, refs_version=4)
    assert (lagging.status, lagging.refs_version) == ("completed", 3)
    assert worker.refs_version == 3


class OperationalError(Exception):
    """Stands in for psycopg.OperationalError (refused connection or connect_timeout)."""


def _raises(error):
    def source():
        raise error

    return source


@pytest.mark.parametrize(
    "source",
    [
        _raises(ConnectionError("database down")),
        _raises(OperationalError("connection timeout expired")),
        _raises(TimeoutError("read timed out")),
        PostgresReferenceSource(""),  # VISION_DB_URL missing from the secret
    ],
    ids=["connection", "connect-timeout", "timeout", "missing-dsn"],
)
def test_reference_read_failure_is_a_failed_frame(source):
    result = analyze(pipeline(references=source), refs_version=2)

    assert result.status == "failed"
    assert result.error == "room references unavailable"
    assert result.sightings == []
    assert result.refs_version == 0
    assert "database" not in result.model_dump_json()
    assert "timeout" not in result.model_dump_json()


def test_failed_reload_after_a_good_load_fails_the_frame_and_keeps_references():
    references = FakeReferences(version=1)
    clock = FakeClock()
    worker = pipeline(references=references, clock=clock)
    analyze(worker, refs_version=1)

    def broken():
        raise OperationalError("connection timeout expired")

    worker._reference_source = broken
    result = analyze(worker, refs_version=2)
    assert (result.status, result.error, result.refs_version) == (
        "failed",
        "room references unavailable",
        1,
    )
    assert result.sightings == []

    worker._reference_source = references
    references.version = 2
    clock.now += 10
    assert analyze(worker, refs_version=2).status == "completed"


def test_lagging_source_keeps_sightings_without_room_evidence():
    references = FakeReferences(version=3)
    worker = pipeline(references=references)

    result = analyze(worker, refs_version=4)

    assert (result.status, result.error, result.refs_version) == ("completed", None, 3)
    assert [s.item for s in result.sightings] == ["keys"]
    assert rooms(result) == [(None, False)]
    assert result.room_match_score is None


def test_lagging_frames_leave_the_agreement_history_alone():
    worker = pipeline(references=FakeReferences(version=3))
    analyze(worker, refs_version=3)  # kitchen, tentative

    assert rooms(analyze(worker, refs_version=4)) == [(None, False)]
    assert rooms(analyze(worker, refs_version=4)) == [(None, False)]

    # The lagging frames added nothing to the history, so the next matched kitchen view
    # agrees with the first one (two None slots would have left it tentative).
    assert rooms(analyze(worker, refs_version=3)) == [(KITCHEN, False)]


def test_lagging_source_is_reread_at_most_every_10_s():
    references = FakeReferences(version=3)
    clock = FakeClock()
    worker = pipeline(references=references, clock=clock)

    analyze(worker, refs_version=4)
    clock.now += 9.9
    references.version = 4
    lagging = analyze(worker, refs_version=4)
    assert (lagging.refs_version, rooms(lagging)) == (3, [(None, False)])
    assert references.reads == 1

    clock.now += 0.1
    caught_up = analyze(worker, refs_version=4)
    assert references.reads == 2
    assert (caught_up.refs_version, rooms(caught_up)) == (4, [(KITCHEN, True)])

    # Caught up: the next version increase reads at once, with no cooldown.
    references.version = 5
    assert analyze(worker, refs_version=5).refs_version == 5
    assert references.reads == 3


def test_failed_read_is_retried_at_most_every_10_s_and_fails_frames_meanwhile():
    clock = FakeClock()
    references = FakeReferences(version=2)
    calls = []

    def flaky():
        calls.append(clock.now)
        if len(calls) == 1:
            raise OperationalError("connection timeout expired")
        return references()

    worker = pipeline(references=flaky, clock=clock)

    assert analyze(worker, refs_version=2).error == "room references unavailable"
    clock.now += 5
    assert analyze(worker, refs_version=2).error == "room references unavailable"
    assert len(calls) == 1

    clock.now += 5
    assert analyze(worker, refs_version=2).status == "completed"
    assert len(calls) == 2


@pytest.mark.parametrize("size", [383, 385, 0])
def test_wrong_embedding_size_is_a_failed_frame(size):
    class WrongSize:
        def embed_images(self, images):
            return [[0.1] * size for _ in images]

    result = analyze(pipeline(embedder=WrongSize()))

    assert (result.status, result.error) == ("failed", "room embedding failed")
    assert result.sightings == []


def test_missing_embedding_is_a_failed_frame():
    class NoVectors:
        def embed_images(self, images):
            return []

    result = analyze(pipeline(embedder=NoVectors()))

    assert (result.status, result.error) == ("failed", "room embedding failed")


def test_truncated_description_is_a_failed_frame():
    class Truncating:
        def complete_json(self, image, prompt, schema):
            raise VisionOutputTruncated

    result = analyze(pipeline(Truncating()))

    assert (result.status, result.error) == ("failed", "vision output truncated")
    assert result.sightings == []


def test_stale_reload_logs_once_per_read_not_per_frame(caplog):
    references = FakeReferences(version=3)
    clock = FakeClock()
    worker = pipeline(references=references, clock=clock)
    stale = "room references behind frame: requested_refs_version=4 loaded_refs_version=3 reason=stale_refs"

    with caplog.at_level(logging.INFO, logger="secondlook_vision.worker"):
        analyze(worker, refs_version=4)
        analyze(worker, refs_version=4)  # cooldown: no read, no log
        clock.now += 10
        analyze(worker, refs_version=4)  # re-read, still behind

    messages = [r.getMessage() for r in caplog.records]
    assert messages == [
        "loaded room references: refs_version=3 rooms=2 vectors=2",
        stale,
        stale,
    ]
    assert references.reads == 2
    assert "0.0" not in caplog.text


FAKE_DSN = "postgresql://secondlook_vision_ro.abc:hunter2@db.example.com:5432/postgres"


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_reference_read_failure_logs_class_name_once_per_read(caplog):
    clock = FakeClock()
    worker = pipeline(
        references=_raises(OperationalError(f'connection to "{FAKE_DSN}" failed')), clock=clock
    )

    with caplog.at_level(logging.INFO, logger="secondlook_vision.worker"):
        first = analyze(worker, refs_version=2)
        clock.now += 5
        in_cooldown = analyze(worker, refs_version=2)  # no read, so no second warning
        clock.now += 5
        analyze(worker, refs_version=2)  # cooldown over: a new read, a new warning

    assert first.error == in_cooldown.error == "room references unavailable"
    assert (
        _warnings(caplog)
        == ["room references read failed: error=OperationalError retry_in_s=10"] * 2
    )


def test_reference_read_failure_log_never_contains_the_message(caplog):
    worker = pipeline(references=_raises(OperationalError(f'connection to "{FAKE_DSN}" failed')))

    with caplog.at_level(logging.INFO, logger="secondlook_vision.worker"):
        analyze(worker, refs_version=2)

    assert _warnings(caplog)
    for secret in ("hunter2", "db.example.com", "postgresql://", "secondlook_vision_ro"):
        assert secret not in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


def test_room_embedding_failure_logs_class_name_only(caplog):
    worker = pipeline(embedder=FakeEmbedder(RuntimeError(f"cuda oom while reading {FAKE_DSN}")))

    with caplog.at_level(logging.INFO, logger="secondlook_vision.worker"):
        result = analyze(worker)

    assert result.error == "room embedding failed"
    assert "room embedding failed: error=RuntimeError" in _warnings(caplog)
    assert "hunter2" not in caplog.text and "cuda oom" not in caplog.text


def test_reference_load_logs_counts_only(caplog):
    references = FakeReferences(
        version=3, references={KITCHEN: [vec(1.0, 0.0), vec(0.9, 0.1)], BEDROOM: [vec(0.0, 1.0)]}
    )
    worker = pipeline(references=references)

    with caplog.at_level(logging.INFO, logger="secondlook_vision.worker"):
        analyze(worker, refs_version=3)
        analyze(worker, refs_version=3)  # no reload, no second line

    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["loaded room references: refs_version=3 rooms=2 vectors=3"]
    assert "0.9" not in caplog.text


def test_matchers_are_per_session():
    worker = pipeline()

    analyze(worker, KITCHEN_VIEW, SESSION_A)
    # Session B's first view is not agreed by session A's history.
    assert rooms(analyze(worker, BEDROOM_VIEW, SESSION_B)) == [(BEDROOM, True)]
    assert rooms(analyze(worker, KITCHEN_VIEW, SESSION_A)) == [(KITCHEN, False)]
    assert rooms(analyze(worker, BEDROOM_VIEW, SESSION_B)) == [(BEDROOM, False)]


def test_no_references_leaves_room_unknown():
    result = analyze(pipeline(references=FakeReferences(version=0, references={})), refs_version=0)

    assert result.status == "completed"
    assert result.refs_version == 0
    assert result.room_match_score is None
    assert rooms(result) == [(None, False)]


def test_embed_images_delegates_in_order():
    embedder = FakeEmbedder()
    out = pipeline(embedder=embedder).embed_images([BEDROOM_VIEW, KITCHEN_VIEW])

    assert out == [VECTORS[BEDROOM_VIEW], VECTORS[KITCHEN_VIEW]]
    assert embedder.calls == [[BEDROOM_VIEW, KITCHEN_VIEW]]


@pytest.mark.parametrize("case", ["multiple_items", "same_label", "doorway", "empty"])
def test_pipeline_reproduces_shared_vision_fixtures(case):
    fixture = FrameAnalysis.model_validate_json(
        files("secondlook_shared").joinpath("fixtures", "vision", f"{case}.json").read_bytes()
    )
    client = FakeClient(
        *[{"item": s.item, "detail": s.detail, "location": s.location} for s in fixture.sightings]
    )
    worker = pipeline(client, references=FakeReferences(fixture.refs_version, REFERENCES))

    result = worker.analyze_frame(
        KITCHEN_VIEW,
        fixture.frame_id,
        fixture.session_id,
        fixture.captured_at,
        fixture.refs_version,
    )

    assert FrameAnalysis.model_validate(result.model_dump(mode="json")) == result
    assert (result.status, result.refs_version) == (fixture.status, fixture.refs_version)
    assert [(s.item, s.detail, s.location) for s in result.sightings] == [
        (s.item, s.detail, s.location) for s in fixture.sightings
    ]
    assert rooms(result) == [(KITCHEN, True)] * len(fixture.sightings)
