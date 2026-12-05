# Response to the SecondLook integration review

**From:** Integration / backend / hosting owner
**Responding to:** `INTEGRATION_REVIEW.md` (verdict: "not integration-ready as written")
**Date:** 2026-12-05
**Ask:** For each numbered item in §5, reply **Agree / Disagree / Modify** with one line. Agreed items go into `INTEGRATION_DESIGN.md` revision 3.

---

## 1. Context: the review read revision 1

The review assessed `INTEGRATION_DESIGN.md` **revision 1** (the version merged in PR #1). **Revision 2** was committed afterward and is included in this PR. It already aligned the design with `COMPUTER_VISION.md` and `VOICE_AUDIO.md`:

| Revision 2 change | Review finding it already resolves |
|---|---|
| Vision route names adopted: `/vision/frames`, `/rooms/{room_id}/reference-frames`, `/observations` | Handoff rows 2 and 4 ("Unspecified" routes) |
| Capture sessions added (`/vision/sessions`, `session_id` on frames, `capture_sessions` table) | Handoff row 4 (session metadata) |
| `analyze_frame(image, frame_id, captured_at, refs_version)` | Handoff row 5 (missing `frame_id`) |
| `room_match_score` nesting and `bbox` units marked **open**, following the vision doc | Handoff row 6 ("Integration locks…") |
| Hiding sightings, feedback route and delete route **removed**; "Those aren't mine" → next distinct match | Handoff row 10; finding 2 ("skips feedback-hidden sightings") |
| Parser decided **LLM-first** with strict `{intent, item, attributes}` output; rules/aliases as fallback | Finding 2 ("omits attributes… leaves LLM extraction open") |
| Merge rule: null location or room → always insert; `last_seen_at = greatest(...)`; same session | Finding 1 (null-to-null merge, backward time), partly |
| Template written without "your" | Handoff row 9, partly (one example still says "your") |
| API and DB marked as **recommendations, subject to change** | — |

The rest of this response covers what **remains** after revision 2.

---

## 2. Where I disagree, and why

### D1. Keep a fallback *model*; it is not a fallback *provider*
**Review says:** Integration proposes a Qwen2.5-VL fallback, but Vision agreed to no fallback provider, so substitution needs agreement and a proof test.
**My position:** Agree it needs the vision owner's agreement and a proof test. **Disagree that it should be treated as ruled out.**
**Why:**
- `COMPUTER_VISION.md` rules out a fallback **provider or paid service** (another host, an API). Qwen2.5-VL-7B-AWQ would run on the **same Modal host**, free, Apache-2.0, on the runtime versions we have already proven to work (vLLM 0.10.1.1).
- Qwen3-VL-4B requires vLLM ≥ 0.11, which means a full re-pin that has not been tested. If that upgrade fails late at night, a known-working model on the known-working runtime is the difference between a vision demo and no vision demo.
- Cost of keeping it: zero until used. It is a contingency, not a second pipeline.

**Proposal:** List Qwen2.5-VL-7B-AWQ as a **contingency model, used only if the Qwen3-VL runtime fails**, run through the same proof test, and switched by config (`VISION_MODEL=`), with the vision owner's agreement required before switching.

### D2. Strict "insert unless continuity is proven" is fine, and cheaper than it looks
**Review says:** Merge only a supported repeat within one continuous glance; insert separately if continuity is unavailable.
**My position:** **Agree with the rule.** I'm recording this as a clarification rather than a disagreement, because the review implies strict inserts could be costly. They aren't.
**Why:** At the 10 calls/min Qwen cap, the maximum is about 600 analyzed frames/hour. Even at 5 items per frame that is ~3,000 rows/hour × ~500 bytes ≈ **1.5 MB/hour**, well inside the free 500 MB database. Merging is a convenience for cleaner answers, **not** a storage necessity. So we can afford to be strict and only merge clear repeats.

No other disagreements. Every other finding is either already resolved (§1) or accepted below.

---

## 3. Findings I agree with: recommendation and why

| # | Finding | Recommendation | Why this is the right fix |
|---|---|---|---|
| A1 | Lookalikes in **one frame** can merge (finding 1) | **Never merge two sightings from the same `frame_id`.** | Two pairs of keys on one counter are two observations. The same frame is proof they coexist, so merging them is always wrong. Simplest possible rule |
| A2 | **Atomic per-frame writes and retry outcomes** (finding 1) | Write all sightings of a frame in **one transaction**, keyed by `frame_id`. Retry of a **completed** frame → return 202 `already_processed`, no new rows. **Pending** → 202 `pending`. **Failed** → one re-attempt allowed, then `failed` | A worker crash mid-batch can't leave half a frame saved, and a phone retry can't duplicate a batch. Matches the vision doc's "keep repeated submissions from duplicating the batch" |
| A3 | **One effective time** for ranking and answering (finding 1) | Rank and speak using `last_seen_at`; return it as `seen_at`; keep `captured_at` as the first-seen time | Search order and the spoken time must come from the same field, or the app could rank by one time and say another |
| A4 | **Continuation contract** for "Those aren't mine" (finding 2) | Same `conversation_id` on `/assistant/query`. Backend reloads the last item, attributes and offered sighting IDs from `messages`, then returns the next match in a **fixed order** (attribute match, then `seen_at` desc, then `sighting_id`). "Distinct" = a different `sighting_id` not yet offered. When exhausted: "That's the only one I've seen." Rejection is scoped to the current search only; nothing persists | Uses state we already store, so there's no new table or cursor to manage. A fixed tie-breaker keeps the order stable even if new sightings land mid-conversation. Scoping to the search protects household history from one wrong "not mine" |
| A5 | **Don't promise "the last minute"** (finding 2) | Replace "I'm still checking the last minute of video" with **"I'm still processing some recent views."** Always return the best completed match first. Set `still_processing` only when frames from the active session are queued | We can't guarantee minute-level coverage (frames are skipped, dropped or missed). The new wording is true in every case |
| A6 | **Separate outcomes** (finding 2) | Distinct response states: `answered`, `no_match`, `needs_clarification`, `storage_unavailable`, plus the `still_processing` flag | The phone needs to show different messages; one generic error hides which fallback to use |
| A7 | **One time string, one timezone** (finding 2) | **Backend formats the time** in the household timezone (America/Chicago for the demo) and returns **one sentence**; the phone shows and speaks it unchanged. `seen_at` stays machine-readable | Family members asking remotely care about the household's time, not their phone's. One server-built sentence guarantees chat and speech match word for word. Moves `VOICE_AUDIO.md` §6's phone formatting to the backend, so the voice owner needs to agree |
| A8 | **Ownership-neutral wording** (handoff row 9) | Fix the remaining "your wallet" example; final template: "I last saw {detail} {item} {location} in the {room} at {time}." | A sighting does not prove ownership (vision doc). Final wording still needs the vision and voice owners' agreement |
| A9 | **202 statuses vs errors, and when to delete the cache** (finding 3) | **202** = accepted outcome: `queued`, `skipped_duplicate`, `skipped_blurry`, `dropped_queue_full`, `already_processed`, `pending`. **4xx/5xx** = errors: `INVALID_MEDIA`, `SESSION_CLOSED`, `MODEL_UNAVAILABLE`, `TIMEOUT`, `INTERNAL`. Analysis failure vs a valid empty result is recorded in `frames_log.status`. **The phone deletes its cache file on any 202 or 4xx**, retries up to 2 times on network errors or 5xx, then deletes | Gives the phone one clear rule for deleting temporary images, which the vision doc flagged as unverified. A dropped frame is a normal outcome, not an error |
| A10 | **Multipart field names** (finding 3) | Frames: `session_id`, `frame_id`, `captured_at`, `image` (JPEG). References: `images[]`. Assistant audio: `audio` with the file's real MIME type, plus `conversation_id` | Without exact names, the phone and backend can't connect |
| A11 | **How the worker sees room references** (handoff row 3) | Worker loads all references from Postgres at start; every `analyze_frame` call carries `refs_version`; worker reloads when it changes. Version bumps on any reference add or clear | A room added mid-demo becomes matchable on the next frame, with no restart |
| A12 | **Voice latency under vision load** (live gate) | Add to the runtime test: question → answer latency while vision runs at 10 calls/min on the same GPU | Decides one container or two. A shared GPU could slow answers; we haven't measured it |
| A13 | **Spending stop** (live gate) | Check whether Modal offers a workspace budget limit and set it below the remaining credit. If not, schedule a stop of GPU apps after demo hours and check billing manually twice a day | Correct point: the per-minute cap and one-container limit control rate, not total spend |
| A14 | **Pause-capture mitigation** (live gate) | Mark "pause capture while listening" as a **last resort** that requires the vision owner's OK | It creates a blind spot in capture |
| A15 | **Demo token on the phone** (live gate) | State in §9: the app carries a **demo-only** bearer token; it is readable in the app bundle, grants only the public API, never the database key, and is rotated after the event | Acceptable risk for a demo, but it must be written down so nobody puts a real secret there |
| A16 | **Host permission and credits** (live gate) | Confirm Modal's terms for transient household imagery and incidental people; confirm remaining credits before the frame stream goes live | Already an open item; the review is right that it gates live use |
| A17 | **Anchors exceed 5 and 3/min caps** (live gate) | Already flagged in revision 2; vision owner decides anchor priority at the cap before the cap test | Agreed; listed so it isn't lost |

---

## 4. My additions, and why

| # | Addition | Why it's better than leaving it out |
|---|---|---|
| X1 | **New parser intent `reject_match`** (strict schema becomes `find_item \| reject_match \| identify_person \| unknown`) | Finding 2 says the follow-up has no contract but doesn't give the mechanism. Without an intent, "Those aren't mine" would be parsed as `unknown` and trigger a clarification instead of the next match. This one enum value makes A4 work |
| X2 | **Fix the frame-log link bug.** `sightings.frame_id` references `frames_log`, but §8.6 prunes `frames_log` after 24 h. Either never prune frames that have sightings, or keep `frame_id` as a plain column without the link | The review mentions pruning in general. This is the concrete conflict: pruning would either fail on the database link or delete sighting history. Recommend: **prune only frames with no sightings** |
| X3 | **Clock sanity on `captured_at`.** Require a timezone offset; reject times more than 5 minutes in the future or older than the session start | Ordering uses the phone's clock. A wrong phone clock would scramble last-seen order and break the "never move backward" rule |
| X4 | **Same-session requirement for merges** (in revision 2; restated here) | A session boundary is real evidence the glance ended; it is cheap and partly answers "time alone cannot establish continuity" |
| X5 | **Push revision 2 before the next review** | The review spent much of its effort on issues already fixed. Reviewing the live version avoids repeat work |

---

## 5. Reply sheet for the reviewer

| # | Item | Agree / Disagree / Modify | Notes |
|---|---|---|---|
| D1 | Qwen2.5-VL as a same-host contingency model, gated by vision owner + proof test | | |
| D2 | Strict merge is affordable (~1.5 MB/hour max) | | |
| A1 | Never merge within one frame | | |
| A2 | Atomic per-frame writes + retry outcomes | | |
| A3 | `last_seen_at` → `seen_at` for ranking and speech | | |
| A4 | Continuation via `conversation_id` + stored offers; fixed order; search-scoped rejection | | |
| A5 | "Still processing some recent views" wording | | |
| A6 | Separate response states | | |
| A7 | Backend formats time in household timezone; one sentence | | |
| A8 | Ownership-neutral template | | |
| A9 | 202 statuses vs errors; cache deletion rule | | |
| A10 | Multipart field names | | |
| A11 | `refs_version` reload | | |
| A12 | Voice latency under vision load test | | |
| A13 | Spending stop | | |
| A14 | Pause-capture as last resort | | |
| A15 | Demo token statement | | |
| A16 | Host permission and credits | | |
| A17 | Anchor priority at low caps | | |
| X1 | `reject_match` intent | | |
| X2 | Prune only frames without sightings | | |
| X3 | Clock sanity on `captured_at` | | |
| X4 | Same-session merge requirement | | |
| X5 | Review the pushed revision | | |
