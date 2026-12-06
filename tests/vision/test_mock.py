from datetime import datetime
from importlib.resources import files
from uuid import uuid4

import pytest
from pydantic import ValidationError
from secondlook_shared.contracts import FrameAnalysis
from secondlook_vision.mock import analyze_frame, embed_images

_FIXTURES = files("secondlook_shared").joinpath("fixtures", "vision")


@pytest.mark.parametrize(
    "name",
    ["empty", "failed", "doorway", "tentative_room", "none_saved", "same_label", "multiple_items"],
)
def test_analyze_frame_uses_fixture_and_echoes_frame_metadata(name):
    fixture = FrameAnalysis.model_validate_json(_FIXTURES.joinpath(f"{name}.json").read_bytes())
    captured_at = datetime.fromisoformat("2026-12-05T14:30:12-06:00")
    frame_id, session_id = uuid4(), uuid4()
    args = (f"mock:{name}".encode(), frame_id, session_id, captured_at, 3)

    result = analyze_frame(*args)

    assert result == analyze_frame(*args)
    assert result.frame_id == frame_id
    assert result.session_id == session_id
    assert result.captured_at.isoformat() == captured_at.isoformat()
    assert result.refs_version == 3
    assert result.status == fixture.status
    assert result.sightings == fixture.sightings
    assert result.room_match_score == fixture.room_match_score
    assert result.error == fixture.error
    assert result.model == fixture.model


def test_analyze_frame_defaults_to_completed_empty():
    fixture = FrameAnalysis.model_validate_json(_FIXTURES.joinpath("empty.json").read_bytes())
    result = analyze_frame(
        b"ordinary image bytes",
        fixture.frame_id,
        fixture.session_id,
        fixture.captured_at,
        fixture.refs_version,
    )
    assert result == fixture
    assert result.status == "completed"
    assert result.sightings == []


def test_embed_images_returns_deterministic_ordered_unit_vectors():
    images = [b"room A", b"room B", b"room A"]
    first, second, repeat = embed_images(images)

    assert [first, second, repeat] == embed_images(images)
    assert first == repeat
    assert first != second
    assert len(first) == len(second) == 384
    assert sum(value * value for value in first) == pytest.approx(1)
    assert embed_images([]) == []


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("reversed_bbox", "x1 <= x2 and y1 <= y2"),
        ("failed_with_sightings", "a failed analysis must not carry sightings"),
    ],
)
def test_invalid_vision_fixtures_are_rejected(name, error):
    payload = _FIXTURES.joinpath("invalid", f"{name}.json").read_bytes()
    with pytest.raises(ValidationError, match=error):
        FrameAnalysis.model_validate_json(payload)


def test_fixture_cases_represent_distinct_worker_outcomes():
    def load(name):
        return FrameAnalysis.model_validate_json(_FIXTURES.joinpath(f"{name}.json").read_bytes())

    empty, none_saved, failed = (load(name) for name in ("empty", "none_saved", "failed"))
    assert empty.status == none_saved.status == "completed"
    assert empty.sightings == none_saved.sightings == failed.sightings == []
    assert failed.status == "failed" and failed.error
    assert empty.room_match_score is None
    assert 0 <= none_saved.room_match_score <= 1

    doorway, tentative = (load(name) for name in ("doorway", "tentative_room"))
    assert doorway.room_match_score is None
    assert doorway.sightings[0].room_id is None
    assert "doorway" in doorway.sightings[0].location
    assert tentative.sightings[0].room_id.version == 4
    assert tentative.sightings[0].room_tentative
    assert 0 <= tentative.room_match_score <= 1

    for name in ("same_label", "multiple_items"):
        frame = load(name)
        assert frame.frame_id.version == frame.session_id.version == 4
        assert len(frame.sightings) == 2
        assert len({sighting.location for sighting in frame.sightings}) == 2
        assert len({sighting.item for sighting in frame.sightings}) == (
            1 if name == "same_label" else 2
        )
