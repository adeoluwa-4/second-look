"""Text contracts and the suggested_item rule (MASTER_SPEC §7.3, §7.5, §7.7)."""

from typing import Any

import pytest
from pydantic import ValidationError
from secondlook_shared.contracts import ParsedQuestion, TranscribeResult, apply_known_items

KNOWN = ["keys", "wallet", "glasses"]


def parsed(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"intent": "find_item", "item": "keys", "parser": "llm"}
    base.update(overrides)
    return base


# --- TranscribeResult ---------------------------------------------------------------------


def test_transcribe_valid() -> None:
    tr = TranscribeResult(text="where are my keys", duration_s=2.5, stt_ms=480)
    assert tr.stt_ms == 480


@pytest.mark.parametrize("overrides", [{"duration_s": -1.0}, {"stt_ms": -5}, {"text": "t" * 2001}])
def test_transcribe_invalid(overrides: dict[str, Any]) -> None:
    data: dict[str, Any] = {"text": "hi", "duration_s": 1.0, "stt_ms": 10}
    data.update(overrides)
    with pytest.raises(ValidationError):
        TranscribeResult.model_validate(data)


# --- ParsedQuestion fields ----------------------------------------------------------------


def test_parsed_valid_defaults() -> None:
    p = ParsedQuestion.model_validate({"intent": "unknown", "parser": "rules"})
    assert p.item is None
    assert p.attributes == []
    assert p.reply is None
    assert p.suggested_item is None


def test_parsed_item_lowercased_and_trimmed() -> None:
    assert ParsedQuestion.model_validate(parsed(item="  Wallet ")).item == "wallet"


@pytest.mark.parametrize("item", ["", "   ", "k" * 41])
def test_parsed_item_invalid(item: str) -> None:
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(item=item))


@pytest.mark.parametrize("intent", ["find_item", "reject_match", "identify_person", "unknown"])
def test_parsed_intent_valid(intent: str) -> None:
    assert ParsedQuestion.model_validate(parsed(intent=intent)).intent == intent


def test_parsed_intent_invalid() -> None:
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(intent="find_person"))


def test_parsed_parser_invalid() -> None:
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(parser="regex"))


def test_parsed_attributes_valid_and_normalized() -> None:
    p = ParsedQuestion.model_validate(parsed(attributes=[" Red ", "small", "leather"]))
    assert p.attributes == ["red", "small", "leather"]


@pytest.mark.parametrize("attributes", [["a", "b", "c", "d"], [""], ["a" * 41], "red"])
def test_parsed_attributes_invalid(attributes: Any) -> None:
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(attributes=attributes))


@pytest.mark.parametrize("reply", ["yes", "no", None])
def test_parsed_reply_valid(reply: str | None) -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, intent="unknown", reply=reply))
    assert p.reply == reply


@pytest.mark.parametrize("reply", ["yeah", "Yes", True, ""])
def test_parsed_reply_invalid(reply: Any) -> None:
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(reply=reply))


def test_parsed_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(confidence=0.7))


def test_parsed_suggested_item_normalized_and_capped() -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item=" Keys "))
    assert p.suggested_item == "keys"
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(item=None, suggested_item="k" * 41))
    with pytest.raises(ValidationError):
        ParsedQuestion.model_validate(parsed(item=None, suggested_item="  "))


# --- suggested_item rule (#8, §7.5, §7.7) -------------------------------------------------


def test_described_item_suggestion_kept() -> None:
    # "the thing I open the door with" → item null, suggested "keys", which is known.
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item="keys"))
    out = apply_known_items(p, KNOWN)
    assert out.item is None
    assert out.suggested_item == "keys"


def test_suggestion_matches_known_items_after_lowercase_and_trim() -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item="  KEYS"))
    assert apply_known_items(p, ["  Keys ", "Wallet"]).suggested_item == "keys"


def test_suggestion_not_in_known_items_dropped() -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item="umbrella"))
    out = apply_known_items(p, KNOWN)
    assert out.suggested_item is None
    assert p.suggested_item == "umbrella"  # input not mutated


def test_suggestion_must_match_exactly_not_partially() -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item="key"))
    assert apply_known_items(p, ["car keys"]).suggested_item is None


def test_suggestion_dropped_with_empty_known_items() -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item="keys"))
    assert apply_known_items(p, []).suggested_item is None


def test_suggestion_dropped_when_item_named() -> None:
    # §7.5: kept only when item is null, else dropped (not a validation error).
    p = ParsedQuestion.model_validate(parsed(item="wallet", suggested_item="keys"))
    assert p.item == "wallet"
    assert p.suggested_item is None
    assert apply_known_items(p, KNOWN).suggested_item is None


def test_rules_parser_suggestion_also_checked_against_known_items() -> None:
    p = ParsedQuestion.model_validate(parsed(item=None, suggested_item="remote", parser="rules"))
    assert apply_known_items(p, KNOWN).suggested_item is None


def test_no_suggestion_is_left_alone() -> None:
    # "I can't find it." → item null, no suggestion → backend asks which item.
    p = ParsedQuestion.model_validate(parsed(item=None))
    assert apply_known_items(p, KNOWN) == p


@pytest.mark.parametrize("suggestion", ["", "   ", "k" * 41])
def test_invalid_suggestion_dropped_when_item_named(suggestion: str) -> None:
    # PR #41 review (Vision): the suggestion is dropped before it is validated, so a blank or
    # over-long suggestion next to a named item does not reject the parse.
    p = ParsedQuestion.model_validate(parsed(item="wallet", suggested_item=suggestion))
    assert p.item == "wallet"
    assert p.suggested_item is None
