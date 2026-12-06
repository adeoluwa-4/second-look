"""Proof-test provider that calls the deployed Modal vision worker (M2-VIS-05, #59).

Warm the worker first: send one frame and wait for the answer, because the first call after
a scale-to-zero can take 90-100 s (cold start). This provider sets no timeout of its own.

Run from the repo root:

    python tests/vision/proof/score.py tests/vision/proof/labels.json \\
        --images ~/proof-photos --provider modal_provider:analyze_frame

score.py's own folder is on sys.path when it runs as a script, so ``modal_provider``
imports from here. The file is not named ``test_*``, so pytest never imports it, and
``modal`` is imported only inside the call. Images stay outside Git.
"""

from datetime import datetime
from functools import cache
from uuid import UUID

from secondlook_shared.contracts import FrameAnalysis

APP_NAME = "second-look-vision"
CLASS_NAME = "VisionWorker"


@cache
def _worker():
    import modal

    return modal.Cls.from_name(APP_NAME, CLASS_NAME)()


def analyze_frame(
    image: bytes,
    frame_id: UUID,
    session_id: UUID,
    captured_at: datetime,
    refs_version: int,
) -> FrameAnalysis:
    """Analyze one proof photo on the deployed worker and validate the result."""
    raw = _worker().analyze_frame.remote(image, frame_id, session_id, captured_at, refs_version)
    return FrameAnalysis.model_validate(raw)
