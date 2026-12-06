"""Composer behaviour that the shared answer table does not cover (M2-TXT-03, §7.7)."""

from datetime import datetime
from uuid import uuid4

import pytest
from secondlook_shared.contracts import SightingView
from secondlook_text.compose import (
    NO_MORE_MATCHES,
    STILL_PROCESSING,
    compose_answer,
)

TZ = "America/Chicago"
NOW = datetime.fromisoformat("2026-12-06T12:00:00-06:00")


def view(room_name: str | None, tentative: bool = False) -> SightingView:
    return SightingView(
        sighting_id=uuid4(),
        item="keys",
        detail=None,
        room_name=room_name,
        room_tentative=tentative,
        location="on the counter",
        first_seen_at=NOW,
        seen_at=NOW,
    )


def test_exhausted_gives_the_no_more_matches_sentence() -> None:
    assert NO_MORE_MATCHES == "I don't have another match."
    answer = compose_answer(None, "no_match", TZ, NOW, False, item="remote", exhausted=True)
    assert answer == NO_MORE_MATCHES


def test_exhausted_keeps_the_still_processing_note() -> None:
    answer = compose_answer(None, "no_match", TZ, NOW, True, exhausted=True)
    assert answer == f"{NO_MORE_MATCHES} {STILL_PROCESSING}"


def test_no_match_without_the_flag_is_unchanged() -> None:
    answer = compose_answer(None, "no_match", TZ, NOW, False, item="passport")
    assert answer == "I haven't seen the passport yet."


@pytest.mark.parametrize("outcome", ["answered", "needs_clarification", "unsupported"])
def test_exhausted_with_another_outcome_is_an_error(outcome: str) -> None:
    with pytest.raises(ValueError):
        compose_answer(view("Kitchen"), outcome, TZ, NOW, False, exhausted=True)


@pytest.mark.parametrize(
    ("room", "tentative", "phrase"),
    [
        ("Kitchen", False, "on the counter in the Kitchen"),
        ("the kitchen", False, "on the counter in the kitchen"),
        ("The Garage", False, "on the counter in The Garage"),
        ("the kitchen", True, "on the counter, probably in the kitchen,"),
        ("Living room", True, "on the counter, probably in the Living room,"),
    ],
)
def test_room_name_never_doubles_the_article(room: str, tentative: bool, phrase: str) -> None:
    answer = compose_answer(view(room, tentative), "answered", TZ, NOW, False)
    assert phrase in answer
    assert "the the" not in answer.lower()


def test_clarification_and_no_match_never_double_the_article() -> None:
    assert compose_answer(None, "needs_clarification", TZ, NOW, False, item="the keys") == (
        "Do you mean the keys?"
    )
    assert compose_answer(None, "no_match", TZ, NOW, False, item="the remote") == (
        "I haven't seen the remote yet."
    )
