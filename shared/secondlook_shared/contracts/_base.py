"""Base model, shared string types and length caps for the contracts (MASTER_SPEC §7.1, §7.5).

Caps marked "spec" come from MASTER_SPEC §7.3. The others are not given a number by the
spec; they are assumptions named here so they can be changed in one place.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

# Caps from MASTER_SPEC §7.3 (spec).
ITEM_MAX_LENGTH = 40
DETAIL_MAX_LENGTH = 80
LOCATION_MAX_LENGTH = 120
ROOM_NAME_MAX_LENGTH = 60
QUERY_TEXT_MAX_LENGTH = 500  # also §7.1 "text ≤ 500 chars"
MAX_ATTRIBUTES = 3

# Caps the spec does not number (assumptions; §7.5 "strings length-capped").
ATTRIBUTE_MAX_LENGTH = 40  # one attribute word or short phrase, same as an item
MODEL_NAME_MAX_LENGTH = 200  # e.g. "Qwen/Qwen3-VL-4B-Instruct"
ERROR_MESSAGE_MAX_LENGTH = 500  # worker error text and API error message
TRANSCRIPT_MAX_LENGTH = 2000  # up to 60 s of speech (§7.1), more than one typed question
ANSWER_MAX_LENGTH = 500  # one spoken sentence; fits the longest composable answer (PR #41)


class ContractModel(BaseModel):
    """Base for every contract model.

    - Unknown fields are rejected (§7.5).
    - Leading and trailing whitespace is stripped from every string before length checks,
      so a blank string fails ``min_length=1`` instead of passing as an empty value (§7.1:
      "no empty strings for missing values").
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# An item name: trimmed and lowercased before the length check (§7.5).
ItemName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, min_length=1, max_length=ITEM_MAX_LENGTH
    ),
]

# One attribute word, e.g. "red". Trimmed and lowercased like an item (assumption).
Attribute = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, min_length=1, max_length=ATTRIBUTE_MAX_LENGTH
    ),
]


def normalize_item(value: str) -> str:
    """Lowercase and trim an item name the same way the models do."""
    return value.strip().lower()
