"""Local DINOv2 room embeddings and recent-view matching."""

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from io import BytesIO
from math import hypot, isfinite, sumprod
from uuid import UUID

# Match the pinned runtime in infra/images.py without importing Modal.
_DINOV2_MODEL = "facebook/dinov2-small"
_DINOV2_REVISION = "ed25f3a31f01632728cabb09d1542f84ab7b0056"


class DinoV2Embedder:
    """Load the Small ViT-S/14 model once for reference and query images."""

    def __init__(self, device: str = "cpu", *, local_files_only: bool = True) -> None:
        import torch
        from transformers import AutoImageProcessor, AutoModel

        self._torch = torch
        self._device = device
        options = {"revision": _DINOV2_REVISION, "local_files_only": local_files_only}
        self._processor = AutoImageProcessor.from_pretrained(_DINOV2_MODEL, **options)
        self._model = AutoModel.from_pretrained(_DINOV2_MODEL, **options).to(device).eval()

    def embed_images(self, images: Sequence[bytes]) -> list[list[float]]:
        """Return one normalized 384-value CLS embedding per image, in input order."""
        from PIL import Image

        if not images:
            return []

        decoded = []
        for image in images:
            with Image.open(BytesIO(image)) as source:
                decoded.append(source.convert("RGB"))
        inputs = self._processor(images=decoded, return_tensors="pt").to(self._device)
        with self._torch.inference_mode():
            cls = self._model(**inputs).pooler_output.float()
            return self._torch.nn.functional.normalize(cls, dim=-1).cpu().tolist()


@dataclass(frozen=True)
class RoomMatch:
    """A room for the current view, if any.

    ``tentative`` marks a clear view of a room that recent views have not yet agreed on;
    the API words it as "probably in".
    """

    room_id: UUID | None
    room_match_score: float | None
    tentative: bool = False


def _unit_vector(vector: Sequence[float]) -> tuple[float, ...]:
    norm = hypot(*vector)
    if not isfinite(norm) or norm == 0:
        return ()
    return tuple(value / norm for value in vector)


class RoomMatcher:
    """Match views in capture order for one session and one reference snapshot.

    Use a fresh matcher for each session or reference snapshot. Unknown views
    occupy a slot in the history but never contribute a vote for a room.
    """

    def __init__(
        self,
        references: Mapping[UUID, Sequence[Sequence[float]]],
        *,
        min_cosine: float = 0.65,
        min_margin: float = 0.05,
        recent_views: int = 3,
        min_agreement: int = 2,
    ) -> None:
        if not -1 <= min_cosine <= 1 or not 0 < min_margin <= 2:
            raise ValueError("Invalid cosine or margin threshold")
        if not 1 <= min_agreement <= recent_views:
            raise ValueError("Agreement must fit within the recent view window")
        self._references = {
            room_id: tuple(filter(None, map(_unit_vector, vectors)))
            for room_id, vectors in references.items()
        }
        self._min_cosine = min_cosine
        self._min_margin = min_margin
        self._min_agreement = min_agreement
        self._recent: deque[UUID | None] = deque(maxlen=recent_views)

    def match(self, embedding: Sequence[float] | None) -> RoomMatch:
        """Return the room and the current view's best similarity, when available."""
        view = _unit_vector(embedding) if embedding is not None else ()
        scores = []
        if view:
            for room_id, vectors in self._references.items():
                best = max(
                    (sumprod(view, ref) for ref in vectors if len(ref) == len(view)),
                    default=None,
                )
                if best is not None:
                    scores.append((max(-1.0, min(1.0, best)), room_id))

        if not scores:
            self._recent.append(None)
            return RoomMatch(None, None)

        scores.sort(reverse=True)
        cosine, winner = scores[0]
        clear_lead = len(scores) == 1 or cosine - scores[1][0] >= self._min_margin
        candidate = winner if cosine >= self._min_cosine and clear_lead else None
        self._recent.append(candidate)
        score = (cosine + 1) / 2
        if candidate is None:
            return RoomMatch(None, score)
        agreed = self._recent.count(candidate) >= self._min_agreement
        return RoomMatch(candidate, score, tentative=not agreed)
