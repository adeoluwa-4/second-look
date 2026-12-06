# ADR-0005: LLM-first question parser with strict output

| Field | Value |
|---|---|
| Decision ID | ADR-0005 |
| Date | 2026-12-05 |
| Status | Accepted at C1 (Text and Integration) |
| Affected components | Text · Integration |
| Approvers | Text; Integration |

## Context
VOICE_AUDIO.md proposed rules and aliases first. Integration prefers an LLM for messy phrasing. The benchmark showed LLMs add unsupported claims when writing answers.

## Options considered
| Option | Pros | Cons |
|---|---|---|
| Rules first | Deterministic, free | Misses paraphrases ("the thing I open the door with") |
| LLM first, free-form | Flexible | Hallucination risk |
| LLM first, strict schema + rules fallback | Flexible extraction with no free text; deterministic fallback | GPU dependency; validation needed |

## Decision
LLM returns only `{intent, item, attributes}` via guided JSON; intents `find_item | reject_match | identify_person | unknown`. `item` and `attributes` must be copied from the question; otherwise the rules parser runs and returns the same shape. Answers are composed by templates, never by the LLM. When the item is unclear or only described, the backend asks "Do you mean the <item>?" and a short yes/no reply (`ParsedQuestion.reply`) resolves it. The parser runs on Qwen3-VL-4B (C1).

**Note (2026-12-05, #8):** the copy-check above still applies to `item` and `attributes`. One exception sits beside it: when the item is only described (e.g. "the thing I open the door with"), `item` stays null and the parser may set `suggested_item` to one of `known_items` (exact match after lowercasing and trimming, otherwise dropped; the rules parser may fill it from its alias table). The backend stores it as the pending item and asks "Do you mean the <item>?"; it is never searched until `reply = "yes"`. With no suggestion, the backend asks which item. Contract change is additive (`CONTRACT_VERSION` 0.2.0, MASTER_SPEC §7.3).

## Consequences
Parser model choice (reuse Qwen3-VL-4B vs separate) decided by the runtime experiment. Table tests cover both paths.
