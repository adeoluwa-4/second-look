"""Vision contracts (MASTER_SPEC §7.3, §7.5)."""

from datetime import datetime
from typing import Any
from uuid import uuid1, uuid4

import pytest
from pydantic import ValidationError
from secondlook_shared.contracts import (
    FrameAccepted,
    FrameAnalysis,
    ScreeningDecision,
    VisionSighting,
)

NOW = "2026-12-05T14:30:00-06:00"


def sighting(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "item": "keys",
        "detail": "silver ring",
        "room_id": str(uuid4()),
        "room_tentative": False,
        "location": "on the kitchen counter",
        "bbox": [0.1, 0.2, 0.3, 0.4],
    }
    base.update(overrides)
    return base


def analysis(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "frame_id": str(uuid4()),
        "session_id": str(uuid4()),
        "captured_at": NOW,
        "status": "completed",
        "room_match_score": 0.82,
        "refs_version": 3,
        "model": "Qwen/Qwen3-VL-4B-Instruct",
        "sightings": [sighting()],
    }
    base.update(overrides)
    return base


# --- FrameAccepted / ScreeningDecision ---------------------------------------------------


def test_frame_accepted_valid() -> None:
    fa = FrameAccepted(frame_id=uuid4(), status="already_received", is_anchor=False)
    assert fa.status == "already_received"


def test_frame_accepted_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError):
        FrameAccepted(frame_id=uuid4(), status="analyzed", is_anchor=False)


def test_screening_decision_valid() -> None:
    assert ScreeningDecision(selected=True, reason="anchor", is_anchor=True).is_anchor


def test_screening_decision_rejects_unknown_reason() -> None:
    with pytest.raises(ValidationError):
        ScreeningDecision(selected=False, reason="dark", is_anchor=False)


# --- VisionSighting -----------------------------------------------------------------------


def test_sighting_valid_and_defaults() -> None:
    s = VisionSighting.model_validate(
        {"item": "wallet", "room_id": None, "location": "by the front door"}
    )
    assert s.detail is None
    assert s.room_tentative is False
    assert s.bbox is None


def test_sighting_item_lowercased_and_trimmed() -> None:
    assert VisionSighting.model_validate(sighting(item="  Car Keys ")).item == "car keys"


@pytest.mark.parametrize("item", ["", "   ", "k" * 41])
def test_sighting_item_length(item: str) -> None:
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(item=item))


def test_sighting_item_cap_counts_after_trim() -> None:
    assert VisionSighting.model_validate(sighting(item=" " + "k" * 40 + " ")).item == "k" * 40


def test_sighting_detail_cap() -> None:
    assert VisionSighting.model_validate(sighting(detail="d" * 80)).detail == "d" * 80
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(detail="d" * 81))


def test_sighting_detail_rejects_empty_string() -> None:
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(detail=""))


def test_sighting_location_required() -> None:
    data = sighting()
    del data["location"]
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(data)


@pytest.mark.parametrize("location", [None, "", "  ", "l" * 121])
def test_sighting_location_invalid(location: str | None) -> None:
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(location=location))


def test_sighting_room_id_required_but_nullable() -> None:
    assert VisionSighting.model_validate(sighting(room_id=None)).room_id is None
    data = sighting()
    del data["room_id"]
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(data)


def test_sighting_room_tentative() -> None:
    assert VisionSighting.model_validate(sighting(room_tentative=True)).room_tentative is True
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(room_tentative="maybe"))


@pytest.mark.parametrize("bbox", [[0, 0, 1, 1], [0.5, 0.5, 0.5, 0.5]])
def test_sighting_bbox_valid(bbox: list[float]) -> None:
    assert VisionSighting.model_validate(sighting(bbox=bbox)).bbox == tuple(bbox)


@pytest.mark.parametrize(
    "bbox",
    [
        [-0.1, 0.2, 0.3, 0.4],  # below 0
        [0.1, 0.2, 1.3, 0.4],  # above 1 (pixels, not normalized)
        [0.1, 0.2, 0.3],  # too short
        [0.1, 0.2, 0.3, 0.4, 0.5],  # too long
        [0.5, 0.2, 0.3, 0.4],  # x1 > x2
        [0.1, 0.6, 0.3, 0.4],  # y1 > y2
    ],
)
def test_sighting_bbox_invalid(bbox: list[float]) -> None:
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(bbox=bbox))


def test_sighting_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(confidence=0.9))


# --- FrameAnalysis ------------------------------------------------------------------------


def test_analysis_valid() -> None:
    fa = FrameAnalysis.model_validate(analysis())
    assert fa.captured_at == datetime.fromisoformat(NOW)
    assert fa.sightings[0].item == "keys"
    assert fa.error is None


def test_analysis_completed_empty_means_nothing_worth_saving() -> None:
    data = analysis(sightings=[])
    assert FrameAnalysis.model_validate(data).sightings == []
    del data["sightings"]
    assert FrameAnalysis.model_validate(data).sightings == []


def test_analysis_failed_valid() -> None:
    fa = FrameAnalysis.model_validate(
        analysis(status="failed", sightings=[], room_match_score=None, error="worker timeout")
    )
    assert fa.status == "failed"


def test_analysis_failed_with_sightings_rejected() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(status="failed", error="x"))


def test_analysis_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(status="empty"))


@pytest.mark.parametrize("score", [0.0, 1.0, None])
def test_analysis_room_match_score_valid(score: float | None) -> None:
    assert FrameAnalysis.model_validate(analysis(room_match_score=score)).room_match_score == score


@pytest.mark.parametrize("score", [-0.01, 1.01])
def test_analysis_room_match_score_out_of_range(score: float) -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(room_match_score=score))


def test_analysis_room_match_score_required() -> None:
    data = analysis()
    del data["room_match_score"]
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(data)


def test_analysis_requires_timezone() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(captured_at="2026-12-05T14:30:00"))


def test_analysis_rejects_negative_refs_version() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(refs_version=-1))


@pytest.mark.parametrize("model", ["", "m" * 201])
def test_analysis_model_name_length(model: str) -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(model=model))


def test_analysis_error_cap() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(status="failed", sightings=[], error="e" * 501))


def test_analysis_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(image_b64="AAAA"))


def test_analysis_invalid_nested_sighting_rejected() -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(sightings=[sighting(location="")]))


def test_analysis_round_trips_through_json() -> None:
    fa = FrameAnalysis.model_validate(analysis())
    assert FrameAnalysis.model_validate_json(fa.model_dump_json()) == fa


# --- UUID v4 (MASTER_SPEC §7.1 "IDs: UUID v4"; PR #41 review, Vision) ----------------------


@pytest.mark.parametrize("field", ["frame_id", "session_id"])
def test_analysis_rejects_uuid1(field: str) -> None:
    with pytest.raises(ValidationError):
        FrameAnalysis.model_validate(analysis(**{field: str(uuid1())}))


def test_frame_accepted_rejects_uuid1() -> None:
    FrameAccepted(frame_id=uuid4(), status="queued", is_anchor=False)
    with pytest.raises(ValidationError):
        FrameAccepted(frame_id=uuid1(), status="queued", is_anchor=False)


def test_sighting_rejects_uuid1_room() -> None:
    with pytest.raises(ValidationError):
        VisionSighting.model_validate(sighting(room_id=str(uuid1())))


@pytest.mark.parametrize("score", [0.0, 0.5, 1.0, None])
def test_room_match_score_mapped_range_valid(score: float | None) -> None:
    # Vision publishes (raw cosine + 1) / 2, so -1 maps to 0.0 and 1 to 1.0; null = no score.
    assert FrameAnalysis.model_validate(analysis(room_match_score=score)).room_match_score == score
