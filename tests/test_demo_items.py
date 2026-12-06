"""Check the offline copies of the demo vocabulary against MASTER_SPEC §13.1."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from secondlook_text.rules import ALIASES, DESCRIPTIONS
from secondlook_vision.normalize import ITEM_ALIASES

ROOT = Path(__file__).resolve().parents[1]
TEXT_FIXTURES = ROOT / "shared/secondlook_shared/fixtures/text"


@pytest.fixture(scope="module")
def demo_vocabulary():
    spec = (ROOT / "docs/design-v1/MASTER_SPEC.md").read_text(encoding="utf-8")
    section = re.search(r"^### 13\.1 [^\n]+\n(.*?)(?=^#{1,3} |\Z)", spec, re.MULTILINE | re.DOTALL)
    assert section is not None, "MASTER_SPEC §13.1 is missing"
    text = section[1]
    known = re.search(r"`known_items\s*=\s*(\[[^\]]*\])`", text)
    assert known is not None, "MASTER_SPEC §13.1 known_items list is missing"
    items = json.loads(known[1])

    rows = [line.split("|")[1:-1] for line in text.splitlines() if line.startswith("|")]
    assert rows[0][0].strip() == "Item (`known_items`)"
    table_items = []
    aliases = {}
    for name, raw_aliases, _role in rows[2:]:
        item = name.split("(", 1)[0].strip()
        table_items.append(item)
        if raw_aliases.strip() != "—":
            for alias in raw_aliases.split(","):
                key = alias.strip().strip("`")
                assert key and key not in aliases, f"Invalid or duplicate alias: {key!r}"
                aliases[key] = item
    assert table_items == items
    return items, aliases


def test_assistant_known_items_match_spec(demo_vocabulary):
    pytest.importorskip("fastapi")
    from secondlook_api.assistant import KNOWN_ITEMS

    items, _ = demo_vocabulary
    assert KNOWN_ITEMS == items


@pytest.mark.parametrize("filename", ["questions.json", "clarification_sequences.json"])
def test_text_fixture_known_items_match_spec(demo_vocabulary, filename):
    items, _ = demo_vocabulary
    fixture = json.loads((TEXT_FIXTURES / filename).read_text(encoding="utf-8"))
    assert fixture["known_items"] == items


def test_rule_aliases_match_spec(demo_vocabulary):
    _, aliases = demo_vocabulary
    assert ALIASES == aliases


def test_description_and_vision_alias_targets_are_known(demo_vocabulary):
    items, _ = demo_vocabulary
    assert {target for _, target in DESCRIPTIONS} <= set(items)
    assert set(ITEM_ALIASES.values()) <= set(items)


def test_proof_labels_cover_every_demo_item(demo_vocabulary):
    items, _ = demo_vocabulary
    labels = json.loads((ROOT / "tests/vision/proof/labels.json").read_text(encoding="utf-8"))
    labeled = {entry["item"] for frame in labels["images"] for entry in frame["items"]}
    assert set(items) <= labeled


def test_seeded_sightings_are_known(demo_vocabulary, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import seed

    items, _ = demo_vocabulary
    plan = seed.build_plan(datetime(2026, 12, 6, tzinfo=UTC))
    assert {sighting.item for sighting in plan.sightings} <= set(items)
