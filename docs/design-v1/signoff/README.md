# Checkpoint C1 sign-off

Each person reviews **only their own sheet** and marks every decision:

- `[x] Approve`: adopt the recommendation as written.
- `[x] Change`: write what you want instead in **Notes**. Integration updates the spec to match, and you re-check that row.

How to submit: edit your sheet on the `docs/c1-signoff` branch (or reply on the PR with "D-V1 approve, D-V3 change: …"). When all three sheets are complete, one PR updates `MASTER_SPEC.md`, the ADR statuses, `TASK_TRACKER.md` (C1 ticks, M0-ALL-01, M0-TXT-01) and removes the PROPOSED labels that were approved.

| Sheet | Person | Decisions |
| --- | --- | --- |
| [vision-ali.md](vision-ali.md) | Ali (Vision) | 7 |
| [text-ade.md](text-ade.md) | Ade (Text: speech, audio, parsing) | 7 |
| [integration-chipo.md](integration-chipo.md) | Chipo (Integration) | 7 |

References: `../MASTER_SPEC.md` (spec sections cited per row), `../adr/`.

## Result (2026-12-05)

C1 reached. Ali approved in a PR comment, Ade in a PR review, Chipo on their sheet. The author's decision table is in [DECISIONS.md](DECISIONS.md); all changes are applied to `MASTER_SPEC.md`, the ADRs, the guidelines and the tracker in this PR.
