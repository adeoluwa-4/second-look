"""Validate Qwen's private payload and convert it to shared sightings."""

import re
import string
from typing import Any

from pydantic import Field, ValidationError
from secondlook_shared.contracts import VisionSighting
from secondlook_shared.contracts._base import (
    DETAIL_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    ContractModel,
    ItemName,
)

MAX_SIGHTINGS = 20

# Exact-match safety net so demo items keep the names search expects.
ITEM_ALIASES = {
    "key": "keys",
    "key ring": "keys",
    "keyring": "keys",
    "car keys": "keys",
    "house keys": "keys",
    "tv remote": "remote",
    "remote control": "remote",
    "clicker": "remote",
    "cell phone": "phone",
    "cellphone": "phone",
    "smartphone": "phone",
    "mobile phone": "phone",
    "iphone": "phone",
    "eyeglasses": "glasses",
    "spectacles": "glasses",
    "reading glasses": "glasses",
    "coffee mug": "mug",
    "billfold": "wallet",
}

_ROOM_NAMES = {
    "kitchen",
    "living room",
    "bedroom",
    "bathroom",
    "office",
    "hallway",
    "hall",
    "dining room",
    "garage",
    "room",
    "house",
    "home",
}
_ROOM_PREFIXES = ("in the ", "in ", "the ")
_EMPTY_LOCATIONS = {
    "unknown",
    "none",
    "na",
    "null",
    "nowhere",
    "unsupported",
    "somewhere nearby",
}
_PUNCTUATION = str.maketrans("‐‑–—-", "     ", string.punctuation.replace("-", "") + "’")
_HOLDER_LOCATION = re.compile(
    r"(?:(?:held |carried )?in )?(?:a |the )?"
    r"(?:(?:someones|somebodys|persons|mans|womans) )?(?:left |right )?hands?"
    r"|(?:being )?(?:held|carried)(?: by (?:someone|somebody|(?:a |the )?(?:person|man|woman)))?"
)


def _canonical_item(item: str) -> str:
    return ITEM_ALIASES.get(" ".join(item.split()), item)


def _is_useful_location(location: str | None) -> bool:
    """Reject room-only and holder-only phrases, coordinates and placeholders."""
    if not location or not any(ch.isalpha() for ch in location):
        return False
    text = " ".join(location.casefold().translate(_PUNCTUATION).split())
    if text in _EMPTY_LOCATIONS or _HOLDER_LOCATION.fullmatch(text):
        return False
    for prefix in _ROOM_PREFIXES:
        if text.startswith(prefix):
            text = text.removeprefix(prefix)
            break
    return text not in _ROOM_NAMES


class _DescribedItem(ContractModel):
    item: ItemName
    detail: str | None = Field(max_length=DETAIL_MAX_LENGTH)
    location: str | None = Field(max_length=LOCATION_MAX_LENGTH)


def _to_sighting(described: _DescribedItem) -> VisionSighting | None:
    """The shared sighting, or None when the location is not a useful placement.

    Raises ``ValidationError`` when normalizing breaks a contract cap (for example a
    detail that grows past its limit when lowercased).
    """
    if not _is_useful_location(described.location):
        return None
    return VisionSighting(
        item=_canonical_item(described.item),
        detail=described.detail.lower() if described.detail else None,
        location=described.location,
        room_id=None,
    )


class FrameDescription(ContractModel):
    """The model supplies visual evidence only. Its JSON schema constrains Qwen's decoding."""

    sightings: list[_DescribedItem] = Field(max_length=MAX_SIGHTINGS)


class InvalidDescription(ValueError):
    """The model's output is unusable, so the frame fails with "invalid vision model output"."""


class _RawDescription(ContractModel):
    """The top-level shape only; each entry is checked on its own in ``parse_description``."""

    sightings: list[Any] = Field(max_length=MAX_SIGHTINGS)


def parse_description(raw: str) -> tuple[list[VisionSighting], int]:
    """Parse Qwen's JSON into shared sightings, dropping malformed entries (#141).

    Each entry is validated and normalized on its own; one that fails either step is
    dropped and counted. Entries without a useful location are filtered out, not counted.
    Returns the sightings and the number dropped.

    Raises ``InvalidDescription`` when the JSON is invalid, the top level is not exactly
    ``{"sightings": [...]}``, there are more than ``MAX_SIGHTINGS`` entries, or the list is
    non-empty and every entry is malformed (§11: failed is not empty).
    """
    try:
        envelope = _RawDescription.model_validate_json(raw)
    except ValidationError:
        raise InvalidDescription from None
    sightings: list[VisionSighting] = []
    dropped = 0
    for entry in envelope.sightings:
        try:
            sighting = _to_sighting(_DescribedItem.model_validate(entry))
        except ValidationError:
            dropped += 1
            continue
        if sighting is not None:
            sightings.append(sighting)
    if envelope.sightings and dropped == len(envelope.sightings):
        raise InvalidDescription
    return sightings, dropped
