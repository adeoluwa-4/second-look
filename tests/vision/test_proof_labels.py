"""Offline checks on the proof-test labels (M2-VIS-05, #59). The images stay outside Git."""

import json
from pathlib import Path

import pytest

LABELS = Path(__file__).parent / "proof" / "labels.json"
DEMO_ITEMS = {"keys", "wallet", "glasses", "remote", "mug", "phone"}  # MASTER_SPEC §13.1


@pytest.fixture(scope="module")
def images():
    return json.loads(LABELS.read_text(encoding="utf-8"))["images"]


def test_twenty_unique_images(images):
    files = [image["file"] for image in images]
    assert len(files) == 20
    assert len(set(files)) == 20


def test_seventeen_labeled_items_and_five_target_free_images(images):
    assert sum(len(image["items"]) for image in images) == 17
    assert sum(not image["items"] for image in images) == 5


def test_every_item_is_a_demo_item_with_a_surface(images):
    for image in images:
        for item in image["items"]:
            assert item["item"] in DEMO_ITEMS, image["file"]
            assert isinstance(item["surface"], str), image["file"]
            assert item["surface"].strip(), image["file"]
