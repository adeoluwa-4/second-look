"""The vision worker's pipeline, with every model and data source injected (#58).

infra/modal_vision.py builds one ``VisionPipeline`` per container and delegates to it, so
everything here runs offline in tests with fakes.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from secondlook_shared.contracts import FrameAnalysis

from .describe import QWEN_MODEL, DescriptionClient, describe_frame
from .rooms import RoomMatcher

logger = logging.getLogger(__name__)

References = Mapping[UUID, Sequence[Sequence[float]]]
# Returns the current (refs_version, room_id -> reference vectors). Read-only.
ReferenceSource = Callable[[], tuple[int, References]]


class Embedder(Protocol):
    def embed_images(self, images: Sequence[bytes]) -> list[list[float]]: ...


class VisionPipeline:
    """Room matching plus Qwen description for one container.

    References are loaded on the first frame and reloaded only when a frame asks for a newer
    ``refs_version``; an older one never rolls them back. Each session keeps its own
    ``RoomMatcher`` (recent-view agreement), rebuilt when the references change.
    """

    def __init__(
        self,
        embedder: Embedder,
        client: DescriptionClient,
        reference_source: ReferenceSource,
    ) -> None:
        self._embedder = embedder
        self._client = client
        self._reference_source = reference_source
        self._refs_version: int | None = None
        self._references: References = {}
        self._matchers: dict[UUID, RoomMatcher] = {}

    @property
    def refs_version(self) -> int | None:
        """The reference version in use, or None before the first frame."""
        return self._refs_version

    def _refresh_references(self, requested: int) -> None:
        if self._refs_version is not None and requested <= self._refs_version:
            return
        version, references = self._reference_source()
        if self._refs_version is None or version > self._refs_version:
            self._refs_version = version
            self._references = references
            self._matchers.clear()
            # Counts only: never the vectors (or the DSN, which the source keeps).
            logger.info(
                "loaded room references: refs_version=%d rooms=%d vectors=%d",
                version,
                len(references),
                sum(len(vectors) for vectors in references.values()),
            )

    def _failed(
        self, frame_id: UUID, session_id: UUID, captured_at: datetime, refs_version: int, error: str
    ) -> FrameAnalysis:
        return FrameAnalysis(
            frame_id=frame_id,
            session_id=session_id,
            captured_at=captured_at,
            status="failed",
            room_match_score=None,
            refs_version=refs_version,
            model=QWEN_MODEL,
            error=error,
        )

    def analyze_frame(
        self,
        image: bytes,
        frame_id: UUID,
        session_id: UUID,
        captured_at: datetime,
        refs_version: int,
    ) -> FrameAnalysis:
        try:
            self._refresh_references(refs_version)
        except Exception:  # noqa: BLE001 - a reference read failure fails this frame only
            used = self._refs_version if self._refs_version is not None else 0
            return self._failed(
                frame_id, session_id, captured_at, used, "room references unavailable"
            )
        used = self._refs_version

        try:
            (embedding,) = self._embedder.embed_images([image])
        except Exception:  # noqa: BLE001 - model failures become a failed frame
            return self._failed(frame_id, session_id, captured_at, used, "room embedding failed")

        matcher = self._matchers.get(session_id)
        if matcher is None:
            matcher = self._matchers[session_id] = RoomMatcher(self._references)
        room = matcher.match(embedding)

        result = describe_frame(image, frame_id, session_id, captured_at, used, client=self._client)
        # A failed description stays failed; it only gains the frame's room score.
        room_fields = {"room_id": room.room_id, "room_tentative": room.tentative}
        payload = result.model_dump() | {
            "room_match_score": room.room_match_score,
            "sightings": [s.model_dump() | room_fields for s in result.sightings],
        }
        return FrameAnalysis.model_validate(payload)

    def embed_images(self, images: Sequence[bytes]) -> list[list[float]]:
        return self._embedder.embed_images(list(images))
