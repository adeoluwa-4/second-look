# SecondLook Implementation Roadmap

**Status:** Draft v0.1 · **Owner:** Integration · **Source of truth for scope:** `MASTER_SPEC.md` · **Task detail:** `TASK_TRACKER.md`

The roadmap sequences work by technical dependency, not calendar dates. The only fixed date is external: coding ends Sun 2026-12-06 08:45 AM. When time runs short, finish **P0** tasks (the demo's critical path) before P1/P2 and defer by updating the tracker, not by skipping acceptance criteria.

The new codebase starts empty. Nothing from the reference design docs is implemented.

---

## 1. Dependency overview

```
M0 Architecture & setup ──C1 contracts v0.1 approved──┐
                                                      ▼
M1 Shared foundations ─────────C2 contracts v1.0 frozen (fixtures + mocks pass)
   │  (runtime re-pin M1-INT-07 runs in parallel from here to M3)
   ▼
M2 Independent development  ── Vision ║ Text ║ Integration  (all against mocks)
   ▼
M3 Component integration ── C3 typed recall E2E ── C4 live walkthrough E2E
   ▼
M4 Validation & refinement (experiments, device tests, defects)
   ▼
M5 Stabilization & delivery ── C5 release baseline (tag) → demo
```

### Critical path (P0)
M0-ALL-01 → M1-INT-01 → M1-INT-03/04 → M2-INT-02..06 → M3-ALL-01 → M1-INT-07 + M2-VIS-03/04 → M3-INT-01 → M3-ALL-02 → M5-INT-02.
The long pole is the GPU runtime (vLLM ≥ 0.11 with Qwen3-VL); it starts in M1 and runs in parallel.

### Checkpoints

| ID | Checkpoint | Who approves | Unblocks |
|---|---|---|---|
| C1 | Contracts v0.1 and architecture approved (**reached 2026-12-05, PR #6**) | Vision, Text, Integration | Fixtures, mocks, pure logic in all three workstreams |
| C2 | Contracts v1.0 frozen: every fixture and mock passes contract tests; O4 decided (**reached 2026-12-06, PR #74**) | All three | Backend wiring against mocks; app type generation |
| C3 | Typed recall end-to-end on seeded data (real parser + composer, mock vision) | Integration + Text | Live vision integration |
| C4 | Live walkthrough end-to-end on deployed stack | All three | Experiments and tuning |
| C5 | Release baseline tagged; demo script passes twice | All three | Demo |

---

## 2. Milestones

### Milestone 0 — Architecture and project setup

| Item | Detail |
|---|---|
| **Objective** | Agree on what to build and how the pieces connect; create an empty, well-structured repository |
| **Features** | Approved MASTER_SPEC and contracts v0.1; ADR statuses set; repo skeleton; Git conventions and PR template; CI skeleton; reference-doc cleanup |
| **Workstreams** | All (approval); Integration (scaffold, conventions); Vision and Text (reference-doc change requests, open decisions) |
| **Prerequisites** | None |
| **Dependencies** | None |
| **Deliverables** | Signed approvals in TASK_TRACKER; directory tree from MASTER_SPEC §8 with placeholder READMEs; `pyproject.toml` with extras; `.env.example`; `.gitignore`; `.github/pull_request_template.md`; `ci.yml` running an empty test suite; updated team Git skill |
| **Acceptance criteria** | All three owners marked Approve on M0-ALL-01; ADR-0005 and ADR-0007 Accepted or revised; `pip install -e .[dev]` and `pytest` succeed on a clean clone on two machines; CI green on an empty PR |
| **Testing** | CI smoke run; clean-clone install on Windows and macOS |
| **Definition of Done** | All M0 P0 tasks COMPLETED in the tracker with PR links |

**Parallel:** scaffold (M0-INT-01..03) can be drafted while approval (M0-ALL-01) is pending, but is not merged until C1.

### Milestone 1 — Shared foundations

| Item | Detail |
|---|---|
| **Objective** | Make the contracts executable and give every workstream mocks, fixtures, config, a database and a running backend shell |
| **Features** | Contracts package; settings and provider selection; DB migration v1 and test DB; FastAPI skeleton with error envelope, auth, health, logging; Modal CPU deploy; Expo app shell with generated API types; Vision and Text fixtures and mocks; contract test suite; GPU runtime re-pin experiment; spend limit and hosting permission |
| **Workstreams** | Integration (most); Vision (fixtures, mock); Text (fixtures, mock) |
| **Prerequisites** | C1 |
| **Dependencies** | Contracts (M1-INT-01) before fixtures validate; migration before DB-backed routes |
| **Deliverables** | `shared/secondlook_shared/contracts/*`; `vision/secondlook_vision/mock.py`; `text/secondlook_text/mock.py`; `shared/secondlook_shared/fixtures/{vision,text}/`; `db/migrations/0001_init.sql`; `backend/` skeleton deployed; `app/` shell; `tests/contracts/`; runtime report in tracker notes |
| **Acceptance criteria** | Contract tests pass for every fixture and mock; `GET /api/v1/health` returns 200 on Modal; app calls health from Expo Go; runtime report lists versions, GPU memory, load times, warm latencies; $0 spend limit verified |
| **Testing** | Unit tests for contracts (valid and invalid examples); contract tests in CI; migration applied to a fresh test schema twice (idempotent reset) |
| **Definition of Done** | C2 approved by all three owners; M1 P0 tasks COMPLETED |

**Parallel:** M1-VIS-01, M1-TXT-01, M1-INT-02..07 run concurrently once M1-INT-01 is merged. M1-INT-07 (runtime) and M1-INT-08 (spend/permission) are independent of everything else.

### Milestone 2 — Independent component development

| Item | Detail |
|---|---|
| **Objective** | Each workstream builds its real functionality against frozen contracts and mocks |
| **Features — Vision** | Screening and anchor scheduling; DINOv2 room embedding and matching; Qwen3-VL description with guided JSON and normalization; Modal vision worker; proof test; parameter decisions |
| **Features — Text** | Rules parser with aliases; LLM parser with copy-check and fallback; answer composer; Ask screen with keyboard dictation and typing, TTS (Expo Go) |
| **Features — Integration** | Rooms and reference routes; sessions and frame intake; queue, cap and status; write path with merge rule; search and continuation; `/assistant/query` orchestration; app setup and capture screens with cache cleanup; seed/reset scripts |
| **Prerequisites** | C2 (C1 suffices for pure-logic tasks) |
| **Dependencies** | Vision worker (M2-VIS-04) needs the runtime image (M1-INT-07). LLM parser (M2-TXT-02) needs the parser model decision (O3) or runs against a stand-in model. |
| **Deliverables** | `vision/`, `text/`, `backend/` modules with tests; Modal workers deployable; app screens |
| **Acceptance criteria** | Each module's unit tests pass; each workstream's outputs pass contract tests; backend integration tests pass with mock providers; app runs the full mock flow in Expo Go |
| **Testing** | Unit (all); contract (all); API integration with mocks (Integration); worker smoke tests on Modal (Vision, Text) |
| **Definition of Done** | All M2 P0 tasks COMPLETED; no open contract-change PRs |

**Parallel:** all three workstreams run fully in parallel. Inside Integration, M2-INT-02 → 03 → 04 are sequential; M2-INT-05/06 can proceed with seeded data.

### Milestone 3 — Component integration

| Item | Detail |
|---|---|
| **Objective** | Replace mocks with real components and prove the complete data flow |
| **Features** | Typed recall E2E with real Text (C3); real vision worker behind `/vision/frames`; live room walkthrough; live walkthrough E2E (C4); error-path tests; privacy verification |
| **Workstreams** | Integration leads; Vision and Text pair on their swaps |
| **Prerequisites** | M2 P0 complete; runtime image working; spend limit verified |
| **Dependencies** | C3 before live vision swap; C4 before M4 experiments |
| **Deliverables** | `tests/e2e/` scripts; deployed stack with `*_PROVIDER=modal`; privacy check report |
| **Acceptance criteria** | All MASTER_SPEC §12.2 cases pass on the deployed stack; error behaviors in §11 verified; no image or audio bytes found in DB, logs or server disk after a full session |
| **Testing** | E2E scripted runs; integration tests for each §11 row; grep/DB audit |
| **Definition of Done** | C4 approved; M3 P0 tasks COMPLETED |

### Milestone 4 — Functional validation and refinement

| Item | Detail |
|---|---|
| **Objective** | Measure, decide the open experimental questions, fix defects |
| **Features** | Cap test 10/5/3; voice decision test; latency under vision load and container layout; camera + microphone concurrency; defect triage; contingency model only if needed |
| **Workstreams** | Vision (cap test), Text (voice test), Integration (load test, defects), all (concurrency) |
| **Prerequisites** | C4 |
| **Dependencies** | O6 decided before the cap test; demo phone confirmed (O9) before the voice test |
| **Deliverables** | Experiment results recorded in tracker notes and, where a decision changes architecture, an ADR |
| **Acceptance criteria** | Operating cap chosen by the agreed rule; keyboard-dictation phone test recorded; warm answer ≤ 2 s under vision load or a container split adopted; no open P0 defects |
| **Testing** | Repeated runs with recorded metrics; regression suite after each fix |
| **Definition of Done** | All decisions recorded; M4 P0 tasks COMPLETED; tracker reflects any scope deferrals |

### Milestone 5 — Stabilization and delivery

| Item | Detail |
|---|---|
| **Objective** | Freeze a stable, verified release and deliver the demo |
| **Features** | Full regression; docs consistency review; demo freeze (tag, reset DB, warm GPU); rehearsal and backup recording; post-demo scale-down and token rotation |
| **Workstreams** | All |
| **Prerequisites** | M4 P0 complete |
| **Dependencies** | None beyond M4 |
| **Deliverables** | Git tag `v1.0-demo`; reset database; warm deployment; backup video; updated docs |
| **Acceptance criteria** | MASTER_SPEC §13 system acceptance criteria all met; demo script passes twice consecutively; spec, roadmap and tracker consistent |
| **Testing** | Full suite + E2E twice on the tagged commit |
| **Definition of Done** | C5 approved; M5 tasks COMPLETED or explicitly DEFERRED |

---

## 3. What must be agreed before Vision and Text work independently

1. **Contracts v0.1** (MASTER_SPEC §7): `FrameAnalysis`, `VisionSighting`, `ScreeningDecision`, `ParsedQuestion`, `SightingView`, `AssistantResponse`, error envelope, function signatures.
2. **Ownership** of directories and shared files (MASTER_SPEC §8.2).
3. **Mock behavior:** each mock returns fixture data for the same inputs; fixtures cover empty, failed, doorway, same-label-twice, null-location (Vision) and the utterance table plus every composer null case (Text).
4. **Provider selection** via config, so swapping a mock never touches another workstream's code.
5. **Open decisions with deadlines:** O2 (Text confirms parser/wording) before M2-TXT-02/03; O4 (score nesting, bbox units) before C2.

## 4. Coordination

| Topic | Rule |
|---|---|
| Ownership | One owner per directory (MASTER_SPEC §8). Another workstream changes it only via a PR approved by the owner |
| Shared files | Contracts, root config, `infra/images.py`, app `package.json`: no single owner; changed through normal reviewed PRs (C1) |
| Interface approval | Contract PRs need every affected workstream's approval and a version bump; breaking changes need an ADR |
| Integration checkpoints | C1–C5 above; each recorded in the tracker with approvers |
| Pairing | Vision + Integration on M3-INT-01; Text + Integration on M3-INT-02 and C3 |
| Conflicting implementations | 1) Each side writes the trade-off in the PR or an ADR draft (≤ 10 lines). 2) Decide by MASTER_SPEC priorities: cheap > features > simple. 3) The owning workstream decides inside its directory; Integration decides cross-component contracts; unresolved within 30 minutes → all three decide together; the losing option is recorded in the ADR |

## 5. Change management

For every significant change (contract, architecture, technology, privacy, cost, scope):

1. Identify the original requirement or decision (MASTER_SPEC section, ADR, task ID).
2. Explain why it must change (evidence: test result, defect, constraint).
3. Assess impact on Vision, Text and Integration (PR Architectural Impact Assessment).
4. List affected interfaces, modules and fixtures.
5. Update or add tracker tasks; mark dependents BLOCKED if needed.
6. Add the tests the change requires.
7. Update MASTER_SPEC, this roadmap and the tracker in the same PR.
8. Record architectural decisions as an ADR (new ADR supersedes, never edit an accepted one).

Spec, roadmap and tracker must agree after every merged PR. The reviewer checks this.
