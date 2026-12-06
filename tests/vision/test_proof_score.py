import importlib.util
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from secondlook_vision.mock import analyze_frame

# Load the scorer by file path: tests/vision/proof is not a package and `score` is a common name.
_PATH = Path(__file__).parent / "proof" / "score.py"
_spec = importlib.util.spec_from_file_location("proof_score", _PATH)
proof = importlib.util.module_from_spec(_spec)
sys.modules["proof_score"] = proof
_spec.loader.exec_module(proof)


def _raw(sightings, status="completed", error="boom"):
    return {
        "frame_id": str(uuid4()),
        "session_id": str(uuid4()),
        "captured_at": "2026-12-05T14:10:06-06:00",
        "status": status,
        "room_match_score": 0.9,
        "refs_version": 1,
        "model": "t",
        "sightings": sightings,
        "error": error if status == "failed" else None,
    }


def _s(item, location):
    return {"item": item, "room_id": str(uuid4()), "location": location}


LABELS = [
    {"file": "a.jpg", "items": [{"item": "keys", "surface": "counter"}]},
    {"file": "b.jpg", "items": []},
]


def test_perfect_run():
    s = proof.score(
        LABELS,
        {
            "a.jpg": {"seconds": 1.0, "raw": _raw([_s("keys", "on the counter by the sink")])},
            "b.jpg": {"seconds": 3.0, "raw": _raw([])},
        },
    )
    assert (s.recall, s.surface_accuracy, s.invented, s.json_validity) == (1.0, 1.0, 0, 1.0)
    assert s.seconds_per_frame == 2.0


def test_miss_invented_and_wrong_surface():
    s = proof.score(
        LABELS,
        {
            "a.jpg": {"raw": _raw([_s("keys", "on the nightstand")])},
            "b.jpg": {"raw": _raw([_s("wallet", "on the shelf")])},
        },
    )
    assert s.recall == 1.0 and s.surface_accuracy == 0.0
    assert s.invented == 1 and s.invented_items == ["b.jpg: wallet"]
    assert len(s.wrong_surface) == 1


def test_missing_item_counts_as_miss():
    s = proof.score(LABELS, {"a.jpg": {"raw": _raw([])}, "b.jpg": {"raw": _raw([])}})
    assert s.recall == 0.0 and s.surface_accuracy is None and s.misses == ["a.jpg: keys"]


def test_prefers_the_right_surface_among_lookalikes():
    labels = [
        {
            "file": "r.jpg",
            "items": [
                {"item": "remote", "surface": "coffee table"},
                {"item": "remote", "surface": "side table"},
            ],
        }
    ]
    raw = _raw([_s("remote", "on the side table"), _s("remote", "on the coffee table")])
    s = proof.score(labels, {"r.jpg": {"raw": raw}})
    assert (s.found, s.surface_correct, s.invented) == (2, 2, 0)


def test_invalid_json_and_missing_result_are_scored_not_raised():
    s = proof.score(LABELS, {"a.jpg": {"raw": "not json"}})
    assert s.json_validity == 0.0 and s.recall == 0.0
    assert s.invalid_files == ["a.jpg", "b.jpg (no result)"]


def test_failed_analysis_is_valid_but_finds_nothing():
    s = proof.score(LABELS, {"a.jpg": {"raw": _raw([], "failed")}, "b.jpg": {"raw": _raw([])}})
    assert s.failed_frames == 1 and s.json_validity == 1.0 and s.recall == 0.0


def test_label_validation(tmp_path):
    bad = tmp_path / "l.json"
    bad.write_text(json.dumps({"images": [{"file": "x", "items": [{"item": "keys"}]}]}))
    with pytest.raises(ValueError, match="surface"):
        proof.load_labels(bad)
    dup = tmp_path / "d.json"
    dup.write_text(json.dumps({"images": [{"file": "x", "items": []}] * 2}))
    with pytest.raises(ValueError, match="duplicate"):
        proof.load_labels(dup)


def test_example_labels_load():
    labels = proof.load_labels(Path(__file__).parent / "proof" / "labels.example.json")
    assert len(labels) == 3


def test_runs_against_the_vision_mock(tmp_path, capsys):
    (tmp_path / "a.jpg").write_bytes(b"mock:multiple_items")
    (tmp_path / "b.jpg").write_bytes(b"mock:empty")
    labels = tmp_path / "labels.json"
    labels.write_text(
        json.dumps(
            {
                "images": [
                    {"file": "a.jpg", "items": [{"item": "keys", "surface": "counter"}]},
                    {"file": "b.jpg", "items": []},
                ]
            }
        )
    )
    results = proof.run_provider(proof.load_labels(labels), tmp_path, analyze_frame)
    s = proof.score(proof.load_labels(labels), results)
    # The fixture also reports a wallet that isn't labeled: one invented item.
    assert (s.recall, s.surface_accuracy, s.invented, s.json_validity) == (1.0, 1.0, 1, 1.0)
    assert (
        proof.main(
            [
                str(labels),
                "--images",
                str(tmp_path),
                "--provider",
                "secondlook_vision.mock:analyze_frame",
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["invented"] == 1


def test_lookalikes_are_not_matched_greedily_by_label_order():
    # Vision's repro on #112: the side-table remote must go to the "side table" label, not the
    # first label in the list, which has no right-surface sighting at all.
    labels = [
        {
            "file": "r.jpg",
            "items": [
                {"item": "remote", "surface": "coffee table"},
                {"item": "remote", "surface": "side table"},
            ],
        }
    ]
    raw = _raw([_s("remote", "on the side table"), _s("remote", "on the floor")])
    s = proof.score(labels, {"r.jpg": {"raw": raw}})
    assert (s.found, s.surface_correct, s.invented) == (2, 1, 0)
    assert s.wrong_surface == ["r.jpg: remote said 'on the floor'"]


def test_overlapping_surface_words_still_match_one_to_one():
    labels = [
        {
            "file": "t.jpg",
            "items": [
                {"item": "remote", "surface": "table"},
                {"item": "remote", "surface": "side table"},
            ],
        }
    ]
    raw = _raw([_s("remote", "on the side table"), _s("remote", "on the coffee table")])
    s = proof.score(labels, {"t.jpg": {"raw": raw}})
    assert (s.found, s.surface_correct, s.invented) == (2, 2, 0)


def test_invalid_model_output_counts_as_invalid_json_not_as_a_failed_analysis():
    bad = _raw([], "failed", error=proof.INVALID_MODEL_OUTPUT)
    s = proof.score(LABELS, {"a.jpg": {"raw": bad}, "b.jpg": {"raw": _raw([])}})
    assert (s.valid_json, s.failed_frames, s.invalid_files) == (1, 0, ["a.jpg"])
    assert s.json_validity == 0.5 and s.misses == ["a.jpg: keys"]


def test_request_failure_is_a_failed_analysis_with_valid_json():
    down = _raw([], "failed", error="vision model request failed")
    s = proof.score(LABELS, {"a.jpg": {"raw": down}, "b.jpg": {"raw": _raw([])}})
    assert (s.valid_json, s.failed_frames, s.invalid_files) == (2, 1, [])


def test_seconds_per_frame_counts_only_frames_with_a_result():
    one = {"seconds": 4.0, "raw": _raw([_s("keys", "on the counter")])}
    s = proof.score(LABELS, {"a.jpg": one})  # b.jpg has no result and adds nothing
    assert s.seconds_per_frame == 4.0


def test_missing_items_key_is_a_friendly_error(tmp_path):
    bad = tmp_path / "l.json"
    bad.write_text(json.dumps({"images": [{"file": "x.jpg"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="missing items"):
        proof.load_labels(bad)


def test_labels_with_non_ascii_text_load(tmp_path):
    f = tmp_path / "l.json"
    f.write_text(
        json.dumps({"images": [{"file": "café.jpg", "items": []}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert proof.load_labels(f)[0]["file"] == "café.jpg"
