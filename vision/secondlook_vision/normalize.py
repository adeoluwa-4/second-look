"""Validate Qwen's private payload and convert it to shared sightings."""

import string

from pydantic import Field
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
    "controller": "remote",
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
    "cup": "mug",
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
_PUNCTUATION = str.maketrans("", "", string.punctuation)


def _canonical_item(item: str) -> str:
    return ITEM_ALIASES.get(" ".join(item.split()), item)


def _is_useful_location(location: str | None) -> bool:
    """Reject bare room names, coordinates and placeholders; keep real placements."""
    if not location or not any(ch.isalpha() for ch in location):
        return False
    text = " ".join(location.casefold().translate(_PUNCTUATION).split())
    if text in _EMPTY_LOCATIONS:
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


class FrameDescription(ContractModel):
    """The model supplies visual evidence only."""

    sightings: list[_DescribedItem] = Field(max_length=MAX_SIGHTINGS)

    def to_sightings(self) -> list[VisionSighting]:
        return [
            VisionSighting(
                item=_canonical_item(sighting.item),
                detail=sighting.detail.lower() if sighting.detail else None,
                location=sighting.location,
                room_id=None,
            )
            for sighting in self.sightings
            if _is_useful_location(sighting.location)
        ]
