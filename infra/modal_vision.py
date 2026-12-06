"""Vision worker on Modal: GPU class, scales to zero (#58, MASTER_SPEC §5.6, §7.4, ADR-0001).

Integration half of #58: the app, the GPU class and the two methods the backend calls.
The methods are **stubs** that answer from ``secondlook_vision.mock``, so the wiring can be
checked end to end before the real models land. Vision (Ali) replaces the two marked bodies
with the real screening/matcher/Qwen pipeline; the signatures and return shapes stay.

Signatures are MASTER_SPEC §7.4 (none were posted on #58 when this was written):

    analyze_frame(image: bytes, frame_id: UUID, session_id: UUID, captured_at: datetime,
                  refs_version: int) -> FrameAnalysis   (sent as model_dump(mode="json"))
    embed_images(images: list[bytes]) -> list[list[float]]   (384 floats each)

The backend client is ``ModalVisionClient`` in backend/secondlook_api/providers.py. It looks
this class up by ``APP_NAME`` and ``CLASS_NAME`` (tests/api/test_modal_vision.py keeps the two
files in step), waits ``VISION_CALL_TIMEOUT_S`` (below ``WORKER_TIMEOUT_S``) and cancels the
call on a timeout. Results are re-validated there (§7.5), so return plain JSON-shaped data.

Do not deploy until the real functions are in (spend). When they are:

    python -m modal deploy infra/modal_vision.py

Before demoing, warm the worker: send one frame (or call ``embed_images``) and wait for
the first answer. While a container boots (about 90-100 s, #44), each frame fails at
``VISION_CALL_TIMEOUT_S`` and is not retried; those frames are disposable.

Tests never import this module (it imports ``modal``); they read it with ``ast``.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import UUID

import modal

from infra.images import MODELS_DIR, gpu_image, model_volume

ROOT = Path(__file__).resolve().parent.parent
_IGNORE = ["**/__pycache__", "**/*.pyc"]

APP_NAME = "second-look-vision"
CLASS_NAME = "VisionWorker"

# Worker-side limit for one call. The backend gives up first (VISION_CALL_TIMEOUT_S, 50 s by
# default) and cancels; this only stops a call that somehow outlives that.
CALL_TIMEOUT_S = 60
# Container start (``@modal.enter``: Qwen and DINOv2 load). Set explicitly: without it,
# ``timeout`` (60 s) also bounds startup and would kill a 90-100 s cold start (Ade on
# #111; Modal docs, "Timeouts", startup_timeout since modal 1.1.4). Same order as the
# smoke apps in infra/gpu_smoke.py.
STARTUP_TIMEOUT_S = 600
# Keep a warm container this long after the last call, then scale to zero (cold start is
# about 90-100 s, #44). Short, so an idle demo costs nothing.
SCALEDOWN_S = 300

LOCAL_PACKAGES = {
    "secondlook_shared": "shared/secondlook_shared",
    "secondlook_vision": "vision/secondlook_vision",
}

image = gpu_image.uv_pip_install(
    # Base dependencies of the repo (pyproject.toml); the [vision] CPU extra is not needed on
    # the GPU worker. Check against vLLM's own pins when the real functions land.
    "pydantic==2.14.4",
    "pydantic-settings==2.16.4",
    "tzdata==2026.6",
).env({"HF_HUB_OFFLINE": "1"})
for _name, _path in LOCAL_PACKAGES.items():
    image = image.add_local_dir(ROOT / _path, f"/root/{_name}", ignore=_IGNORE)

app = modal.App(APP_NAME)


@app.cls(
    image=image,
    gpu="L4",
    volumes={MODELS_DIR: model_volume},
    min_containers=0,  # scale to zero
    max_containers=1,  # one GPU at most; QUEUE_MAX_IN_FLIGHT calls share it
    scaledown_window=SCALEDOWN_S,
    timeout=CALL_TIMEOUT_S,
    startup_timeout=STARTUP_TIMEOUT_S,
)
class VisionWorker:
    @modal.enter()
    def load(self) -> None:
        # Qwen (vLLM) and DINOv2 load once per container from the Volume (HF_HUB_OFFLINE).
        from secondlook_vision.qwen_client import QwenClient
        from secondlook_vision.rooms import DinoV2Embedder
        from secondlook_vision.worker import VisionPipeline

        self.pipeline = VisionPipeline(
            DinoV2Embedder(device="cuda", local_files_only=True),
            QwenClient(),
            _room_references,
        )

    @modal.method()
    def analyze_frame(
        self,
        image: bytes,
        frame_id: UUID,
        session_id: UUID,
        captured_at: datetime,
        refs_version: int,
    ) -> dict:
        # Reloads references when refs_version is newer; never rolls back (#58).
        result = self.pipeline.analyze_frame(image, frame_id, session_id, captured_at, refs_version)
        return result.model_dump(mode="json")

    @modal.method()
    def embed_images(self, images: list[bytes]) -> list[list[float]]:
        # DINOv2 ViT-S/14, 384 L2-normalized floats per image, in input order.
        return self.pipeline.embed_images(images)


def _room_references() -> tuple[int, dict[UUID, list[list[float]]]]:
    """Current (refs_version, room_id -> reference vectors).

    TODO #58: read room_references once Integration confirms. Until then no references are
    loaded, so every frame gets room_id null.
    """
    return 0, {}
