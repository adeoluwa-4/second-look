# ADR-0006: No images or audio persisted

| Field | Value |
|---|---|
| Decision ID | ADR-0006 |
| Date | 2026-12-05 |
| Status | Accepted (amended 2026-12-06, #42) |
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

Images are not stored by Second Look (no DB, logs or disk). Modal may retain function inputs, including frame bytes sent to the worker with `.spawn()` and upload bodies to our `asgi_app` Web Function, for up to 7 days, encrypted, then deletes them ([security guide](https://modal.com/docs/guide/security)). The privacy rules and the conditions for sending frames to Modal are in MASTER_SPEC §10.

## History
- **2026-12-05:** accepted.
- **2026-12-06 (#42, from the #38 terms check):** corrected the retention fact. The decision is unchanged: Second Look stores no images or audio. Modal keeps function inputs for up to 7 days, so "never stored" holds for our code only, not for Modal.
- **2026-12-06 (#145):** checked Modal's docs: `@modal.asgi_app` is a Web Function, so upload request bodies may also be retained for up to 7 days (Modal's docs do not say outright that the HTTP body is the Web Function's input; we assume it is), besides each `.spawn()` worker input, including retries. Decision unchanged; the zero-retention follow-up is in MASTER_SPEC §10.
