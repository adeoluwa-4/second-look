# ADR-0003: Model calls are internal; the backend is the sole database writer

| Field | Value |
|---|---|
| Decision ID | ADR-0003 |
| Date | 2026-12-05 |
| Status | Accepted |
| Affected components | Vision · Text · Integration |
| Approvers | Integration; Vision (change request R1 to COMPUTER_VISION.md) |

## Context
COMPUTER_VISION.md sketched public routes for room identification, item description and observation writes.

## Options considered
| Option | Pros | Cons |
|---|---|---|
| Public model routes | Simple to call from anywhere | Phone coordinates several calls per frame; anyone with the URL can write fake sightings or spend GPU credits; cap and validation enforced in many places |
| Internal functions behind the backend | One enforcement point for cap, validation and merge rule; models swappable without app changes | Backend is a central dependency |

## Decision
The phone sends each frame once to `/vision/frames`. The backend calls vision and text functions internally (`.remote()` on Modal or in-process for CPU logic). Only the backend writes to the database.

## Consequences
Workers return contracts, never touch the DB. Mocks plug in at the provider layer. COMPUTER_VISION.md §6 route table needs a note (tracker task).
