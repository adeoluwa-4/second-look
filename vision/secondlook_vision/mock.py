"""Deterministic stand-ins for the Vision worker."""

from datetime import datetime
from hashlib import shake_256
from importlib.resources import files
from uuid import UUID

from secondlook_shared.contracts import FrameAnalysis

_CASES = {
    b"mock:empty": "empty",
    b"mock:failed": "failed",
    b"mock:doorway": "doorway",
    b"mock:tentative_room": "tentative_room",
    b"mock:none_saved": "none_saved",
    b"mock:same_label": "same_label",
    b"mock:multiple_items": "multiple_items",
}
_EMBEDDING_SIZE = 384


def analyze_frame(
    image: bytes,
    frame_id: UUID,
    session_id: UUID,
    captured_at: datetime,
    refs_version: int,
) -> FrameAnalysis:
    """Use an explicit synthetic case marker, defaulting to an empty result."""
    case = _CASES.get(image, "empty")
    fixture = files("secondlook_shared").joinpath("fixtures", "vision", f"{case}.json")
    payload = FrameAnalysis.model_validate_json(fixture.read_bytes()).model_dump()
    payload.update(
        frame_id=frame_id,
        session_id=session_id,
        captured_at=captured_at,
        refs_version=refs_version,
    )
    return FrameAnalysis.model_validate(payload)


def embed_images(images: list[bytes]) -> list[list[float]]:
    """Return one unit vector per input in input order."""
    embeddings = []
    for image in images:
        digest = shake_256(image).digest(_EMBEDDING_SIZE // 8)
        scale = _EMBEDDING_SIZE ** -0.5
        embeddings.append(
            [scale if byte & (1 << bit) else -scale for byte in digest for bit in range(8)]
        )
    return embeddings
