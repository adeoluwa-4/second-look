# ADR-0002: Vision pipeline — Option B with Qwen3-VL-4B and DINOv2-S

| Field | Value |
|---|---|
| Decision ID | ADR-0002 |
| Date | 2026-12-05 |
| Status | Accepted, including the contingency clause (C1) |
| Affected components | Vision · Integration |
| Approvers | Vision (owner); Integration |

## Context
Users ask about arbitrary household items (keys, glasses, wallets) and expect a location phrase. Standard COCO detectors lack keys, glasses and wallets; ByteTrack adds little at ~1 fps.

## Options considered
| Option | Pros | Cons |
|---|---|---|
| A: YOLO + ByteTrack first, VLM optional | Per-frame recall of brief glimpses; independent cross-check | Fixed labels; more components; location text still needs a VLM |
| B: screening + DINOv2 room match + VLM on selected frames | Open-set items and location in one call; two models | Brief glimpses can be missed; single model, no cross-check |

## Decision
Option B. 1 fps candidates, server-side OpenCV screening, fixed 10 s anchor plus clear changed views, bounded queue starting at 10 Qwen calls/min. Qwen3-VL-4B-Instruct (requires vLLM ≥ 0.11) with schema-forced JSON; DINOv2 ViT-S/14 for rooms. YOLOE deferred to v2.
**Priority under load (C1):** the 10 s anchor stays fixed; when the cap is tight, a clear new view beats a duplicate anchor.
**Contingency (Accepted at C1):** Qwen2.5-VL-7B-AWQ on the same host only if the Qwen3-VL runtime fails, with Vision's approval and a same-contract proof test.

## Consequences
Runtime must be re-pinned. Proof test and cap test (10/5/3) required. Known limitation: skipped glimpses are unrecoverable.
