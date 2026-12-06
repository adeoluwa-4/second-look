import json
import logging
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


@pytest.mark.parametrize(
    "location",
    [
        None,
        "  ",
        "unknown",
        "Unknown.",
        "N/A",
        "none",
        "null",
        "nowhere",
        "somewhere nearby",
        "[0.4, 0.5]",
        "Kitchen",
        "in the living room",
        "living-room",
        "in the dining-room",
        "in hand",
        "in a person's left hand",
        "in someone’s hand",
        "held in hand",
        "held in a hand",
        "being held",
        "held by someone",
        "carried",
        "In the Kitchen.",
        "the bedroom",
        "in hallway",
        "home",
    ],
)
def test_unsupported_location_is_omitted(location):
    result = analyze(
        response(
            {"item": "wallet", "detail": None, "location": location},
            {"item": "phone", "detail": None, "location": "beside the lamp"},
        )
    )

    assert result.status == "completed"
    assert [s.item for s in result.sightings] == ["phone"]


def test_mixed_reply_keeps_only_the_useful_placement():
    result = analyze(
        response(
            {"item": "keys", "detail": None, "location": "Kitchen"},
            {"item": "wallet", "detail": None, "location": "[0.4, 0.5]"},
            {"item": "mug", "detail": None, "location": "on the desk"},
        )
    )

    assert result.status == "completed"
    assert [(s.item, s.location) for s in result.sightings] == [("mug", "on the desk")]


@pytest.mark.parametrize(
    "location",
    ["on the kitchen counter", "on the hand towel", "beside the hand soap", "on the counter"],
)
def test_useful_placement_is_kept(location):
    result = analyze(response({"item": "mug", "detail": None, "location": location}))

    assert [s.location for s in result.sightings] == [location]


@pytest.mark.parametrize(
    ("raw_item", "item"),
    [
        ("tv remote", "remote"),
        ("Cell Phone", "phone"),
        ("key ring", "keys"),
        ("reading glasses", "glasses"),
        ("coffee mug", "mug"),
        ("billfold", "wallet"),
        ("book", "book"),
        ("controller", "controller"),
        ("cup", "cup"),
    ],
)
def test_demo_item_names_are_pinned(raw_item, item):
    result = analyze(response({"item": raw_item, "detail": None, "location": "on the desk"}))

    assert [s.item for s in result.sightings] == [item]


def test_demo_item_names_are_pinned_in_the_prompt():
    client = response()
    analyze(client)
    _, prompt, _ = client.complete_json.call_args.args

    assert '"remote", not "tv remote"' in prompt
    assert '"phone", not "cell phone"' in prompt


def test_too_many_sightings_is_a_failure():
    sightings = [{"item": "mug", "detail": None, "location": "on the desk"}] * 21
    result = analyze(response(*sightings))

    assert result.status == "failed"
    assert result.sightings == []
    assert result.error == "invalid vision model output"


def test_successfully_described_empty_frame():
    result = analyze(response())

    assert result.status == "completed"
    assert result.sightings == []
    assert result.error is None


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "{}",
        "[]",
        '{"sightings":null}',
        '{"sightings":{}}',
        '{"sightings":[],"extra":1}',
    ],
)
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


GOOD = {"item": "mug", "detail": None, "location": "on the desk"}
SECRET = "private-entry-text"


@pytest.mark.parametrize(
    "bad",
    [
        {},
        None,
        "mug",
        [],
        {"item": "", "detail": None, "location": "on the desk"},
        {"item": "x" * 41, "detail": None, "location": "on the desk"},
        {"item": "keys", "detail": None, "location": "x" * 121},
        {"item": "keys", "detail": None, "location": "on the desk", "colour": SECRET},
        {"item": "keys", "location": "on the desk"},
    ],
)
def test_one_invalid_entry_is_dropped_and_the_rest_kept(bad, caplog):
    with caplog.at_level(logging.INFO, logger="secondlook_vision.describe"):
        result = analyze(response(GOOD, bad, {**GOOD, "item": "phone"}))

    assert result.status == "completed"
    assert result.error is None
    assert [s.item for s in result.sightings] == ["mug", "phone"]
    assert [r.getMessage() for r in caplog.records] == [
        "dropped invalid sighting entries: dropped=1"
    ]


def test_drop_log_carries_the_count_only(caplog):
    bad = {"item": SECRET, "detail": SECRET * 10, "location": SECRET}
    with caplog.at_level(logging.INFO, logger="secondlook_vision.describe"):
        result = analyze(response(bad, GOOD, {"item": SECRET * 5, "detail": None}))

    assert [s.item for s in result.sightings] == ["mug"]
    assert [r.getMessage() for r in caplog.records] == [
        "dropped invalid sighting entries: dropped=2"
    ]
    assert SECRET not in caplog.text
    assert all(not r.args or r.args == (2,) for r in caplog.records)


@pytest.mark.parametrize("raw", ['{"sightings":[{}]}', '{"sightings":[{}, null, {"item": ""}]}'])
def test_every_entry_malformed_is_a_failure(raw):
    # Ali (#161): a wholly malformed list is not an empty scan (§11: failed is not empty).
    result = analyze(Mock(complete_json=Mock(return_value=raw)))

    assert result.status == "failed"
    assert result.sightings == []
    assert result.error == "invalid vision model output"


@pytest.mark.parametrize("location", ["Kitchen", "held in hand"])
def test_well_formed_entries_without_a_useful_location_still_complete_empty(caplog, location):
    with caplog.at_level(logging.INFO, logger="secondlook_vision.describe"):
        result = analyze(response({**GOOD, "location": location}, {**GOOD, "location": None}))

    assert result.status == "completed"
    assert result.error is None
    assert result.sightings == []
    assert caplog.records == []


def test_malformed_and_filtered_entries_complete_empty():
    # One malformed entry plus one filtered by location: not every entry is malformed.
    result = analyze(response({}, {**GOOD, "location": "Kitchen"}))

    assert result.status == "completed"
    assert result.sightings == []


DOTTED_I = "\u0130"  # lowercases to two characters, so lowercasing can break a length cap


@pytest.mark.parametrize(
    "bad",
    [
        {"item": "mug", "detail": DOTTED_I * 80, "location": "on the desk"},
        {"item": DOTTED_I * 40, "detail": None, "location": "on the desk"},
    ],
)
def test_entry_that_breaks_a_cap_when_normalized_is_dropped(bad, caplog):
    # Ali (#161): normalizing happens inside the per-entry guard, so this cannot escape.
    with caplog.at_level(logging.INFO, logger="secondlook_vision.describe"):
        result = analyze(response(bad, {**GOOD, "item": "keys"}))

    assert result.status == "completed"
    assert [s.item for s in result.sightings] == ["keys"]
    assert "dropped=1" in caplog.text


def test_only_entry_breaking_a_cap_when_normalized_is_a_failure():
    result = analyze(response({"item": "mug", "detail": DOTTED_I * 80, "location": "on the desk"}))

    assert result.status == "failed"
    assert result.error == "invalid vision model output"


def test_valid_frame_logs_nothing(caplog):
    with caplog.at_level(logging.INFO, logger="secondlook_vision.describe"):
        analyze(response(GOOD))

    assert caplog.records == []


def test_twenty_entries_with_some_invalid_is_within_the_cap():
    result = analyze(response(*([GOOD] * 19 + [{}])))

    assert result.status == "completed"
    assert len(result.sightings) == 19


def test_too_many_entries_fails_even_if_some_are_invalid():
    result = analyze(response(*([GOOD] * 15 + [{}] * 6)))

    assert result.status == "failed"
    assert result.sightings == []
    assert result.error == "invalid vision model output"
