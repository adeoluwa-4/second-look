"""M1-TXT-01, M2-TXT-01, M2-TXT-03: the Text fixture tables validate, and the rules parser
and answer composer (which the mock provider uses) pass every row."""

import json
import re
from datetime import datetime
from pathlib import Path

import pytest
import secondlook_shared
from secondlook_shared.contracts import (
    ANSWER_MAX_LENGTH,
    ParsedQuestion,
    SightingView,
    apply_known_items,
)
from secondlook_text import mock
from secondlook_text.compose import compose_answer
from secondlook_text.rules import parse_question

FIXTURES = Path(secondlook_shared.__file__).parent / "fixtures" / "text"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


QUESTIONS = load("questions.json")
SEQUENCES = load("clarification_sequences.json")
ANSWERS = load("answers.json")


def _ids(cases: list[dict]) -> list[str]:
    return [c["id"] for c in cases]


def test_table_sizes_and_unique_ids() -> None:
    assert len(QUESTIONS["cases"]) >= 30
    for cases in (QUESTIONS["cases"], SEQUENCES["sequences"], ANSWERS["cases"]):
        ids = _ids(cases)
        assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", QUESTIONS["cases"], ids=_ids(QUESTIONS["cases"]))
def test_question_fixture_validates(case: dict) -> None:
    ParsedQuestion.model_validate({**case["expected"], "parser": "rules"})


@pytest.mark.parametrize("case", QUESTIONS["cases"], ids=_ids(QUESTIONS["cases"]))
def test_mock_parser_matches_table(case: dict) -> None:
    known = case.get("known_items", QUESTIONS["known_items"])
    expected = ParsedQuestion.model_validate({**case["expected"], "parser": "rules"})
    assert parse_question(case["text"], known) == expected


@pytest.mark.parametrize("case", QUESTIONS["cases"], ids=_ids(QUESTIONS["cases"]))
def test_item_and_attributes_are_copied_from_question(case: dict) -> None:
    # §7.5 copy-check: never an invented item or attribute.
    words = set(re.findall(r"[a-z]+", case["text"].lower()))
    expected = case["expected"]
    if expected["item"]:
        assert set(expected["item"].split()) <= words
    assert set(expected["attributes"]) <= words


def test_model_suggestion_outside_known_items_is_dropped() -> None:
    # A suggestion the LLM path might return for an item never seen.
    parsed = ParsedQuestion(intent="find_item", suggested_item="umbrella", parser="llm")
    assert apply_known_items(parsed, QUESTIONS["known_items"]).suggested_item is None
    kept = ParsedQuestion(intent="find_item", suggested_item="keys", parser="llm")
    assert apply_known_items(kept, [" Keys "]).suggested_item == "keys"


@pytest.mark.parametrize("seq", SEQUENCES["sequences"], ids=_ids(SEQUENCES["sequences"]))
def test_sequence_parses_match(seq: dict) -> None:
    known = seq.get("known_items", SEQUENCES["known_items"])
    for step in seq["steps"]:
        expected = ParsedQuestion.model_validate({**step["expected_parse"], "parser": "rules"})
        assert parse_question(step["text"], known) == expected


def test_no_then_standalone_yes_never_searches() -> None:
    seq = next(s for s in SEQUENCES["sequences"] if s["id"] == "no-then-standalone-yes")
    last = seq["steps"][-1]
    assert last["expected_parse"]["reply"] == "yes"
    assert last["backend_action"] == {"search": None}
    assert seq["steps"][-2]["pending_after"] is None


@pytest.mark.parametrize("case", ANSWERS["cases"], ids=_ids(ANSWERS["cases"]))
def test_mock_composer_matches_table(case: dict) -> None:
    view = SightingView.model_validate(case["view"]) if case["view"] else None
    answer = compose_answer(
        view,
        case["outcome"],
        case["tz"],
        datetime.fromisoformat(case["now"]),
        case["still_processing"],
        item=case.get("item"),
        exhausted=case.get("exhausted", False),
    )
    assert answer == case["expected"]
    assert len(answer) <= ANSWER_MAX_LENGTH
    assert not re.search(r"\b(your|my)\b", answer, re.IGNORECASE)  # ownership-neutral


def test_answered_without_view_is_an_error() -> None:
    with pytest.raises(ValueError):
        compose_answer(None, "answered", "America/Chicago", datetime.now().astimezone(), False)


def test_mock_uses_rules_parser_and_composer() -> None:
    assert mock.parse_question is parse_question
    assert mock.compose_answer is compose_answer
