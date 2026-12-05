# ADR-0006: No images or audio persisted

| Field | Value |
|---|---|
| Decision ID | ADR-0006 |
| Date | 2026-12-05 |
| Status | Accepted |
| Affected components | Vision · Text · Integration |
| Approvers | Team |

## Context
Frames show the inside of a home and incidental people. Storing frames at 1 fps would be ~216 MB/hour, exceeding the free database within hours.

## Options considered
| Option | Pros | Cons |
|---|---|---|
| Store frames | Replay, debugging | Privacy, storage cost |
| Store thumbnails per sighting | "Here's where I saw it" view | Privacy; rejected by Vision |
| Store text sightings only | Private, ~1 MB/day | No visual evidence for users or debugging |

## Decision
Only structured text sightings and room embeddings are stored. Frames and audio live in server memory and are released after skip, expiry, completion or failure. The phone deletes its cache file per the cleanup rule. No bytes in logs, DB or disk retries.

## Consequences
Worker crashes after the phone deletes its copy are unrecoverable and recorded as `failed`. Debugging relies on structured logs and frame status rows.
