# Second Look: Integration, Backend, Models, Voice and Storage Design

**Author:** Integration / backend / hosting owner
**Status:** Raw draft for the master-design merge. Each section is marked **LOCKED** (agreed with the feature owner), **PROPOSED** (my recommendation, open for edit) or **OPEN** (needs data or a decision).
**Date:** 2026-12-05 · **Coding ends:** Sun 2026-12-06 08:45 AM · **Judging:** 9:00 AM
**Related repo docs:** [`COMPUTER_VISION.md`](COMPUTER_VISION.md) (primary for vision) · [`VOICE_AUDIO.md`](VOICE_AUDIO.md) (primary for voice/audio)

> **Recommendations, subject to change.** All API routes, request/response shapes, internal function signatures and database tables in this document (§6.2, §7, §8) are the integration owner's **recommendations**. They will change as features are built. Where this doc and a feature owner's doc disagree on that feature's behavior, the feature owner's doc wins unless §19 lists an agreed change.

**Revision 2 (2026-12-05):** aligned with `COMPUTER_VISION.md` and `VOICE_AUDIO.md` after a difference review. Agreed changes: vision endpoint names, capture sessions, internal model calls, "next distinct match" instead of hiding sightings, LLM-first parser with a strict output. See §19.

---

## Contents

0. [Constraints and decision rules](#0-constraints-and-decision-rules)
1. [Product scope for the demo](#1-product-scope-for-the-demo)
2. [System architecture](#2-system-architecture)
3. [Hosting and compute (Modal)](#3-hosting-and-compute-modal)
4. [Models: choices, versions, measured performance](#4-models-choices-versions-measured-performance)
5. [Voice: speech-to-text, question handling, spoken answers](#5-voice-speech-to-text-question-handling-spoken-answers)
6. [Vision pipeline (Option B, locked v1)](#6-vision-pipeline-option-b-locked-v1)
7. [Backend API](#7-backend-api)
8. [Database and storage](#8-database-and-storage)
9. [Privacy and data handling](#9-privacy-and-data-handling)
10. [Repository, environments and team workflow](#10-repository-environments-and-team-workflow)
11. [Cost model and spending controls](#11-cost-model-and-spending-controls)
12. [Testing and experiments](#12-testing-and-experiments)
13. [Build plan and timeline](#13-build-plan-and-timeline)
14. [Risks and mitigations](#14-risks-and-mitigations)
15. [Open items and owners](#15-open-items-and-owners)
16. [Deferred (v2 and later)](#16-deferred-v2-and-later)
17. [Decision log](#17-decision-log)
18. [Appendix: rejected alternatives](#18-appendix-rejected-alternatives)
19. [Cross-document differences and change requests](#19-cross-document-differences-and-change-requests)

---

## 0. Constraints and decision rules

### Hackathon rules (verified on hackkstate.tech)
| Rule | Effect on design |
|---|---|
| Coding ends Sun 08:45 AM | Everything must run end-to-end before then; no last-minute native rebuilds |
| Judging criteria weighted equally: **Technology, Design, Completion, Learning, Originality** (pitch/idea not judged) | Favor a working, self-hosted, well-wired system over many half-features |
| No pre-event code reuse | All code written this weekend; benchmark scripts are throwaway |
| Team of 4, ~16 h each, AI coding agents | Parallel work behind frozen contracts and mocks |

### Decision priority (team-wide)
1. **Cheapness** (stay inside free credits)
2. **Features / capabilities**
3. **Simplicity**

Every premise is verified independently before it is adopted; unverified claims are labeled.

---

## 1. Product scope for the demo

**One sentence:** A camera worn by a person with memory difficulties records *where it last saw* their belongings; they (or family) ask by voice or text and get a spoken + written answer such as *"I last saw your keys on the kitchen counter beside the fruit bowl at 2:10 PM."*

### In v1 (demo)
| Feature | Status |
|---|---|
| Caregiver names rooms; walkthrough builds room references | LOCKED |
| Phone camera (handheld or chest-mounted, simulating glasses) streams 1 candidate frame/s | LOCKED |
| Item sightings (open-ended: any item Qwen recognizes) with room, location phrase and time | LOCKED |
| Voice/text question → "last seen" answer, shown and spoken | LOCKED (voice design pending Ade's sign-off) |
| "Those aren't mine / it's not here" → offer the **next distinct match**; history is never hidden or deleted | AGREED (matches vision + voice docs) |
| Active capture sessions (start/stop on the phone) | AGREED |

### Out of v1
People/face recognition, personal memories, accounts and multi-device sharing, wake word, live navigation/ARKit/SLAM, YOLOE. See §16.

### Answer honesty rule (LOCKED)
- Always say **when** the item was seen. Never claim it is there **now**.
- Unknown room or location → say so; never guess.
- A sighting does not prove ownership, that the wearer put the item down, or that it is still there (from `COMPUTER_VISION.md`).
- Search ranks **requested attributes first, then capture time**: an older sighting of red glasses beats a newer sighting of black glasses when the user asked for red.
- The answer sentence for "where is X" is **built from the stored sighting by a template**, not written freely by an LLM. (In our benchmark the LLM added "They haven't been moved since then" and "They might still be there" — exactly what we must not say.)

---

## 2. System architecture

### 2.1 Topology (PROPOSED)

```
┌──────────────── Phone (Expo / React Native) ───────────────┐
│  Session start/stop; camera 1 fps → upload, delete cache   │
│  Ask button    →  native speech (primary) / record audio   │
│                   (Whisper fallback) / typed                │
│  Answer        →  show text + expo-speech (TTS)            │
│  Setup         →  create rooms, walkthrough capture         │
└───────────────┬────────────────────────────────────────────┘
                │ HTTPS, Bearer demo token
                ▼
┌──────────── Backend: FastAPI on Modal (CPU, public URL) ────┐
│  /vision/sessions, /vision/frames → screening → queue       │
│  /assistant/query → parse → DB lookup → template answer     │
│  /rooms, /observations, /health, /vision/status             │
│  Only component that writes to the database                 │
└──────┬──────────────────────────────────────┬───────────────┘
       │ internal .remote() calls              │ service key (Modal secret)
       ▼                                       ▼
┌──── Modal GPU functions (not public) ───┐  ┌──── Supabase ─────────┐
│ vision.analyze_frame  Qwen3-VL-4B       │  │ Postgres (+pgvector?) │
│ vision.embed          DINOv2 ViT-S/14   │  │ rooms, references,    │
│ speech.transcribe     Whisper large-v3  │  │ sightings, sessions,  │
│ llm.parse_question    (see §4.3)        │  │ conversations, ...    │
│ Modal Volume: model weights + caches    │  │ NO images             │
└─────────────────────────────────────────┘  └───────────────────────┘
```

### 2.2 Principles
| Principle | Why |
|---|---|
| **Phone talks only to the backend** | One public surface; no secrets on the phone; models swappable without app rebuilds |
| **Model calls are internal, not public endpoints** (AGREED) | The phone sends a frame once; the backend alone enforces the Qwen cap, validates JSON and applies the merge rule. Public model endpoints would make the phone coordinate several calls per frame and let anyone with the URL write fake sightings or burn GPU credits |
| **GPU functions return JSON, never write to the DB** | One place validates and writes; easy to mock |
| **Vision observes, memory remembers, assistant answers** | Three separate layers with one contract between each |
| **Mock first** | Every internal function has a mock with the same signature so nobody blocks anyone |
| **No images persisted** | Privacy and storage (see §8.5, §9) |
| **Config selects providers** (`VISION_PROVIDER=modal|mock`, `STT_PROVIDER=modal|mock`, ...) | Swap implementations without code changes |

### 2.3 Data flows

**A. Object memory (continuous)**
```
POST /vision/sessions (start) → session_id
phone frame (1/s) → POST /vision/frames {session_id, frame_id, captured_at, image} (202)
  → screening: blur/duplicate/anchor decision
  → if selected: bounded queue (cap 10 Qwen calls/min)
  → internal analyze_frame: DINOv2 room match + Qwen3-VL JSON sightings
  → backend validates JSON → merge rule → INSERT/UPDATE sightings → frame bytes dropped
POST /vision/sessions/{id}/stop → queue drains for that session
```

**B. Question (on demand)**
```
native transcript (text) | audio → Whisper | typed text
  → POST /assistant/query → LLM parse → strict {intent, item, attributes}
  → search sightings: attributes first, then capture time; skip ones already offered in this conversation
  → template answer + sources → phone shows + speaks it
```

**C. Room setup (once per room)**
```
POST /rooms {name} → room_id → walkthrough images → POST /rooms/{id}/reference-frames
  → DINOv2 embeddings (384-dim) stored → images dropped
```

---

## 3. Hosting and compute (Modal)

### 3.1 Decision (LOCKED)
**Modal** hosts the backend and all models. **L4 for development, L40S for the demo.**

### 3.2 Why Modal (compared options)
| Option | Verdict | Reason |
|---|---|---|
| **Modal** | ✅ Chosen | $30/month free credits, per-second billing, GPUs on demand, Python-native, public HTTPS endpoints, Volumes for weights; tested end-to-end today |
| Beocat (K-State HPC) | ❌ Excluded for now | Outbound-only networking → needs a polling worker pattern; jobs killable; Slurm/Apptainer overhead; no jobs running. Beocat's data policy says it is unequipped for personally identifiable information, so it is **not** an approved fallback for household video (`COMPUTER_VISION.md`); a verbal admin OK for demo face data needs a written source |
| DigitalOcean droplet (existing) | ❌ For models | 1 shared vCPU, 1 GB RAM (~200 MB free), no GPU, no swap, no Docker, only port 22, hosts other projects |
| Render ($7) | ❌ | CPU only; can't run the models |
| Groq (hosted) | Emergency fallback only | Free tier ~20 RPM / 2,000 req/day Whisper; vision enterprise-only; weaker "we built it" story |
| OpenRouter / OpenAI | ❌ | Paid per call; "wrapper" perception; team rejected OpenAI |
| Laptop (local) | Dev only | Not reachable / reliable for demo |

### 3.3 GPU choice
| GPU | Price | Memory | Use |
|---|---|---|---|
| L4 | ~$0.80/h | 24 GB | Development, functional tests |
| L40S | ~$1.95/h | 48 GB | Demo/judging; ~2× faster, room for all models in one container |

Billing is per second **while a container exists** (including idle time inside `scaledown_window`).

### 3.4 Container settings
| Setting | Dev | Demo | Meaning |
|---|---|---|---|
| `scaledown_window` | 60 s | 300–600 s | Idle time before shutdown |
| `min_containers` | 0 | 1 (only during judging) | Keeps one warm → no cold start |
| `max_containers` | 1 | 1 | Hard cap on parallel GPUs = cost cap |
| `@modal.concurrent(max_inputs=16)` | ✓ | ✓ | Many requests share one container (vLLM batches them) |
| `timeout` | 1800 s | 1800 s | Per call |

### 3.5 Serving mode (measured, LOCKED)
- **vLLM in server mode** (`vllm serve` inside the container, OpenAI-compatible API on localhost) with continuous batching. Solves queueing when several people ask at once.
- **`--enforce-eager`** halves model load time (LLM load 74 s → 34 s on L40S). Torch compile cache gave no benefit.
- Load **vLLM before Whisper** in-process (CUDA init order issue seen in testing).
- Weights and caches on **Modal Volume** (`HF_HOME=/cache/hf`, `VLLM_CACHE_ROOT=/cache/vllm`, Whisper in `/cache/whisper`). Volume: $0.09/GiB/month, first 1 TiB free → effectively free. Existing bench volume `second-look-bench-cache` kept.

### 3.6 Container layout (PROPOSED, OPEN until memory test)
| Option | Pros | Cons |
|---|---|---|
| **One GPU container** with Qwen3-VL-4B + DINOv2-S + Whisper (+ text LLM if separate) | One warm container = one bill; simplest | Must fit memory; vision load competes with Q&A latency |
| Two containers (vision / voice) | Isolation; Q&A never waits on vision | Two warm GPUs = ~2× cost |

Recommendation: **one container on L40S for the demo**, with `gpu-memory-utilization` split per vLLM engine; re-measure after the vLLM ≥0.11 upgrade. If Qwen3-VL-4B also handles text Q&A (§4.3), only one vLLM engine is needed.

### 3.7 Version pins
Proven today (Qwen2.5 text LLM + Whisper):
```
base image: nvidia/cuda:12.8.1-cudnn-runtime-ubuntu22.04, Python 3.12
apt: build-essential            # Triton needs a C compiler
vllm==0.10.1.1                  # unpinned → CUDA driver init failure
transformers>=4.55,<4.57        # newer → Qwen2Tokenizer attribute error
faster-whisper==1.1.1
av<14                           # newer → av.open() metadata_errors error
modal client 1.7.0
```
**OPEN:** Qwen3-VL requires **vLLM ≥ 0.11.0** (Qwen's repo). The whole pin set must be re-solved and re-tested together (vLLM, torch, transformers, faster-whisper, av). Do this once, after the model set is final.

---

## 4. Models: choices, versions, measured performance

### 4.1 Model roster
| Job | Model | License | Status |
|---|---|---|---|
| Item discovery + location phrase | **Qwen3-VL-4B-Instruct** | Apache-2.0 | LOCKED (vision owner) |
| Room recognition | **DINOv2 ViT-S/14** (384-dim) | Apache-2.0 | LOCKED |
| Speech-to-text fallback | **faster-whisper large-v3** (`int8_float16`, beam 1, VAD on) | MIT | LOCKED as fallback |
| Speech-to-text primary | Phone's native recognizer (Apple Speech / Android) | Platform | LOCKED pending Ade's test |
| Question parsing / non-template replies | Qwen2.5-7B-Instruct-AWQ (benchmarked) **or** Qwen3-VL-4B reused | Apache-2.0 | OPEN (§4.3) |
| Text-to-speech | `expo-speech` on the phone | Platform | LOCKED |
| Brief-glimpse trigger | YOLOE | AGPL-3.0 | Deferred to v2 |

### 4.2 Measured voice-loop performance (Modal, 7 s spoken question)
**Round 1 — in-process vLLM (Qwen2.5-7B-AWQ) + Whisper**
| | L4 | L40S |
|---|---|---|
| Warm total | 1.51–1.54 s (STT 0.75, LLM 0.56 @ 48 tok/s, network 0.20) | 0.86–0.88 s |
| Cold start | 145 s (LLM 123, Whisper 7) | 87 s (LLM 74, Whisper 4.7) |
| 3 simultaneous | 3.6 / 5.5 / 7.9 s (queued) | 2.4 / 3.2 / 4.1 s |
| GPU memory used | 15.5 / 23 GB | 28.6 / 46 GB |

**Round 2 — vLLM server mode, L40S**
| Variant | Cold start | Warm | Concurrency |
|---|---|---|---|
| A: first run | 152 s | — | — |
| B: cached | 86 s (LLM 74) | — | — |
| **C: `--enforce-eager`** | **46 s** (LLM 34, Whisper 5.3) | **~0.6 s** (STT 0.28 + LLM 0.24) | 3 at once: 1.9/2.3/2.5 s; 5 at once: all ≤ ~2.6 s |

Takeaways: target of <2 s answers is met on both GPUs warm; server mode fixes queueing; cold start is acceptable because the demo keeps one container warm.

### 4.3 Text LLM for the question parser: separate model or reuse Qwen3-VL-4B? (OPEN)
The parser is **LLM-first** (AGREED, §5.4); which model runs it is still open.
| | Separate Qwen2.5-7B-AWQ | Reuse Qwen3-VL-4B for text |
|---|---|---|
| Measured | Yes (above) | No |
| GPU memory | +~5–8 GB, second vLLM engine | None extra |
| Load time | +34 s | 0 |
| vLLM versions | Must also run on ≥0.11 | One engine |
| Quality for parsing | Known OK | Unknown; likely sufficient (task is tiny) |

Recommendation: **test reuse first.** The LLM's job is small and strictly bounded: return `{intent, item, attributes}` as schema-forced JSON (§5.4). A rules/alias parser is the fallback when the LLM is down or its output fails validation.

### 4.4 Vision performance (OPEN — not yet measured)
Estimates only: ~2–4 s per selected frame on L4 with Qwen3-VL-4B. Must measure seconds/frame, sustained frames/min, small-item recall, location accuracy, JSON validity (§12.2).

---

## 5. Voice: speech-to-text, question handling, spoken answers

Primary source: [`VOICE_AUDIO.md`](VOICE_AUDIO.md). This section summarizes it and adds integration details.

### 5.1 Input paths (from `VOICE_AUDIO.md`)
| Path | What the user does | Runs where | Needs |
|---|---|---|---|
| **Native speech** (candidate primary) `expo-speech-recognition`, `en-US`, on-device required when supported | Tap Ask → Listening → Done; submit once on the final transcript | Phone | Development build; must pass the phone test (§12.1) |
| **Server Whisper** | Tap Ask, speak, tap Done; `expo-audio` records, clip uploads to Whisper large-v3 on Modal | Modal GPU | Works in Expo Go; reachable backend |
| **Keyboard dictation / typed** | Keyboard mic or typing, tap Search; sent as `input_mode: "typed"` | Phone | Always available |
| Output | `expo-speech` reads the backend's answer text aloud; same text shown in chat | Phone | — |

Voice-owner rules carried over:
- Server Whisper: **tell the user their question audio will be uploaded**, and delete temporary recordings after each attempt.
- Native speech: recording persistence off; if it fails with no saved clip, **offer to record again or type**. Microphone permission denied → go straight to typing.
- **End microphone capture before speaking the answer.**

### 5.2 Speech adapter (PROPOSED, not in `VOICE_AUDIO.md`; pending Ade)
One interface (`start`, `stop`, `onPartial`, `onFinal`, `onError`); `getSpeechInput()` picks native if the module is present and permitted, else server Whisper. The native import is **guarded** (try/require) so Expo Go never crashes. On native failure the adapter **offers** record-again (Whisper) or typing, per the voice doc; it does not switch silently.

### 5.3 Session behavior (from Ade's proposal, LOCKED)
- Tap to listen; `continuous: false`, `interimResults: true`; partials shown on screen only.
- Submit only on `isFinal`; **Done** button calls `stop()`; plan for Apple's ~1-minute limit.
- `recordingOptions.persist` off — no audio saved on the native path; backend receives text only.
- Fallback copy: "Please type your question." / "I couldn't check the last sighting right now." (**preserve the question for retry**)
- No wake word in v1.

### 5.4 Question handling on the backend (AGREED: LLM-first; template wording PROPOSED)

**Parser: LLM first, strict output (AGREED).** The integration owner chose LLM-first; `VOICE_AUDIO.md` currently says rules first, so this needs the voice owner's agreement (§19). The LLM may return **only** this JSON, forced by guided decoding and validated with Pydantic; anything else is rejected and the rules/alias parser runs instead:

```json
{
  "intent": "find_item | identify_person | unknown",
  "item": "wallet | null",
  "attributes": ["red"]
}
```
| Field | Rule |
|---|---|
| `intent` | One of three enum values; nothing else |
| `item` | Lowercase singular noun (≤ 3 words) **copied from the question**, then mapped through `item_aliases`; `null` if no item is named. Never an item the user didn't say |
| `attributes` | 0–3 short lowercase words **copied from the question** (color, material, owner word like "car" in "car keys"); no inferred attributes |
| No other fields | No free text, no answer, no confidence, no locations |

`needs_clarification` is computed by the backend, not the LLM: `true` when `intent = find_item` and `item = null`, or `intent = unknown`.

**Answer flow**
```
find_item → search sightings for item (+ aliases), rank by attribute match, then capture time,
            skipping sightings already offered in this conversation
          → template (wording PROPOSED, see §19 C1 on "your"):
              "I last saw {item}{ with detail} {location} in the {room} at {time}."
              - room null     → "I last saw {item} {location} at {time}, but I'm not sure which room."
              - location null → "I last saw {item} in the {room} at {time}."
              - no sighting   → "I haven't seen {item} yet."
              - queue busy    → append "I'm still checking the last minute of video."
identify_person → "I can't recognize people yet." (v1)
needs_clarification → short follow-up question ("Which item do you mean?")
"Those aren't mine" / "It's not here" → offer the next distinct match; if none, say so.
              Nothing is hidden or deleted (AGREED, matches both owner docs).
```
- Typed and spoken versions of the same question must return **identical** answers.
- Naming two items is **not** a reason to clarify: "I found my keys, but where's my wallet?" → wallet (from `VOICE_AUDIO.md`).
- A parser miss prompts clarification, never "the camera hasn't seen it."
- Time formatting: `VOICE_AUDIO.md` says the phone formats the time in its locale, including the day for older sightings. **OPEN (§19):** backend returns `seen_at` and the phone fills the time into the sentence, or the backend formats it.

### 5.5 Build/platform facts (verified, cited in Expo docs)
| | iPhone | Android |
|---|---|---|
| Expo Go | Runs from any OS, no Mac | Same |
| Native speech in Expo Go | ❌ dev build required | ❌ dev build required |
| Local dev build | Mac + Xcode (free Apple ID, 7-day profile) | Android Studio on Windows/Mac/Linux |
| Cloud build (EAS) | No Mac, but paid Apple membership ($99/yr) to install | No Mac, no paid account (APK) |
| End users | Install the finished app; never need Xcode/Studio/Expo Go | Same |

---

## 6. Vision pipeline (Option B, locked v1)

Primary source: [`COMPUTER_VISION.md`](COMPUTER_VISION.md). Integration-relevant summary; where they differ, the vision doc wins.

### 6.1 Agreed pipeline
| Step | Decision |
|---|---|
| Session | Capture runs only inside an **active capture session** started and stopped on the phone (AGREED). No background capture is assumed |
| Capture | `expo-camera`, **1 candidate/s**, ~640 px JPEG (~50–80 KB). Upload, then **delete the cache file immediately** (v1 exception to memory-only). Cleanup after a failed upload or app interruption is **unverified** |
| Screening (server) | OpenCV on small copies: sharpness, change across the whole scene **and in smaller regions**, group near-duplicates and favor the sharpest. ~0.02–0.05 s/frame (unverified estimate) |
| Selection | **Fixed 10 s anchor** + clear, changed views between anchors; extra views never reset the anchor timer |
| Queue | Bounded; **cap 10 Qwen calls/min** to start; under load skip a duplicate anchor before dropping a clear new view |
| Room | DINOv2-S embedding vs room references: cosine similarity, best room vs next-best **different room**, agreement across recent views → `room_id` or unknown; reported as `room_match_score` (similarity, not probability). Thresholds, reference counts and refresh limits are **open** |
| Reference refresh | Add a limited number of recent views only when several views still strongly match the caretaker-confirmed references; automatic matches alone never relabel a room; caretaker can rescan one room |
| Items | Qwen3-VL-4B, one call per selected frame → 0..n sightings, **schema-forced JSON** (guided decoding), validated before saving; valid format ≠ verified item |
| Persistence | Structured sightings only. **No images, thumbnails, or image URLs**. No image bytes in logs or disk retries |
| Merge | Only a clear repeat: same item + same room + same location text within one continuous glance (≤ ~60 s) → refresh `last_seen_at`. Time alone does not prove continuity; **two missing locations never match**; a late result never moves `last_seen_at` backward. Moved, ambiguous, lookalike or later glance → new row. Item out of view → history untouched |
| Join | Results are joined to the **frame and its `captured_at`**, not processing time (a kitchen frame analyzed after entering the bedroom is still a kitchen observation) |

### 6.2 Vision output contract (fields agreed; nesting and units OPEN, per `COMPUTER_VISION.md`)
```json
{
  "frame_id": "uuid",
  "session_id": "uuid",
  "captured_at": "2026-12-05T14:10:00-06:00",
  "room_match_score": 0.91,
  "sightings": [
    {
      "item": "keys",
      "detail": "blue key ring",
      "room_id": "uuid | null",
      "location": "on the counter beside the fruit bowl | null",
      "bbox": [x1, y1, x2, y2]
    }
  ]
}
```
| Field | Status |
|---|---|
| `frame_id`, `captured_at`, `sightings`, `item`, `detail`, nullable per-sighting `room_id` and `location` | Agreed (vision doc) |
| `session_id` | Added with capture sessions (AGREED) |
| `room_match_score` | Name and meaning agreed; **nesting (frame vs sighting) and behavior when no match is available OPEN**. Shown at frame level as in the vision doc |
| `bbox` | Optional; order `[x1, y1, x2, y2]`; **units OPEN** (integration suggests normalized 0–1) |
| `detail` | Leave blank when unclear |
| Confidence | No invented Qwen confidence score |

An empty `sightings` list is valid; a failed request is different from an empty list.

### 6.3 Integration responsibilities
| Who | Does |
|---|---|
| Vision owner | `analyze_frame`, `embed`, screening + selection logic, Qwen prompt/schema, normalization, merge-rule spec, mocks, example I/O |
| Integration (me) | `/vision/sessions`, `/vision/frames`, `/observations` routes, queue/cap enforcement, DB writes, `frames_log`, `/vision/status`, Modal deployment, cost limits |
| Frontend | Session start/stop, capture loop, upload, cache deletion, `frame_id` generation, retry with same id |

### 6.4 Known limitation (accepted)
A skipped glimpse cannot be recovered: keys visible for two seconds can be missed because of blur, screening, queue pressure, or Qwen overlooking them. Clutter can hide items; an omission is not evidence an item disappeared. Mitigation in v2: YOLOE trigger (§16).

---

## 7. Backend API

> **All routes and shapes in this section are recommendations, subject to change.** Route names follow `COMPUTER_VISION.md` (AGREED). Model work stays behind internal calls (AGREED, §2.2).

### 7.1 Conventions (PROPOSED)
| Rule | Detail |
|---|---|
| Base path | `/api/v1` |
| Framework | FastAPI on Modal (`@modal.asgi_app()`), Pydantic v2 models in `shared/schemas/` |
| Auth v1 | `Authorization: Bearer <DEMO_TOKEN>` (Modal secret); single household |
| Errors | `{"error": {"code", "message", "request_id"}}`; codes `INVALID_INPUT`, `INVALID_MEDIA`, `NOT_FOUND`, `SESSION_CLOSED`, `MODEL_UNAVAILABLE`, `TIMEOUT`, `QUEUE_FULL`, `INTERNAL` |
| IDs | UUIDs; `frame_id` client-generated (idempotent retries); `session_id`, `room_id`, `sighting_id` server-generated |
| Time | ISO 8601 with offset; DB `timestamptz` |
| Unknowns | `null`, never guessed |
| Evolution | Additive only within v1; clients ignore unknown fields; breaking → `/api/v2` |
| Docs | OpenAPI at `/docs`; TypeScript types generated for the app |
| CORS | Allow app origins (Expo dev URLs) |
| Limits | Frame ≤ 300 KB, audio ≤ 60 s / 2 MB, text ≤ 500 chars |

### 7.2 Public endpoints (recommended)
| # | Method | Path | Purpose | Owner |
|---|---|---|---|---|
| 1 | GET | `/health` | DB, GPU warm/cold, active config | Integration |
| 2 | POST | `/rooms` | Create caretaker-named room → `{room_id, name}` | Integration |
| 3 | GET | `/rooms` | List rooms with `reference_count` | Integration |
| 4 | PATCH | `/rooms/{room_id}` | Rename (ID and earlier sightings unchanged) | Integration |
| 5 | DELETE | `/rooms/{room_id}` | Delete room + references; sightings keep `room_id = null` | Integration |
| 6 | POST | `/rooms/{room_id}/reference-frames` | Multipart walkthrough views → embeddings kept, images discarded → `{added, reference_count}` | Vision (logic) / Integration (route) |
| 7 | DELETE | `/rooms/{room_id}/reference-frames` | Clear references for a one-room rescan | Integration |
| 8 | POST | `/vision/sessions` | Start a capture session → `{session_id, started_at}` | Integration |
| 9 | POST | `/vision/sessions/{session_id}/stop` | End a session; queued frames still finish → `{session_id, ended_at, frames_received, frames_analyzed}` | Integration |
| 10 | GET | `/vision/sessions/{session_id}` | Session status (active/ended, counts) | Integration |
| 11 | POST | `/vision/frames` | Multipart `{session_id, frame_id, captured_at, image}` → 202 `{frame_id, status: queued|skipped_duplicate|skipped_blurry|dropped_queue_full, is_anchor}`. 409 `SESSION_CLOSED` if the session ended | Integration + Vision |
| 12 | GET | `/vision/status` | Queue depth, latest processed `captured_at`, Qwen calls last minute | Integration |
| 13 | GET | `/observations?item=&attributes=&limit=&cursor=` | Search sightings: attribute match, then capture time; paginated | Integration |
| 14 | GET | `/observations/{sighting_id}` | One sighting | Integration |
| 15 | POST | `/assistant/query` | JSON text **or** multipart audio → answer (§7.3) | Integration + Audio-AI |
| 16 | GET | `/conversations/{conversation_id}/messages` | History (stretch) | Integration |

**Deliberately not public (AGREED: internal calls):**
| Vision doc's proposed route | Handled instead by |
|---|---|
| `POST /vision/rooms/identify` | Internal `analyze_frame` (room match step) |
| `POST /vision/describe` | Internal `analyze_frame` (Qwen step) |
| `POST /observations` | Backend writes sightings itself after validating `analyze_frame` output; no public write route |

**Removed after review:** `POST /sightings/{id}/feedback` and `DELETE /sightings/{id}`. "Those aren't mine / it's not here" is a follow-up question in `/assistant/query` that returns the next distinct match; nothing is hidden or deleted (AGREED).

### 7.3 `/assistant/query`
Request (JSON): `{"text": "...", "input_mode": "native_text | typed", "conversation_id": "uuid | null"}`
Request (multipart): `audio=<file>` with its actual MIME type, `conversation_id` → `input_mode = whisper_audio`.
A follow-up such as "Those aren't mine" sent with the same `conversation_id` returns the next distinct match.

Response:
```json
{
  "request_id": "uuid",
  "conversation_id": "uuid",
  "transcript": "I found my keys, but where's my wallet?",
  "input_mode": "native_text | whisper_audio | typed",
  "intent": "find_item | identify_person | unknown",
  "item": "wallet",
  "attributes": [],
  "answer": "I last saw your wallet on the living room couch at 3:10 PM.",
  "sources": [{"type": "sighting", "id": "uuid", "seen_at": "2026-12-05T15:10:00-06:00"}],
  "has_more_matches": true,
  "needs_clarification": false,
  "still_processing": false
}
```
`transcript`, `answer`, `sources`, `needs_clarification` match `VOICE_AUDIO.md`; the other fields are additive. Answer wording ("your") and who formats the time are OPEN (§19).

### 7.4 Internal function interfaces (backend → Modal, recommended)
```python
analyze_frame(image: bytes, frame_id: str, captured_at: datetime, refs_version: str) -> FrameResult
#   FrameResult = the §6.2 contract (room match + Qwen sightings, joined on the frame)
embed(images: list[bytes]) -> list[list[float]]              # 384-dim each (DINOv2-S)
transcribe(audio: bytes, mime: str) -> {"text": str, "duration_s": float, "stt_ms": int}
parse_question(text: str, known_items: list[str]) -> {"intent": str, "item": str | None, "attributes": list[str]}
#   LLM-first, schema-forced and validated; on failure the rules/alias parser returns the same shape
```
Each ships with a mock returning fixed, realistic data. The earlier `chat()` function is dropped: all v1 answers come from templates.

### 7.5 Queue implementation (PROPOSED)
- In-process `asyncio.Queue` inside the backend container (single container, `max_containers=1`) with a token bucket for the per-minute cap. Simplest; state loss on restart is acceptable (frames are disposable).
- Alternative if the backend scales out: `modal.Queue` / `modal.Dict`. Not needed for v1.

---

## 8. Database and storage

> **Recommendation, subject to change.** This is a draft schema, not final. Logical records follow `COMPUTER_VISION.md` (`Rooms`, `RoomReferences`, sightings); exact columns are an integration decision.

### 8.1 Choice (PROPOSED)
**Supabase Postgres** (free tier: 500 MB DB, 1 GB file storage, pauses after 7 days idle). Accessed only by the backend with the service key stored as a Modal secret. Schema managed as SQL migrations in `supabase/migrations/`. No Supabase Auth/Realtime in v1.

Why not alternatives: SQLite can't be shared across teammates/containers; Modal Dict isn't queryable; self-hosted Postgres costs time.

### 8.2 Draft schema
```sql
create extension if not exists vector;   -- optional, see 8.3

create table rooms (
  room_id     uuid primary key default gen_random_uuid(),
  name        text not null,
  created_at  timestamptz not null default now(),
  deleted_at  timestamptz
);

create table room_references (
  ref_id      uuid primary key default gen_random_uuid(),
  room_id     uuid not null references rooms(room_id) on delete cascade,
  embedding   vector(384) not null,          -- or real[] if no pgvector
  source      text not null default 'caregiver' check (source in ('caregiver','auto')),
  model       text not null default 'dinov2-vits14',
  created_at  timestamptz not null default now()
);

create table capture_sessions (             -- AGREED feature: active capture sessions
  session_id      uuid primary key default gen_random_uuid(),
  started_at      timestamptz not null default now(),
  ended_at        timestamptz,               -- null = active
  frames_received integer not null default 0,
  frames_analyzed integer not null default 0
);

create table frames_log (                    -- no image data, ever
  frame_id      uuid primary key,            -- client-generated, idempotency
  session_id    uuid not null references capture_sessions(session_id),
  captured_at   timestamptz not null,
  received_at   timestamptz not null default now(),
  status        text not null,               -- queued|skipped_duplicate|skipped_blurry|dropped_queue_full|processed|failed
  is_anchor     boolean not null default false,
  processing_ms integer,
  model         text,
  error         text
);

create table sightings (
  sighting_id      uuid primary key default gen_random_uuid(),
  frame_id         uuid references frames_log(frame_id),
  captured_at      timestamptz not null,     -- first seen in this glance
  last_seen_at     timestamptz not null,     -- updated by merge rule
  item             text not null,            -- normalized lowercase
  item_raw         text,                     -- as Qwen said it
  detail           text,
  room_id          uuid references rooms(room_id) on delete set null,
  room_match_score real,
  location         text,
  bbox             real[4],
  model            text,
  created_at       timestamptz not null default now()
);                                           -- no "hidden" flag: history is never hidden (AGREED)
create index sightings_item_time on sightings (item, last_seen_at desc);
-- room_match_score placement (frame vs sighting) and bbox units are OPEN (§6.2)

create table item_aliases (                  -- "eyeglasses" -> "glasses"
  alias  text primary key,
  item   text not null
);

create table conversations (
  conversation_id uuid primary key default gen_random_uuid(),
  created_at      timestamptz not null default now()
);

create table messages (
  message_id      uuid primary key default gen_random_uuid(),
  conversation_id uuid not null references conversations(conversation_id) on delete cascade,
  role            text not null check (role in ('user','assistant')),
  text            text not null,
  input_mode      text,                      -- native_text|whisper_audio|typed
  intent          text,
  item            text,
  attributes      text[],
  sources         jsonb,                     -- sightings offered; used to skip them on "Those aren't mine"
  stt_ms          integer,
  total_ms        integer,
  created_at      timestamptz not null default now()
);
```

### 8.3 Room embeddings: pgvector vs in-memory (OPEN)
One house ≈ 5 rooms × ~15 refs = ~75 vectors. Matching in numpy in the GPU container is microseconds. **Recommendation:** store in Postgres (pgvector or `real[]`), load all into memory on container start and on a `refs_version` change (bumped whenever references change). pgvector search is unnecessary at this scale but harmless.

### 8.4 Merge rule (backend applies it, vision owner defines "same location")
```
on new sighting s:
  if s.location is null or s.room_id is null: INSERT new row      # two missing values never match
  candidate = latest row with same item, same room_id,
              same normalized location, same session (one continuous glance),
              last_seen_at >= s.captured_at - 60 s
  if candidate: UPDATE last_seen_at = greatest(last_seen_at, s.captured_at)   # never backward
  else:         INSERT new row
```
Retried frames (same `frame_id`) are ignored, so a batch is never duplicated. Time alone does not prove a continuous glance; the vision owner defines any extra continuity check.
Normalization of location: lowercase, strip articles/punctuation. Fuzzy match is OPEN.

### 8.5 Storage budget
| Data | Size | Per day (8 h wear) |
|---|---|---|
| Frames (not stored) | 50–80 KB each | 0 |
| frames_log rows | ~150 B | ~4 MB at 1 fps (prune after 24 h or log selected frames only) |
| Sightings (deduplicated) | 300–500 B | ≤ ~1 MB |
| Room references | 384 × 4 B ≈ 1.5 KB | one-time ~120 KB |
| Messages | ~500 B | negligible |
Storing every frame would be ~216 MB/hour and fill the free tier in under 5 hours — rejected.

### 8.6 Operations
- `scripts/seed.py`: demo rooms + sightings so voice work never waits on vision.
- `scripts/reset.py`: wipe sightings/frames_log before judging.
- Keep-alive: query `/health` daily so the free project doesn't pause.
- Retention: keep all sightings for the demo; prune `frames_log` older than 24 h.

---

## 9. Privacy and data handling

| Data | Where | Retention |
|---|---|---|
| Camera frames | Server memory only; phone cache file deleted after upload | Seconds |
| Room walkthrough images | Memory during embedding | Seconds; only embeddings kept |
| Native speech audio | Never leaves the phone (on-device mode), not persisted | None |
| Whisper fallback audio | Uploaded, transcribed in memory | Seconds |
| Transcripts, answers, sightings | Supabase | Demo duration |
| Secrets (Supabase key, demo token, HF token) | Modal secrets / local `.env` | Never in repo or app |

Rules: no image bytes in logs, errors or retries; demo data only from consenting team members; Whisper path tells the user their audio is uploaded; repo `.gitignore` already blocks media, model weights and `.env`. `EXPO_PUBLIC_*` values are readable in the app bundle — never secrets.

**OPEN (hosting owner):** Modal still *processes* household frames, including people who walk into view, even though nothing is kept. Confirm this is acceptable under Modal's terms and the team's consent rules. The phone cache is a brief v1 exception to "never on disk"; cleanup after a failed upload or interruption is unverified.

---

## 10. Repository, environments and team workflow

### 10.1 Proposed layout
```
second-look/
├─ AGENTS.md                 # rules for every coding agent (to write)
├─ README.md
├─ docs/                     # design docs (this file, COMPUTER_VISION.md, ...)
├─ app/                      # Expo app (TypeScript)
│  ├─ app.json               # plugins, permissions, neutral bundle ids
│  ├─ src/api/               # generated types + client
│  ├─ src/speech/            # speech adapter
│  └─ src/camera/            # capture loop
├─ backend/                  # FastAPI + Modal deploy
│  ├─ app/routes/  app/services/  app/providers/{mock,modal}/
│  ├─ modal_app.py
│  └─ requirements.txt (pinned)
├─ workers/                  # Modal GPU functions
│  ├─ vision/   speech/   llm/
│  └─ requirements.txt (pinned, matches image)
├─ shared/schemas/           # Pydantic models = single source of truth
├─ supabase/migrations/
├─ scripts/                  # seed, reset, gen-types, benchmarks
└─ .env.example
```

### 10.2 Environment rules (LOCKED for Expo, PROPOSED for Python)
| Area | Rule |
|---|---|
| Expo native folders | Don't commit `ios/`/`android/`; regenerate with `npx expo prebuild` |
| Signing | Stays local in Xcode; neutral `bundleIdentifier` |
| JS deps | Commit `package.json` + lockfile; add with `npx expo install`; pin Node in `.nvmrc` |
| Python | One venv per service (`backend/.venv`, `workers/.venv`), pinned `requirements.txt`, Python 3.12 |
| Modal images | Built from the same pinned requirements; never `pip install` unpinned |
| Config | `.env` locally, Modal secrets in cloud, `.env.example` committed |
| Native rebuild | Only when native deps/permissions/plugins change; JS reloads via Metro |

### 10.3 Workflow (PROPOSED)
- `main` protected; feature branches `feat/<area>-<short>`; PRs reviewed by one teammate (or an agent review + owner approval when time-pressed).
- Contracts (`shared/schemas`, migrations, API paths) change only via PR tagged for the integration owner.
- CI (GitHub Actions, free): lint + unit tests + schema/type generation check. No GPU in CI.
- Commit small and often; no media, weights, recordings or secrets.

---

## 11. Cost model and spending controls

### 11.1 Free resources
| Service | Free allowance |
|---|---|
| Modal | $30/month credits |
| Modal Volume | First 1 TiB free |
| Supabase | Free tier (500 MB DB) |
| Expo Go / local builds | Free |
| GitHub Actions | Free tier |

### 11.2 Estimated Modal spend
| Activity | GPU | Hours | Cost |
|---|---|---|---|
| Benchmarks to date | L4 + L40S | — | a few dollars |
| Development (on-demand, scales to zero) | L4 | ~6–8 | ~$5–6.50 |
| Vision tests (proof test + cap test) | L4 | ~1–2 | ~$1–2 |
| Demo warm (rehearsal + judging) | L40S | ~3–4 | ~$6–8 |
| Backend CPU container | CPU | — | cents |
| **Total** | | | **~$15–20 of $30** |

### 11.3 Controls
- `max_containers=1` on every GPU function.
- `min_containers=0` except during judging; short `scaledown_window` in dev.
- Hard workspace spending limit in the Modal dashboard below $30 (OPEN: confirm setting exists and set it).
- Auto-stop guard on test scripts (stop app on repeated runner failure — a crash-loop cost ~$0.10 earlier).
- Qwen cap (10/min) bounds vision GPU work even under a frame flood.

---

## 12. Testing and experiments

### 12.1 Voice decision test (on demo phone, run by Ade)
12–15 utterances (quiet / noisy / slow with pause), one with networking off, one with camera preview open. App logs end-of-speech → final-transcript delay. Same clips run through Whisper for comparison.
**Native stays primary if:** item word correct ≥ ~90%, median delay ≤ ~1 s, works offline, works with camera open. Else Whisper primary (no code change).

### 12.2 Vision proof test (on Modal L4)
15–20 real photos with hand-labeled ground truth (keys, glasses, wallet, phone, remote, mug; clean/cluttered; one held in hand; one through a doorway).
Measure: per-item recall, invented items, surface accuracy, seconds/frame, JSON validity.
**Proposed pass bar (integration suggestion only; `COMPUTER_VISION.md` notes no threshold was agreed):** recall ≥ ~80%, surface accuracy ≥ ~70%, ≥ 3 frames/min sustained. Failing small-item recall → reconsider YOLOE (v2) earlier. Include the vision doc's planning cases: doorway transition, similar bedrooms, 2-second key glimpse, glasses carried past a desk, lookalike items, late/retried frames.

### 12.3 Qwen cap test
Same walkthrough at **10, 5, 3 calls/min**. Compare recall, capture→searchable delay, GPU cost per hour; bandwidth/battery unchanged (capture stays 1 fps). **Pick the lowest cap with recall within ~5% of 10/min.**
**Capacity issue (from `COMPUTER_VISION.md`, OPEN):** 6 anchors are scheduled per minute, so caps of 5 and 3 cannot analyze every anchor even with no extra views. Priority among distinct anchors at the cap must be decided before this test. Also define "within ~5%" (relative vs percentage points).

### 12.4 Runtime upgrade test
Rebuild the Modal image on vLLM ≥0.11 with Qwen3-VL-4B + DINOv2 + Whisper (+ text LLM or reuse). Measure load time, memory, warm latencies, concurrency — same harness as round 2.

### 12.5 End-to-end checks
| Check | Pass |
|---|---|
| Seeded sighting → voice question → spoken answer | Correct template sentence < 2 s warm |
| Walk past keys → ask | Sighting found with correct room |
| Typed vs spoken same question | Identical answer |
| Backend down | Phone shows fallback message, no crash |
| Expo Go teammate | Whisper path works |
| Doorway item | `room_id = null` or correct other room, never wear-room guess |

### 12.6 Camera + microphone together
First test on the demo phone: 1 fps capture running while native speech listens. Affects both features.

---

## 13. Build plan and timeline

| Phase | Target (Sat → Sun) | Deliverable |
|---|---|---|
| 0 | Now | Repo skeleton, AGENTS.md, schemas, `.env.example`, Supabase project + migrations, seed script |
| 1 | +2 h | Backend on Modal with mocks: `/health`, `/assistant/query` (text) against seeded sightings, template answers |
| 2 | +4 h | App: ask screen (typed + adapter), answer display + TTS, calls real backend |
| 3 | +6 h | `/rooms` + reference-frames (mock embed), `/vision/sessions` + `/vision/frames` → screening → queue → mock `analyze_frame` → sightings |
| 4 | +8 h | Runtime upgrade test; real DINOv2 + Qwen3-VL behind `/vision/frames`; Whisper fallback live |
| 5 | +10 h | Native speech dev build on demo phone; decision test; vision proof + cap tests |
| 6 | Night | End-to-end walkthrough, bug fixes, "Those aren't mine" → next distinct match |
| 7 | Sun 06:00–08:45 | Freeze, reset DB, warm L40S, rehearse demo, record backup video |

---

## 14. Risks and mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| vLLM ≥0.11 pin set breaks (CUDA/transformers/av) | Medium | High | Do the upgrade test early; fallback Qwen2.5-VL-7B-AWQ on proven 0.10.1.1 pins |
| Qwen misses small items / hallucinates | Medium | High | Proof test; template answers; next-distinct-match follow-up; YOLOE v2 |
| Qwen too slow (< 3 frames/min) | Low–Med | Med | L40S; lower resolution; cap test |
| Camera + mic conflict on iPhone | Unknown | High | Test first; Whisper path; pause capture while listening |
| Dev build / signing fails | Medium | Med | Whisper fallback in Expo Go |
| Cold start during judging | Low | High | `min_containers=1` from 30 min before judging |
| Credits exhausted | Low | High | Spending limit, `max_containers=1`, auto-stop |
| Venue Wi-Fi poor (1 fps upload) | Medium | Med | Lower capture to 0.5 fps; phone hotspot; recorded backup |
| Supabase paused / unreachable | Low | Med | Keep-alive; health check before demo |
| Teammate code diverges from contract | Medium | Med | Schemas as single source; contract PR rule; mocks |

---

## 15. Open items and owners

| # | Item | Owner |
|---|---|---|
| 1 | Re-pin and retest runtime on vLLM ≥0.11 with Qwen3-VL-4B | Integration |
| 2 | Which model runs the LLM-first parser (separate vs reuse Qwen3-VL-4B) | Integration + Audio-AI |
| 3 | One vs two GPU containers (after memory test) | Integration |
| 4 | Modal hard spending limit | Integration |
| 5 | Confirm demo phone; native speech decision test | Ade |
| 6 | Camera + mic concurrency | Ade + Vision |
| 7 | Vision proof test and cap test | Vision |
| 8 | Item naming: free text vs normalized + alias table owner | Vision + Audio-AI |
| 9 | "Same location" matching (exact vs fuzzy) | Vision |
| 10 | Supabase project creation, region, access | Storage |
| 11 | pgvector vs `real[]` | Storage |
| 12 | Conversation history scope | Ade + Integration |
| 13 | Soft vs hard delete | Integration |
| 14 | Ade's sign-off on the speech adapter (§5.2) and LLM-first parser (§5.4) | Ade |
| 15 | `room_match_score` nesting; `bbox` units | Vision + Integration |
| 16 | Answer wording: "your {item}" vs no ownership (§19 C1) | Vision + Ade |
| 17 | Who formats the time: phone vs backend (§19) | Ade + Integration |
| 18 | Anchor priority when the cap is below 6/min; meaning of "within ~5%" | Vision |
| 19 | Modal permission to process household frames | Integration |
| 20 | Phone cache cleanup after failed upload / interruption | Frontend |

---

## 16. Deferred (v2 and later)

| Item | Why deferred | Hook already in design |
|---|---|---|
| YOLOE trigger + cross-check | +2–4 h, AGPL, not needed for core loop | Optional `yoloe_confirmed` field; internal step in vision worker |
| On-phone screening (`react-native-vision-camera`), truly memory-only capture | Dev build + frame processors | `/vision/frames` unchanged; fewer uploads |
| Persistent object identity, removal detection, object-state tracking | Not needed for last-seen | Sightings stay independent |
| Automatic room naming / discovery without walkthrough | Scope | `rooms` table |
| 30-day retention cleanup | Optional per vision doc | Storage owner decides |
| People / face recognition | Scope, privacy | Reserved `/people`, `identify_person` intent |
| Personal memories | Scope | Reserved `/memories` |
| Accounts: one account per wearable, any number of devices/people query it, shared chat, no separate caregiver role | Time | Reserved `users`, `devices`; `conversation_id` already shared |
| Realtime push of answers to other devices | Needs accounts | Supabase Realtime |
| Wake word / Siri shortcut | Native work | Speech adapter |
| ARKit / SLAM / live guidance | Post-hackathon | — |

---

## 17. Decision log

| Date | Decision | Basis |
|---|---|---|
| 12-05 | Host on Modal; Beocat out of the bake-off; droplet not for models | Constraints + measured runs |
| 12-05 | L4 dev, L40S demo | Measured latency/cost |
| 12-05 | vLLM server mode + `--enforce-eager` | Round 2 measurements |
| 12-05 | "Where is X" answers from templates | LLM hallucinated certainty in tests |
| 12-05 | ~15 endpoints instead of ~80 | Scope/time; additive evolution |
| 12-05 | Vision = Option B; YOLOE v2 | A/B analysis; owner review |
| 12-05 | 1 fps, server screening, 10 s anchor, cap 10/min (test 5 and 3) | Owner review + integration addition |
| 12-05 | No images/thumbnails stored | Owner review; privacy; storage |
| 12-05 | Qwen3-VL-4B-Instruct (needs vLLM ≥0.11) | Owner choice; license; grounding |
| 12-05 | Native speech primary, Whisper fallback, typed last; speech adapter | Expo Q&A + red/blue analysis |
| 12-05 | No `ios/`/`android/` in repo; pinned deps; env config | Multi-machine team |
| 12-05 | Accounts shelved; single household + demo token | Time |
| 12-05 | Vision route names adopted (`/vision/frames`, `/rooms/{id}/reference-frames`, `/observations`) | More precise (integration owner) |
| 12-05 | Capture sessions added | Integration owner, from vision doc |
| 12-05 | Model calls stay internal (no public identify/describe/save routes) | Single enforcement point; security; swappable models |
| 12-05 | "Those aren't mine" → next distinct match; no hiding/deleting | Vision + voice docs |
| 12-05 | Parser LLM-first with strict `{intent, item, attributes}` output; rules fallback | Integration owner (needs voice owner's agreement) |

---

## 18. Appendix: rejected alternatives

| Alternative | Rejected because |
|---|---|
| Option A (YOLO + ByteTrack first) | COCO YOLO lacks keys/glasses/wallet; ByteTrack useless at ~1 fps; more components |
| Storing frames or thumbnails | 216 MB/h; privacy; owner rejected thumbnails |
| On-phone frame analysis in v1 | Needs dev build + frame processors |
| Free-form LLM answers for "where is" | Hallucinated persistence claims |
| PWA instead of Expo app | Weaker camera/mic/background control on iPhone |
| OpenAI / OpenRouter APIs | Cost per call; wrapper perception |
| Groq as primary | Rate limits; no vision on free tier |
| Beocat for live inference | Outbound-only networking, job model, setup time |
| ~80-endpoint API | Not buildable in the time; most unused by the demo |

---

## 19. Cross-document differences and change requests

Compared on 2026-12-05 against `COMPUTER_VISION.md` (primary for vision) and `VOICE_AUDIO.md` (primary for voice/audio). This doc has been updated to follow those docs except where marked **change request**.

### 19.1 Resolved in this revision (this doc changed to match)
| Topic | Now |
|---|---|
| Endpoint names | Vision names adopted |
| Capture sessions | Added (§7.2 #8–10, `capture_sessions` table) |
| `room_match_score` / `bbox` | No longer called locked; nesting and units open |
| Merge rule | Missing locations never match; `last_seen_at` never moves backward |
| Search ranking | Attributes first, then capture time |
| "Those aren't mine" | Next distinct match; no hiding, no feedback/delete routes |
| Two items in one question | Not a reason to clarify |
| Whisper upload notice, temp-file cleanup, mic off before speaking, keep question for retry | Added |
| Proof-test thresholds | Marked as integration suggestion only |
| Cap test vs 6 anchors/min | Flagged as open |
| Beocat personal-data claim | Corrected to the policy |
| Host permission, phone cache cleanup, no background capture | Added as open items |

### 19.2 Change requests to feature owners
| # | Doc | Section | Requested change | Reason |
|---|---|---|---|---|
| R1 | `COMPUTER_VISION.md` | §6 "Connection to the earlier API handoff" | Mark `POST /vision/rooms/identify`, `POST /vision/describe` and `POST /observations` as **internal calls**, not public routes | Agreed: one enforcement point for the cap, validation and merge rule; phone can't write fake sightings or burn GPU credits |
| R2 | `COMPUTER_VISION.md` | §7 "Read rules" step 3 | Speech output is `expo-speech` on the phone, not Piper | Voice owner's doc is primary for audio |
| R3 | `COMPUTER_VISION.md` | §7 "Read rules" step 1 | Speech input: native recognizer candidate primary, server Whisper fallback | Matches `VOICE_AUDIO.md` |
| R4 | `VOICE_AUDIO.md` | §4 | Parser is **LLM-first** with strict `{intent, item, attributes}` JSON; rules/aliases are the fallback | Integration owner's decision; needs voice owner's agreement |
| R5 | `VOICE_AUDIO.md` | §3 | Consider the speech adapter (§5.2) so one codebase runs native and Whisper paths | Works on every teammate's machine |

### 19.3 Still open between docs
| # | Topic | `COMPUTER_VISION.md` | `VOICE_AUDIO.md` | This doc |
|---|---|---|---|---|
| C1 | Ownership in answers | "I last saw **black glasses**…" (no ownership) | "I last saw **your wallet**…" | Template written without "your" pending decision |
| C2 | Who formats the time | — | Phone formats in its locale, with the day for older sightings | Open: backend sends `seen_at`; phone or backend builds the final time text |
| C3 | Fallback after native speech fails | — | Offer record-again or typing | Adapter offers, does not switch silently |
