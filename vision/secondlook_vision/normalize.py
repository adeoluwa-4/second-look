"""Validate Qwen's private payload and convert it to shared sightings."""

from pydantic import Field
from secondlook_shared.contracts import VisionSighting
from secondlook_shared.contracts._base import (
    DETAIL_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    ContractModel,
    ItemName,
)


class _DescribedItem(ContractModel):
    item: ItemName
    detail: str | None = Field(max_length=DETAIL_MAX_LENGTH)
    location: str | None = Field(max_length=LOCATION_MAX_LENGTH)


class FrameDescription(ContractModel):
    """The model supplies visual evidence only."""

    sightings: list[_DescribedItem]

    def to_sightings(self) -> list[VisionSighting]:
        sightings = []
        for sighting in self.sightings:
            location = sighting.location
            if not location or location.casefold() in {
                "unknown",
                "unsupported",
                "somewhere nearby",
            }:
                continue
            sightings.append(
                VisionSighting(
                    item=sighting.item,
                    detail=sighting.detail.lower() if sighting.detail else None,
                    location=location,
                    room_id=None,
                )
            )
        return sightings
