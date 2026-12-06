"""Proof-test scorer (M2-VIS-05, #59). Images stay local; only labels and this scorer are committed.

Labels file (JSON)::

    {"images": [{"file": "kitchen_04.jpg", "room": "kitchen",
                 "items": [{"item": "keys", "surface": "counter", "detail": "blue tag"}]}]}

``surface`` is a word or phrase the spoken ``location`` must contain (case-insensitive) for the
sighting to count as placed correctly. ``detail`` is optional and informational. An image with
``"items": []`` is target-free: anything reported there is invented.

Run a provider over a folder of images (any ``analyze_frame``-shaped function)::

    python tests/vision/proof/score.py labels.json --images DIR \
        --provider secondlook_vision.mock:analyze_frame

or score results already collected (``[{"file": ..., "seconds": 1.2, "raw": <FrameAnalysis JSON>}]``)::

    python tests/vision/proof/score.py labels.json --results results.json

Metrics: recall (labeled items found), invented items (reported but not labeled, total and per
frame), surface accuracy (of found items), seconds per frame, JSON validity (raw output parses
as a ``FrameAnalysis``; a ``failed`` analysis is valid but counts as no output for recall).
"""

import argparse
import importlib
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError
from secondlook_shared.contracts import FrameAnalysis


@dataclass
class Score:
    frames: int = 0
    labeled_items: int = 0
    found: int = 0
    invented: int = 0
    surface_correct: int = 0
    valid_json: int = 0
    failed_frames: int = 0
    seconds_total: float = 0.0
    misses: list[str] = field(default_factory=list)
    invented_items: list[str] = field(default_factory=list)
    wrong_surface: list[str] = field(default_factory=list)
    invalid_files: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float | None:
        return self.found / self.labeled_items if self.labeled_items else None

    @property
    def surface_accuracy(self) -> float | None:
        return self.surface_correct / self.found if self.found else None

    @property
    def invented_per_frame(self) -> float | None:
        return self.invented / self.frames if self.frames else None

    @property
    def seconds_per_frame(self) -> float | None:
        return self.seconds_total / self.frames if self.frames else None

    @property
    def json_validity(self) -> float | None:
        return self.valid_json / self.frames if self.frames else None

    def summary(self) -> dict:
        d = asdict(self)
        d.update(
            recall=self.recall,
            surface_accuracy=self.surface_accuracy,
            invented_per_frame=self.invented_per_frame,
            seconds_per_frame=self.seconds_per_frame,
            json_validity=self.json_validity,
        )
        return d


def load_labels(path: Path) -> list[dict]:
    images = json.loads(path.read_text())["images"]
    seen: set[str] = set()
    for img in images:
        if img["file"] in seen:
            raise ValueError(f"duplicate label for {img['file']}")
        seen.add(img["file"])
        for it in img["items"]:
            if not it.get("item") or not it.get("surface"):
                raise ValueError(f"{img['file']}: every labeled item needs item and surface")
    return images


def parse_raw(raw: object) -> FrameAnalysis | None:
    """A FrameAnalysis, or None when the output is not valid JSON for the contract."""
    try:
        if isinstance(raw, str | bytes):
            return FrameAnalysis.model_validate_json(raw)
        return FrameAnalysis.model_validate(raw)
    except (ValidationError, ValueError, TypeError):
        return None


def score(labels: list[dict], results: dict[str, dict]) -> Score:
    """``results`` maps file → ``{"seconds": float, "raw": FrameAnalysis JSON or text}``."""
    s = Score()
    for img in labels:
        name = img["file"]
        s.frames += 1
        s.labeled_items += len(img["items"])
        res = results.get(name)
        if res is None:
            s.invalid_files.append(f"{name} (no result)")
            s.misses += [f"{name}: {it['item']}" for it in img["items"]]
            continue
        s.seconds_total += float(res.get("seconds") or 0.0)
        analysis = parse_raw(res.get("raw"))
        if analysis is None:
            s.invalid_files.append(name)
            s.misses += [f"{name}: {it['item']}" for it in img["items"]]
            continue
        s.valid_json += 1
        if analysis.status == "failed":
            s.failed_frames += 1
        pool = list(analysis.sightings)
        for it in img["items"]:
            hit = next((x for x in pool if x.item == it["item"].lower()), None)
            # Prefer a sighting of the right item on the right surface when there are several.
            right = next(
                (
                    x
                    for x in pool
                    if x.item == it["item"].lower() and it["surface"].lower() in x.location.lower()
                ),
                None,
            )
            hit = right or hit
            if hit is None:
                s.misses.append(f"{name}: {it['item']}")
                continue
            pool.remove(hit)
            s.found += 1
            if right is not None:
                s.surface_correct += 1
            else:
                s.wrong_surface.append(f"{name}: {it['item']} said {hit.location!r}")
        s.invented += len(pool)
        s.invented_items += [f"{name}: {x.item}" for x in pool]
    return s


def run_provider(labels: list[dict], images: Path, analyze) -> dict[str, dict]:
    """Call ``analyze(image, frame_id, session_id, captured_at, refs_version)`` per image."""
    out: dict[str, dict] = {}
    for img in labels:
        path = images / img["file"]
        if not path.is_file():
            continue
        start = time.perf_counter()
        try:
            raw = analyze(path.read_bytes(), uuid4(), uuid4(), datetime.now(UTC), 0).model_dump(
                mode="json"
            )
        except Exception as exc:  # noqa: BLE001 -- a provider crash is a scored invalid frame
            raw = f"provider error: {type(exc).__name__}"
        out[img["file"]] = {"seconds": time.perf_counter() - start, "raw": raw}
    return out


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.0%}"


def report(s: Score) -> str:
    lines = [
        f"frames                 {s.frames}",
        f"recall                 {_pct(s.recall)}  ({s.found}/{s.labeled_items})",
        f"invented items         {s.invented}  ({s.invented_per_frame or 0:.2f} per frame)",
        f"surface accuracy       {_pct(s.surface_accuracy)}  ({s.surface_correct}/{s.found})",
        f"seconds per frame      {s.seconds_per_frame or 0:.2f}",
        f"JSON validity          {_pct(s.json_validity)}  ({s.valid_json}/{s.frames})",
        f"failed analyses        {s.failed_frames}",
    ]
    for title, rows in (
        ("missed", s.misses),
        ("invented", s.invented_items),
        ("wrong surface", s.wrong_surface),
        ("invalid", s.invalid_files),
    ):
        if rows:
            lines += [f"{title}:"] + [f"  {r}" for r in rows]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("labels", type=Path)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--results", type=Path, help="collected results JSON")
    src.add_argument("--images", type=Path, help="local image folder; needs --provider")
    p.add_argument("--provider", help="module:function, e.g. secondlook_vision.mock:analyze_frame")
    p.add_argument("--json", action="store_true", help="print the summary as JSON")
    a = p.parse_args(argv)
    labels = load_labels(a.labels)
    if a.results:
        rows = json.loads(a.results.read_text())
        results = {r["file"]: r for r in rows}
    else:
        if not a.provider:
            p.error("--images needs --provider")
        mod, _, fn = a.provider.partition(":")
        results = run_provider(labels, a.images, getattr(importlib.import_module(mod), fn))
    s = score(labels, results)
    print(json.dumps(s.summary(), indent=2) if a.json else report(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
