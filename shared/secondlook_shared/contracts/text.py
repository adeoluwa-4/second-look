"""Text contracts: transcription and question parsing (MASTER_SPEC §7.3, §7.5, §7.7)."""

from collections.abc import Iterable
from typing import Any, Literal

from pydantic import Field, model_validator

from ._base import (
    MAX_ATTRIBUTES,
    TRANSCRIPT_MAX_LENGTH,
    Attribute,
    ContractModel,
    ItemName,
    normalize_item,
)

Intent = Literal["find_item", "reject_match", "identify_person", "unknown"]


class TranscribeResult(ContractModel):
    text: str = Field(max_length=TRANSCRIPT_MAX_LENGTH)  # may be empty (silence)
    duration_s: float = Field(ge=0.0)
    stt_ms: int = Field(ge=0)


class ParsedQuestion(ContractModel):
    """``text.parse_question`` → backend (strict).

    ``suggested_item`` (0.2.0) is only meaningful when ``item`` is None and the item is
    described, not named. The model drops it whenever ``item`` is set. Whether it is one of
    ``known_items`` cannot be checked here: the backend must call :func:`apply_known_items`
    on every ParsedQuestion it receives, before storing a pending item.
    """

    intent: Intent
    item: ItemName | None = None
    attributes: list[Attribute] = Field(default_factory=list, max_length=MAX_ATTRIBUTES)
    reply: Literal["yes", "no"] | None = None  # used only when a clarification is pending
    suggested_item: ItemName | None = None  # never searched until reply = "yes"
    parser: Literal["llm", "rules"]

    @model_validator(mode="before")
    @classmethod
    def _drop_suggestion_when_item_named(cls, data: Any) -> Any:
        # §7.5: kept only when item is null, else dropped (not an error). Dropped before field
        # validation, so a blank or over-long suggestion next to a named item cannot reject an
        # otherwise valid parse (PR #41 review, Vision).
        if isinstance(data, dict) and data.get("item") is not None and "suggested_item" in data:
            data = {k: v for k, v in data.items() if k != "suggested_item"}
        return data


def apply_known_items(parsed: ParsedQuestion, known_items: Iterable[str]) -> ParsedQuestion:
    """Apply the §7.5 ``suggested_item`` rule that needs ``known_items``.

    Returns a copy in which ``suggested_item`` is kept only when ``item`` is None and it
    exactly equals one of ``known_items`` after lowercasing and trimming both sides;
    otherwise it is None. Applies to LLM and rules output alike. The backend calls this
    after re-validating the worker's ParsedQuestion (§7.5) and before §7.7 clarification.
    """
    suggestion = parsed.suggested_item
    if suggestion is None:
        return parsed
    known = {normalize_item(k) for k in known_items}
    if parsed.item is None and normalize_item(suggestion) in known:
        return parsed
    return parsed.model_copy(update={"suggested_item": None})
