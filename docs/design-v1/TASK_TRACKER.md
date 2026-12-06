# SecondLook Task Tracker

**Living document.** Owner: Integration. Every contributor updates rows for their own tasks in the same PR as the work. Scope: `MASTER_SPEC.md`; sequencing: `IMPLEMENTATION_ROADMAP.md`.

**Progress rows:** don't hand-edit the Tasks / Completed / In progress / Blocked counts in §1; run `python scripts/tracker_counts.py --write` (CI runs `--check`). It also resolves merge conflicts inside those two tables; if both sides changed a Checkpoint or Next task cell it stops (exit 3) and names the row, so pick that text by hand and rerun.

**Workstreams:** VIS = Vision · TXT = Text (voice, parsing, answer wording) · INT = Integration · ALL = shared
**Priority:** P0 demo-critical · P1 important · P2 nice to have
**Statuses:** `NOT_STARTED` · `IN_PROGRESS` · `IN_REVIEW` · `BLOCKED` · `COMPLETED` · `DEFERRED`

Last updated: 2026-12-06 (M5-ALL-01 consistency pass on main `d893877`: M3-INT-03 and M3-INT-04 merged; live deploy of `3cdf486` at ~14:01 UTC logged on #157)

---

## 1. Progress overview

### By milestone
| Milestone | Tasks | Completed | In progress / review | Blocked | Checkpoint |
|---|---|---|---|---|---|
| M0 Architecture & setup | 12 | 12 | 0 | 0 | C1 reached 2026-12-05 |
| M1 Shared foundations | 11 | 11 | 0 | 0 | C2 reached 2026-12-06 |
| M2 Independent development | 20 | 17 | 1 | 0 | — |
| M3 Component integration | 6 | 3 | 1 | 0 | C3 reached 2026-12-06; C4 not reached |
| M4 Validation & refinement | 7 | 1 | 1 | 0 | — |
| M5 Stabilization & delivery | 5 | 0 | 3 | 0 | C5 not reached |

### By workstream
| Workstream | Tasks | Completed | Next task |
|---|---|---|---|
| Vision | 11 | 9 | None open. M4-VIS-01 deferred per #152 because C4 is not done. |
| Text | 11 | 9 | M4-ALL-01 camera + microphone concurrency on the demo phone (with Integration, on the live stack deployed ~14:01 UTC, #157; #151) |
| Integration | 31 | 23 | M3-INT-01 live vision swap (#149): backend and vision worker deployed ~14:01 UTC (#157), room setup on the phone next; then C4 (#150) and the freeze (M5-INT-02, #175) |
| Shared (ALL) | 8 | 3 | M3-ALL-02 live walkthrough (C4) |

### Checkpoint approvals
| Checkpoint | Vision | Text | Integration | Date |
|---|---|---|---|---|
| C1 contracts v0.1 + architecture | ☑ Ali | ☑ Ade | ☑ Chipo | 2026-12-05 (PR #6) |
| C2 contracts v1.0 frozen | ☑ Ali | ☑ Ade | ☑ Chipo | 2026-12-06 (PR #74, merged aa9cf25; sign-offs on #36) |
| C3 typed recall E2E | — | ☑ Ade | ☑ Chipo | 2026-12-06 (deployed run on `ceec632`, rules-parser fallback + real composer; Text sign-off on #109) |
| C4 live walkthrough E2E | ☐ | ☐ | ☐ | |
| C5 release baseline | ☐ | ☐ | ☐ | |

---

## 2. Current blockers
| # | Blocker | Blocks | Owner | Resolution |
|---|---|---|---|---|

## 3. Upcoming dependencies
| When this completes | It unblocks |
|---|---|
| M0-ALL-01 (C1) | M1-INT-01, M1-VIS-01, M1-TXT-01, and all pure-logic M2 tasks |
| M1-INT-01 contracts package | Fixtures validating, mocks, backend skeleton |
| M1-INT-06 contract suite (C2) | Backend wiring, TS type generation for the app |
| M1-INT-07 runtime image | Vision worker on Modal |
| M3-ALL-01 (C3) | Live vision swap |
| M3-ALL-02 (C4) | All M4 experiments |

---

## 4. Tasks

Columns: **ID** · **Task** · **Owner** · **Pri** · **Depends on** · **Status** · **Acceptance criteria** · **Expected files/modules** · **PR/commit** · **Notes/blockers**

### M0 — Architecture and project setup
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M0-ALL-01 | Review and approve MASTER_SPEC, contracts v0.1, directory structure | ALL | P0 | — | COMPLETED | Each owner ticks C1 in §1 or files change requests in a PR | docs/design-v1/MASTER_SPEC.md, signoff/ | #6 | C1 reached 2026-12-05 |
| M0-ALL-02 | Set ADR statuses: accept or revise ADR-0005, ADR-0007 | ALL | P0 | M0-ALL-01 | COMPLETED | Both ADRs Accepted or superseded | docs/design-v1/adr/ | #6 | Also ADR-0002 clause accepted |
| M0-INT-01 | Repository scaffold per MASTER_SPEC §8 | INT | P0 | M0-ALL-01 | COMPLETED | Tree exists with placeholder READMEs; `pip install -e .[dev]` and `pytest` pass on clean clones (Windows + macOS, Python 3.12 or 3.13) | pyproject.toml, .env.example, .gitignore, README.md, AGENTS.md, */README.md | #16 | Issue #9. Windows (Python 3.13) and macOS (Python 3.12, via #19) pass |
| M0-INT-02 | PR template (git skill update and branch protection deferred, C1 D-I7) | INT | P2 | — | COMPLETED | Template in `.github/` | .github/pull_request_template.md | #15 | Issue #11 |
| M0-INT-03 | CI skeleton: lint + pytest + contract tests (no GPU) | INT | P1 | M0-INT-01 | COMPLETED | CI green on an empty PR | .github/workflows/ci.yml | #20 | Issue #10. First merged into integration/scaffold by mistake (#18) |
| M0-INT-04 | Resolve PR #2 (integration design rev 2 + review response) | INT | P1 | — | COMPLETED | PR merged or closed with a note pointing to MASTER_SPEC | docs/ | #2 | Closed; superseded by design-v1 |
| M0-INT-05 | Update Integration docs for the keyboard-dictation decision (diagram, privacy, errors, tests, roadmap, tracker) | INT | P1 | M0-TXT-02 | COMPLETED | No design-v1 doc lists Whisper or a development build in the demo path | docs/design-v1/ | #24, #184 | Issue #23 (closed by #24); follow-up issue #179 (closed by #184) fixed MASTER_SPEC §5.3 C and ADR-0001 |
| M0-VIS-01 | Update COMPUTER_VISION.md for agreed changes (internal routes, expo-speech, STT paths, C1 changes) or mark superseded by MASTER_SPEC | VIS | P2 | M0-ALL-01 | COMPLETED | Doc consistent with MASTER_SPEC | docs/COMPUTER_VISION.md | #17 | Issue #14 · `vision/doc-sync` |
| M0-VIS-02 | Survey reference datasets; collect 15–20 labeled test photos (kept off the repo) | VIS | P1 | — | COMPLETED | Dataset table posted, ≤ 2 recommended; labeled photos stored outside the repo | — | #27 | Team approved 15 synthetic stills in place of phone photos. Survey and labels posted in #7. Feeds M2-VIS-05. Branch vision/dataset-survey |
| M0-TXT-01 | Update VOICE_AUDIO.md to match C1 (LLM-first parser, server-composed neutral sentence, clarifying follow-up, tentative room wording) | TXT | P1 | M0-ALL-01 | COMPLETED | Doc consistent with MASTER_SPEC | docs/VOICE_AUDIO.md | #19 | Decision part done at C1; voice guide submitted on text/doc-sync (#13); issue #12 tracks the remaining input decision |
| M0-TXT-02 | Name the demo phone; choose the demo voice input | TXT | P0 | — | COMPLETED | Phone and input recorded in ADR-0004 / §14.2 O9 | docs/design-v1/adr/0004 | #21 | Issue #12. iPhone 16, iOS 26.2; Expo Go keyboard dictation and typing |
| M0-TXT-03 | Update VOICE_AUDIO.md input paths to keyboard dictation | TXT | P1 | M0-TXT-02 | COMPLETED | VOICE_AUDIO.md matches MASTER_SPEC §6.2 / §9 | docs/VOICE_AUDIO.md | #26 | Issue #22 |

### M1 — Shared foundations
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M1-INT-01 | Contracts package v0.2.0 (MASTER_SPEC §7.3; 0.2.0 adds `ParsedQuestion.suggested_item`, #8) with valid/invalid unit tests | INT | P0 | M0-ALL-01, M0-INT-01 | COMPLETED | All models import; tests cover each field rule | shared/secondlook_shared/contracts/, tests/contracts/ | #41 | Issue #29 |
| M1-INT-02 | Settings + provider selection (`*_PROVIDER=mock|modal`) | INT | P0 | M1-INT-01 | COMPLETED | Switching env var swaps implementation with no code change; tested | shared/secondlook_shared/config.py, backend/secondlook_api/providers.py | #53 | Issue #30 |
| M1-INT-03 | DB migration v1 + test-DB approach (O10) | INT | P0 | M1-INT-01 | COMPLETED | Migration applies twice cleanly to a fresh test schema; tables mirror contracts; no image/audio columns | db/migrations/0001_init.sql, scripts/db_migrate.py, scripts/reset.py, tests/db/ | #77 | Issue #31. `test` migrated twice; `public` migrated |
| M1-INT-04 | Backend skeleton: FastAPI, error envelope, auth, health, structured logging; deploy CPU app to Modal | INT | P0 | M1-INT-02 | COMPLETED | `/api/v1/health` 200 on Modal; error envelope tested; logs contain request_id and no payload bytes | backend/secondlook_api/, infra/modal_app.py | #76 | Issue #32. Deployed on Modal; health OK |
| M1-INT-05 | Expo app shell, navigation, API client, generated TS types | INT | P0 | M1-INT-04 | COMPLETED | App in Expo Go shows health status from the deployed backend | app/ | #46 | Issue #33. Ade: Expo Go on iPhone, real mode, Home shows "Backend OK" from the deployed Modal backend (2026-12-06, comment on #33). HTTP client unit tests (fake fetch): issue #174 |
| M1-VIS-01 | Vision fixtures + mock: empty, failed, doorway (room null, landmark location), tentative room, items seen but none saved (completed + []), two same-label items, multi-item | VIS | P0 | M1-INT-01 | COMPLETED | Fixtures validate; mock returns them deterministically | shared/secondlook_shared/fixtures/vision/, vision/secondlook_vision/mock.py | #70 | Issue #34. O4 closed at C1 |
| M1-TXT-01 | Text fixtures + mock: ≥ 30-utterance table with expected ParsedQuestion; SightingView → expected sentence cases | TXT | P0 | M1-INT-01 | COMPLETED | Fixtures validate; mock parser/composer pass the tables | shared/secondlook_shared/fixtures/text/, text/secondlook_text/mock.py | #35 | Include all VOICE_AUDIO.md §4 examples. `suggested_item` cases (#8): a description that maps to a known item → suggestion and clarification; a description of an item never seen → no suggestion, ask which item; a model suggestion not in `known_items` → dropped; "no" followed by a standalone "yes" → no search for the rejected item, ask what to look for. Branch text/fixtures: 33 questions (37 with text/rules-compose), 6 clarification sequences, 24 answer cases (29 with text/rules-compose); depends on #41 |
| M1-INT-06 | Contract test suite (fixtures, mocks, OpenAPI snapshot) → C2 | INT | P0 | M1-VIS-01, M1-TXT-01 | COMPLETED | CI fails on any contract drift; O4 decided | tests/contracts/ | #74 | Checkpoint C2. Issue #36. Merged aa9cf25, CI green; 496 contract tests pass. Ali, Ade and Chipo signed off C2 on #36 |
| M1-INT-07 | GPU runtime re-pin on Modal: vLLM ≥ 0.11 + Qwen3-VL-4B + DINOv2 + parser LLM | INT | P0 | — | COMPLETED | Image builds; each model loads; report: versions, GPU memory, load times, warm latencies | infra/images.py, infra/gpu_smoke.py | #44 | Issue #37. vLLM 0.19.1, torch 2.10.0+cu128, transformers 4.57.6. L4: Qwen3-VL-4B engine load 50-54 s, 15.4 GiB used at 0.70 util (weights 8.68 GiB), warm vision JSON 3.4 s (88 tok), warm parser-style call 0.73 s (reduced schema, a floor: real parser re-measured in M2-TXT-02); cold start 90-100 s, so the demo keeps one warm container (M5-INT-02); DINOv2 load 0.6 s, 0.4 GiB, warm embed 16 ms (1 img) / 75 ms (8) |
| M1-INT-08 | Spending limits and hosting permission | INT | P0 | — | COMPLETED | Limits set and notification on; credits recorded; Modal terms checked | — | #43 | Issue #38. Usage limit $35, spend limit $5, $29 credit left (2026-12-05) |
| M1-INT-09 | Correct the "images never stored" wording for Modal's 7-day input retention; close O7 and B4 | INT | P1 | M1-INT-08 | COMPLETED | No design-v1 doc claims zero retention on Modal's side | docs/design-v1/ | #43 | Issue #42. Branch integration/retention-wording |

### M2 — Independent development
#### Vision
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M2-VIS-01 | Screening: sharpness, whole + regional change, near-duplicate grouping, fixed 10 s anchor | VIS | P0 | C1 | COMPLETED | Unit tests: extra views never move the anchor; duplicates dropped; regional change detected | vision/secondlook_vision/screening.py, tests/vision/ | #73 | Merged db7ae10 (#73); issue #55 closed. Issue #55. Threshold tuning in M2-VIS-06 |
| M2-VIS-02 | Room embedding + matcher (cosine, margin over next different room, smoothing, unknown) | VIS | P0 | C1 | COMPLETED | Tests on stored vectors: return visit matches; ambiguous → unknown | vision/secondlook_vision/rooms.py | #84 | Merged f715254 (#84); issue #56 closed. Issue #56. Stored-vector tests pass. Calibration in #60. |
| M2-VIS-03 | Qwen3-VL description: prompt, guided JSON, normalization → FrameAnalysis | VIS | P0 | C2 | COMPLETED | Output validates; failure ≠ empty; unsupported room/location → null | vision/secondlook_vision/describe.py, normalize.py, prompts/ | #103 | Merged (#103); issue #57 closed |
| M2-VIS-04 | Modal vision worker (`analyze_frame`, `embed_images`) | VIS | P0 | M1-INT-07, M2-VIS-02, M2-VIS-03 | COMPLETED | Worker passes contract test on fixtures; reloads refs on `refs_version` change, never rolls back | infra/modal_vision.py | #119 | Merged 3b04f93 (#119), image fix 10a200e (#163). Issue #58. Branch vision/modal-worker, stacked on #111 and #103. Reads references with the read-only role (#58, option A). Run on Modal L4 on 2026-12-06: test frame completed with the read-only role (#58, #157). |
| M2-VIS-05 | Proof test: 15–20 labeled photos | VIS | P1 | M2-VIS-04 | COMPLETED | Recall, invented items, surface accuracy, s/frame, JSON validity recorded | tests/vision/proof/ (no images committed) | #138 | Merged f5b5845 (#138). Real-model run on Modal L4, 2026-12-06: recall 17/17, 5 invented, surface 16/17, 2.01 s/frame (warm), JSON 20/20; details on #59. Photos stay local; images cover every demo item in MASTER_SPEC §13.1 (#39, #40) |
| M2-VIS-06 | Decide O5: thresholds, reference counts, refresh limits, queue depth/expiry | VIS | P0 | M2-VIS-02 | COMPLETED | Values recorded in MASTER_SPEC | docs/design-v1/MASTER_SPEC.md | #87 | Merged 099b4f8 (#87); issue #60 closed. Issue #60. Starting settings in MASTER_SPEC §6.1, including M2-INT-03 queue policy. Phone, DINOv2, and cap calibration pending. |

#### Text
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M2-TXT-01 | Rules parser + aliases | TXT | P0 | C1 | COMPLETED | Passes utterance table; never invents items | text/secondlook_text/rules.py | #45 | Also the fallback; aliases per MASTER_SPEC §13.1 (#39). From text/rules-compose (#48), merged into #45; the mock uses it |
| M2-TXT-02 | LLM parser: guided JSON, copy-check, fallback to rules | TXT | P0 | C1, M1-INT-07 | COMPLETED | Passes utterance table; invalid LLM output falls back; `parser` field set | text/secondlook_text/parse.py, prompts/ | #71 | Issue #61. parse.py + prompts/parse_question.txt, tested against a stand-in model; the timeout comes from the backend's PARSER_TIMEOUT_S setting (#50, agreed on #53); real-model check now possible (#44 merged) |
| M2-TXT-03 | Answer composer (neutral, omits missing parts, household tz, day when not today, processing suffix) | TXT | P0 | C1 | COMPLETED | Golden tests for every null combination, day boundary, each outcome | text/secondlook_text/compose.py | | From text/rules-compose (#48), merged into #45; golden cases in fixtures/text/answers.json |
| M2-TXT-04 | Whisper worker (`transcribe`) | TXT | P1 | M1-INT-07 | DEFERRED | Contract test passes; warm latency recorded | text/secondlook_text/transcribe.py, infra/modal_text.py | | Not in the demo (PR #21) |
| M2-TXT-05 | Ask screen: mic button focuses the question field (keyboard dictation), typing, explicit submit, TTS after submit | TXT | P0 | M1-INT-05 | COMPLETED | Works in Expo Go on the demo iPhone; dictated and typed questions sent as `input_mode: typed`; answer shown and spoken | app/src/voice/, app/src/screens/Ask* | #81, #91 | Issue #62, closed. Ade's Expo Go check on his iPhone against the fake client passed 2026-12-06 (dictation, typing, Ask from Capture, same conversation across screens, fresh conversation per capture session). |
| M2-TXT-06 | Development build on confirmed demo phone | TXT | P1 | M2-TXT-05 | DEFERRED | Native recognizer produces a final transcript on device | app/app.json (plugin), local build only | | Not in the demo (PR #21) |

#### Integration
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M2-INT-01 | Rooms CRUD + reference-frames routes (mock embed) | INT | P0 | C2 | COMPLETED | API tests pass; rename keeps ID; delete nulls sightings' room | backend/secondlook_api/routes/rooms.py | #83 | Merged c4f26d6 (#83); issue #63 closed. Issue #63. Branch integration/rooms-routes; multipart field `images`; mock embeds once #75 merges. Postgres room store (vectors and `refs_version` in one transaction): #125, PR #129 |
| M2-INT-02 | Capture sessions + frame intake (atomic claim, statuses, MIME/size, timestamp sanity) | INT | P0 | C2 | COMPLETED | Duplicate → `already_received`; closed session → 409; future time rejected | backend/secondlook_api/sessions.py, intake.py | #79 | Merged (#79). Issue #64. Branch integration/intake (targets main; #78 merged); in-memory session store until M2-INT-04; screening stand-in until #73 |
| M2-INT-03 | Bounded queue, token-bucket cap, expiry, drop policy, `/vision/status` | INT | P0 | M2-INT-02 | COMPLETED | Unit tests: cap respected; redundant views dropped first; status counts correct | backend/secondlook_api/queue.py | #78 | Issue #65. Branch integration/queue, stacked on #76. In-flight cap 2 and worker deadline 60 s (Ade, #65). Drop policy per O5/O6: depth 10, expiry 90 s, drop_oldest are provisional Settings until #60 |
| M2-INT-04 | Write path: validate, one transaction per frame, strict merge, monotonic time, retention | INT | P0 | M2-INT-03, M1-INT-03 | COMPLETED | MASTER_SPEC §12.2 cases 2–5 and 9 pass with mock vision | backend/secondlook_api/store/, worker.py | #102 | Merged (#102). Issue #66. Branch integration/write-path (base main since #79 merged); Postgres stores when DATABASE_URL is set; live test tests/db/test_write_path_live.py |
| M2-INT-05 | Search + active search + continuation | INT | P0 | M1-INT-03 | COMPLETED | Ordered, frozen list; skips identical spoken answers; exhaustion; no active search → clarify | backend/secondlook_api/store/search.py | #82 | Merged 62c7673 (#82); issue #67 closed. Issue #67. Branch integration/search (base main since #77 merged). Search transitions lock the conversation row (Ade, #67); live race test passed on a throwaway Postgres (Ade, #82); CI db run is #98. Match singular and plural item forms (MASTER_SPEC §13.1, #39) |
| M2-INT-06 | `/assistant/query` orchestration (text and audio), outcomes, `still_processing` | INT | P0 | M2-INT-05 | COMPLETED | Typed and audio paths return identical `answer`; each outcome tested | backend/secondlook_api/assistant.py | #95 | Merged 87d0b1f (#95); issue #50 closed. Issue #50. Branch integration/assistant-query, stacked on #82 (search); typed path only (server audio deferred, ADR-0004) |
| M2-INT-07 | App: room setup screens, capture session, 1 fps upload, cache cleanup rules | INT | P0 | M1-INT-05 | IN_REVIEW | Cache deleted after 202/4xx/final retry and on restart; session start/stop works | app/src/screens/Setup*, Capture*, app/src/camera/ | #72 | Merged (#72). Issue #68. Branch integration/app-capture; fake API client; phone check pending |
| M2-INT-08 | Seed and reset scripts | INT | P1 | M1-INT-03 | COMPLETED | Seed creates demo rooms and sightings; reset clears session data | scripts/seed.py, scripts/reset.py | #85 | Merged 16d0f24 (#85); issue #69 closed. Issue #69. Branch integration/seed. `public` seeded on the Supabase project |

### M3 — Component integration
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M3-ALL-01 | Typed recall E2E on seeded data with real parser + composer → C3 | INT + TXT | P0 | M2-INT-06, M2-TXT-01..03 | COMPLETED | Scripted questions return expected sentences on the deployed stack | tests/e2e/test_typed_recall.py | #115 (085d02e) | Checkpoint C3. Issue #109. 13 conversations (19 steps) in fixtures/e2e/typed_recall.json pass in-process in CI. Deployed run 2026-12-06 ~08:25 UTC on main `ceec632`: PASS health + 13/13 PASS script (evidence on #109). Providers: `TEXT_PROVIDER=modal` with no text worker deployed, so the rules-parser fallback (#75) plus the real composer; the LLM parser path is not yet run E2E. Text signed off C3 on #109 (Ade, 2026-12-06), accepting this rules-parser run for C3; the deployed LLM-parser path stays a separate validation |
| M3-INT-01 | Swap to real vision worker; live room walkthrough | INT + VIS | P0 | C3, M2-VIS-04, M1-INT-08 | IN_PROGRESS | Walkthrough stores references; frames produce sightings | infra/, backend/providers.py | | Issue #149. Backend (`VISION_PROVIDER=modal`) and vision worker deployed from `3cdf486` at ~14:01 UTC, health ok, vision warm (#157). At 14:32 UTC the 3 rooms had 0 reference photos; room setup and the capture walk on the demo phone are next (#149) |
| M3-INT-02 | Swap to real Whisper; phone Whisper path E2E | INT + TXT | P1 | M2-TXT-04 | DEFERRED | Spoken question from Expo Go answered | — | | Not in the demo (PR #21) |
| M3-ALL-02 | Live walkthrough E2E: capture → sighting → voice answer → reject → next match → C4 | ALL | P0 | M3-INT-01 | NOT_STARTED | MASTER_SPEC §12.2 cases 1–10 pass on the deployed stack | tests/e2e/ | | Checkpoint C4. In-process half: `tests/e2e/test_walkthrough.py` runs cases 1–10 with mock vision models (#148); the deployed run is still to do |
| M3-INT-03 | Error-path integration tests (MASTER_SPEC §11) | INT | P1 | M2-INT-06 | COMPLETED | Each row of §11 has a passing test or a documented manual check | tests/api/test_error_paths.py, docs/design-v1/ERROR_PATHS.md | #121 | Merged (#121, 2026-12-06); issue #108 closed. With #79 and #102 on main, all 31 tests run (none skipped). The §11 rate-limit row (#218) is covered by `tests/api/test_rate_limit.py` |
| M3-INT-04 | Privacy audit: no image/audio bytes in DB, logs or server disk | INT | P0 | M3-ALL-02 | COMPLETED | Audit script and result recorded | scripts/privacy_audit.py | #118 | Merged (#118, 2026-12-06); issue #110 closed. Script, offline result and .gitignore fix in docs/design-v1/PRIVACY_AUDIT.md; offline re-run on `d893877` has no FAIL. The live run (--live, --run-tests) is still to do after M3-ALL-02 |

### M4 — Validation and refinement
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M4-VIS-01 | Cap test 10 / 5 / 3 per min | VIS + INT | P1 | C4, O6 | DEFERRED | Recall, delay, GPU cost per cap recorded; cap chosen by agreed rule | tests/vision/cap/ | | #152: C4 live walkthrough not done before code freeze; cap stays at the current default. Define "within ~5%" before running. |
| M4-TXT-01 | Keyboard-flow test on demo phone | TXT | P1 | M2-TXT-05 | COMPLETED | Keyboard dictation, typed submission, complete-question lookup and speech playback tested on iPhone 16 / iOS 26.2, including camera-open operation; record dictation availability and delay | — | #164 | Issue #151. 2026-12-06, iPhone 16, iOS 27.2.1 (known difference from 26.2), Expo Go over tunnel, app in fake mode: five Ask-screen keyboard checks passed, dictation worked with ~1 s delay (end of speech to text in field), and follow-up checks (speech playback, camera-open operation, offline) completed with no failures reported ([evidence on #151](https://github.com/adeoluwa-4/second-look/issues/151#issuecomment-7456870158)). Not tested: a real-backend lookup (fake mode only), covered by M3-ALL-02 |
| M4-INT-01 | Answer latency under vision load; container layout; parser model (O3) | INT | P0 | C4 | NOT_STARTED | Warm answer ≤ 2 s under load or split adopted via ADR | infra/, scripts/latency_under_load.py | | Issue #186. Prep: `scripts/latency_under_load.py` (#130, merged in #133) measures idle vs 1 fps-loaded p50/p95; `--dry-run` passed on `afe61ee` (Ali, #175). Chipo runs it on the deployed stack after C4 (M3-ALL-02); the live run is not done yet |
| M4-INT-02 | Ask screen: one-tap "Those aren't mine" button after an answer (FR-12, §13 criterion 4) | INT | P1 | M2-TXT-05, M2-INT-05 | IN_REVIEW | Shown only after `answered`; sends `Those aren't mine.` with the same request and conversation as typed input; accessible label; disabled while a request is in flight; app tests pass; Ade's check on the demo phone | app/src/voice/ask.ts, app/src/screens/AskScreen.tsx | #191 | Merged (#191, 2026-12-06); issue #176 closed. Ade's check on the demo phone is still to do |
| M4-ALL-01 | Camera + microphone concurrency on demo phone | TXT + INT | P0 | M2-TXT-05, M2-INT-07 | NOT_STARTED | Capture continues while listening, or the agreed fallback is documented | — | | Pausing capture needs Vision approval |
| M4-ALL-02 | Defect triage and fixes | ALL | P0 | C4 | NOT_STARTED | No open P0 defects | — | | |
| M4-VIS-02 | Contingency model evaluation (only if runtime fails) | VIS | P2 | runtime fails | DEFERRED | Same-contract proof test passes; Vision approves | — | | ADR-0002 clause |

### M5 — Stabilization and delivery
| ID | Task | Owner | Pri | Depends on | Status | Acceptance criteria | Expected files | PR | Notes |
|---|---|---|---|---|---|---|---|---|---|
| M5-INT-01 | Full regression on the release candidate | INT | P0 | M4 P0 | IN_PROGRESS | Unit, contract, integration, E2E all pass twice | `scripts/release_check.py` | #134 | Issue #187. `release_check.py --ref <rc>` (#131, merged in #134) runs the offline regression twice; PASS, all 9 checks in both runs, on main `d893877` (Ali, [#175](https://github.com/adeoluwa-4/second-look/issues/175#issuecomment-7458799769)). The run on the `v1.0-demo` tag is still to do |
| M5-ALL-01 | Documentation consistency review | ALL | P1 | M5-INT-01 | IN_REVIEW | Spec, roadmap, tracker, ADRs consistent | docs/ | #233 | Issue #181. Final pass on `d893877`: README, MASTER_SPEC, ERROR_PATHS, DEMO_SCRIPT, DEMO_RUNBOOK, PRIVACY_AUDIT, infra and scripts READMEs, this tracker |
| M5-INT-02 | Demo freeze: tag `v1.0-demo`, reset DB, `min_containers=1`, health check | INT | P0 | M5-INT-01 | IN_PROGRESS | Tag pushed; health all warm; spend limit verified | scripts/demo_check.py | #156 | Issue #175. `min_containers=1` merged (#156) and deployed ~14:01 UTC (#157); the DB reset, the tag and the F7 check are still to do. Checkpoint C5. Prep: `scripts/demo_check.py` (#120): health, scripted recall, warm-container and spend-limit checks. Checklist: [`DEMO_RUNBOOK.md`](DEMO_RUNBOOK.md) "Freeze" (#135) `GET /health` reports live `db_ping` and `vision_state` warm/cold, and demo_check reads them (#142) |
| M5-ALL-02 | Rehearsal + backup video | ALL | P0 | M5-INT-02 | NOT_STARTED | Demo script passes twice; video saved outside the repo | docs/design-v1/DEMO_SCRIPT.md | | Script written (#155): 3-minute flow, roles, fallbacks, backup-video shot list; rehearsal after M5-INT-02 |
| M5-INT-03 | Post-demo: scale to zero, rotate demo token | INT | P1 | Demo | NOT_STARTED | No warm containers; old token rejected | — | | Issues #185, #188. Checklist: [`DEMO_RUNBOOK.md`](DEMO_RUNBOOK.md) "Post-demo" (#135); post-demo script in PR #197 (open); the live run happens after judging |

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
| Milestone complete | Run `python scripts/tracker_counts.py --write` for the §1 counts; update checkpoint approvals; record the date |

Only the task owner changes a task's status, except Integration may mark `BLOCKED` when a contract changes.
