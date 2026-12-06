"""The vision worker's pipeline, with every model and data source injected (#58).

infra/modal_vision.py builds one ``VisionPipeline`` per container and delegates to it, so
everything here runs offline in tests with fakes.
"""

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from secondlook_shared.contracts import FrameAnalysis

from .describe import QWEN_MODEL, DescriptionClient, describe_frame
from .rooms import RoomMatch, RoomMatcher

logger = logging.getLogger(__name__)

EMBEDDING_SIZE = 384  # DINOv2 ViT-S/14
# After a read that failed or came back older than requested, wait this long before reading
# again, so a lagging or down database is not queried on every frame.
REFERENCE_RETRY_S = 10.0


class ReferencesUnavailable(Exception):
    """The reference read failed recently; frames fail until the next allowed read."""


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

    If the loaded references are older than a frame asks for (the source lags), the frame
    keeps its sightings with no room evidence and reports the version it used. A read that
    fails or lags is retried at most once every ``reference_retry_s``; until then a failed
    read keeps failing frames and a lagging one keeps the no-room path.
    """

    def __init__(
        self,
        embedder: Embedder,
        client: DescriptionClient,
        reference_source: ReferenceSource,
        *,
        clock: Callable[[], float] = time.monotonic,
        reference_retry_s: float = REFERENCE_RETRY_S,
    ) -> None:
        self._embedder = embedder
        self._client = client
        self._reference_source = reference_source
        self._clock = clock
        self._reference_retry_s = reference_retry_s
        self._retry_at: float | None = None  # set after a failed or lagging read
        self._read_failed = False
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
        now = self._clock()
        if self._retry_at is not None and now < self._retry_at:
            if self._read_failed:
                raise ReferencesUnavailable
            return  # still lagging: the caller takes the no-room path
        try:
            version, references = self._reference_source()
        except Exception as exc:
            self._read_failed, self._retry_at = True, now + self._reference_retry_s
            # Class name only: database errors can carry the DSN or host (#192). Logged once
            # per read attempt; frames in the cooldown don't read, so they don't log.
            logger.warning(
                "room references read failed: error=%s retry_in_s=%g",
                type(exc).__name__,
                self._reference_retry_s,
            )
            raise
        self._read_failed = False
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
        behind = self._refs_version is None or self._refs_version < requested
        self._retry_at = now + self._reference_retry_s if behind else None
        if behind:
            # Once per read that came back behind; frames in the cooldown don't log.
            logger.warning(
                "room references behind frame: requested_refs_version=%d "
                "loaded_refs_version=%s reason=stale_refs",
                requested,
                self._refs_version,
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

        if used < refs_version:
            # The source lags the frame: keep the sightings but claim no room, and leave the
            # session's agreement history alone.
            room = RoomMatch(None, None)
        else:
            try:
                (embedding,) = self._embedder.embed_images([image])
                if len(embedding) != EMBEDDING_SIZE:
                    raise ValueError("unexpected embedding size")
            except Exception as exc:  # noqa: BLE001 - model failures become a failed frame
                # Class name only, never the message (#192).
                logger.warning("room embedding failed: error=%s", type(exc).__name__)
                return self._failed(
                    frame_id, session_id, captured_at, used, "room embedding failed"
                )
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
