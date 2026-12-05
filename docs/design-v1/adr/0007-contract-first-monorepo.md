# ADR-0007: Contract-first monorepo with mock providers

| Field | Value |
|---|---|
| Decision ID | ADR-0007 |
| Date | 2026-12-05 |
| Status | Accepted at C1 |
| Affected components | Vision · Text · Integration |
| Approvers | All three workstreams |

## Context
Three contributors start from an empty repository with a fixed deadline and must work in parallel without waiting on GPUs or each other.

## Options considered
| Option | Pros | Cons |
|---|---|---|
| Separate repos per workstream | Full isolation | Contract drift; harder end-to-end testing |
| One repo, one shared Python project, workstream-owned directories, shared Pydantic contracts and mocks | One source of truth; CI checks contracts; parallel work on mocks | Shared root files need ownership rules |
| Microservices with separate deployments | Independent deploys | Overhead not justified for one household |

## Decision
One repository with `shared/`, `vision/`, `text/`, `backend/`, `infra/`, `db/`, `app/`, `tests/`. Contracts are Pydantic v2 models in `shared/`; each workstream ships a mock beside its real implementation; the backend selects providers by config. TypeScript types are generated from OpenAPI.

## Consequences
Shared files change through normal reviewed PRs (MASTER_SPEC §8.2, C1); contract approval checkpoints in the roadmap.
