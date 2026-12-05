---
name: secondlook-git
description: Use before any SecondLook commit, push, branch or pull request, and whenever an agent starts editing files, to keep work on its own branch and inside its task's scope.
---

# SecondLook Git hygiene

Team-authored. Keep it simple: one task, one branch, one pull request.

## Branches

| Branch | Who | Rule |
| --- | --- | --- |
| `main` | Everyone, via pull requests only | Never commit, push, force-push, rebase or reset `main` directly. |
| `<github-username>/<short-task>` | One person (user branch) | Personal work and experiments. Only its owner pushes. |
| `feat/<area>-<short-task>`, `fix/…`, `docs/…`, `chore/…` | The task owner (feature branch) | One feature or change. Open a pull request into `main` when ready. |

Areas: `app`, `backend`, `vision`, `voice`, `db`, `infra`, `docs`.

## Steps for every agent session

1. **Check the branch first.** Run `git status` and `git branch --show-current`. If on `main`, create or switch to the user's branch or a feature branch before editing anything. Ask which one if unclear.
2. **Stay in scope.** Edit only the files the task needs, inside the task's area. Do not change another owner's design doc, skill, shared schema or folder unless the user asked for it. If the task needs a change outside its scope, stop and ask, or note it in the pull request for that owner.
3. **Stay on your branch.** Do not check out, commit to, rebase or push someone else's branch. Do not merge pull requests. Do not delete branches you did not create.
4. **Never rewrite shared history.** No `push --force` to `main` or to a branch others use. On your own unmerged branch, use `--force-with-lease` only when the user asks.
5. **Commit small and plain.** Pull `main` into your branch before opening a pull request. Use short messages such as `feat(vision): add frame screening`. No tool or AI attribution lines, co-author trailers or emojis. The commit author is the person who owns the branch.
6. **Never commit** secrets, `.env` files, images, video, audio recordings, face data, model weights or generated `ios/` and `android/` folders. Check `git diff --staged` before each commit.
7. **Open a pull request into `main`** with a short summary of what changed and what was checked. One teammate approves before merge. Changes to shared contracts (API routes, schemas, database migrations) also need the integration owner.

## Stop and ask when

- the current branch is `main` or belongs to someone else,
- the change touches files outside the task's area,
- a command would force-push, reset, rebase or delete anything shared,
- a merge conflict involves another owner's files.
