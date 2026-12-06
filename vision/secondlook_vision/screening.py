"""CPU-only frame screening for one capture session."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import cv2
import numpy as np
from numpy.typing import NDArray
from secondlook_shared.contracts import ScreeningDecision


@dataclass(frozen=True)
class ScreeningSettings:
    """Starting values for local tests. Tune against representative phone frames."""

    anchor_interval: timedelta = timedelta(seconds=10)
    thumbnail_size: int = 96
    sharpness_min: float = 45.0
    whole_change_min: float = 12.0
    regional_change_min: float = 24.0

    def __post_init__(self) -> None:
        if self.anchor_interval <= timedelta(0):
            raise ValueError("anchor_interval must be positive")
        if self.thumbnail_size < 8 or self.thumbnail_size % 4:
            raise ValueError("thumbnail_size must be at least 8 and divisible by 4")
        if not np.isfinite(self.sharpness_min) or self.sharpness_min < 0:
            raise ValueError("sharpness_min must be finite and nonnegative")
        if not (0 < self.whole_change_min <= 255 and 0 < self.regional_change_min <= 255):
            raise ValueError("change thresholds must be in (0, 255]")


@dataclass
class ScreeningState:
    """Keep one instance per session and submit frames in capture-time order."""

    settings: ScreeningSettings = field(default_factory=ScreeningSettings)
    _started_at: datetime | None = field(default=None, init=False)
    _last_capture: datetime | None = field(default=None, init=False)
    _anchor_slot: int = field(default=-1, init=False)
    _last_selected: NDArray[np.uint8] | None = field(default=None, init=False, repr=False)


def screen(image: bytes, captured_at: datetime, state: ScreeningState) -> ScreeningDecision:
    """Select sharp anchors and changed views from validated image uploads.

    Slots are fixed relative to the first capture. A blurry frame leaves its slot
    eligible for the next sharp frame. Capture gaps never enqueue missed anchors.
    A changed anchor retains its anchor flag and uses the changed queue priority.
    """
    if captured_at.utcoffset() is None:
        raise ValueError("captured_at must include a time zone")
    captured_at = captured_at.astimezone(UTC)
    if state._last_capture is not None and captured_at < state._last_capture:
        raise ValueError("captured_at must be in capture order")
    if not image:
        raise ValueError("image must contain decodable bytes")
    decoded = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if decoded is None:
        raise ValueError("image must contain decodable bytes")

    settings = state.settings
    size = settings.thumbnail_size
    thumbnail = cv2.resize(decoded, (size, size), interpolation=cv2.INTER_AREA)
    started_at = state._started_at if state._started_at is not None else captured_at
    slot = (captured_at - started_at) // settings.anchor_interval
    is_anchor = slot > state._anchor_slot
    state._started_at = started_at
    state._last_capture = captured_at

    if cv2.Laplacian(thumbnail, cv2.CV_64F).var() < settings.sharpness_min:
        return ScreeningDecision(selected=False, reason="blurry", is_anchor=is_anchor)
    # Keep one thumbnail per session; skipped views do not move the comparison baseline.
    changed = state._last_selected is not None and _has_changed(
        thumbnail, state._last_selected, settings
    )
    if not is_anchor and not changed:
        return ScreeningDecision(selected=False, reason="duplicate", is_anchor=False)

    if is_anchor:
        state._anchor_slot = slot
    state._last_selected = thumbnail
    return ScreeningDecision(
        selected=True, reason="changed" if changed else "anchor", is_anchor=is_anchor
    )


def _has_changed(
    thumbnail: NDArray[np.uint8], previous: NDArray[np.uint8], settings: ScreeningSettings
) -> bool:
    difference = cv2.absdiff(thumbnail, previous)
    if difference.mean() >= settings.whole_change_min:
        return True
    tile_size = settings.thumbnail_size // 4
    regions = difference.reshape(4, tile_size, 4, tile_size).mean(axis=(1, 3))
    return bool(regions.max() >= settings.regional_change_min)
