# SecondLook Task Tracker

**Living document.** Owner: Integration. Every contributor updates rows for their own tasks in the same PR as the work. Scope: `MASTER_SPEC.md`; sequencing: `IMPLEMENTATION_ROADMAP.md`.

**Workstreams:** VIS = Vision · TXT = Text (voice, parsing, answer wording) · INT = Integration · ALL = shared
**Priority:** P0 demo-critical · P1 important · P2 nice to have
**Statuses:** `NOT_STARTED` · `IN_PROGRESS` · `IN_REVIEW` · `BLOCKED` · `COMPLETED` · `DEFERRED`

Last updated: 2026-12-05 (initial version; codebase empty)

---

## 1. Progress overview

### By milestone
| Milestone | Tasks | Completed | In progress / review | Blocked | Checkpoint |
|---|---|---|---|---|---|
| M0 Architecture & setup | 8 | 0 | 0 | 0 | C1 not reached |
| M1 Shared foundations | 10 | 0 | 0 | 0 | C2 not reached |
| M2 Independent development | 20 | 0 | 0 | 0 | — |
| M3 Component integration | 6 | 0 | 0 | 0 | C3, C4 not reached |
| M4 Validation & refinement | 6 | 0 | 0 | 0 | — |
| M5 Stabilization & delivery | 5 | 0 | 0 | 0 | C5 not reached |

### By workstream
| Workstream | Tasks | Completed | Next task |
|---|---|---|---|
| Vision | 10 | 0 | M0-ALL-01 approval, then M0-VIS-01 |
| Text | 9 | 0 | M0-ALL-01 approval, then M0-TXT-01 |
| Integration | 28 | 0 | M0-INT-01 scaffold draft |
| Shared (ALL) | 8 | 0 | M0-ALL-01 |

### Checkpoint approvals
| Checkpoint | Vision | Text | Integration | Date |
|---|---|---|---|---|
| C1 contracts v0.1 + architecture | ☐ | ☐ | ☐ | |
| C2 contracts v1.0 frozen | ☐ | ☐ | ☐ | |
| C3 typed recall E2E | — | ☐ | ☐ | |
| C4 live walkthrough E2E | ☐ | ☐ | ☐ | |
| C5 release baseline | ☐ | ☐ | ☐ | |

---

## 2. Current blockers
| # | Blocker | Blocks | Owner | Resolution |
|---|---|---|---|---|
| B1 | Contracts v0.1 not yet approved | All M1 work | ALL | M0-ALL-01 |
| B2 | Reference runtime pins (vLLM 0.10.1.1) cannot serve Qwen3-VL (needs ≥ 0.11) | M2-VIS-04, M2-TXT-04, M3-INT-01 | INT | M1-INT-07 |
| B3 | Voice owner has not confirmed LLM-first parser, server-composed sentence, neutral wording (O2) | M2-TXT-02, M2-TXT-03 | TXT | M0-TXT-01 |
| B4 | Modal $0 net-spend limit and hosting permission unverified (O7) | Any live household frames (M3) | INT | M1-INT-08 |
| B5 | Demo phone not confirmed; Xcode listed it unavailable (O9) | M2-TXT-06, M4-TXT-01 | TXT | M2-TXT-06 |

## 3. Upcoming dependencies
| When this completes | It unblocks |
|---|---|
| M0-ALL-01 (C1) | M1-INT-01, M1-VIS-01, M1-TXT-01, and all pure-logic M2 tasks |
| M1-INT-01 contracts package | Fixtures validating, mocks, backend skeleton |
| M1-INT-06 contract suite (C2) | Backend wiring, TS type generation for the app |
| M1-INT-07 runtime image | Vision and Whisper workers on Modal |
| M3-ALL-01 (C3) | Live vision swap |
| M3-ALL-02 (C4) | All M4 experiments |

---

## 4. Tasks

Columns: **ID** · **Task** · **Owner** · **Pri** · **Depends on** · **Status** · **Acceptance criteria** · **Expected files/modules** · **PR/commit** · **Notes/blockers**

### M0 — Architecture and project setup
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M0-ALL-01 | Review and approve MASTER_SPEC, contracts v0.1, directory structure | ALL | P0 | — | NOT_STARTED | Each owner ticks C1 in §1 or files change requests in a PR | docs/design-v1/MASTER_SPEC.md | | Checkpoint C1 |
| M0-ALL-02 | Set ADR statuses: accept or revise ADR-0005, ADR-0007 | ALL | P0 | M0-ALL-01 | NOT_STARTED | Both ADRs Accepted or superseded | docs/design-v1/adr/ | | ADR-0005 needs Text |
| M0-INT-01 | Repository scaffold per MASTER_SPEC §8 | INT | P0 | M0-ALL-01 | NOT_STARTED | Tree exists with placeholder READMEs; `pip install -e .[dev]` and `pytest` pass on clean clones (Windows + macOS) | pyproject.toml, .env.example, .gitignore, README.md, AGENTS.md, */README.md | | Draft may start before C1; merge after |
| M0-INT-02 | Git conventions: PR template, branch naming, update team Git skill, request `main` protection | INT | P0 | — | NOT_STARTED | Template in `.github/`; `secondlook-git` skill uses `vision/ text/ integration/ fix/ docs/` names; repo owner enables PR-required on `main` | .github/pull_request_template.md, .agents/skills/secondlook-git/ | | Skill branch `chore/secondlook-git-skill` not yet merged; repo admin is the repo owner |
| M0-INT-03 | CI skeleton: lint + pytest + contract tests (no GPU) | INT | P1 | M0-INT-01 | NOT_STARTED | CI green on an empty PR | .github/workflows/ci.yml | | |
| M0-INT-04 | Resolve PR #2 (integration design rev 2 + review response) | INT | P1 | — | NOT_STARTED | PR merged or closed with a note pointing to MASTER_SPEC | docs/ | #2 | MASTER_SPEC supersedes its open items |
| M0-VIS-01 | Update COMPUTER_VISION.md for agreed changes (internal routes R1, expo-speech R2, STT paths R3) or mark superseded by MASTER_SPEC | VIS | P2 | M0-ALL-01 | NOT_STARTED | Doc consistent with MASTER_SPEC | docs/COMPUTER_VISION.md | | |
| M0-TXT-01 | Confirm O2: LLM-first strict parser, server-composed sentence, neutral wording; update VOICE_AUDIO.md | TXT | P0 | — | NOT_STARTED | Decision recorded in ADR-0005 and §5 of MASTER_SPEC | docs/VOICE_AUDIO.md, docs/design-v1/adr/0005 | | Blocker B3 |

### M1 — Shared foundations
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M1-INT-01 | Contracts package v0.1 (MASTER_SPEC §7.3) with valid/invalid unit tests | INT | P0 | M0-ALL-01, M0-INT-01 | NOT_STARTED | All models import; tests cover each field rule | shared/secondlook_shared/contracts/, tests/contracts/ | | |
| M1-INT-02 | Settings + provider selection (`*_PROVIDER=mock|modal`) | INT | P0 | M1-INT-01 | NOT_STARTED | Switching env var swaps implementation with no code change; tested | shared/secondlook_shared/config.py, backend/secondlook_api/providers.py | | |
| M1-INT-03 | DB migration v1 + test-DB approach (O10) | INT | P0 | M1-INT-01 | NOT_STARTED | Migration applies twice cleanly to a fresh test schema; tables mirror contracts; no image/audio columns | db/migrations/0001_init.sql, scripts/reset.py | | Supabase project `aobiysdymkjzjsjjeyqo` exists, empty |
| M1-INT-04 | Backend skeleton: FastAPI, error envelope, auth, health, structured logging; deploy CPU app to Modal | INT | P0 | M1-INT-02 | NOT_STARTED | `/api/v1/health` 200 on Modal; error envelope tested; logs contain request_id and no payload bytes | backend/secondlook_api/, infra/modal_app.py | | |
| M1-INT-05 | Expo app shell, navigation, API client, generated TS types | INT | P0 | M1-INT-04 | NOT_STARTED | App in Expo Go shows health status from the deployed backend | app/ | | |
| M1-VIS-01 | Vision fixtures + mock: empty, failed, doorway (room null), null location, two same-label items, multi-item | VIS | P0 | M1-INT-01 | NOT_STARTED | Fixtures validate; mock returns them deterministically; O4 decided (`room_match_score` nesting, `bbox` units) | shared/secondlook_shared/fixtures/vision/, vision/secondlook_vision/mock.py | | O4 must land before C2 |
| M1-TXT-01 | Text fixtures + mock: ≥ 30-utterance table with expected ParsedQuestion; SightingView → expected sentence cases | TXT | P0 | M1-INT-01 | NOT_STARTED | Fixtures validate; mock parser/composer pass the tables | shared/secondlook_shared/fixtures/text/, text/secondlook_text/mock.py | | Include all VOICE_AUDIO.md §4 examples |
| M1-INT-06 | Contract test suite (fixtures, mocks, OpenAPI snapshot) → C2 | INT | P0 | M1-VIS-01, M1-TXT-01 | NOT_STARTED | CI fails on any contract drift; O4 decided | tests/contracts/ | | Checkpoint C2 |
| M1-INT-07 | GPU runtime re-pin on Modal: vLLM ≥ 0.11 + Qwen3-VL-4B + DINOv2 + faster-whisper + parser LLM | INT | P0 | — | NOT_STARTED | Image builds; each model loads; report: versions, GPU memory, load times, warm latencies | infra/images.py | | Blocker B2; long pole; run in parallel from now |
| M1-INT-08 | Set and verify Modal $0 net-spend limit; check credits; confirm hosting permission | INT | P0 | — | NOT_STARTED | Limit visible in Modal settings; credits recorded; permission note recorded | — | | Blocker B4 |

### M2 — Independent development
#### Vision
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M2-VIS-01 | Screening: sharpness, whole + regional change, near-duplicate grouping, fixed 10 s anchor | VIS | P0 | C1 | NOT_STARTED | Unit tests: extra views never move the anchor; duplicates dropped; regional change detected | vision/secondlook_vision/screening.py, tests/vision/ | | |
| M2-VIS-02 | Room embedding + matcher (cosine, margin over next different room, smoothing, unknown) | VIS | P0 | C1 | NOT_STARTED | Tests on stored vectors: return visit matches; ambiguous → unknown | vision/secondlook_vision/rooms.py | | |
| M2-VIS-03 | Qwen3-VL description: prompt, guided JSON, normalization → FrameAnalysis | VIS | P0 | C2 | NOT_STARTED | Output validates; failure ≠ empty; unsupported room/location → null | vision/secondlook_vision/describe.py, normalize.py, prompts/ | | |
| M2-VIS-04 | Modal vision worker (`analyze_frame`, `embed_images`) | VIS | P0 | M1-INT-07, M2-VIS-02, M2-VIS-03 | NOT_STARTED | Worker passes contract test on fixtures; reloads refs on `refs_version` change, never rolls back | infra/modal_vision.py | | Blocked by B2 |
| M2-VIS-05 | Proof test: 15–20 labeled photos | VIS | P1 | M2-VIS-04 | NOT_STARTED | Recall, invented items, surface accuracy, s/frame, JSON validity recorded | tests/vision/proof/ (no images committed) | | Photos stay local |
| M2-VIS-06 | Decide O5: thresholds, reference counts, refresh limits, queue depth/expiry | VIS | P0 | M2-VIS-02 | NOT_STARTED | Values recorded in MASTER_SPEC | docs/design-v1/MASTER_SPEC.md | | Feeds M2-INT-03 drop policy |

#### Text
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M2-TXT-01 | Rules parser + aliases | TXT | P0 | C1 | NOT_STARTED | Passes utterance table; never invents items | text/secondlook_text/rules.py | | Also the fallback |
| M2-TXT-02 | LLM parser: guided JSON, copy-check, fallback to rules | TXT | P0 | M0-TXT-01, M1-INT-07 | NOT_STARTED | Passes utterance table; invalid LLM output falls back; `parser` field set | text/secondlook_text/parse.py, prompts/ | | Blocked by B3; can develop against a stand-in model |
| M2-TXT-03 | Answer composer (neutral, omits missing parts, household tz, day when not today, processing suffix) | TXT | P0 | M0-TXT-01 | NOT_STARTED | Golden tests for every null combination, day boundary, each outcome | text/secondlook_text/compose.py | | |
| M2-TXT-04 | Whisper worker (`transcribe`) | TXT | P1 | M1-INT-07 | NOT_STARTED | Contract test passes; warm latency recorded | text/secondlook_text/transcribe.py, infra/modal_text.py | | |
| M2-TXT-05 | App voice adapter (guarded native import, Whisper upload with disclosure, typed), Ask screen, TTS after mic stops | TXT | P0 | M1-INT-05 | NOT_STARTED | Works in Expo Go (Whisper + typed) without crashing; temp recordings deleted | app/src/voice/, app/src/screens/Ask* | | |
| M2-TXT-06 | Development build on confirmed demo phone | TXT | P1 | M2-TXT-05 | NOT_STARTED | Native recognizer produces a final transcript on device | app/app.json (plugin), local build only | | Blocker B5 |

#### Integration
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M2-INT-01 | Rooms CRUD + reference-frames routes (mock embed) | INT | P0 | C2 | NOT_STARTED | API tests pass; rename keeps ID; delete nulls sightings' room | backend/secondlook_api/routes/rooms.py | | |
| M2-INT-02 | Capture sessions + frame intake (atomic claim, statuses, MIME/size, timestamp sanity) | INT | P0 | C2 | NOT_STARTED | Duplicate → `already_received`; closed session → 409; future time rejected | backend/.../sessions.py, intake.py | | |
| M2-INT-03 | Bounded queue, token-bucket cap, expiry, drop policy, `/vision/status` | INT | P0 | M2-INT-02 | NOT_STARTED | Unit tests: cap respected; redundant views dropped first; status counts correct | backend/.../queue.py | | Drop policy per O5/O6 |
| M2-INT-04 | Write path: validate, one transaction per frame, strict merge, monotonic time, retention | INT | P0 | M2-INT-03, M1-INT-03 | NOT_STARTED | MASTER_SPEC §12.2 cases 2–5 and 9 pass with mock vision | backend/.../store/ | | |
| M2-INT-05 | Search + active search + continuation | INT | P0 | M1-INT-03 | NOT_STARTED | Ordered, frozen list; skips identical spoken answers; exhaustion; no active search → clarify | backend/.../store/search.py | | |
| M2-INT-06 | `/assistant/query` orchestration (text and audio), outcomes, `still_processing` | INT | P0 | M2-INT-05 | NOT_STARTED | Typed and audio paths return identical `answer`; each outcome tested | backend/.../routes/assistant.py | | |
| M2-INT-07 | App: room setup screens, capture session, 1 fps upload, cache cleanup rules | INT | P0 | M1-INT-05 | NOT_STARTED | Cache deleted after 202/4xx/final retry and on restart; session start/stop works | app/src/screens/Setup*, Capture*, app/src/camera/ | | |
| M2-INT-08 | Seed and reset scripts | INT | P1 | M1-INT-03 | NOT_STARTED | Seed creates demo rooms and sightings; reset clears session data | scripts/seed.py, scripts/reset.py | | |

### M3 — Component integration
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M3-ALL-01 | Typed recall E2E on seeded data with real parser + composer → C3 | INT + TXT | P0 | M2-INT-06, M2-TXT-01..03 | NOT_STARTED | Scripted questions return expected sentences on the deployed stack | tests/e2e/test_typed_recall.py | | Checkpoint C3 |
| M3-INT-01 | Swap to real vision worker; live room walkthrough | INT + VIS | P0 | C3, M2-VIS-04, M1-INT-08 | NOT_STARTED | Walkthrough stores references; frames produce sightings | infra/, backend/providers.py | | |
| M3-INT-02 | Swap to real Whisper; phone Whisper path E2E | INT + TXT | P1 | M2-TXT-04 | NOT_STARTED | Spoken question from Expo Go answered | — | | |
| M3-ALL-02 | Live walkthrough E2E: capture → sighting → voice answer → reject → next match → C4 | ALL | P0 | M3-INT-01 | NOT_STARTED | MASTER_SPEC §12.2 cases 1–10 pass on the deployed stack | tests/e2e/ | | Checkpoint C4 |
| M3-INT-03 | Error-path integration tests (MASTER_SPEC §11) | INT | P1 | M2-INT-06 | NOT_STARTED | Each row of §11 has a passing test or a documented manual check | tests/integration/ | | |
| M3-INT-04 | Privacy audit: no image/audio bytes in DB, logs or server disk | INT | P0 | M3-ALL-02 | NOT_STARTED | Audit script and result recorded | scripts/privacy_audit.py | | |

### M4 — Validation and refinement
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M4-VIS-01 | Cap test 10 / 5 / 3 per min | VIS + INT | P1 | C4, O6 | NOT_STARTED | Recall, delay, GPU cost per cap recorded; cap chosen by agreed rule | tests/vision/cap/ | | Define "within ~5%" first |
| M4-TXT-01 | Voice decision test on demo phone | TXT | P1 | M2-TXT-06 | NOT_STARTED | Item-word accuracy, median delay, offline, camera-open results; native go/no-go recorded | — | | |
| M4-INT-01 | Answer latency under vision load; container layout; parser model (O3) | INT | P0 | C4 | NOT_STARTED | Warm answer ≤ 2 s under load or split adopted via ADR | infra/ | | |
| M4-ALL-01 | Camera + microphone concurrency on demo phone | TXT + INT | P0 | M2-TXT-06, M2-INT-07 | NOT_STARTED | Capture continues while listening, or the agreed fallback is documented | — | | Pausing capture needs Vision approval |
| M4-ALL-02 | Defect triage and fixes | ALL | P0 | C4 | NOT_STARTED | No open P0 defects | — | | |
| M4-VIS-02 | Contingency model evaluation (only if runtime fails) | VIS | P2 | B2 unresolved | DEFERRED | Same-contract proof test passes; Vision approves | — | | ADR-0002 clause |

### M5 — Stabilization and delivery
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M5-INT-01 | Full regression on the release candidate | INT | P0 | M4 P0 | NOT_STARTED | Unit, contract, integration, E2E all pass twice | — | | |
| M5-ALL-01 | Documentation consistency review | ALL | P1 | M5-INT-01 | NOT_STARTED | Spec, roadmap, tracker, ADRs consistent | docs/ | | |
| M5-INT-02 | Demo freeze: tag `v1.0-demo`, reset DB, `min_containers=1`, health check | INT | P0 | M5-INT-01 | NOT_STARTED | Tag pushed; health all warm; spend limit verified | — | | Checkpoint C5 |
| M5-ALL-02 | Rehearsal + backup video | ALL | P0 | M5-INT-02 | NOT_STARTED | Demo script passes twice; video saved outside the repo | — | | |
| M5-INT-03 | Post-demo: scale to zero, rotate demo token | INT | P1 | Demo | NOT_STARTED | No warm containers; old token rejected | — | | |

---

## 5. How to update this tracker

| Event | Update |
|---|---|
| Start a task | Set `IN_PROGRESS`; add your branch name in Notes |
| Open a PR | Set `IN_REVIEW`; add the PR number |
| Merge | Set `COMPLETED` **only if every acceptance criterion is met and its tests ran**; add the merge commit. Code existing is not enough |
| Blocked | Set `BLOCKED`; add a row to §2 with the blocking task or decision |
| Test results / experiments | Record numbers and the decision in Notes; link any ADR |
| Scope change | Edit the task, mark dependents, update MASTER_SPEC/roadmap in the same PR; dropped work becomes `DEFERRED` with a reason |
| New task | Next free ID in that milestone and workstream (e.g. `M2-VIS-07`) |
| Milestone complete | Update §1 counts and checkpoint approvals; record the date |

Only the task owner changes a task's status, except Integration may mark `BLOCKED` when a contract changes.
