# SecondLook Master Technical Specification

**Status:** v0.2, approved at checkpoint C1 on 2026-12-05 (PR #6) · **Owner:** Integration · **Applies to:** the fresh implementation starting from an empty codebase
**Hard constraint:** Hack K-State coding ends Sun 2026-12-06 08:45 AM; judging 9:00 AM.

This is the authoritative blueprint. It lives in `docs/design-v1/` with the roadmap (`IMPLEMENTATION_ROADMAP.md`), tracker (`TASK_TRACKER.md`), guidelines (`CONTRIBUTION_GUIDELINES.md`) and ADRs (`adr/`) must stay consistent with it.

### C1 outcome (2026-12-05)
All three owners approved this spec at checkpoint C1 (PR #6; decisions in `signoff/`). Items labeled PROPOSED in v0.1 are now AGREED. The changes made at C1:
- **Vision (Ali):** a sighting is saved only with a useful location clue; per-sighting `room_tentative`; first clear sighting saved per glance, repeats skipped, `last_seen_at` updated on each frame that sees the item again (#105); the anchor stays fixed and under load a clear new view beats a duplicate anchor.
- **Text (Ade):** a clarifying follow-up ("Do you mean the keys?") when the item is unclear or only described; native phone speech is the planned primary input, with the demo phone confirmed in M0 (M0-TXT-02). **Revised 2026-12-06 (PR #21, ADR-0004):** the demo uses Expo Go with iPhone keyboard dictation and typing on Ade's iPhone 16 (iOS 26.2); no development build or Whisper.
- **Integration (Chipo):** no single owner for shared files; Modal usage limit $35 and spend limit $5 with notification; parser runs on Qwen3-VL-4B; test schema in the same Supabase project; squash merges and branch protection dropped for now.
- **Defaults set at C1** (stand unless the owner objects in their M0 issue): a glance ends after ~10 s without seeing the item or on a room change; "within ~5%" means 5 percentage points of recall; the wording "probably in the living room" and "Do you mean the keys?"; a short yes/no answers the pending clarification.

### Labels used throughout

| Label | Meaning |
|---|---|
| **[REQUIRED]** | Mandatory requirement. Changing it needs an ADR and all three owners. |
| **[AGREED]** | Decided by the owning workstream or the whole team in the reference docs. |
| **[PROPOSED]** | Not yet approved. After C1 no items carry this label; new proposals use it until their PR is merged. |
| **[EXPERIMENTAL]** | To be tested; adopted only if its test passes. |
| **[OPEN]** | Unresolved; owner and deadline-by-dependency listed in §14. |
| **[DEFERRED]** | Out of v1. |

### Reference implementation

The reference is the `integration_feedback` snapshot: `main` at commit `4f49232` ("Integration planning complete", adds `docs/INTEGRATION_FEEDBACK.md`), merged as `36985ea`. **It contains design documents only: no application code, dependencies, configuration or tests.** What the new codebase implements is tracked in `TASK_TRACKER.md`, not in this spec.

| Reference document | Workstream | Role in this spec |
|---|---|---|
| `docs/COMPUTER_VISION.md` | Vision | Primary source for vision behavior |
| `docs/VOICE_AUDIO.md` | Text (voice/audio) | Primary source for question, speech and answer behavior |
| `docs/INTEGRATION_DESIGN.md` (rev 1 on `main`; rev 2 in PR #2) | Integration | Hosting, API, storage, measured benchmarks |
| `docs/INTEGRATION_REVIEW_RESPONSE.md` (PR #2; not on `main`) | Integration | Proposed resolutions to the integration review |
| `docs/INTEGRATION_FEEDBACK.md` | Vision reviewer | Replies to the response (Agree/Modify per item) |

Where the reference docs conflict, this spec states the resolution and its label. Superseded proposals are listed in §14.3.

---

## 1. Project overview and goals

**SecondLook** helps a person with memory difficulties find belongings. A phone camera (handheld or chest-mounted, standing in for smart glasses) records structured, text-only *sightings* of items while the wearer moves through their home. Later, the wearer or a family member asks by voice or text, "Where are my keys?", and the app answers aloud and in chat: *"I last saw keys with a blue ring on the kitchen counter beside the fruit bowl at 2:10 PM."*

| Goal | Measure |
|---|---|
| G1 Answer "where did I last see X" from real camera evidence | End-to-end demo: walk past an item, ask, get the correct room/location/time |
| G2 Never overclaim | No answer states ownership, current presence, or an unsupported room or surface |
| G3 Fast, consistent answers | Typed and spoken versions of a question return the identical sentence; warm answer ≤ 2 s |
| G4 Privacy by design | No images, video or audio persisted by Second Look (Modal's own input retention: §10) |
| G5 Zero cost | Runs within free credits with an enforced $0 overage limit |
| G6 Buildable by three people in parallel | Contract-first, mock-first plan in this document |

Judging criteria (equal weight): Technology, Design, Completion, Learning, Originality.

## 2. Target users and problem statement

| User | Need |
|---|---|
| **Wearer** (person with memory difficulty) | Ask simply, by voice; get a short, calm, truthful answer |
| **Caretaker** | One-time setup: name rooms and walk through them; no cataloguing of belongings |
| **Family member** | Ask the same question from their own phone (shared single household in v1) |

**Problem:** misplaced belongings cause stress and dependence. Existing trackers require tagging each item. SecondLook discovers items visually without enrollment and keeps only text evidence.

## 3. Functional requirements

| ID | Requirement | Label | Owner |
|---|---|---|---|
| FR-1 | Caretaker creates, renames and deletes named rooms; each has a permanent UUID | REQUIRED | Integration |
| FR-2 | Caretaker walkthrough captures several views per room; the system keeps only DINOv2 embeddings | REQUIRED | Vision (logic), Integration (route/storage) |
| FR-3 | The phone runs an explicit, foreground **capture session**; no background capture | AGREED | Integration |
| FR-4 | During a session the phone uploads one candidate frame per second and deletes its cache file per the cleanup rule (§11) | AGREED | Integration |
| FR-5 | The server screens every candidate, schedules a fixed 10 s anchor plus clear changed views, and queues selected frames under a Qwen call cap (start 10/min) | AGREED | Vision (logic), Integration (queue) |
| FR-6 | Each selected frame yields 0..n validated sightings (item, detail, room, location, optional bbox) joined to the frame's capture time | AGREED | Vision |
| FR-7 | Sightings are stored as text only; repeats merge only under the strict same-glance rule (§7.6) | AGREED | Integration (writes), Vision (rule) |
| FR-8 | The demo user submits keyboard-dictated or typed text from Expo Go to one endpoint | AGREED (revised 2026-12-06, PR #21) | Text (phone + parse), Integration (endpoint) |
| FR-9 | The backend parses the question into strict `{intent, item, attributes}` | AGREED (LLM-first) | Text |
| FR-10 | Search ranks attribute match first, then latest capture time; returns one match | AGREED | Integration (query), Text (composition) |
| FR-11 | The answer is one server-composed, ownership-neutral sentence in the household timezone; the phone shows and speaks it unchanged after the mic stops. A tentative room is said as "probably in the <room>"; an unclear item gets "Do you mean the <item>?" | AGREED (C1) | Text |
| FR-12 | "Those aren't mine / it's not here" returns the next distinct match from the active search; nothing is hidden or deleted | AGREED | Integration (state), Text (intent) |
| FR-13 | Distinct outcomes: answered, no match, clarification, storage unavailable, unsupported; plus a `still_processing` flag | AGREED (C1) | Integration |
| FR-14 | "Who is this?" returns a polite unsupported answer | AGREED | Text |
| FR-15 | Health endpoint reports DB and GPU worker state | AGREED | Integration |

## 4. Non-functional requirements

| ID | Requirement | Target | Label |
|---|---|---|---|
| NFR-1 | Warm question → answer latency | ≤ 2 s (measured 0.6 s for STT+LLM on L40S in the reference benchmark) | REQUIRED |
| NFR-2 | Capture → searchable delay | Typically ≤ 30 s at the chosen cap; measured in the cap test | AGREED |
| NFR-3 | Cost | Inside free Modal credits; workspace net-spend limit $0 after credits; free Supabase tier | REQUIRED |
| NFR-4 | Privacy | No image/audio bytes written by our code to disk, logs, DB or retries; phone cache deleted per §11; Modal's input retention per §10 | REQUIRED |
| NFR-5 | Honesty | Answers state "last seen" and time; never present tense location or ownership | REQUIRED |
| NFR-6 | Reproducibility | Pinned Python/Node deps; every teammate can run mocks without a GPU or Mac | REQUIRED |
| NFR-7 | Accessibility | Large text, clear controls, typed input always available | REQUIRED |
| NFR-8 | Availability for judging | One warm GPU container during judging; health check before demo | AGREED |
| NFR-9 | Licenses | Apache-2.0/MIT models and libraries; no AGPL in v1 | AGREED |

## 5. System architecture

### 5.1 Overview [AGREED]

```
┌──────────────────────────── Phone: Expo / React Native ────────────────────────────┐
│ Integration: app shell, API client, room setup, capture session, frame upload      │
│ Text:        Ask screen: keyboard dictation or typing, explicit submit, TTS         │
└───────────────┬────────────────────────────────────────────────────────────────────┘
                │ HTTPS /api/v1, bearer demo token
                ▼
┌──────────── Backend: FastAPI on Modal (CPU) · package secondlook_api (Integration) ─┐
│ routes · validation · capture sessions · frame intake · bounded queue + cap         │
│ DB writes (sole writer) · search + continuation state · health · config             │
│ calls in-process: vision.screening (Vision) · text.parse/compose (Text)             │
└───────┬──────────────────────────────────────────────────────────┬──────────────────┘
        │ internal Modal function calls (never public)              │ service key (Modal secret)
        ▼                                                           ▼
┌──── GPU workers on Modal ─────────────────────┐        ┌──── Supabase Postgres ─────┐
│ vision.analyze_frame  DINOv2-S + Qwen3-VL-4B  │        │ rooms, room_references,    │
│ vision.embed_images   DINOv2-S                │        │ capture_sessions, frames,  │
│ text.transcribe       deferred (not in demo)  │        │ sightings, searches,       │
│ text.parse_question   LLM (vLLM)              │        │ conversations, messages    │
│ Modal Volume: weights + caches                │        │ NO images or audio         │
└───────────────────────────────────────────────┘        └────────────────────────────┘
```

**Read-only exception (#58, Option A):** `vision.analyze_frame` reads the room reference vectors from Supabase itself (`refs_version` from `reference_state` and the vectors from `room_references`, in one REPEATABLE READ transaction), and only when a frame's `refs_version` is newer than the version the container has loaded: one query per version per container, never per frame. It connects as the role `secondlook_vision_ro`, which has SELECT on those two tables and nothing else (`db/migrations/0002_vision_ro_role.sql`). The DSN is `VISION_DB_URL` in the Modal secret `second-look-vision-db`. It must point at the Supabase **session pooler (port 5432)** or a direct connection, **not the transaction pooler (6543)**, because the REPEATABLE READ read needs one session (Ade on #58). The backend remains the only writer. The worker never receives the backend's `second-look-supabase` secret.

### 5.2 Architectural principles

| # | Principle | Label |
|---|---|---|
| P1 | The phone talks only to the backend | AGREED |
| P2 | Model calls are internal functions, not public routes; the backend is the single place that enforces the cap, validates output and writes the DB | AGREED (ADR-0003) |
| P3 | Workers return data; workers may read room references read-only (#58); only the backend writes | AGREED (read-only reference read decided on #58) |
| P4 | Contract-first, mock-first: every component boundary has a Pydantic/TypeScript contract, fixtures and a mock | AGREED (ADR-0007) |
| P5 | Vision observes, storage remembers, Text interprets and words the answer | AGREED |
| P6 | Providers are selected by configuration (`*_PROVIDER=mock|modal`) | AGREED |
| P7 | No images or audio persisted by Second Look | AGREED (ADR-0006) |
| P8 | Avoid premature abstraction: one backend service, one Python project, no message broker | AGREED |

### 5.3 Data flows

**A. Room setup**
```
POST /rooms {name} → room_id
POST /rooms/{room_id}/reference-frames (images[]) → vision.embed_images → backend stores vectors, bumps refs_version → images dropped
```

**B. Object memory**
```
POST /vision/sessions → session_id
every 1 s: POST /vision/frames {session_id, frame_id, captured_at, image} → 202 {status, is_anchor}
  backend: claim frame_id atomically → vision.screening.decide() (in-process, CPU)
    rejected → release bytes, frames.status = skipped_*
    selected → bounded queue (cap/min) → vision.analyze_frame (GPU)
      → validate FrameAnalysis → one transaction: sightings (merge rule) + frames.status = completed|failed
      → release bytes
POST /vision/sessions/{id}/stop → queued work still finishes
```

**C. Question**
```
text (keyboard dictation or typing; audio → text.transcribe is deferred, not in demo) → text.parse_question → ParsedQuestion
  find_item     → search (attributes, then last_seen_at, fixed tie-break) → new active search
  reject_match  → next unoffered, non-repeat entry of the active search
  identify_person / unknown → unsupported / clarification
→ text.compose_answer(SightingView, household tz) → one sentence → AssistantResponse
→ phone displays it, stops mic, speaks the same text
```

### 5.4 Error handling (summary; detail §11)
- Every API error uses one envelope (§7.1). Accepted-but-not-analyzed frames are **202 statuses**, not errors.
- Worker failure never becomes a valid empty result; it is recorded as `failed`.
- Storage unavailable returns outcome `storage_unavailable`; the phone keeps the question for retry.

### 5.5 Logging and debugging [AGREED]
- Structured JSON logs with `request_id`, `session_id`, `frame_id`, `stage`, `duration_ms`, `outcome`. **Never** image bytes, audio bytes, base64, or secrets.
- One INFO line `frame` per handled frame (#201, #219): `session_id`, `frame_id`, `stage` `analyze`, `duration_ms` and `outcome` (`completed`, `not_written`, `failed` or `cancelled`); a failure adds `error_type`, a class name or fixed label only.
- `frames` rows record status, anchor flag, processing time and model ID for debugging and the cap test.
- `messages` rows record input mode, parsed result, STT and total latency for the voice decision test.
- `GET /vision/status` exposes queue depth, running count and calls in the last minute.

### 5.6 Configuration and environments [AGREED]

| Setting | Local dev | Modal |
|---|---|---|
| Source | `.env` (gitignored; `.env.example` committed) | Modal secrets |
| `VISION_PROVIDER`, `TEXT_PROVIDER`, `STT_PROVIDER` | `mock` | `modal` |
| `DATABASE_URL` / `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | test schema | Modal secret `second-look-supabase` |
| `VISION_DB_URL` | unset (vision worker only) | Modal secret `second-look-vision-db`: DSN of the read-only role `secondlook_vision_ro` (§5.1 read-only exception, #126) |
| `QWEN_CAP_PER_MIN` | 10 | 10 (cap test: 5, 3) |
| `PARSER_TIMEOUT_S` | 1.5 | 1.5 (> 0 and ≤ 10) |
| `RATE_LIMIT_PER_MIN` | 120 | 120 per token and route group; `0` disables (§10, #218) |
| `QUEUE_MAX_DEPTH`, `QUEUE_EXPIRY_S`, `QUEUE_FULL_POLICY` | 10, 90, `drop_oldest` | same (O5 starting values, §6.1) |
| `QUEUE_MAX_IN_FLIGHT`, `WORKER_TIMEOUT_S` | 2, 60 | same |
| `VISION_CALL_TIMEOUT_S` | 50 | same; must be below `WORKER_TIMEOUT_S` (checked at startup with the modal vision provider, #111) |
| `HOUSEHOLD_TZ` | America/Chicago | America/Chicago |
| `DEMO_TOKEN` | dev value | Modal secret `second-look-demo`; treated as public (§10) |
| `VISION_MODEL` | — | `Qwen/Qwen3-VL-4B-Instruct` (contingency per ADR-0002) |
| App | `EXPO_PUBLIC_API_URL`, `EXPO_PUBLIC_DEMO_TOKEN` | — |

`PARSER_TIMEOUT_S` is how long the backend waits for the parser LLM before the rules parser answers (§11). The default keeps a slow model inside NFR-1 (≤ 2 s question to answer). The cap keeps the rules answer ahead of the app's 15 s request timeout; a cold worker (90-100 s) always falls back. The backend passes it to `parse_question` as `timeout_s` (decided on #53, set in #75).

---

## 6. Component specifications

### 6.1 Vision

| Aspect | Specification |
|---|---|
| **Responsibilities** | Frame screening and selection logic; room reference embeddings and room matching; item discovery and placement via VLM; normalization to the shared `FrameAnalysis` contract; the merge-rule specification and its fixtures |
| **Owns** | `vision/` package, `infra/modal_vision.py` worker body, `shared/secondlook_shared/fixtures/vision/` |
| **Inputs** | JPEG frame bytes (~640 px) with `frame_id`, `session_id`, `captured_at` and `refs_version`; reference image batches. The current room reference set is read by the worker itself, read-only, when `refs_version` goes up (#58): `reference_state` and `room_references` as role `secondlook_vision_ro` (`VISION_DB_URL`). If the database still holds an older version, the worker keeps the sightings without room evidence (`room_id` null, `room_tentative` false, `room_match_score` null), reports the version it used, logs `reason=stale_refs` and re-reads at most every 10 s; it never rolls back. |
| **Outputs** | `ScreeningDecision`; `FrameAnalysis`; embeddings (384-float) |
| **Internal processing** | (1) Screening on small copies: sharpness, whole-scene and regional change, near-duplicate grouping, fixed 10 s anchor schedule (extra views never reset it). (2) DINOv2 ViT-S/14 embedding; cosine similarity vs references; best room vs next-best *different* room; agreement across recent views; else unknown. (3) Qwen3-VL-4B-Instruct with schema-forced JSON: per visible portable item → type, visible detail, most specific supported location; omit unsupported room/placement. (4) Join room evidence and items by frame; validate; return. |
| **Shared interfaces** | §7.4 `screen`, `analyze_frame`, `embed_images`; §7.3 `FrameAnalysis`, `VisionSighting` |
| **Dependencies** | opencv-python-headless, numpy, torch, DINOv2 weights (Apache-2.0), vLLM ≥ 0.11 + Qwen3-VL-4B-Instruct (Apache-2.0), Modal; psycopg for the read-only reference load (#58) |
| **Expected behavior** | Empty list is valid; failure is not empty; no invented confidence; `room_id` null when room unsupported (doorway case), with the surface or landmark in `location`; `room_tentative` true for a plausible but uncertain room; an item with no useful location clue (e.g. in hand) is not returned |
| **Testing** | Unit: screening on synthetic sequences (anchor timing, duplicate drop, regional change); room matcher on stored vectors (return visit, ambiguous room → unknown). Contract: every fixture validates against `FrameAnalysis`. Model: proof test on 15–20 labeled photos (§12.4). Cap test 10/5/3. |
| **Definition of Done** | `vision.analyze_frame` and `embed_images` pass contract tests with mock and real models; screening unit tests pass; proof test results recorded in tracker; Modal worker loads within the pinned runtime |

**Agreed vs open (Vision):** pipeline, models, fixed anchor, cap start, no images, location-required sightings, `room_tentative`, glance rule, priority under load (clear new view beats a duplicate anchor): AGREED (C1). Qwen2.5-VL-7B-AWQ contingency: AGREED with Vision approval and the same proof test (ADR-0002). O5 starting settings and calibration are recorded below. YOLOE: DEFERRED.

#### O5 starting settings (M2-VIS-06, #60)

These are the starting settings for the demo. Local tests exercise algorithm and queue behavior. Numeric thresholds, walkthrough coverage, and queue sizing remain provisional until the phone, room-model, and cap tests below.

| Setting | Starting value and rationale |
|---|---|
| Screening sharpness | Minimum Laplacian variance **45** on the **96 × 96** grayscale thumbnail (`sharpness_min`). Retain the existing gate for the first device comparison. |
| Screening change | Select when mean absolute grayscale difference is **≥12** over the whole thumbnail or **≥24** in any tile of a **4 × 4** grid. Compare with the last selected view. Keep the current thresholds and grid for the baseline comparison. |
| Anchor schedule | **10 s** slots relative to the first capture. A blurry candidate leaves the slot available for its next sharp frame. Extra views never reschedule anchors, and missed slots are never backfilled. |
| Room match | Best raw cosine **≥0.65** and a lead **≥0.05** over the next distinct room when one is comparable. Require the current candidate to agree in **2 of the last 3** analyzed views, including the current view. Weak or ambiguous views return unknown. Report the frame similarity as `(cosine + 1) / 2`. |
| Walkthrough references | Target **5 distinct caretaker-confirmed views per room**, a setup guideline. Cover the doorway, two interior positions, a reverse view toward the entrance, and another useful angle. This gives several perspectives in a single short walkthrough. Keep the existing API limit of **20 images per upload batch** (§7.1). |
| Reference refresh | **0 automatic additions per room** for the demo. Refresh manually when a room becomes persistently uncertain, one room at a time, with the same **5-view target** and **20-image batch limit**. Keep its existing room ID. This limits drift from mistaken recognition until real DINOv2 comparisons can establish a safe automatic refresh threshold and rate. The worker's versioned reference reload is tracked in #58. |
| Pending queue | **10 waiting frames** per backend process (`QUEUE_MAX_DEPTH`), separate from in-flight calls. This is roughly one minute of dispatch capacity at the initial **10 calls/min** with slots available. |
| Pending frame expiry | Expire once the frame has waited **more than 90 s from enqueue** (`QUEUE_EXPIRY_S`). This bounds queue residence separately from the worker deadline and allows a short dispatch backlog. |
| Full queue | Keep **`drop_oldest`** for equal priority (`QUEUE_FULL_POLICY`) to favor newer views. An incoming clear changed view can evict the oldest anchor-only view. Drop an incoming anchor-only view when all waiting views are changed. Dispatch surviving views FIFO. |

**Anchor counts for the cap test.** Count distinct scheduled slots, selected anchors (`selected && is_anchor`), and dispatched anchors separately. A blurry candidate can have `is_anchor=true` before any frame fills the slot. A selected changed anchor counts once as an anchor and keeps changed-view queue priority. Queue eviction or expiry after selection does not reopen its slot. At 1 fps the schedule offers six slots per minute, and caps of 5 or 3 calls/min cannot dispatch all six.

**Local evidence.** The screening suite exercises fixed anchor timing, blur rejection for its synthetic input, duplicate handling, and whole-frame and regional change. The stored-vector suite exercises room return visits, ambiguous and weak views, and the margin across distinct rooms. Fake-clock queue tests exercise the call cap, overload priority, equal-priority eviction, and expiry while capped or busy. Recall, matching accuracy, and live queue delay still require calibration.

**Calibration.** The #73 review found that a sharp scene at 15% brightness fell below 45, moderate motion blur passed at 96 px, and small localized changes could miss the regional threshold. A separate local synthetic JPEG probe for #60 also admitted 31 px horizontal blur and rejected heavy Gaussian blur. Its 15%-brightness sharp variant still passed, illustrating the dependence on scene texture and contrast. [#73 screening review](https://github.com/adeoluwa-4/second-look/pull/73#pullrequestreview-6208728689)

On representative phone captures, compare the baseline with contrast normalization and a larger sharpness copy, and compare the current regional grid with a finer grid for small-item changes. Choose thresholds using dim but sharp scenes, handheld blur, and small changes. Use real DINOv2 vectors from repeat visits, similar rooms, and doorways to calibrate cosine, margin, agreement, reference count, and any later automatic refresh. Use the 10/5/3 cap walkthrough to measure searchable delay, queue expiry and drops, dispatched anchors, and item recall before tuning depth or expiry.

### 6.2 Text (voice, interpretation and answer wording)

| Aspect | Specification |
|---|---|
| **Responsibilities** | Phone question input through Expo Go keyboard dictation or typing; Ask/answer screen and TTS playback; question parsing; answer sentence composition; follow-up phrasing |
| **Owns** | `text/` package, `app/src/voice/`, `app/src/screens/AskScreen*`, `infra/modal_text.py` worker body, `shared/fixtures/text/` |
| **Inputs** | Submitted keyboard-dictated or typed text; `SightingView` + household timezone for composition |
| **Outputs** | `ParsedQuestion`; `TranscribeResult`; answer sentence |
| **Internal processing** | (1) Phone: the app microphone button opens the keyboard; the user taps its microphone and dictates, then explicitly submits with Search or Find my item. Keyboard dictation and typing both send input_mode: typed. No app audio capture or Whisper upload in the demo. (2) Keyboard Dictation is controlled by iOS; offline availability is not guaranteed. (3) Parser: LLM-first with guided JSON; validate; on failure, rules + aliases produce the same shape. `item` and `attributes` must be copied from the question. (4) Composer: deterministic template; omits missing detail/room and their connecting words; says "probably in the <room>" when the room is tentative; household-local time with day when not today. |
| **Shared interfaces** | §7.4 `transcribe`, `parse_question`, `compose_answer`; §7.3 `ParsedQuestion`, `SightingView` |
| **Dependencies** | Expo SDK, `expo-speech`, iOS Keyboard Dictation; vLLM; pydantic |
| **Expected behavior** | "I found my keys, but where's my wallet?" → wallet, no clarification; "Where are my red glasses?" → attributes ["red"]; "I can't find it." → clarification; "the thing I open the door with" → "Do you mean the keys?", then yes/no resolves it; "Those aren't mine." → `reject_match`; "Who is this?" → `identify_person`; parser never invents an item |
| **Testing** | Unit: parser table tests (≥ 30 utterances incl. the voice-doc examples) for both LLM and rules paths; composer golden tests for every null combination and day boundary. Device: voice decision test (§12.4). |
| **Definition of Done** | Parser and composer pass table/golden tests; Expo Go keyboard dictation and typed submission reach the backend and play its answer on the demo iPhone; camera concurrency is tested |

**Agreed vs open (Text), revised 2026-12-06 (PR #21, ADR-0004):** demo input is Expo Go with iPhone keyboard dictation and typing on Ade's iPhone 16 (iOS 26.2), submitted explicitly as `input_mode: typed`. No development build, native recognizer or Whisper in the demo. Parser, clarification and answer decisions stand as agreed at C1. The audio contracts (`transcribe`, `whisper_audio`) stay defined but unused (DEFERRED). Physical phone test in M4 (M4-TXT-01). Wake word, person recognition: DEFERRED.

### 6.3 Integration (architecture, backend, storage, hosting, app shell)

| Aspect | Specification |
|---|---|
| **Responsibilities** | Shared contracts and their versioning; FastAPI backend; capture sessions, frame intake, queue and cap; DB schema, migrations and the sole writer; merge-rule implementation; search and continuation state; health; Modal deployment, runtime pins, spend limits; app shell, API client, room setup and capture screens; CI; integration and end-to-end tests |
| **Owns** | `shared/` (with approval rules §8.3), `backend/`, `db/`, `infra/` (except worker bodies), `app/` (except `app/src/voice/` and Ask screens), `tests/integration/`, `tests/e2e/`, root config |
| **Inputs** | HTTP requests from the app; worker results |
| **Outputs** | HTTP responses; DB rows; logs |
| **Internal processing** | Request validation → session/frame claim → screening call → bounded queue with token-bucket cap → worker call → result validation → single transaction write → release bytes. Question → parse → search → active-search state → compose → respond. |
| **Shared interfaces** | All of §7 |
| **Dependencies** | FastAPI, Pydantic v2, asyncpg or supabase-py, Modal, Supabase Postgres (+pgvector optional), Expo SDK, expo-camera |
| **Expected behavior** | Idempotent frames; no partial batches; monotonic `last_seen_at`; deterministic search order; outcomes per §11 |
| **Testing** | Unit: queue/cap, merge rule, search ordering, continuation. Integration: routes with mock providers against a test DB schema. E2E: seeded typed recall; live walkthrough. |
| **Definition of Done** | All routes in §7.2 implemented with mocks; integration suite green; deployed on Modal with real workers; e2e demo script passes twice in a row |

---

## 7. Shared interfaces and data contracts [AGREED at C1; frozen as v1.0 at C2]

All contracts live in `shared/secondlook_shared/contracts/` as Pydantic v2 models, versioned `CONTRACT_VERSION = "0.3.0"` (0.2.0 adds `ParsedQuestion.suggested_item`, #8; 0.3.0 adds `RATE_LIMITED`, #199). "v1.0" (C2) is the name of the frozen contract set, not a version number: the frozen set is `CONTRACT_VERSION` 0.3.0, which `/health` reports (#74). TypeScript types for the app are generated from the OpenAPI schema. Additive changes bump minor; breaking changes bump major and need an ADR.

### 7.1 Conventions

| Rule | Detail |
|---|---|
| Base path | `/api/v1` |
| Auth | `Authorization: Bearer <DEMO_TOKEN>` |
| IDs | UUID v4. `frame_id` client-generated; others server-generated |
| Time | ISO 8601 with offset; DB `timestamptz`; reject frames > 5 min in the future; flag times before session start minus 2 min |
| Unknowns | `null`, never a guess; no empty strings for missing values |
| Error envelope | `{"error": {"code": "...", "message": "...", "request_id": "..."}}` |
| Error codes | `INVALID_INPUT` 400, `INVALID_MEDIA` 415, `UNAUTHORIZED` 401, `NOT_FOUND` 404, `SESSION_CLOSED` 409, `PAYLOAD_TOO_LARGE` 413, `RATE_LIMITED` 429 (with `Retry-After` header), `MODEL_UNAVAILABLE` 503, `STORAGE_UNAVAILABLE` 503, `TIMEOUT` 504, `INTERNAL` 500 |
| Limits | frame ≤ 300 KB JPEG; reference batch ≤ 20 images; audio ≤ 60 s / 2 MB; text ≤ 500 chars |

### 7.2 Public HTTP API

| # | Method · Path | Request | Response |
|---|---|---|---|
| 1 | `GET /health` | — | `{status, db, db_ping, db_ping_ms, workers: {vision, text, stt, vision_state, text_state}, contract_version, config: {cap_per_min, vision_model}}`. Live state (#142): `db_ping` is a `SELECT 1` bounded to 1 s (`ok`/`timeout`/`unreachable`/`not_configured`); `vision_state` is `warm`/`cold` from the deployed worker's container count (never a worker call), `not_deployed` if Modal has no such app, `unknown` if Modal does not answer in 1 s, `mock` on mocks; `text_state` is the same for the parser worker (#139; undeployed means the rules parser answers). Cached 5 s; no error details or secrets |
| 2 | `POST /rooms` | `{name}` | `Room` |
| 3 | `GET /rooms` | — | `Room[]` with `reference_count` |
| 4 | `PATCH /rooms/{room_id}` | `{name}` | `Room` |
| 5 | `DELETE /rooms/{room_id}` | — | 204; sightings keep `room_id = null` |
| 6 | `POST /rooms/{room_id}/reference-frames` | multipart `images[]` | `{room_id, added, reference_count, refs_version}` |
| 7 | `DELETE /rooms/{room_id}/reference-frames` | — | `{room_id, reference_count: 0, refs_version}` |
| 8 | `POST /vision/sessions` | `{}` | `{session_id, started_at}` |
| 9 | `POST /vision/sessions/{id}/stop` | — | `{session_id, ended_at, frames_received, frames_analyzed}` |
| 10 | `GET /vision/sessions/{id}` | — | session status + counts |
| 11 | `POST /vision/frames` | multipart `session_id, frame_id, captured_at, image` | 202 `FrameAccepted` |
| 12 | `GET /vision/status` | — | `{queue_depth, running, calls_last_min, latest_completed_captured_at}` |
| 13 | `GET /observations` | `item, attributes, limit, cursor` | `SightingView[]` + `next_cursor` (debug/caretaker view) |
| 14 | `GET /observations/{sighting_id}` | — | `SightingView` |
| 15 | `POST /assistant/query` | JSON `QueryText` (`conversation_id` in the body); multipart `audio` is DEFERRED (ADR-0004) | `AssistantResponse` |
| 16 | `GET /conversations/{id}/messages` | — | message list (stretch) |

Not public, by decision ADR-0003: room identification, item description, observation writes.

### 7.3 Shared models

```python
# shared/secondlook_shared/contracts/  (AGREED at C1)
from typing import Literal
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, Field

class Room(BaseModel):
    room_id: UUID
    name: str = Field(min_length=1, max_length=60)
    reference_count: int = 0

FrameStatus = Literal[
    "queued", "skipped_duplicate", "skipped_blurry", "dropped_queue_full",
    "already_received", "running", "completed", "failed", "expired"]

class FrameAccepted(BaseModel):              # 202 body of POST /vision/frames
    frame_id: UUID
    status: FrameStatus                      # intake outcome only; 202 never promises analysis
    is_anchor: bool

class ScreeningDecision(BaseModel):          # vision.screen → backend
    selected: bool
    reason: Literal["anchor", "changed", "duplicate", "blurry"]
    is_anchor: bool

class VisionSighting(BaseModel):
    item: str = Field(min_length=1, max_length=40)        # lowercase type, e.g. "keys"
    detail: str | None = Field(default=None, max_length=80)
    room_id: UUID | None                                   # null when unsupported (doorway)
    room_tentative: bool = False                           # plausible but uncertain room → "probably in"
    location: str = Field(min_length=1, max_length=120)    # required: no useful location clue → not saved
    bbox: tuple[float, float, float, float] | None = None # [x1,y1,x2,y2], normalized 0–1

class FrameAnalysis(BaseModel):              # vision.analyze_frame → backend
    frame_id: UUID
    session_id: UUID
    captured_at: datetime
    status: Literal["completed", "failed"]   # failed ≠ empty
    room_match_score: float | None           # frame-level similarity, not probability (stays on the frame);
                                             # (raw cosine + 1) / 2, 0–1; null when no score was computed
    refs_version: int
    model: str
    sightings: list[VisionSighting] = []     # completed + [] = nothing worth saving
    error: str | None = None                 # no image data, ever

class TranscribeResult(BaseModel):
    text: str
    duration_s: float
    stt_ms: int

Intent = Literal["find_item", "reject_match", "identify_person", "unknown"]

class ParsedQuestion(BaseModel):             # text.parse_question → backend (strict)
    intent: Intent
    item: str | None = Field(default=None, max_length=40)
    attributes: list[str] = Field(default=[], max_length=3)
    reply: Literal["yes", "no"] | None = None # short yes/no; used only when a clarification is pending
    suggested_item: str | None = None        # 0.2.0: only when item is None and the item is described, not named; must equal one of known_items; never searched until reply = "yes"
    parser: Literal["llm", "rules"]

class SightingView(BaseModel):               # backend → text.compose_answer, and GET /observations
    sighting_id: UUID
    item: str
    detail: str | None
    room_name: str | None
    room_tentative: bool
    location: str
    first_seen_at: datetime                  # captured_at of the first frame
    seen_at: datetime                        # last_seen_at; used for ranking AND speech

Outcome = Literal["answered", "no_match", "needs_clarification",
                  "storage_unavailable", "unsupported"]

class QueryText(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    input_mode: Literal["native_text", "typed"]
    conversation_id: UUID | None = None

class Source(BaseModel):
    type: Literal["sighting"]
    id: UUID
    seen_at: datetime

class AssistantResponse(BaseModel):
    request_id: UUID
    conversation_id: UUID
    transcript: str
    input_mode: Literal["native_text", "whisper_audio", "typed"]
    outcome: Outcome
    answer: str                              # the one sentence shown AND spoken
    intent: Intent
    item: str | None
    attributes: list[str]
    sources: list[Source]
    has_more_matches: bool
    still_processing: bool                   # queued or running frames in the active session
```

`transcript`, `answer`, `sources` and the clarification state are compatible with `VOICE_AUDIO.md` §5; other fields are additive.

### 7.4 Internal function signatures (Python, AGREED)

```python
# vision/  (owner: Vision) — CPU, called in-process by the backend
def screen(image: bytes, captured_at: datetime, state: "ScreeningState") -> ScreeningDecision: ...

# vision/  — GPU, deployed as Modal functions, called via .spawn() by the backend
def analyze_frame(image: bytes, frame_id: UUID, session_id: UUID,
                  captured_at: datetime, refs_version: int) -> FrameAnalysis: ...
def embed_images(images: list[bytes]) -> list[list[float]]: ...   # 384 floats each

# text/  (owner: Text)
def transcribe(audio: bytes, mime: str) -> TranscribeResult: ...            # GPU
def parse_question(text: str, known_items: list[str],
                   *, timeout_s: float | None = None) -> ParsedQuestion: ...  # GPU (LLM) w/ CPU rules fallback;
                   # the backend passes PARSER_TIMEOUT_S; on timeout or any LLM failure the rules answer is used
def compose_answer(view: SightingView | None, outcome: Outcome,
                   tz: str, now: datetime, still_processing: bool,
                   *, item: str | None = None,
                   exhausted: bool = False) -> str: ...  # CPU, pure; item names the item for no_match and
                   # the suggestion for needs_clarification (PR #45); exhausted (no_match only) gives
                   # "I don't have another match." after "Those aren't mine" (§7.7, #50, #86)
```

Each function ships with a mock in the same package (`vision/secondlook_vision/mock.py`, `text/secondlook_text/mock.py`) returning fixture data. The backend selects implementations through `backend/secondlook_api/providers.py` based on config.

### 7.5 Validation requirements

| Boundary | Validation |
|---|---|
| App → backend | Pydantic request models; MIME sniffing for JPEG/m4a/wav; size limits; session open; timestamp sanity |
| Worker → backend | `FrameAnalysis` / `ParsedQuestion` re-validated in the backend; `frame_id`/`session_id` must equal the request's; `item` lowercased, trimmed; strings length-capped; unknown fields rejected |
| LLM output | Guided JSON decoding + Pydantic; `item` and each attribute must appear in the normalized question text, else fall back to rules; `suggested_item` is kept only when `item` is null and it exactly equals one of `known_items` after lowercasing and trimming, else it is dropped. The rules parser may also fill `suggested_item` from its alias table |
| DB | Constraints and enums mirror the contracts |

### 7.6 Write semantics [AGREED; from review A1–A3, X2, X4, feedback and C1]

1. **Claim:** `INSERT frames(frame_id, …) ON CONFLICT DO NOTHING`. A duplicate upload returns 202 `already_received` with no new work.
2. **Commit once:** a frame's sightings and its terminal status (`completed`/`failed`) commit in one transaction.
3. **Retry:** analysis retries once only while bytes are still in memory; after a worker crash with no bytes, mark `failed`. Never save bytes to disk to enable recovery.
4. **Glance rule (C1; amended by #105, Ali):** within one glance, save the first clear sighting and skip obvious repeats; each analyzed frame that sees the item again in the same glance updates `last_seen_at` (the latest frame that actually saw it; at most one UPDATE per analyzed frame, bounded by the cap; no pending-update buffer). A glance ends after 12 s without seeing that item (just above the 10 s anchor interval), or on a room change. Moved or ambiguous items stay separate rows. At low caps (5 or 3 calls/min) analyzed frames can be more than 12 s apart, so one long glance may split into extra rows; answers are unaffected because search orders by seen time (re-checked in M4-VIS-01).
5. **Merge (strict):** merge a new sighting into an earlier row only if all hold: same session; same item; same non-null room; same non-null normalized location; matching visible detail; earlier row's `last_seen_at` within 60 s; consecutive analyzed frames (continuity); the earlier row is not already updated by another sighting in the same batch; and the two are not from the same frame. Otherwise insert.
6. **Monotonic time:** `last_seen_at = greatest(last_seen_at, new.captured_at)`; `first_seen_at` never changes. A merge from a view whose room is not tentative also clears `room_tentative` on the row (#207, #223).
7. **Retention:** prune only terminal frame rows that no sighting references, after the retry window.

### 7.7 Search and continuation [AGREED; from A4, X1, feedback and C1]

- A `find_item` question creates an **active search** for the conversation: an ordered list of candidate `sighting_id`s (attribute match desc, `seen_at` desc, `sighting_id` asc), frozen when created.
- `reject_match` returns the next entry not yet offered, **skipping entries that would produce an identical spoken answer** (same item, detail, room, location). When exhausted: "I don't have another match." (outcome `no_match`, composed with `exhausted=True`; #50)
- `reject_match` with no active search → ask which item. A new item request replaces the active search.
- Rejection is scoped to the active search; nothing persists or hides history.
- **Clarification (C1):** when the item is only described, the parser returns `item = null` and a `suggested_item` taken from `known_items`; the backend stores it as the **pending item** for the conversation and answers "Do you mean the <item>?" (`needs_clarification`). The pending item is never searched until `reply = "yes"`. With no `suggested_item` (e.g. "I can't find it."), it asks which item. The next reply consumes the pending item either way: `reply = "yes"` clears it and runs the search for that item; `"no"` clears it and asks what to look for. A `yes` or `no` with no pending item (for example a second "yes" after a "no") never searches a previously suggested item; the backend asks what to look for. Any new item request also clears the pending item.

---

## 8. Directory structure [AGREED]

```
second-look/
├─ README.md                      Integration · quick start
├─ AGENTS.md                      Integration · rules for coding agents (points to CONTRIBUTION_GUIDELINES)
├─ pyproject.toml                 Integration · one Python project; extras: [api] [vision] [text] [dev]
├─ uv.lock / requirements*.txt    Integration · pinned
├─ .env.example                   Integration
├─ .github/
│  ├─ workflows/ci.yml            Integration · lint, unit, contract tests (no GPU)
│  └─ pull_request_template.md    Integration
├─ shared/secondlook_shared/      Integration (approval rules §8.3)
│  ├─ contracts/                  Pydantic models (§7)
│  ├─ fixtures/                   synthetic JSON fixtures; vision/ (Vision), text/ (Text)
│  └─ config.py                   typed settings
├─ vision/secondlook_vision/      Vision
│  ├─ screening.py  rooms.py  describe.py  normalize.py  mock.py
│  └─ prompts/
├─ text/secondlook_text/          Text
│  ├─ parse.py  rules.py  compose.py  transcribe.py  mock.py
│  └─ prompts/
├─ backend/secondlook_api/        Integration
│  ├─ main.py  routes/  sessions.py  intake.py  queue.py
│  ├─ store/ (db access, merge rule, search)  providers.py  logging.py
├─ infra/                         Integration (worker bodies import from vision/ and text/)
│  ├─ modal_app.py  images.py (pins)  modal_vision.py  modal_text.py
├─ db/migrations/                 Integration · SQL, numbered
├─ app/                           Expo app
│  ├─ app.json  package.json  .nvmrc            Integration
│  ├─ src/api/ (generated types + client)       Integration
│  ├─ src/screens/Setup*, Capture*              Integration
│  ├─ src/camera/                               Integration
│  ├─ src/voice/                                Text
│  └─ src/screens/Ask*                          Text
├─ tests/
│  ├─ vision/   (Vision)   text/ (Text)   api/ (Integration)
│  ├─ contracts/  (Integration; each owner adds fixture cases)
│  ├─ integration/  e2e/  (Integration)
├─ scripts/  seed.py  reset.py  gen_types.sh  bench/    Integration
└─ docs/  design-v1/ (MASTER_SPEC.md  IMPLEMENTATION_ROADMAP.md  TASK_TRACKER.md
                    CONTRIBUTION_GUIDELINES.md  adr/)  + reference docs
```

### 8.1 Why this layout
- Each workstream owns whole directories, so parallel PRs rarely touch the same file.
- `vision/` and `text/` are importable libraries with no FastAPI or Modal code; they run on any laptop with mocks.
- `infra/` keeps Modal and runtime pins in one place, since one GPU image may host several workers.

### 8.2 Shared files [C1: D-I3]
No single owner. Anyone may change a shared file (contracts, `pyproject.toml`, `.gitignore`, `infra/images.py`, `app/package.json`, the design docs) through a normal reviewed PR; the PR's Architectural Impact Assessment names who is affected, and review catches conflicts. Fixtures must still validate against the contracts in CI.

### 8.3 Contract approval
A contract change needs: the PR template's Architectural Impact Assessment, approval by every affected workstream, updated fixtures and tests, and a version bump. Breaking changes need an ADR.

---

## 9. Dependencies and technology choices

| Area | Choice | Label | Note |
|---|---|---|---|
| Compute | Modal; L4 dev, L40S demo; per-second billing | AGREED (ADR-0001) | Free credits ($29 left on 2026-12-05); usage limit $35 and spend limit $5 set; Chipo is notified and decides on more credits |
| Serving | vLLM server mode, `--enforce-eager`; weights on Modal Volume | AGREED | Measured: cold 46 s, warm 0.6 s (text+STT, L40S) |
| Runtime | Python 3.12 in the Modal image (3.12 or 3.13 locally), CUDA 12.8 base, **vLLM ≥ 0.11** | REQUIRED for Qwen3-VL | Re-pin and retest; reference pins (vLLM 0.10.1.1, transformers <4.57, faster-whisper 1.1.1, av<14, build-essential) do not serve Qwen3-VL |
| Vision models | DINOv2 ViT-S/14; Qwen3-VL-4B-Instruct | AGREED | Contingency Qwen2.5-VL-7B-AWQ only with Vision approval |
| STT | iPhone keyboard dictation in Expo Go; typing available | AGREED (revised 2026-12-06, PR #21) | Ade’s iPhone 16, iOS 26.2; explicitly submit text; device test in M4 |
| Parser LLM | Qwen3-VL-4B-Instruct (shared with vision) | AGREED (C1) | Split to a separate text model only if answers exceed 2 s under vision load |
| TTS | `expo-speech` on phone | AGREED | Piper not used |
| Backend | FastAPI, Pydantic v2 | AGREED | |
| DB | Supabase Postgres (free tier), project `aobiysdymkjzjsjjeyqo`; SQL migrations in repo | AGREED (project exists; migrations 0001-0003 applied to `public`, `test` lacks 0002, #157) | Integration-only access |
| Mobile | Expo (React Native), Expo Go for the demo | AGREED (revised 2026-12-06, PR #21) | `ios/`, `android/` not committed |
| Screening | OpenCV | AGREED | |
| Tests | pytest, jest (app logic), schemathesis optional | AGREED | |

## 10. Security and privacy

| Topic | Requirement |
|---|---|
| Images | Not stored by Second Look: server memory only; released after skip, expiry, completion or failure; never in our logs, DB or disk retries. Modal may keep each image at both stages, including retries, for up to 7 days, encrypted, then deletes it: as the upload request to our `asgi_app` (a Web Function) and as each worker input sent with `.spawn()` (a retried call is another input). See "Modal retention (#145)" below |
| Phone cache | Delete after any 202 or 4xx, and after the final failed upload retry; clean up on interruption and app restart; same for reference uploads |
| Audio | The app records no audio. Questions arrive as text from iPhone keyboard dictation or typing; iOS controls dictation and may process speech on Apple's servers depending on device settings. If a server speech path is ever re-enabled: disclosed to the user, not stored by Second Look server-side (Modal may retain function inputs up to 7 days, as for images), phone temp file deleted after the attempt |
| Question text | Stored in Supabase for the demo (transcripts). Also part of the `POST /assistant/query` request, and the answer part of its response, on our `asgi_app` Web Function, so Modal may keep both for up to 7 days, encrypted ("Modal retention (#145)" below). Sent to the parser worker (`complete_json` via `.spawn()`, a Function input, up to 7 days) only when the Text app `second-look-text` is deployed; otherwise the backend answers by rules and no question text goes to a Function. No media, so no change to the privacy position |
| Secrets | Supabase secret key only in Modal secrets/local `.env`; never in app, repo or chat |
| Demo token | Treated as **public**. Restricted to this API, rate limited per token in memory (`RATE_LIMIT_PER_MIN`, default 120/min per group with separate sliding-window budgets for `POST /assistant/query` and `/rooms*`, `0` disables; checked after auth so 401 spends nothing; frames already bounded by `QWEN_CAP_PER_MIN`), rotated after the event, used only with staged demo data from consenting team members |
| Hosting permission | Modal [terms](https://modal.com/legal/terms) allow transient household frames, checked in #38. Conditions: staged rooms and consenting team members only; no health or patient data (no BAA); no face or person recognition or embeddings; never log image bytes or base64, including in tracebacks; no frames in Modal Dicts, Queues or Volumes; rotate the demo token after the event |
| Modal retention (#145) | **Verified 2026-12-06 from Modal's docs.** Modal's [security guide](https://modal.com/docs/guide/security) (Data privacy > Data retention) keeps "Inputs and outputs" of Functions (`.remote`, `.spawn`, `.map`), **Web Functions** and Scheduled Functions for up to 7 days, encrypted at rest, then deletes them. Only Servers (`@app.server()`), Endpoints and Model APIs are zero-retention: their request and response payloads are proxied to the container and never written to disk. [`modal.asgi_app`](https://modal.com/docs/reference/modal.asgi_app) is "Decorator for registering an ASGI app as a Web Function", and the [Web Functions guide](https://modal.com/docs/guide/webhooks) covers `asgi_app`, `wsgi_app`, `web_server` and `fastapi_endpoint`. So our backend (`infra/modal_app.py`, `@modal.asgi_app`) is a Web Function: the bodies of `POST /vision/frames` and `POST /rooms/{room_id}/reference-frames` (JPEGs, at most 300 KB each) may be kept up to 7 days. The docs do not say in so many words that a Web Function's HTTP body is its "input"; we read it that way to be safe. Second Look then sends the same bytes to the vision worker with `ModalVisionClient` (`analyze_frame` / `embed_images` via `.spawn()`), which are Function inputs: up to 7 days, once per call, so a frame retried under §7.6.3 is kept once per attempt. Worker outputs are JSON sightings and vectors, no image bytes. Inside our backend the bytes stay in memory: the body limit buffers at most 300 KB per part before parsing, so Starlette never spools an upload to disk (its spool threshold is 1 MB), and the queue and reference route drop the bytes after the call. App and container logs are kept 1 day (Starter) or 30 days (Team) on every product, so no image bytes or base64 in stdout, stderr or tracebacks (rule above) |
| Zero-retention option | Follow-up, not built (#145): (1) serve the FastAPI app from an `@app.server()` class (uvicorn on port 8000) instead of `@modal.asgi_app`, so upload bodies are not stored. Servers need `unauthenticated=True` (we keep `DEMO_TOKEN`), return 503 instead of queueing while scaled to zero, and need `target_concurrency`; check the pinned `modal` version supports them. (2) Send frames to the vision worker over HTTP to a Server (e.g. the vLLM server) instead of `.spawn()`. Both are needed for no Modal-side copy; until then the 7-day encrypted retention above applies and is accepted for the staged demo (Hosting permission row) |
| Beocat | Not used; its policy excludes identifiable data |
| Data scope | One household; demo data from consenting participants only |

## 11. Error handling and fallback behavior

| Situation | Behavior |
|---|---|
| Frame duplicate / blurry / queue full | 202 with status; phone deletes cache; not an error |
| Bad image / closed session / too large | 4xx envelope; phone deletes cache; does not retry |
| Network error or 5xx on upload | Phone retries same `frame_id` ≤ 2 times, then deletes cache |
| Worker crash | Retry once if bytes in memory, else `failed`; never "empty" |
| Invalid VLM JSON | `failed` with logged reason (no bytes) |
| Parser LLM down or invalid | Rules parser; `parser: "rules"` |
| Keyboard dictation off or unavailable | The person types the question; the same field and Search button work either way |
| DB unreachable on question | `outcome: storage_unavailable`, "I couldn't check the last sighting right now."; phone keeps the question for retry |
| No match | "I haven't seen {item} yet." |
| Recent frames pending | Answer from completed sightings; append "I'm still processing some recent views." |
| Demo token over `RATE_LIMIT_PER_MIN` on `POST /assistant/query` or `/rooms*` | 429 `RATE_LIMITED` with `Retry-After` (#218); the Ask screen keeps the question and asks to try again in a moment |
| GPU cold during demo | Avoided by `min_containers=1` during judging (#156, deployed 2026-12-06 ~14:01 UTC, #157) |

## 12. Testing strategy

### 12.1 Levels

| Level | Scope | Owner | Runs in CI |
|---|---|---|---|
| Unit | Pure logic in `vision/`, `text/`, `backend/` | Each owner | Yes |
| Contract | All fixtures validate; mocks return valid contracts; OpenAPI snapshot | Integration (+ fixture owners) | Yes |
| API integration | Routes with mock providers against a test DB schema | Integration | Yes when DB secret present; else local |
| Worker | Real models on Modal against fixtures | Vision / Text | Manual (costs credits) |
| End-to-end | Seeded typed recall; live walkthrough | Integration | Manual, scripted |
| Device | Voice decision test; camera+mic concurrency; cache cleanup | Text / Integration | Manual on demo phone |

### 12.2 Required test cases (cross-component)
1. Room setup, return visit from a new angle → same `room_id`; ambiguous room → unknown.
2. One frame, two items with the same label → two sightings.
3. Retry of the same frame → no new rows.
4. Older frame completing late → `last_seen_at` unchanged.
5. Item moves couch → shelf → two sightings, history kept.
6. Question + "Those aren't mine" → next distinct match; exhaustion message.
7. Typed vs spoken same question → identical `answer`.
8. Storage down → `storage_unavailable`; empty history → `no_match`.
9. Worker crash → `failed`, not empty.
10. Doorway item → `room_id` null; the answer gives the landmark and omits the room (§8: missing room is left out with its connecting words).

### 12.3 Synthetic data only
Fixtures are synthetic or from consenting participants; no real household images committed.

### 12.4 Experiments
| Experiment | Owner | Decision it drives |
|---|---|---|
| Runtime re-pin (vLLM ≥ 0.11) with Qwen3-VL + DINOv2 + parser LLM (Whisper deferred); memory, load time, latency under vision load | Integration | One vs two containers; parser model |
| Vision proof test (15–20 labeled photos) | Vision | Prompt/threshold tuning; contingency model |
| Cap test 10 / 5 / 3 per min | Vision + Integration | Operating cap (lowest within ~5% recall of 10/min; define relative vs points first) |
| Keyboard-flow phone test (12–15 utterances, camera open) | Text | Dictation reliability and delay on the demo iPhone; typed fallback |

## 13. Acceptance criteria (system)

The system is accepted for the demo when:
1. A caretaker can create rooms and complete a walkthrough on the demo phone.
2. During a capture session, an item placed in view is retrievable by voice within the measured capture→searchable delay.
3. The answer is ownership-neutral, includes the time, and is identical in chat and speech.
4. "Those aren't mine" yields the next distinct match or the exhaustion message.
5. All §12.2 cases pass.
6. No image/audio bytes exist in our DB, logs or disk after a full session (checked by grep and DB query). Modal's encrypted input retention (§10) is outside this check.
7. Health reports all workers warm; spend limit verified.
8. The demo script passes twice consecutively on the deployed system.

### 13.1 Demo item list (#39)

One list is shared by the vision test images, the parser's `known_items` and aliases, the voice examples and the demo script. Text confirmed it on #39; Vision (Ali) confirmed keys, wallet, glasses and the two remotes on #39. `tests/test_demo_items.py` checks that every copy agrees with this list (#200, #217).

| Item (`known_items`) | Aliases (rules parser) | Role in the demo |
|---|---|---|
| keys | keychain, key chain, keyring, key ring | Headline flow; also the "Do you mean the keys?" clarification ("the thing I open the door with") |
| wallet | billfold | "I found my keys, but where's my wallet?" |
| glasses | specs, spectacles, eyeglasses | Attribute question ("Where are my red glasses?") |
| remote (two) | clicker, controller | Look-alike pair for "Those aren't mine" and the next match; the two must differ by a visible detail such as colour or button |
| mug (optional) | cup | Extra item |
| phone (optional) | cellphone, iphone, mobile, smartphone | Extra item |

- `known_items = ["keys", "wallet", "glasses", "remote", "mug", "phone"]`. Aliases and descriptions only *suggest* a known item, confirmed by "Do you mean the …?" (§7.7).
- The parser copies the item exactly as said ("key" stays "key"). **Retrieval matches singular and plural forms** (M2-INT-05).
- Dropping mug or phone changes only `known_items` and their alias entries.
- Every listed item must appear in the vision proof-test images (M2-VIS-05, #40).

## 14. Known limitations and unresolved decisions

### 14.1 Known limitations (accepted)
- A skipped brief glimpse cannot be recovered; clutter can hide items; an omission is not evidence of removal.
- Room match describes the view, not the item's room, so doorway items may be room-unknown.
- Valid JSON does not prove the item or placement is real.
- Phone cache briefly touches disk (v1 exception).
- Upload bandwidth (~0.5 Mbit/s), phone battery and heat are unmeasured.

### 14.2 Open decisions

| # | Decision | Owner | Needed before | Status |
|---|---|---|---|---|
| O1 | Approve contracts and architecture | All three | C1 | **Closed** at C1 |
| O2 | LLM-first parser, server-composed sentence, neutral wording | Text | M2 | **Closed** at C1 (plus clarifying follow-up) |
| O3 | Parser model | Integration + Text | M2 | **Closed**: Qwen3-VL-4B; split only if > 2 s under load |
| O4 | `room_match_score` nesting; `bbox` units | Vision | C2 | **Closed**: score on the frame; bbox 0–1; `room_tentative` per sighting |
| O5 | Screening thresholds, reference counts, refresh limits, queue depth/expiry | Vision | M2-VIS-06 | Starting settings in §6.1 (#60), calibration pending |
| O6 | Priority under load; "within ~5%" | Vision | Cap test (M4) | **Closed** (default): clear new view beats a duplicate anchor; 5 percentage points of recall |
| O7 | Modal hosting permission; spending limits | Integration | Live household frames (M3) | **Closed**: limits set; terms allow transient frames with the §10 conditions (#38) |
| O8 | Contingency model switch criteria | Vision | Only if runtime fails | **Closed**: Vision approval + same proof test + same contract |
| O9 | Demo phone and voice input | Text | M0 | **Closed**: iPhone 16, iOS 26.2; Expo Go keyboard dictation and typing (PR #21) |
| O10 | Test DB approach | Integration | M1 | **Closed**: separate `test` schema, same Supabase project |

### 14.3 Superseded proposals (do not build)
20 s anchor; 2-minute merge; thumbnails; Option A detector-first pipeline; ByteTrack; public identify/describe/observation-write routes; feedback/hide/delete sighting routes; `/frames` and `/references` route names; Piper TTS; free-form LLM answers; "last minute" wording; Beocat inference; Groq/OpenRouter as primary.

### 14.4 Deferred
Native speech recognizer and development build; server Whisper transcription (PR #21); YOLOE trigger; on-phone screening / memory-only capture (`react-native-vision-camera`); person recognition; personal memories; accounts and multi-device push; wake word; persistent object identity; automatic room discovery; ARKit/SLAM/navigation; 30-day retention job.
