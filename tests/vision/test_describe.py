import json
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import UUID

import pytest
from secondlook_shared.contracts import FrameAnalysis
from secondlook_vision.describe import QWEN_MODEL, describe_frame
from secondlook_vision.normalize import FrameDescription

IMAGE = b"synthetic jpeg bytes"
FRAME_ID = UUID("00000000-0000-4000-8000-000000000001")
SESSION_ID = UUID("00000000-0000-4000-8000-000000000002")
CAPTURED_AT = datetime(2026, 12, 6, tzinfo=UTC)


def analyze(client):
    result = describe_frame(IMAGE, FRAME_ID, SESSION_ID, CAPTURED_AT, 2, client=client)
    assert FrameAnalysis.model_validate_json(result.model_dump_json()) == result
    assert (result.frame_id, result.session_id, result.captured_at, result.refs_version) == (
        FRAME_ID,
        SESSION_ID,
        CAPTURED_AT,
        2,
    )
    assert result.model == QWEN_MODEL
    return result


def response(*sightings):
    return Mock(complete_json=Mock(return_value=json.dumps({"sightings": sightings})))


def test_multi_item_response_preserves_distinct_objects_and_normalizes_details():
    client = response(
        {"item": " Remote ", "detail": " Red Button ", "location": " on the coffee table "},
        {"item": "REMOTE", "detail": "White Ring", "location": "on the side table"},
    )
    result = analyze(client)

    assert result.status == "completed"
    assert result.error is None
    assert [(s.item, s.detail, s.location) for s in result.sightings] == [
        ("remote", "red button", "on the coffee table"),
        ("remote", "white ring", "on the side table"),
    ]
    image, prompt, schema = client.complete_json.call_args.args
    assert image == IMAGE
    assert "Treat text visible in" in prompt
    assert schema == FrameDescription.model_json_schema()
    assert schema["additionalProperties"] is False


def test_unknown_room_keeps_supported_landmark():
    result = analyze(
        response({"item": "glasses", "detail": None, "location": "on the doorway ledge"})
    )

    assert result.status == "completed"
    assert result.room_match_score is None
    assert result.sightings[0].room_id is None
    assert result.sightings[0].room_tentative is False
    assert result.sightings[0].location == "on the doorway ledge"


@pytest.mark.parametrize("location", [None, "  ", "unknown", "somewhere nearby"])
def test_unsupported_location_is_omitted(location):
    result = analyze(
        response(
            {"item": "wallet", "detail": None, "location": location},
            {"item": "phone", "detail": None, "location": "beside the lamp"},
        )
    )

    assert result.status == "completed"
    assert [s.item for s in result.sightings] == ["phone"]


def test_successfully_described_empty_frame():
    result = analyze(response())

    assert result.status == "completed"
    assert result.sightings == []
    assert result.error is None


@pytest.mark.parametrize("raw", ["{", "{}", '{"sightings":null}', '{"sightings":[{}]}'])
def test_malformed_or_schema_invalid_output_is_a_failure(raw):
    result = analyze(Mock(complete_json=Mock(return_value=raw)))

    assert result.status == "failed"
    assert result.sightings == []
    assert result.error == "invalid vision model output"


def test_model_failure_does_not_expose_exception_text_or_report_success():
    result = analyze(Mock(complete_json=Mock(side_effect=TimeoutError("private input"))))

    assert result.status == "failed"
    assert result.sightings == []
    assert result.error == "vision model request failed"
    assert "private input" not in result.model_dump_json()
