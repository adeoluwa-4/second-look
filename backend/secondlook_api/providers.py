"""Provider selection: mock or Modal implementation per component (MASTER_SPEC §5.6, §7.4).

``VISION_PROVIDER``, ``TEXT_PROVIDER`` and ``STT_PROVIDER`` choose the
implementation; nothing else in the backend branches on them. CPU-only
functions that do not change between modes (``vision.screen``) are imported
directly, not through a provider.

- mock (#51): ``MockVisionProvider`` wraps ``secondlook_vision.mock`` and
  ``MockTextProvider`` wraps ``secondlook_text`` (rules parser + composer). STT
  stays a stand-in while server speech is deferred (ADR-0004);
- modal: Vision and Text look up their deployed Modal workers lazily. Text requests
  guided JSON from ``second-look-text.TextWorker`` within ``PARSER_TIMEOUT_S``.
  The existing parser validates it and falls back to rules on any failure. The
  composer is CPU-only and runs in-process in both modes. STT stays deferred.

The text providers always pass ``PARSER_TIMEOUT_S`` to ``parse_question`` (#50).
"""

import contextlib
from collections.abc import Callable, Sequence
from datetime import datetime
from hashlib import sha256
from time import monotonic
from typing import Protocol, runtime_checkable
from uuid import UUID

from secondlook_shared.config import Settings, get_settings
from secondlook_shared.contracts import (
    FrameAnalysis,
    Outcome,
    ParsedQuestion,
    SightingView,
    TranscribeResult,
)
from secondlook_text import compose as text_compose
from secondlook_text import parse as text_parse
from secondlook_vision import mock as vision_mock

# --- Interfaces (§7.4) -------------------------------------------------------


@runtime_checkable
class VisionProvider(Protocol):
    def analyze_frame(
        self,
        image: bytes,
        frame_id: UUID,
        session_id: UUID,
        captured_at: datetime,
        refs_version: int,
    ) -> FrameAnalysis: ...

    def embed_images(self, images: list[bytes]) -> list[list[float]]: ...  # 384 floats each


@runtime_checkable
class TextProvider(Protocol):
    def parse_question(self, text: str, known_items: list[str]) -> ParsedQuestion: ...

    def compose_answer(
        self,
        view: SightingView | None,
        outcome: Outcome,
        tz: str,
        now: datetime,
        still_processing: bool,
        *,
        item: str | None = None,
        exhausted: bool = False,
    ) -> str: ...


@runtime_checkable
class SttProvider(Protocol):
    def transcribe(self, audio: bytes, mime: str) -> TranscribeResult: ...


# --- Mock providers (package mocks, #51) --------------------------------------

# Completed fixture cases the mock picks from for ordinary image bytes. "failed" is
# left out so a real JPEG behind the API usually produces sightings; tests still reach
# every case with the explicit b"mock:<case>" markers.
MOCK_IMAGE_CASES = (
    "empty",
    "doorway",
    "tentative_room",
    "none_saved",
    "same_label",
    "multiple_items",
)
_MARKER_PREFIX = b"mock:"
_EMBEDDING_SIZE = 384  # §7.4 DINOv2 ViT-S/14

RoomIds = Callable[[], Sequence[UUID]]


def mock_case_for(image: bytes) -> str:
    """Deterministic fixture case for ordinary image bytes (same bytes, same case)."""
    return MOCK_IMAGE_CASES[
        int.from_bytes(sha256(image).digest()[:8], "big") % len(MOCK_IMAGE_CASES)
    ]


class MockVisionProvider:
    """``secondlook_vision.mock`` behind the API.

    - ``b"mock:<case>"`` keeps selecting that fixture (direct tests).
    - Any other bytes select a completed case from a hash of the bytes, so real
      JPEGs do not always come back empty (#70 review).
    - Fixture ``room_id``s do not exist in the ``rooms`` table. Each is mapped to
      one of ``room_ids()`` (stable per fixture id), or to null (and not
      tentative) when no rooms exist or no ``room_ids`` source was given.
    """

    def __init__(self, room_ids: RoomIds | None = None) -> None:
        self._room_ids = room_ids

    def analyze_frame(
        self,
        image: bytes,
        frame_id: UUID,
        session_id: UUID,
        captured_at: datetime,
        refs_version: int,
    ) -> FrameAnalysis:
        selector = (
            image
            if image.startswith(_MARKER_PREFIX)
            else _MARKER_PREFIX + mock_case_for(image).encode()
        )
        result = vision_mock.analyze_frame(
            selector, frame_id, session_id, captured_at, refs_version
        )
        return self._map_rooms(result)

    def embed_images(self, images: list[bytes]) -> list[list[float]]:
        return vision_mock.embed_images(images)

    def _map_rooms(self, result: FrameAnalysis) -> FrameAnalysis:
        rooms = sorted(self._room_ids() if self._room_ids else [], key=str)
        sightings = []
        for s in result.sightings:
            if s.room_id is None:
                sightings.append(s)
            elif rooms:
                pick = rooms[int.from_bytes(s.room_id.bytes[:8], "big") % len(rooms)]
                sightings.append(s.model_copy(update={"room_id": pick}))
            else:
                sightings.append(s.model_copy(update={"room_id": None, "room_tentative": False}))
        # Re-validate: what the backend gets must still be a valid FrameAnalysis.
        return FrameAnalysis.model_validate(
            {**result.model_dump(), "sightings": [x.model_dump() for x in sightings]}
        )


class MockTextProvider:
    """``secondlook_text`` without a model: the rules parser and the composer."""

    def __init__(self, timeout_s: float) -> None:
        self.timeout_s = timeout_s

    def parse_question(self, text: str, known_items: list[str]) -> ParsedQuestion:
        # llm=None: parse_question uses the rules parser, as the mock provider must.
        return text_parse.parse_question(text, known_items, llm=None, timeout_s=self.timeout_s)

    def compose_answer(
        self,
        view: SightingView | None,
        outcome: Outcome,
        tz: str,
        now: datetime,
        still_processing: bool,
        *,
        item: str | None = None,
        exhausted: bool = False,
    ) -> str:
        return text_compose.compose_answer(
            view, outcome, tz, now, still_processing, item=item, exhausted=exhausted
        )


class _MockSttStandIn:
    """STAND-IN: server speech is deferred (ADR-0004, M2-TXT-04), so no STT mock is planned."""

    def transcribe(self, audio, mime):
        raise NotImplementedError("server speech is deferred: ADR-0004, M2-TXT-04")


# --- Modal clients (stubs; no Modal calls, no credits) ------------------------


# Deployed vision worker (infra/modal_vision.py). tests/api/test_modal_vision.py checks
# these names against that file.
VISION_APP = "second-look-vision"
VISION_CLASS = "VisionWorker"


class VisionCallTimeout(TimeoutError):
    """The Modal vision call did not answer within ``VISION_CALL_TIMEOUT_S``.

    **Not retriable** (Ade on #111): a retry would start after the first attempt's
    50 s, so it would outlive the ``WORKER_TIMEOUT_S`` deadline and its queue slot (the
    thread in ``run_in_threadpool`` keeps waiting after the handler is cancelled), and
    it could not succeed in the 10 s left anyway. A timeout means the worker is slow or
    cold: the frame fails once, and the next frame tries again. A worker retry loop must
    check :func:`may_retry` (retriable, and the retry fits the remaining deadline).
    """

    retriable = False


def is_retriable(exc: BaseException) -> bool:
    """Whether a worker call that raised ``exc`` may be retried within the same deadline.

    False for :class:`VisionCallTimeout` (any ``TimeoutError``), or any exception whose
    ``retriable`` attribute is False; true otherwise.
    """
    return getattr(exc, "retriable", True) and not isinstance(exc, TimeoutError)


# Time kept free after a retry's own call timeout for ``call.cancel()`` to reach Modal and
# the thread to return, so a retry is cancelled before the queue slot is released.
CANCEL_MARGIN_S = 5.0


def retry_fits(
    elapsed_s: float,
    worker_timeout_s: float,
    call_timeout_s: float,
    cancel_margin_s: float = CANCEL_MARGIN_S,
) -> bool:
    """Whether a full retry, plus its cancel, still fits before the worker deadline.

    Yosief on #111: a non-timeout failure near the deadline must not start a second call
    that outlives the queue slot. A retry may start only when the time left
    (``worker_timeout_s - elapsed_s``) covers a whole ``call_timeout_s`` plus
    ``cancel_margin_s``. With the defaults (60 s, 50 s, 5 s) that is a failure within the
    first 5 s.
    """
    return worker_timeout_s - elapsed_s >= call_timeout_s + cancel_margin_s


def may_retry(
    exc: BaseException,
    elapsed_s: float,
    worker_timeout_s: float,
    call_timeout_s: float,
    cancel_margin_s: float = CANCEL_MARGIN_S,
) -> bool:
    """The gate a worker retry loop must use: :func:`is_retriable` and :func:`retry_fits`."""
    return is_retriable(exc) and retry_fits(
        elapsed_s, worker_timeout_s, call_timeout_s, cancel_margin_s
    )


def _is_timeout(exc: BaseException) -> bool:
    # modal.exception.TimeoutError is not the builtin; match it by name, no modal import.
    return isinstance(exc, TimeoutError) or type(exc).__name__ == "TimeoutError"


class ModalVisionClient:
    """Calls the deployed vision worker (#58), §7.4 signatures.

    Each call is ``spawn()`` then ``get(timeout=VISION_CALL_TIMEOUT_S)``. On a timeout or
    any other failure the call is **cancelled on Modal**, so a slow GPU call stops using
    the GPU and cannot run outside ``QUEUE_MAX_IN_FLIGHT`` and the cap (#78 Q1), and
    the backend thread is freed (#102). The worker returns JSON-shaped data
    (``FrameAnalysis.model_dump(mode="json")``, lists of floats), which is re-validated
    here (§7.5).

    ``worker`` replaces the Modal lookup in tests; ``modal`` is imported lazily, so
    nothing imports it unless this provider is used.
    """

    def __init__(self, timeout_s: float, worker: object | None = None) -> None:
        self.timeout_s = timeout_s
        self._worker = worker

    def _get_worker(self) -> object:
        if self._worker is None:
            import modal  # deployed backend image only

            self._worker = modal.Cls.from_name(VISION_APP, VISION_CLASS)()
        return self._worker

    def _call(self, method: str, *args: object) -> object:
        call = getattr(self._get_worker(), method).spawn(*args)
        try:
            return call.get(timeout=self.timeout_s)
        except BaseException as exc:
            with contextlib.suppress(Exception):
                call.cancel()
            if _is_timeout(exc):
                raise VisionCallTimeout(
                    f"vision {method} took longer than {self.timeout_s:g} s"
                ) from None
            raise

    def analyze_frame(
        self,
        image: bytes,
        frame_id: UUID,
        session_id: UUID,
        captured_at: datetime,
        refs_version: int,
    ) -> FrameAnalysis:
        data = self._call("analyze_frame", image, frame_id, session_id, captured_at, refs_version)
        return FrameAnalysis.model_validate(data)

    def embed_images(self, images: list[bytes]) -> list[list[float]]:
        data = self._call("embed_images", list(images))
        if not isinstance(data, list) or len(data) != len(images):
            raise ValueError("embed_images: one vector per image expected")
        vectors = [[float(x) for x in v] for v in data]
        if any(len(v) != _EMBEDDING_SIZE for v in vectors):
            raise ValueError(f"embed_images: vectors must have {_EMBEDDING_SIZE} floats")
        return vectors


TEXT_APP = "second-look-text"
TEXT_CLASS = "TextWorker"
TEXT_UNAVAILABLE_COOLDOWN_S = 10.0


class ModalTextClient:
    """Guided JSON through Modal, validated by Text with rules fallback."""

    def __init__(self, timeout_s: float, worker: object | None = None) -> None:
        self.timeout_s = timeout_s
        self._worker = worker
        self._down_until = 0.0

    def complete_json(self, prompt: str, schema: dict, timeout_s: float | None) -> str:
        budget = self.timeout_s if timeout_s is None else timeout_s
        deadline = monotonic() + budget
        if monotonic() < self._down_until:
            # The worker was missing or unreachable moments ago (for example, not
            # deployed for the demo): answer by rules without another round trip.
            raise RuntimeError("text worker unavailable (cooldown)")
        try:
            if self._worker is None:
                import modal

                self._worker = modal.Cls.from_name(TEXT_APP, TEXT_CLASS)()
            if monotonic() >= deadline:
                raise TimeoutError("parser lookup exceeded deadline")
            call = self._worker.complete_json.spawn(prompt, schema)
        except BaseException:
            self._down_until = monotonic() + TEXT_UNAVAILABLE_COOLDOWN_S
            raise
        try:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("parser submission exceeded deadline")
            return call.get(timeout=remaining)
        except BaseException:
            with contextlib.suppress(Exception):
                call.cancel()
            raise

    def parse_question(self, text: str, known_items: list[str]) -> ParsedQuestion:
        return text_parse.parse_question(text, known_items, llm=self, timeout_s=self.timeout_s)

    def compose_answer(
        self, view, outcome, tz, now, still_processing, *, item=None, exhausted=False
    ):
        return text_compose.compose_answer(
            view, outcome, tz, now, still_processing, item=item, exhausted=exhausted
        )


class ModalSttClient:
    """Calls the deployed Whisper worker. Stub; M2-TXT-04 is DEFERRED (PR #21)."""

    def transcribe(self, audio, mime):
        raise NotImplementedError("Modal STT client not implemented yet: M2-TXT-04 (deferred)")


# --- Factories ----------------------------------------------------------------

_STT = {"mock": _MockSttStandIn, "modal": ModalSttClient}


def get_vision_provider(
    settings: Settings | None = None, room_ids: RoomIds | None = None
) -> VisionProvider:
    """``room_ids`` lists current room IDs (from the DB); used by the mock only."""
    if (settings or get_settings()).vision_provider == "mock":
        return MockVisionProvider(room_ids)
    return ModalVisionClient((settings or get_settings()).vision_call_timeout_s)


def get_text_provider(settings: Settings | None = None) -> TextProvider:
    s = settings or get_settings()
    cls = MockTextProvider if s.text_provider == "mock" else ModalTextClient
    return cls(timeout_s=s.parser_timeout_s)


def get_stt_provider(settings: Settings | None = None) -> SttProvider:
    return _STT[(settings or get_settings()).stt_provider]()
