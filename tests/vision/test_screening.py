import os
from datetime import UTC, datetime, timedelta

import pytest
from secondlook_shared.contracts import ScreeningDecision

# CI installs the vision extra, so there a missing OpenCV must fail, not skip.
if os.environ.get("CI") != "true":
    pytest.importorskip("cv2")

import cv2
import numpy as np
from numpy.typing import NDArray
from secondlook_vision.screening import ScreeningSettings, ScreeningState, screen

START = datetime(2026, 12, 5, tzinfo=UTC)


def encode(image: NDArray[np.uint8]) -> bytes:
    encoded, data = cv2.imencode(".jpg", image)
    assert encoded
    return data.tobytes()


@pytest.fixture
def scene() -> NDArray[np.uint8]:
    row, column = np.indices((96, 96))
    return np.where(((row // 4) + (column // 4)) % 2, 100, 30).astype(np.uint8)


def at(seconds: int) -> datetime:
    return START + timedelta(seconds=seconds)


def test_regional_change_selects_extra_without_resetting_anchor(scene):
    state = ScreeningState()
    base = encode(scene)
    regional = scene.copy()
    regional[:24, :24] += 80
    changed = encode(regional)

    assert screen(base, at(0), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )
    assert screen(changed, at(6), state) == ScreeningDecision(
        selected=True, reason="changed", is_anchor=False
    )
    assert screen(changed, at(9), state) == ScreeningDecision(
        selected=False, reason="duplicate", is_anchor=False
    )
    assert screen(changed, at(10), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )
    assert screen(changed, at(20), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )


def test_whole_frame_change_and_near_duplicate(scene):
    settings = ScreeningSettings(whole_change_min=12, regional_change_min=80)
    state = ScreeningState(settings)
    assert screen(encode(scene), at(0), state).selected
    assert screen(encode(scene + 2), at(1), state).reason == "duplicate"
    assert screen(encode(scene + 20), at(2), state) == ScreeningDecision(
        selected=True, reason="changed", is_anchor=False
    )


def test_blurry_anchor_leaves_slot_open_without_moving_schedule(scene):
    state = ScreeningState()
    clear = encode(scene)
    blurred = encode(cv2.GaussianBlur(scene, (15, 15), 4))

    assert screen(clear, at(0), state).selected
    assert screen(blurred, at(5), state) == ScreeningDecision(
        selected=False, reason="blurry", is_anchor=False
    )
    assert screen(blurred, at(10), state) == ScreeningDecision(
        selected=False, reason="blurry", is_anchor=True
    )
    assert screen(clear, at(12), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )
    assert screen(clear, at(20), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )


def test_capture_gap_and_configurable_interval(scene):
    state = ScreeningState(ScreeningSettings(anchor_interval=timedelta(seconds=5)))
    image = encode(scene)

    assert screen(image, at(0), state).is_anchor
    assert screen(image, at(16), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )
    assert screen(image, at(17), state) == ScreeningDecision(
        selected=False, reason="duplicate", is_anchor=False
    )
    assert screen(image, at(20), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )


def test_invalid_input_does_not_consume_slot(scene):
    state = ScreeningState()
    image = encode(scene)

    assert screen(image, at(0), state).is_anchor
    with pytest.raises(ValueError, match="decodable"):
        screen(b"invalid image", at(10), state)
    with pytest.raises(ValueError, match="capture order"):
        screen(image, at(-1), state)
    with pytest.raises(ValueError, match="time zone"):
        screen(image, at(10).replace(tzinfo=None), state)
    assert screen(image, at(10), state) == ScreeningDecision(
        selected=True, reason="anchor", is_anchor=True
    )


def test_changed_anchor_keeps_changed_view_priority(scene):
    state = ScreeningState()
    base = encode(scene)
    changed = encode(scene + 35)

    assert screen(base, at(0), state).reason == "anchor"
    decision = screen(changed, at(10), state)
    assert decision == ScreeningDecision(selected=True, reason="changed", is_anchor=True)
    assert screen(changed, at(11), state).reason == "duplicate"
    assert screen(changed, at(20), state).reason == "anchor"
