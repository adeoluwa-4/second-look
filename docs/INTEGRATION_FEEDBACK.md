# SecondLook integration response review

**Recommendation for revision 3.** Start independent work with mock inputs. Keep Option B. Resolve the repeat, retry and follow-up rules before wiring the components together. Verify permissions, access and a zero-spend limit before live household use.

These are suggested replies from the vision perspective. They are not team approvals. This review compares INTEGRATION_REVIEW_RESPONSE.md with the agreed vision design. Revision 2, the PR, runtime and billing settings were not independently verified.

## Suggested replies to section 5

| Item | Reply | Reason or smallest change |
|---|---|---|
| D1 | Agree | Keep Qwen3-VL-4B-Instruct primary. Switch only with Ali’s approval after a runtime failure and a same-contract test on representative items. Pin each model with its compatible runtime. Same host does not guarantee zero cost. |
| D2 | Modify | Keep strict inserts. 1.5 MB/hour assumes five items per call and 500 bytes per row. It excludes indexes and frame logs and is not a maximum. |
| A1 | Modify | Keep same-frame sightings separate. Also prevent two sightings in one batch from updating the same earlier row. |
| A2 | Modify | Claim each frame ID atomically and commit its sightings and completion status together. Retry analysis once only while bytes remain in memory. After a worker crash with no bytes, record failure. |
| A3 | Agree | Rank and speak using the latest capture time. Preserve the earliest capture time for merged sightings and include the day where needed. |
| A4 | Modify | Keep an ordered list for the active search. A tie-breaker alone cannot freeze changing results. Skip obvious repeats of the same clue, preserve distinguishable items, and say “I don’t have another match” when exhausted. |
| A5 | Modify | Count queued and currently running work. Use the proposed wording and return completed results first. |
| A6 | Agree | Keep separate outcomes and the independent processing flag. |
| A7 | Agree | Confirm with the voice owner that the backend formats one household-local answer for both speech and chat. |
| A8 | Modify | Keep neutral wording. Omit missing details, room, location and their connecting words. |
| A9 | Modify | Separate upload retries from worker retries. Reuse the frame ID, clean up interrupted uploads and avoid a disk retry queue. A 202 response does not guarantee successful analysis. |
| A10 | Agree | Use the proposed multipart fields. Apply the same image cleanup to room setup uploads. |
| A11 | Agree | Reload references after changes. An older request should not roll the worker back to stale references. |
| A12 | Agree | Measure spoken-answer latency under the starting vision load before deciding whether to split workers. |
| A13 | Modify | Set and verify a $0 workspace spend limit after credits. Check credits and usage separately. Manual monitoring cannot enforce free-only use. |
| A14 | Agree | Keep capture pauses a last resort and disclose any gap in observation. |
| A15 | Modify | Treat a bundled token as public. Limit it to an isolated demo with staged data, restricted routes, rate limits and expiry. Do not use it alone to protect household records. |
| A16 | Agree | Confirm host permission and available credits before live use. |
| A17 | Modify | Keep the 10-second timer. For the 5/min and 3/min trials, agree how to skip distinct anchors when full. Drop redundant views first and count skipped frames. |
| X1 | Agree | With no active search, ask which item the wearer means. A new item request starts a new search. |
| X2 | Modify | Preserve referenced frame rows. Prune only terminal unreferenced rows after the retry window, including when a frame updated an older sighting. |
| X3 | Modify | Keep timezone-aware timestamps. Allow for phone/server clock differences around session start and flag suspect times before ranking. |
| X4 | Modify | Require the same session, matching visible details, room and spot, and evidence of one continuous glance up to about 60 seconds. If continuity is unavailable, insert separately. |
| X5 | Agree | Review the same pushed revision across owners and identify the commit in the review. |

## Two examples to settle together

- **Two similar remotes.** One previous sighting and two remotes visible now must not collapse into one row. Conversely, three separate records of the same indistinguishable desk clue need not produce three identical spoken answers. Keep the records. Handle repetition when presenting matches.
- **Worker crash after acceptance.** Once the phone deletes its cache file, a crash can destroy the only remaining copy. Mark that frame failed if recovery is impossible. Never treat it as a successful empty observation or save image bytes to disk to enable recovery.

## References

- [Modal budgets and net spend limits](https://modal.com/docs/guide/budgets)
- [React Native security and bundled secrets](https://reactnative.dev/docs/0.82/security)
