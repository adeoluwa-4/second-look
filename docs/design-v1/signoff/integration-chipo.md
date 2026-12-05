# C1 sign-off: Integration (Chipo)

**Signed:** ☑ Chipo · Date: 2026-12-05

### D-I1 Public API and shared contracts (MASTER_SPEC §7.1–7.3)
- **Current architecture:** Proposed. 16 routes under `/api/v1`, one error envelope, Pydantic v2 models in `shared/`, TypeScript types for the app generated from OpenAPI.
- **Recommendation:** Approve; freeze as v1.0 at C2 once fixtures and mocks pass the contract tests.
- **Why:** The phone, the backend and both workers share one definition, so drift is caught in CI instead of at the demo.
- ☑ Approve ☐ Change · **Notes:** Approve as v0.1; detail is in MASTER_SPEC §7; freeze at C2.

### D-I2 Repo layout and mocks (ADR-0007, MASTER_SPEC §8)
- **Current architecture:** Proposed. One repo: `shared/`, `vision/`, `text/`, `backend/`, `infra/`, `db/`, `app/`, `tests/`. Each workstream ships a mock next to its real code; `*_PROVIDER=mock|modal` picks which one runs.
- **Recommendation:** Approve.
- **Why:** All three can build in parallel with no GPU or Mac. One root `pyproject.toml` keeps setup to one command.
- ☑ Approve ☐ Change · **Notes:**

### D-I3 Shared-file ownership (MASTER_SPEC §8.2)
- **Current architecture:** Proposed. You own the contracts, root config, `.gitignore`, `infra/images.py` and the app's `package.json`. Changes need approval from every workstream affected.
- **Recommendation:** Approve.
- **Why:** These are the files most likely to cause merge conflicts or break someone else's work silently.
- ☐ Approve ☑ Change · **Notes:** No single owner. Anyone may change a shared file through a normal PR; PR review catches conflicts.

### D-I4 Hosting on Modal and the spending cap (ADR-0001, O7)
- **Current architecture:** Accepted: Modal with L4 for development, L40S for the demo, `max_containers=1` per GPU function. Open: a $0 limit after the free credits are used, and checking Modal's terms for household images.
- **Recommendation:** Set and verify the $0 limit now (M1-INT-08). Check the terms before any live frames.
- **Why:** Free credits only matter if overspend is impossible. Live household images are the one privacy risk we haven't checked.
- ☐ Approve ☑ Change · **Notes:** Spending stops when the credits are used up and Chipo is notified; Chipo decides whether to add credits. Check Modal terms before live frames.

### D-I5 Parser model (O3, joint with Text)
- **Current architecture:** Open.
- **Recommendation:** Reuse Qwen3-VL-4B; measure it in M1-INT-07; split it out only if answers exceed 2 s under vision load.
- **Why:** Cheapest option with one fewer model to host and pin. (Same row as Ade's D-T7; both must agree.)
- ☑ Approve ☐ Change · **Notes:** LLM-first with Qwen3-VL-4B.

### D-I6 Test database (O10) — backend database is shelved
- **Current architecture:** Open.
- **Recommendation:** When the backend database comes back, use a separate `test` schema in the same Supabase project, reset by `scripts/reset.py`.
- **Why:** Free, nothing to install on three different machines, and the same Postgres version as production.
- ☑ Approve ☐ Change ☐ Defer · **Notes:** Separate test schema.

### D-I7 Git process (CONTRIBUTION_GUIDELINES)
- **Current architecture:** Agreed on paper but not enforced. PRs #4 and #5 were merge commits, not squash, and `main` still allows direct pushes.
- **Recommendation:**
  - Set squash merge as the repo default.
  - Ask the repo owner (adeoluwa-4) to require PRs on `main`.
  - Update the `secondlook-git` skill to the `vision/ text/ integration/` branch names (M0-INT-02).
- **Why:** Stops the stale-`main` merges that brought old commits back, and gives `main` one clean commit per task.
- ☐ Approve ☑ Change (deferred) · **Notes:** Dropped for now to keep it simple. No squash default, no PR-required rule, git skill unchanged.
