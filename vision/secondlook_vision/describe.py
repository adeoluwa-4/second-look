"""Describe a selected frame using a Qwen guided-JSON client."""

import logging
from datetime import datetime
from importlib.resources import files
from typing import Any, Protocol
from uuid import UUID

from pydantic import ValidationError
from secondlook_shared.contracts import FrameAnalysis

from .normalize import FrameDescription, parse_description

logger = logging.getLogger(__name__)

QWEN_MODEL = "Qwen/Qwen3-VL-4B-Instruct"
PROMPT = (
    files("secondlook_vision").joinpath("prompts", "describe_frame.txt").read_text(encoding="utf-8")
)


class VisionOutputTruncated(Exception):
    """The model hit its token limit, so the JSON it returned is incomplete."""


class DescriptionClient(Protocol):
    """The Qwen client constrains decoding to the supplied schema and returns raw JSON."""

    def complete_json(self, image: bytes, prompt: str, schema: dict[str, Any]) -> str: ...


def describe_frame(
    image: bytes,
    frame_id: UUID,
    session_id: UUID,
    captured_at: datetime,
    refs_version: int,
    *,
    client: DescriptionClient,
) -> FrameAnalysis:
    """Return the frame result with room evidence left to the vision worker (#58)."""
    error = None
    sightings = []
    try:
        raw = client.complete_json(image, PROMPT, FrameDescription.model_json_schema())
    except VisionOutputTruncated:
        error = "vision output truncated"
    except Exception:  # noqa: BLE001 - model failures become a failed frame
        error = "vision model request failed"
    else:
        try:
            description, dropped = parse_description(raw)
        except ValidationError:
            error = "invalid vision model output"
        else:
            sightings = description.to_sightings()
            if dropped:
                # The count only: never the entry, which is model output about the image.
                logger.warning("dropped invalid sighting entries: dropped=%d", dropped)

    # Keep raw output and exception messages out of persisted frame errors.
    return FrameAnalysis(
        frame_id=frame_id,
        session_id=session_id,
        captured_at=captured_at,
        status="failed" if error else "completed",
        room_match_score=None,
        refs_version=refs_version,
        model=QWEN_MODEL,
        sightings=sightings,
        error=error,
    )
