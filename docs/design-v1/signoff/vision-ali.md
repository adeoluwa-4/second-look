# C1 sign-off: Vision (Ali)

**Signed:** ☐ all decisions marked below · Date: ______

### D-V1 Vision contracts (MASTER_SPEC §7.3, §7.4)
- **Current architecture:** Proposed. `analyze_frame(image, frame_id, session_id, captured_at, refs_version) -> FrameAnalysis`. `FrameAnalysis` has `status` (`completed` / `failed`), `room_match_score`, `refs_version`, `model`, `sightings[]`, `error`. Each `VisionSighting` has `item`, `detail`, `room`, `location`, optional `bbox`. `screen(...) -> ScreeningDecision`; `embed_images(...) -> 384-float vectors`.
- **Recommendation:** Approve as written.
- **Why:** Gives Text and Integration a fixed shape to build mocks against now. A failed analysis is distinct from "nothing seen", so a crash never looks like an empty room.
- ☐ Approve ☐ Change · **Notes:**

### D-V2 Model calls stay internal (ADR-0003)
- **Current architecture:** `COMPUTER_VISION.md` sketched public routes for identify / describe / save. The spec has the phone send each frame once to `POST /vision/frames`; the backend calls your functions internally and is the only database writer.
- **Recommendation:** Approve, and mark the old route table in `COMPUTER_VISION.md` as superseded (task M0-VIS-01).
- **Why:** One place enforces the cap, validation and merge rule. Nobody with the URL can write fake sightings or spend GPU credits. You can swap models without app changes.
- ☐ Approve ☐ Change · **Notes:**

### D-V3 Write and merge rules (MASTER_SPEC §7.6)
- **Current architecture:** Taken from your feedback (A1, A2, X2, X4). Each frame ID is claimed atomically. All of a frame's sightings save in one transaction. Two sightings in one frame never update the same row. Merging requires same session, matching details, same room and spot, and continuity within ~60 s. A worker crash marks the frame `failed`.
- **Recommendation:** Approve as written.
- **Why:** These are your modifications, written into the contract. Approving confirms they were captured correctly.
- ☐ Approve ☐ Change · **Notes:**

### D-V4 `room_match_score` and `bbox` format (O4) — needed before C2
- **Current architecture:** Open. Draft: `room_match_score` is one similarity number per frame (not a probability); `bbox` is `[x1,y1,x2,y2]`.
- **Recommendation:** Keep the score at frame level. Use `bbox` normalized 0–1.
- **Why:** Rooms are matched per frame, not per item. Normalized boxes survive any resize or phone resolution with no conversion.
- ☐ Approve ☐ Change · **Notes:**

### D-V5 Tuning values (O5)
- **Current architecture:** Open; no values yet. Covers screening thresholds, reference photos per room, refresh limits, queue size and how long a frame may wait.
- **Recommendation:** Defer the numbers to your proof test (M2-VIS-06), but approve that they live in config (`shared/…/config.py`) with these starting values: 5 reference photos per room, queue size 10, frames expire after 60 s.
- **Why:** Lets Integration build the queue now with placeholders, and you tune them later without a contract change.
- ☐ Approve ☐ Change · **Notes:**

### D-V6 Low-cap priority and the cap-test rule (O6)
- **Current architecture:** Open. Cap starts at 10 Qwen calls/min; the test tries 10 / 5 / 3 and picks the lowest cap with recall "within ~5%" of 10/min.
- **Recommendation:** Below 6/min, 10-second anchor frames go first and changed-view frames use what's left. "Within ~5%" means within 5 percentage points of recall.
- **Why:** Anchors guarantee steady coverage of every room. Percentage points is unambiguous; "5% relative" shrinks as recall drops.
- ☐ Approve ☐ Change · **Notes:**

### D-V7 Backup model clause (ADR-0002, O8)
- **Current architecture:** Proposed. Qwen2.5-VL-7B-AWQ only if the Qwen3-VL setup fails.
- **Recommendation:** Approve the clause with three conditions: the switch needs your approval, the backup must pass the same proof test, and it uses the same contract.
- **Why:** Qwen3-VL needs a newer vLLM than the one we've proven. This keeps the demo alive if the upgrade fails, without you losing control of model choice.
- ☐ Approve ☐ Change · **Notes:**
