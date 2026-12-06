"""#177 follow-up: next-match phrases ("another one", "the other ones") are a rejection only
when the user names no item and does not negate them (rules parser)."""

import pytest
from secondlook_text.rules import parse_question

KNOWN = ["keys", "wallet", "glasses", "remote", "mug", "phone"]


@pytest.mark.parametrize(
    ("text", "item"),
    [
        ("Where are my keys? I have the other ones.", "keys"),
        ("Can you find my keys? The other ones are at work.", "keys"),
        ("Where are my glasses? Not the other ones, the red ones.", "glasses"),
        ("Where is my other phone, the next one I bought?", "phone"),
    ],
)
def test_named_item_survives_other_ones(text: str, item: str) -> None:
    parsed = parse_question(text, KNOWN)
    assert (parsed.intent, parsed.item) == ("find_item", item)


@pytest.mark.parametrize(
    "text",
    [
        "Yes, that's mine, I don't need another one.",
        "That's the one, no need for another one.",
        "I don't want another one.",
        "There is no other one.",
    ],
)
def test_negated_next_is_not_a_rejection(text: str) -> None:
    assert parse_question(text, KNOWN).intent != "reject_match"


@pytest.mark.parametrize(
    "text",
    [
        "Show me the next one",
        "Another one",
        "Show me another",
        "What about another?",
        "Next match",
        "Can I see the other ones?",
        "Not mine. Show me the next one.",
    ],
)
def test_bare_next_match_phrases_still_reject(text: str) -> None:
    assert parse_question(text, KNOWN).intent == "reject_match"
