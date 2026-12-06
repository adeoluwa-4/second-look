"""LLM question parser with copy-check and rules fallback (M2-TXT-02).

MASTER_SPEC §7.4 ``parse_question``, §7.5 "LLM output" and §11 "Parser LLM down or invalid":

1. Ask the model for guided JSON (:data:`LLM_SCHEMA`). The backend owns the timeout: it
   passes ``timeout_s`` from its ``PARSER_TIMEOUT_S`` setting (#50, decided on #53). Without
   it the call waits for the client to return or fail.
2. Validate it as a :class:`ParsedQuestion` with ``parser="llm"``. Unknown fields fail.
3. Copy-check: ``item`` and each attribute must appear in the normalized question text.
4. Apply :func:`apply_known_items` to ``suggested_item``.

Any failure (no model, timeout, error, bad JSON, failed validation or copy-check) returns
the rules parser's answer, with ``parser="rules"``. The reason is logged; the question
text is not.

The model is reached through :class:`LlmClient`, so tests and local runs use a stand-in.
The Modal client (vLLM + Qwen3-VL-4B, M1-INT-07) implements the same method.
"""

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from string import Template
from typing import Any, Protocol

from pydantic import ValidationError
from secondlook_shared.contracts import ParsedQuestion, apply_known_items
from secondlook_shared.contracts._base import (
    ATTRIBUTE_MAX_LENGTH,
    ITEM_MAX_LENGTH,
    MAX_ATTRIBUTES,
)

from . import rules

log = logging.getLogger(__name__)

PROMPT = Template(
    (Path(__file__).parent / "prompts" / "parse_question.txt").read_text(encoding="utf-8")
)

# Guided-JSON schema for the model: ParsedQuestion without ``parser``, which we set.
_NULLABLE_ITEM = {"anyOf": [{"type": "string", "maxLength": ITEM_MAX_LENGTH}, {"type": "null"}]}
LLM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"enum": ["find_item", "reject_match", "identify_person", "unknown"]},
        "item": _NULLABLE_ITEM,
        "attributes": {
            "type": "array",
            "items": {"type": "string", "maxLength": ATTRIBUTE_MAX_LENGTH},
            "maxItems": MAX_ATTRIBUTES,
        },
        "reply": {"enum": ["yes", "no", None]},
        "suggested_item": _NULLABLE_ITEM,
    },
    "required": ["intent", "item", "attributes", "reply", "suggested_item"],
    "additionalProperties": False,
}


class LlmClient(Protocol):
    """One guided-JSON completion. Returns the model's raw text.

    ``timeout_s`` is the backend's limit, or None when it set none.
    """

    def complete_json(
        self, prompt: str, schema: dict[str, Any], timeout_s: float | None
    ) -> str: ...


class ParserFallback(Exception):
    """Why the LLM answer was not used. The message never contains the question."""


# The wait below holds even if a client ignores its own ``timeout_s``. A client that hangs
# keeps its thread, so there are a few: one stuck call does not block the next question.
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="llm-parser")


def build_prompt(text: str, known_items: list[str]) -> str:
    known = [k.strip().lower() for k in known_items]
    return PROMPT.substitute(known_items=json.dumps(known), question=text.strip())


def _appears(phrase: str, normalized: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", normalized) is not None


def _complete(prompt: str, llm: LlmClient, timeout_s: float | None) -> str:
    if timeout_s is None:
        return llm.complete_json(prompt, LLM_SCHEMA, None)
    future = _executor.submit(llm.complete_json, prompt, LLM_SCHEMA, timeout_s)
    try:
        return future.result(timeout=timeout_s)
    except FutureTimeout:
        future.cancel()
        raise


def _llm_parse(
    text: str, known_items: list[str], llm: LlmClient, timeout_s: float | None
) -> ParsedQuestion:
    try:
        raw = _complete(build_prompt(text, known_items), llm, timeout_s)
    except FutureTimeout:
        raise ParserFallback(f"timeout after {timeout_s} s") from None
    except Exception as exc:  # noqa: BLE001 - any model failure means the rules parser
        raise ParserFallback(f"model error: {type(exc).__name__}") from None

    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise ParserFallback("output is not JSON") from None
    if not isinstance(data, dict):
        raise ParserFallback("output is not a JSON object")
    data["parser"] = "llm"
    try:
        parsed = ParsedQuestion.model_validate(data)
    except ValidationError as exc:
        fields = sorted({".".join(map(str, e["loc"])) or "root" for e in exc.errors()})
        raise ParserFallback(f"invalid fields: {', '.join(fields)}") from None

    normalized = rules.normalize(text)
    if parsed.item is not None and not _appears(parsed.item, normalized):
        raise ParserFallback("item not in question")
    if any(not _appears(a, normalized) for a in parsed.attributes):
        raise ParserFallback("attribute not in question")
    return apply_known_items(parsed, known_items)


def parse_question(
    text: str,
    known_items: list[str],
    *,
    llm: LlmClient | None = None,
    timeout_s: float | None = None,
) -> ParsedQuestion:
    """§7.4 ``parse_question``: the LLM first, the rules parser when it fails.

    ``timeout_s`` comes from the backend's ``PARSER_TIMEOUT_S`` setting (#50).
    """
    if llm is not None and text.strip():
        try:
            return _llm_parse(text, known_items, llm, timeout_s)
        except ParserFallback as reason:
            log.info("parser fallback to rules: %s", reason)
    return rules.parse_question(text, known_items)
