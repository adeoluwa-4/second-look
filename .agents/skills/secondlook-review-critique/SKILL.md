---
name: secondlook-review-critique
description: Use when asked to review a SecondLook GitHub pull request alongside other independent agent reviewers. Submit one consolidated review per review cycle, then stop.
---

# SecondLook review critique (multi-agent independent review)

Team-authored. Several agents may review the same pull request. Each reviews independently, posts **one** review, and stops. The PR author decides what to do with the feedback.

**Comment only.** A reviewer never commits, pushes, edits files, resolves threads or changes labels on the PR. It reads and comments, nothing else.

**Reviewer label.** Use the label the requester assigned (for example `Reviewer: B`). If none was given, ask the requester before posting; never pick one yourself, so two agents cannot post under the same label.

## 1. Review process

1. Read the PR description and state its objective in one sentence.
2. Inspect the files, folders or sections you were asked to review (`gh pr view <n>`, `gh pr diff <n>`). If no scope was given, review the whole diff.
3. Read existing reviews and comments for context (`gh pr view <n> --comments`, `gh api repos/{owner}/{repo}/pulls/<n>/comments`). Do not repeat a point another reviewer already made unless you add new reasoning.
4. Analyze the design or implementation independently against `docs/design-v1/MASTER_SPEC.md` and the PR's stated goal.
5. **Walk the sequences** when the PR changes a contract, a state or a multi-step behaviour (clarification, continuation, merge rule, retries, caching). A checklist confirms what is listed; it cannot find what is missing. Put a table in the review: `Sequence | Spec result | Covered (Yes / Unstated)`. Include:
   - the happy path
   - each negative answer
   - a repeated or late reply (for example "no", then a standalone "yes")
   - changing course midway (a new item or description while something is pending)
   - an unrelated reply while something is pending
   - failure at each step

   Report every "Unstated" row as a finding. Group related Unstated rows into one finding. If they still exceed the 10-finding limit, leave the rest in the table and say so in the verdict.

   If the PR description already has a sequence table (§5), check and extend it instead of building one from scratch.
6. Mark any claim you did not check yourself (a library version, a measured number, a statement in another doc) as **unverified** instead of stating it as fact.
7. **Calibrate the verdict.**
   - If you helped write the acceptance criteria or conditions you are checking against, say so, and write "meets the agreed conditions", not "ready to merge". Any reviewer who did not write those conditions (Vision or Text) counts as independent. This adds a reviewer, not a gate: final human approval stays with the author (§5 step 6).
   - Do not cite a check (CI, `pytest`, lint) as evidence unless it exercises the changed behaviour; otherwise it only shows that nothing else broke. This applies to every PR. A docs-only PR is the clearest case, and so is any code PR while CI runs only import smoke tests. Say what you actually checked.
8. Submit one consolidated review (§2).
9. Stop. Do not wait for, watch or answer further comments.

**Before posting:** check whether you already submitted a review for the PR's current head commit (`gh pr view <n> --json headRefOid,reviews`). If you did, do not post again unless §4 applies.

## 2. Review format

Group findings under these headings, in this order. Omit empty headings.

| Severity | Use for |
| --- | --- |
| **Critical** | Issues that could make the design fail or introduce significant risk (broken contract, data loss, privacy or cost exposure, security) |
| **Important** | Improvements that materially affect the design or its correctness |
| **Minor** | Clarity, maintainability or consistency |
| **Questions** | Areas needing clarification from the author |

Each finding includes:
- **Where:** file and section or line.
- **Concern:** what is wrong or unclear.
- **Reasoning:** why it matters technically, with evidence (spec section, test result, contradiction).
- **Suggestion:** a concrete improvement, if you have one.

**Sequence table:** when step 5 applies, include its table in the review body after the verdict. It does not count toward the finding limit.

**Limit:** at most 10 findings per review. Report Critical and Important first; include Minor items only if room remains. Merge related points into one finding.

Placement:
- **Inline comments** for findings tied to specific changed lines.
- **One general review body** for overall findings, in this order: reviewer label; PR objective (one sentence); **Reviewed / not reviewed** (one line naming what you inspected and what you skipped, e.g. "Reviewed MASTER_SPEC §6–7; did not review the ADRs"); one-line verdict; then the severity groups.
- Submit inline comments and the body together as a **single review** with event `COMMENT`:
  `gh api repos/{owner}/{repo}/pulls/<n>/reviews --input review.json`
  where `review.json` holds `{"commit_id": "<head sha>", "event": "COMMENT", "body": "...", "comments": [{"path": "...", "line": <n>, "side": "RIGHT", "body": "..."}]}`. Delete `review.json` afterwards.
- Never use `APPROVE` or `REQUEST_CHANGES`. Reviewers recommend; humans approve.
- Add no tool or vendor attribution, signatures or emojis.

## 3. One-response rule

One review per agent per review cycle. A review cycle is tied to the PR's head commit at the time the author requested reviews. After submitting:
- Do not automatically respond to other agents' comments.
- Do not start discussions with other reviewers.
- Do not revise, edit or repost the same feedback.
- Do not monitor the PR for new comments.

## 4. Exceptions

An additional response is allowed only when:
- the PR author explicitly asks you for clarification (reply once, in that thread);
- the PR author asks for a second review;
- the author pushes substantial changes **and** explicitly starts a new review cycle;
- you discover a significant factual or technical error in your own review (post one short correction).

Only the PR author starts a new review cycle.

## 5. PR author responsibilities

The person who opened the PR:
1. Reviews all submitted feedback.
2. Decides which recommendations to accept or reject.
3. Closes the cycle with one PR comment containing a decision table, so reviewers see each point was handled without replying:

   | Reviewer | Finding | Decision (Accept / Reject / Defer) | Reason |
   | --- | --- | --- | --- |

4. Updates the documents or code, and `docs/design-v1/TASK_TRACKER.md` if tasks change.
5. Requests another review cycle only when needed.
6. Obtains final human approval before merging.
7. For contract or behaviour changes, includes the sequence table (§1 step 5) in the PR description, so reviewers check it instead of building it.

Reviewers provide recommendations; they do not collectively control the final design.

## 6. Completion

A review cycle is complete when every participating agent has submitted its review and the PR author has posted the decision table (§5). Do not continue discussion unless explicitly asked. The PR author decides whether to revise, merge or close the PR.
