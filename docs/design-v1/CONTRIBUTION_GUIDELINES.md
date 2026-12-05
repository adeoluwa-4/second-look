# SecondLook Contribution Guidelines

Applies to every contributor and every coding agent. Scope and decisions: `MASTER_SPEC.md`. Tasks: `TASK_TRACKER.md`.

## 1. Workstreams and ownership

| Workstream | Owns | Branch prefix |
|---|---|---|
| Vision | `vision/`, `infra/modal_vision.py` worker body, `shared/…/fixtures/vision/`, `tests/vision/` | `vision/` |
| Text | `text/`, `app/src/voice/`, `app/src/screens/Ask*`, `infra/modal_text.py` worker body, `shared/…/fixtures/text/`, `tests/text/` | `text/` |
| Integration | `shared/…/contracts/`, `backend/`, `db/`, `infra/` (rest), `app/` (rest), `tests/api|contracts|integration|e2e/`, root config, `docs/` planning files | `integration/` |

Edit another workstream's files only when the task requires it, and then only through a PR that owner approves. Shared files (contracts, root config, `infra/images.py`, `app/package.json`) have no single owner: change them through a normal reviewed PR (`MASTER_SPEC.md` §8.2).

## 2. Branches

- `main` is stable and changes through reviewed pull requests (team convention; not enforced by branch protection for now).
- One branch per task: `vision/<feature>`, `text/<feature>`, `integration/<feature>`, `fix/<issue>`, `docs/<topic>`. Example: `vision/screening-anchor`.
- Branch from the latest `main`. Keep branches short-lived; merge `main` into your branch (do not rebase shared branches) before opening the PR.
- Only the branch's author pushes to it, unless they invite a pair.

## 3. Git sanitation

- Never overwrite another contributor's work. Never commit directly to `main`.
- **No force pushes and no history rewriting** on `main` or shared branches. On your own unmerged branch, only with `--force-with-lease` and only if no one else uses it.
- Do not merge a stale local `main` into `main`: run `git fetch` and work from `origin/main`.
- Keep commits focused, one logical change each, with a descriptive message: `vision: add anchor scheduler`, `integration: claim frames atomically`.
- No tool or AI attribution lines, co-author trailers or emojis in commits or PRs. The author is the person who owns the branch.
- Never commit credentials, `.env`, local virtual environments, `node_modules`, build output, generated `ios/`/`android/`, model weights, images, video, audio recordings or face data. Check `git diff --staged` before every commit.
- Maintain `.gitignore` (Integration owns it). New ignore patterns go in the PR that needs them.
- Avoid changes to unrelated files, including formatting-only changes outside your task.
- **Agents:** a planning or review agent does not commit, push, open PRs or merge without explicit authorization from the human it works for. Implementation agents follow the same branch and scope rules as people and stop to ask when a change falls outside their task's files.

## 4. Before opening a pull request

1. Tests for the change pass locally (`pytest` for Python, app tests where relevant).
2. Contract tests pass if any contract, fixture or worker output changed.
3. `TASK_TRACKER.md` rows for your tasks are updated in the same PR.
4. Docs updated if behavior, contracts or decisions changed.
5. The PR template below is filled in completely, including the Architectural Impact Assessment.

## 5. Review and merge

- One approval from another workstream is required; for contract changes, the affected workstreams should review.
- The reviewer checks: tests ran (not just "should pass"), scope stayed inside the task, no secrets or media, tracker and docs consistent.
- The PR author merges after approval. Any merge method is fine for now.
- Delete the branch after merge.

## 6. Pull request template

Copy into `.github/pull_request_template.md` (task M0-INT-02).

```markdown
## Summary
<!-- What this PR does in 1–3 sentences -->

## Motivation
<!-- Why it is needed; link the requirement (MASTER_SPEC §) -->

## Related tasks and milestone
<!-- e.g. M2-VIS-01 (M2) -->

## Files and modules affected

## Tests performed
<!-- Commands run and their results. Label mock / local / phone / hosted results separately -->

## Dependencies
<!-- New packages, runtime pins, or tasks this depends on -->

## Interface or schema changes
<!-- Contract models, API routes, DB migrations, fixtures. "None" if none -->

## Potential regressions

## Documentation updates

## Tracker updates
<!-- Task IDs and new statuses -->

## Architectural Impact Assessment (mandatory)
- What changed?
- Why?
- Does it affect Vision? (yes/no + how)
- Does it affect Text? (yes/no + how)
- Does it affect Integration? (yes/no + how)
- Are shared contracts affected? (version bump?)
- Do other contributors need to make changes?
- Are existing tests still valid?
- Are new tests required?
- Does MASTER_SPEC need updating?
- Does the roadmap need updating?
- ADR needed? (link)
```

## 7. Significant changes

A change is significant if it touches a shared contract, the architecture, a technology choice, privacy behavior, cost, or milestone scope. For those, follow `IMPLEMENTATION_ROADMAP.md` §5: cite the original requirement, explain the reason, assess impact on all three workstreams, list affected interfaces, update tasks and tests, update MASTER_SPEC/roadmap/tracker in the same PR, and add an ADR (`docs/design-v1/adr/0000-template.md`) when the decision is architectural.

## 8. Design PRs and work issues

Two phases, in this order:
1. **Decisions happen in PRs.** Someone proposes; each reviewer reviews once (`secondlook-review-critique`); the author posts a decision table (accept, reject, defer); the docs are updated in that same PR; it merges. Once merged, the decision is final and lives in `docs/design-v1/`.
2. **Work happens in issues.** Issues are created after the design PR merges. Each issue is a task built on decisions already made, with no design debate inside it.

If a task raises a new design question, open a small PR to change the doc (or an ADR). Don't decide it in the issue or in chat.

## 9. Resolving conflicts between implementations

1. Each side states its option and trade-off in the PR (or an ADR draft) in under 10 lines.
2. Apply the project priority: **cheap > features/capabilities > simple**, then evidence from tests.
3. The owning workstream decides inside its directory; Integration decides cross-component contracts.
4. If unresolved within 30 minutes, all three decide together. Record the outcome and the rejected option in an ADR.

## 10. Local setup expectations

- Python 3.12 or 3.13 locally (the Modal image uses 3.12), one virtual environment from the root `pyproject.toml` (`pip install -e ".[dev]"`, plus `[vision]` or `[text]` extras only if you run models locally).
- Node version from `app/.nvmrc`; add app packages with `npx expo install`.
- Configuration from `.env` (copy `.env.example`); use `*_PROVIDER=mock` for routine work, so no GPU or Mac is needed.
- Spending hosted GPU credits, deploying, or recording live media requires the Integration owner's go-ahead.
