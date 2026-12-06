"""Question request, answer response and sighting view (MASTER_SPEC §7.2, §7.3)."""

from typing import Literal

from pydantic import UUID4, AwareDatetime, Field

from ._base import (
    ANSWER_MAX_LENGTH,
    DETAIL_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    MAX_ATTRIBUTES,
    QUERY_TEXT_MAX_LENGTH,
    ROOM_NAME_MAX_LENGTH,
    TRANSCRIPT_MAX_LENGTH,
    Attribute,
    ContractModel,
    ItemName,
)
from .text import Intent

Outcome = Literal[
    "answered", "no_match", "needs_clarification", "storage_unavailable", "unsupported"
]


class SightingView(ContractModel):
    """backend → ``text.compose_answer``, and ``GET /observations``."""

    sighting_id: UUID4
    item: ItemName
    detail: str | None = Field(min_length=1, max_length=DETAIL_MAX_LENGTH)
    room_name: str | None = Field(min_length=1, max_length=ROOM_NAME_MAX_LENGTH)
    room_tentative: bool
    location: str = Field(min_length=1, max_length=LOCATION_MAX_LENGTH)
    first_seen_at: AwareDatetime  # captured_at of the first frame
    seen_at: AwareDatetime  # last_seen_at; used for ranking AND speech


class QueryText(ContractModel):
    """JSON body of ``POST /assistant/query``."""

    text: str = Field(min_length=1, max_length=QUERY_TEXT_MAX_LENGTH)
    input_mode: Literal["native_text", "typed"]
    conversation_id: UUID4 | None = None


class Source(ContractModel):
    type: Literal["sighting"]
    id: UUID4
    seen_at: AwareDatetime


class AssistantResponse(ContractModel):
    request_id: UUID4
    conversation_id: UUID4
    transcript: str = Field(max_length=TRANSCRIPT_MAX_LENGTH)
    input_mode: Literal["native_text", "whisper_audio", "typed"]
    outcome: Outcome
    answer: str = Field(min_length=1, max_length=ANSWER_MAX_LENGTH)  # shown AND spoken
    intent: Intent
    item: ItemName | None
    attributes: list[Attribute] = Field(max_length=MAX_ATTRIBUTES)
    sources: list[Source]
    has_more_matches: bool
    still_processing: bool  # queued or running frames in the active session
