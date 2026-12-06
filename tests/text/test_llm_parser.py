"""M2-TXT-02: the LLM parser passes the question table and falls back to rules on any failure.

The model is a stand-in (:class:`TableLlm`); the real one is Qwen3-VL-4B on Modal (#37).
"""

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import secondlook_shared
from secondlook_shared.contracts import ParsedQuestion
from secondlook_text import parse, rules

FIXTURES = Path(secondlook_shared.__file__).parent / "fixtures" / "text"
QUESTIONS = json.loads((FIXTURES / "questions.json").read_text(encoding="utf-8"))
KNOWN = QUESTIONS["known_items"]


def _question(prompt: str) -> str:
    return re.search(r"<<<QUESTION\n(.*)\nQUESTION>>>", prompt, re.DOTALL).group(1)


class TableLlm:
    """A model that answers every table question correctly."""

    def __init__(self, cases: list[dict]) -> None:
        self.answers = {c["text"]: c["expected"] for c in cases}
        self.calls: list[tuple[str, dict, float]] = []

    def complete_json(self, prompt: str, schema: dict[str, Any], timeout_s: float | None) -> str:
        self.calls.append((prompt, schema, timeout_s))
        return json.dumps(self.answers[_question(prompt)])


class FixedLlm:
    """A model that always returns the same raw text."""

    def __init__(self, raw: str) -> None:
        self.raw = raw

    def complete_json(self, prompt: str, schema: dict[str, Any], timeout_s: float | None) -> str:
        return self.raw


def fixed(**fields: Any) -> FixedLlm:
    answer = {"intent": "find_item", "item": None, "attributes": [], "reply": None}
    return FixedLlm(json.dumps({**answer, "suggested_item": None, **fields}))


class SlowLlm:
    """A model that ignores its timeout (a cold worker)."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.release = threading.Event()

    def complete_json(self, prompt: str, schema: dict[str, Any], timeout_s: float | None) -> str:
        self.release.wait(self.seconds)
        return json.dumps({"intent": "unknown", "item": None, "attributes": [], "reply": None})


class BrokenLlm:
    def complete_json(self, prompt: str, schema: dict[str, Any], timeout_s: float | None) -> str:
        raise ConnectionError("worker down")


def _cases_with_unique_text() -> list[dict]:
    # Two cases reuse a question with different known_items; the stand-in keys on text.
    seen: set[str] = set()
    out = []
    for c in QUESTIONS["cases"]:
        if c["text"] not in seen and "known_items" not in c:
            seen.add(c["text"])
            out.append(c)
    return out


TABLE = _cases_with_unique_text()


@pytest.mark.parametrize("case", TABLE, ids=[c["id"] for c in TABLE])
def test_llm_path_passes_question_table(case: dict) -> None:
    llm = TableLlm(TABLE)
    parsed = parse.parse_question(case["text"], KNOWN, llm=llm)
    assert parsed == ParsedQuestion.model_validate({**case["expected"], "parser": "llm"})
    assert len(llm.calls) == 1


def test_prompt_carries_question_known_items_and_schema() -> None:
    llm = TableLlm(TABLE)
    parse.parse_question("Where are my red glasses?", [" Keys ", "glasses"], llm=llm)
    prompt, schema, timeout_s = llm.calls[0]
    assert _question(prompt) == "Where are my red glasses?"
    assert 'KNOWN ITEMS: ["keys", "glasses"]' in prompt
    assert "$" not in prompt  # every placeholder was filled
    assert schema is parse.LLM_SCHEMA and "parser" not in schema["properties"]
    assert timeout_s is None  # no limit of its own: the backend sets it (#50)


def test_backend_timeout_is_passed_to_the_client() -> None:
    llm = TableLlm(TABLE)
    parsed = parse.parse_question("Where are my keys?", KNOWN, llm=llm, timeout_s=2.5)
    assert parsed.parser == "llm"
    assert llm.calls[0][2] == 2.5


def test_dollar_sign_in_question_is_kept_verbatim() -> None:
    assert "$question" in parse.build_prompt("Where's my $question wallet?", KNOWN)


@pytest.mark.parametrize(
    ("llm", "reason"),
    [
        (FixedLlm("not json"), "not JSON"),
        (FixedLlm("[]"), "not a JSON object"),
        (fixed(intent="search"), "invalid fields: intent"),
        (fixed(attributes=["a", "b", "c", "d"]), "invalid fields: attributes"),
        (fixed(confidence=0.9), "invalid fields: confidence"),
        (fixed(item="umbrella"), "item not in question"),  # invented item
        (fixed(item="keys", attributes=["blue"]), "attribute not in question"),
        (fixed(item="key"), "item not in question"),  # "keys" asked: no partial word
        (BrokenLlm(), "model error: ConnectionError"),
    ],
    ids=[
        "not-json",
        "not-object",
        "bad-intent",
        "too-many-attributes",
        "unknown-field",
        "invented-item",
        "invented-attribute",
        "partial-word",
        "worker-down",
    ],
)
def test_bad_model_output_falls_back_to_rules(
    llm: Any, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    text = "Where are my red keys?"
    with caplog.at_level(logging.INFO, logger="secondlook_text.parse"):
        parsed = parse.parse_question(text, KNOWN, llm=llm)
    assert parsed == rules.parse_question(text, KNOWN)
    assert parsed.parser == "rules"
    assert reason in caplog.text
    assert "red keys" not in caplog.text  # the question is never logged


def test_timeout_falls_back_to_rules_quickly() -> None:
    llm = SlowLlm(seconds=5)
    start = time.monotonic()
    parsed = parse.parse_question("Where are my keys?", KNOWN, llm=llm, timeout_s=0.05)
    elapsed = time.monotonic() - start
    llm.release.set()
    assert parsed.parser == "rules" and parsed.item == "keys"
    assert elapsed < 1.0


def test_hung_worker_does_not_block_the_next_question() -> None:
    slow = SlowLlm(seconds=5)
    parse.parse_question("Where are my keys?", KNOWN, llm=slow, timeout_s=0.05)
    parsed = parse.parse_question("Where are my red glasses?", KNOWN, llm=TableLlm(TABLE))
    slow.release.set()
    assert parsed.parser == "llm" and parsed.attributes == ["red"]


def test_no_model_or_empty_question_uses_rules() -> None:
    assert parse.parse_question("Where are my keys?", KNOWN).parser == "rules"
    llm = TableLlm(TABLE)
    assert parse.parse_question("   ", KNOWN, llm=llm).parser == "rules"
    assert llm.calls == []


def test_suggestion_outside_known_items_is_dropped_but_llm_answer_kept() -> None:
    parsed = parse.parse_question(
        "Where's the thing I open the door with?", KNOWN, llm=fixed(suggested_item="umbrella")
    )
    assert parsed.parser == "llm" and parsed.suggested_item is None


def test_model_cannot_claim_to_be_rules() -> None:
    parsed = parse.parse_question(
        "Where are my keys?", KNOWN, llm=fixed(item="keys", parser="rules")
    )
    assert parsed.parser == "llm" and parsed.item == "keys"


def test_item_matches_after_normalizing_contractions_and_case() -> None:
    parsed = parse.parse_question("WHERE'S MY Wallet?", KNOWN, llm=fixed(item="wallet"))
    assert parsed.parser == "llm" and parsed.item == "wallet"


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("Where did I put it?", "no"),
        ("Where are my keys?", "yes"),
        ("Yes", "no"),  # the word said was yes
    ],
)
def test_reply_not_in_question_is_dropped(text: str, reply: str) -> None:
    item = "keys" if "keys" in text else None
    intent = "find_item" if "where" in text.lower() else "unknown"
    parsed = parse.parse_question(text, KNOWN, llm=fixed(intent=intent, item=item, reply=reply))
    assert parsed.parser == "llm" and parsed.reply is None


def test_reply_in_question_is_kept() -> None:
    parsed = parse.parse_question("Nope", KNOWN, llm=fixed(intent="unknown", reply="no"))
    assert parsed.parser == "llm" and parsed.reply == "no"


@pytest.mark.parametrize(
    "answer",
    [
        {"item": None},  # dropped the named item: would ask "which item?"
        {"item": "keys", "intent": "identify_person"},
        {"item": None, "intent": "unknown"},
    ],
    ids=["item-dropped", "wrong-intent", "unknown-intent"],
)
def test_named_item_the_llm_drops_uses_rules(
    answer: dict, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="secondlook_text.parse"):
        parsed = parse.parse_question("Where are my keys?", KNOWN, llm=fixed(**answer))
    assert parsed == rules.parse_question("Where are my keys?", KNOWN)
    assert "named item dropped" in caplog.text


def test_llm_may_pick_a_different_named_item() -> None:
    # A correction the rules parser might miss: the LLM's choice still stands.
    parsed = parse.parse_question(
        "Where are my keys, actually my wallet", KNOWN, llm=fixed(item="wallet")
    )
    assert parsed.parser == "llm" and parsed.item == "wallet"


def test_schema_has_no_null_inside_an_enum() -> None:
    def enums(node: object) -> list[list]:
        if isinstance(node, dict):
            found = [node["enum"]] if "enum" in node else []
            return found + [e for v in node.values() for e in enums(v)]
        if isinstance(node, list):
            return [e for v in node for e in enums(v)]
        return []

    assert all(None not in e for e in enums(parse.LLM_SCHEMA))
