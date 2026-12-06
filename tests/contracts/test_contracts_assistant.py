"""Question request, answer response and sighting view (MASTER_SPEC §7.3)."""

from typing import Any
from uuid import uuid1, uuid4

import pytest
from pydantic import ValidationError
from secondlook_shared.contracts import (
    ANSWER_MAX_LENGTH,
    DETAIL_MAX_LENGTH,
    ITEM_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    ROOM_NAME_MAX_LENGTH,
    AssistantResponse,
    QueryText,
    SightingView,
    Source,
)

T1 = "2026-12-05T14:30:00-06:00"
T2 = "2026-12-05T14:31:10-06:00"


def view(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "sighting_id": str(uuid4()),
        "item": "keys",
        "detail": None,
        "room_name": "Kitchen",
        "room_tentative": True,
        "location": "on the counter",
        "first_seen_at": T1,
        "seen_at": T2,
    }
    base.update(overrides)
    return base


def response(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "request_id": str(uuid4()),
        "conversation_id": str(uuid4()),
        "transcript": "where are my keys",
        "input_mode": "typed",
        "outcome": "answered",
        "answer": "Your keys are probably in the kitchen, on the counter.",
        "intent": "find_item",
        "item": "keys",
        "attributes": [],
        "sources": [{"type": "sighting", "id": str(uuid4()), "seen_at": T2}],
        "has_more_matches": False,
        "still_processing": False,
    }
    base.update(overrides)
    return base


# --- SightingView -------------------------------------------------------------------------


def test_view_valid() -> None:
    v = SightingView.model_validate(view())
    assert v.room_tentative is True


def test_view_doorway_has_null_room() -> None:
    assert SightingView.model_validate(view(room_name=None)).room_name is None


@pytest.mark.parametrize("field", ["detail", "room_name"])
def test_view_nullable_fields_are_required(field: str) -> None:
    data = view()
    del data[field]
    with pytest.raises(ValidationError):
        SightingView.model_validate(data)


@pytest.mark.parametrize(
    "overrides",
    [
        {"location": ""},
        {"location": "l" * 121},
        {"detail": "d" * 81},
        {"room_name": "r" * 61},
        {"item": ""},
        {"seen_at": "2026-12-05T14:31:10"},  # no offset
        {"extra": 1},
    ],
)
def test_view_invalid(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SightingView.model_validate(view(**overrides))


# --- QueryText ----------------------------------------------------------------------------


def test_query_valid() -> None:
    q = QueryText(text="Where are my keys?", input_mode="typed")
    assert q.conversation_id is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"text": ""},
        {"text": "   "},
        {"text": "q" * 501},
        {"input_mode": "whisper_audio"},  # audio goes through multipart, not QueryText
        {"conversation_id": "abc"},
        {"debug": True},
    ],
)
def test_query_invalid(overrides: dict[str, Any]) -> None:
    data: dict[str, Any] = {"text": "Where are my keys?", "input_mode": "native_text"}
    data.update(overrides)
    with pytest.raises(ValidationError):
        QueryText.model_validate(data)


def test_query_text_at_cap() -> None:
    assert len(QueryText(text="q" * 500, input_mode="typed").text) == 500


# --- Source / AssistantResponse -----------------------------------------------------------


def test_source_rejects_other_types() -> None:
    with pytest.raises(ValidationError):
        Source.model_validate({"type": "frame", "id": str(uuid4()), "seen_at": T2})


def test_response_valid() -> None:
    r = AssistantResponse.model_validate(response())
    assert r.sources[0].type == "sighting"


def test_response_clarification() -> None:
    r = AssistantResponse.model_validate(
        response(
            outcome="needs_clarification",
            answer="Do you mean the keys?",
            intent="find_item",
            item=None,
            sources=[],
        )
    )
    assert r.item is None


def test_response_item_normalized() -> None:
    assert AssistantResponse.model_validate(response(item=" KEYS ")).item == "keys"


@pytest.mark.parametrize(
    "overrides",
    [
        {"outcome": "error"},
        {"intent": "search"},
        {"input_mode": "voice"},
        {"answer": ""},
        {"answer": "a" * (ANSWER_MAX_LENGTH + 1)},
        {"attributes": ["a", "b", "c", "d"]},
        {"transcript": "t" * 2001},
        {"extra": 1},
    ],
)
def test_response_invalid(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AssistantResponse.model_validate(response(**overrides))


def test_response_item_required_but_nullable() -> None:
    data = response()
    del data["item"]
    with pytest.raises(ValidationError):
        AssistantResponse.model_validate(data)


def test_response_answer_at_field_caps_validates() -> None:
    # The longest sentence the composer can build from a valid SightingView (agreed template
    # plus the still-processing suffix) must fit the answer cap (PR #41 review, Ade).
    answer = (
        f"I last saw the {'d' * DETAIL_MAX_LENGTH} {'i' * ITEM_MAX_LENGTH} "
        f"{'l' * LOCATION_MAX_LENGTH}, probably in the {'r' * ROOM_NAME_MAX_LENGTH}, "
        "on Wednesday at 12:45 PM. I'm still processing some recent views."
    )
    assert len(answer) <= ANSWER_MAX_LENGTH
    AssistantResponse.model_validate(response(answer=answer, still_processing=True))


def test_query_rejects_uuid1_conversation_id() -> None:
    # The phone echoes conversation_id back; it must be the server's UUID v4 (§7.1).
    QueryText.model_validate(
        {"text": "where are my keys", "input_mode": "typed", "conversation_id": str(uuid4())}
    )
    with pytest.raises(ValidationError):
        QueryText.model_validate(
            {"text": "where are my keys", "input_mode": "typed", "conversation_id": str(uuid1())}
        )
