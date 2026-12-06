"""Room and error envelope (MASTER_SPEC §7.1, §7.3)."""

from uuid import uuid4

import pytest
from pydantic import ValidationError
from secondlook_shared.contracts import ERROR_HTTP_STATUS, ErrorEnvelope, Room


def test_room_valid_defaults_reference_count() -> None:
    room = Room(room_id=uuid4(), name="  Living room  ")
    assert room.name == "Living room"
    assert room.reference_count == 0


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_room_name_length(name: str) -> None:
    with pytest.raises(ValidationError):
        Room(room_id=uuid4(), name=name)


def test_room_name_at_cap() -> None:
    assert Room(room_id=uuid4(), name="x" * 60).name == "x" * 60


def test_room_rejects_negative_reference_count() -> None:
    with pytest.raises(ValidationError):
        Room(room_id=uuid4(), name="Kitchen", reference_count=-1)


def test_room_rejects_bad_uuid_and_unknown_field() -> None:
    with pytest.raises(ValidationError):
        Room(room_id="not-a-uuid", name="Kitchen")
    with pytest.raises(ValidationError):
        Room(room_id=uuid4(), name="Kitchen", floor=2)


def test_error_envelope_valid() -> None:
    body = {"error": {"code": "NOT_FOUND", "message": "No such room", "request_id": str(uuid4())}}
    env = ErrorEnvelope.model_validate(body)
    assert env.error.code == "NOT_FOUND"
    assert ERROR_HTTP_STATUS[env.error.code] == 404


def test_error_envelope_rejects_unknown_code() -> None:
    body = {"error": {"code": "TEAPOT", "message": "x", "request_id": str(uuid4())}}
    with pytest.raises(ValidationError):
        ErrorEnvelope.model_validate(body)


def test_error_status_table_covers_every_code() -> None:
    assert len(ERROR_HTTP_STATUS) == 11
    assert ERROR_HTTP_STATUS["RATE_LIMITED"] == 429
