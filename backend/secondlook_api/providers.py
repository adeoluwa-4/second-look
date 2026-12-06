"""Provider selection: mock or Modal implementation per component (MASTER_SPEC §5.6, §7.4).

``VISION_PROVIDER``, ``TEXT_PROVIDER`` and ``STT_PROVIDER`` choose the
implementation; nothing else in the backend branches on them. CPU-only
functions that do not change between modes (``vision.screen``) are imported
directly, not through a provider.

Both sides are stand-ins for now and raise ``NotImplementedError`` naming the
task that replaces them:

- mock: the package mocks (``secondlook_vision.mock`` from #70 and
  ``secondlook_text.mock``, both on main) replace the vision and text
  stand-ins; #51 does the wiring. STT
  stays a stand-in while server speech is deferred (ADR-0004);
- modal: the Modal clients call the deployed workers (M2-VIS-04, M2-TXT-02,
  M2-TXT-04). These stubs never import ``modal`` and never spend credits.
"""

from datetime import datetime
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
    ) -> str: ...


@runtime_checkable
class SttProvider(Protocol):
    def transcribe(self, audio: bytes, mime: str) -> TranscribeResult: ...


# --- Mock stand-ins (replaced by the package mocks) ---------------------------


class _MockVisionStandIn:
    """STAND-IN: ``secondlook_vision.mock`` is merged (#70) and awaits backend wiring in #51."""

    _todo = "vision mock merged (#70), awaiting backend wiring in #51"

    def analyze_frame(self, image, frame_id, session_id, captured_at, refs_version):
        raise NotImplementedError(self._todo)

    def embed_images(self, images):
        raise NotImplementedError(self._todo)


class _MockTextStandIn:
    """STAND-IN until ``secondlook_text.mock`` is wired in (#51)."""

    _todo = "text mock not wired in yet: #51"

    def parse_question(self, text, known_items):
        raise NotImplementedError(self._todo)

    def compose_answer(self, view, outcome, tz, now, still_processing, *, item=None):
        raise NotImplementedError(self._todo)


class _MockSttStandIn:
    """STAND-IN: server speech is deferred (ADR-0004, M2-TXT-04), so no STT mock is planned."""

    def transcribe(self, audio, mime):
        raise NotImplementedError("server speech is deferred: ADR-0004, M2-TXT-04")


# --- Modal clients (stubs; no Modal calls, no credits) ------------------------


class ModalVisionClient:
    """Calls the deployed vision worker via ``.remote()``. Stub until M2-VIS-04."""

    _todo = "Modal vision client not implemented yet: M2-VIS-04"

    def analyze_frame(self, image, frame_id, session_id, captured_at, refs_version):
        raise NotImplementedError(self._todo)

    def embed_images(self, images):
        raise NotImplementedError(self._todo)


class ModalTextClient:
    """Calls the deployed parser worker via ``.remote()``. Stub until M2-TXT-02."""

    _todo = "Modal text client not implemented yet: M2-TXT-02"

    def parse_question(self, text, known_items):
        raise NotImplementedError(self._todo)

    def compose_answer(self, view, outcome, tz, now, still_processing, *, item=None):
        # CPU and pure (§7.4): #51 delegates this to secondlook_text.compose in-process.
        raise NotImplementedError(self._todo)


class ModalSttClient:
    """Calls the deployed Whisper worker. Stub; M2-TXT-04 is DEFERRED (PR #21)."""

    def transcribe(self, audio, mime):
        raise NotImplementedError("Modal STT client not implemented yet: M2-TXT-04 (deferred)")


# --- Factories ----------------------------------------------------------------

_VISION = {"mock": _MockVisionStandIn, "modal": ModalVisionClient}
_TEXT = {"mock": _MockTextStandIn, "modal": ModalTextClient}
_STT = {"mock": _MockSttStandIn, "modal": ModalSttClient}


def get_vision_provider(settings: Settings | None = None) -> VisionProvider:
    return _VISION[(settings or get_settings()).vision_provider]()


def get_text_provider(settings: Settings | None = None) -> TextProvider:
    return _TEXT[(settings or get_settings()).text_provider]()


def get_stt_provider(settings: Settings | None = None) -> SttProvider:
    return _STT[(settings or get_settings()).stt_provider]()
