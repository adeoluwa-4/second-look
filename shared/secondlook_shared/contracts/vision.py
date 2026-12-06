"""Vision contracts: frame intake, screening and frame analysis (MASTER_SPEC §7.3, §7.4)."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from ._base import (
    DETAIL_MAX_LENGTH,
    ERROR_MESSAGE_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    MODEL_NAME_MAX_LENGTH,
    ContractModel,
    ItemName,
)

FrameStatus = Literal[
    "queued",
    "skipped_duplicate",
    "skipped_blurry",
    "dropped_queue_full",
    "already_received",
    "running",
    "completed",
    "failed",
    "expired",
]

# One normalized coordinate (0–1).
Coordinate = Annotated[float, Field(ge=0.0, le=1.0)]


class FrameAccepted(ContractModel):
    """202 body of ``POST /vision/frames``. Intake outcome only; 202 never promises analysis."""

    frame_id: UUID
    status: FrameStatus
    is_anchor: bool


class ScreeningDecision(ContractModel):
    """``vision.screen`` → backend."""

    selected: bool
    reason: Literal["anchor", "changed", "duplicate", "blurry"]
    is_anchor: bool


class VisionSighting(ContractModel):
    item: ItemName  # lowercase type, e.g. "keys"
    detail: str | None = Field(default=None, min_length=1, max_length=DETAIL_MAX_LENGTH)
    room_id: UUID | None  # null when unsupported (doorway); required, no default
    room_tentative: bool = False  # plausible but uncertain room → "probably in"
    # Required: no useful location clue → not saved.
    location: str = Field(min_length=1, max_length=LOCATION_MAX_LENGTH)
    # [x1, y1, x2, y2], normalized 0–1.
    bbox: tuple[Coordinate, Coordinate, Coordinate, Coordinate] | None = None

    @model_validator(mode="after")
    def _bbox_ordered(self) -> "VisionSighting":
        if self.bbox is not None:
            x1, y1, x2, y2 = self.bbox
            if x1 > x2 or y1 > y2:
                raise ValueError("bbox must be [x1, y1, x2, y2] with x1 <= x2 and y1 <= y2")
        return self


class FrameAnalysis(ContractModel):
    """``vision.analyze_frame`` → backend. ``failed`` is not the same as an empty result."""

    frame_id: UUID
    session_id: UUID
    captured_at: AwareDatetime
    status: Literal["completed", "failed"]
    # Frame-level similarity, not a probability; stays on the frame. Required, may be null.
    room_match_score: float | None = Field(ge=0.0, le=1.0)
    refs_version: int = Field(ge=0)
    model: str = Field(min_length=1, max_length=MODEL_NAME_MAX_LENGTH)
    sightings: list[VisionSighting] = Field(default_factory=list)  # completed + [] = nothing
    error: str | None = Field(
        default=None, min_length=1, max_length=ERROR_MESSAGE_MAX_LENGTH
    )  # no image data, ever

    @model_validator(mode="after")
    def _failed_has_no_sightings(self) -> "FrameAnalysis":
        if self.status == "failed" and self.sightings:
            raise ValueError("a failed analysis must not carry sightings")
        return self
