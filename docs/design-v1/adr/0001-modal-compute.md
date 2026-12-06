# ADR-0001: Host backend and models on Modal

| Field | Value |
|---|---|
| Decision ID | ADR-0001 |
| Date | 2026-12-05 |
| Status | Accepted |
| Affected components | Vision · Text · Integration |
| Approvers | Integration (hosting owner); team |

## Context
The models (Qwen3-VL-4B, DINOv2-S, faster-whisper large-v3, a parser LLM; faster-whisper was later deferred and is not in the demo, see ADR-0004) need a GPU, a public HTTPS endpoint and zero cost (MASTER_SPEC NFR-3).

## Options considered
| Option | Pros | Cons |
|---|---|---|
| Modal | $30/month free credits, per-second GPU billing, Python-native, public endpoints, Volumes; benchmarked end to end | Credits finite; cold starts |
| Beocat (K-State HPC) | Free GPUs | Outbound-only networking (worker polling), killable jobs, PII policy excludes household data |
| DigitalOcean droplet | Already owned | 1 vCPU / 1 GB RAM, no GPU |
| Hosted APIs (Groq, OpenRouter, OpenAI) | No ops | Per-call cost, rate limits, no free vision, "wrapper" perception |

## Decision
Modal for the backend (CPU) and GPU workers. L4 for development, L40S for the demo. vLLM in server mode with `--enforce-eager`; weights on a Modal Volume. `max_containers=1` per GPU function; `min_containers=1` only during judging. Spending: usage limit $35 and spend limit $5 set in Modal; Chipo is notified and decides whether to add credits (C1, D-I4).

## Consequences
Runtime pins live in `infra/images.py` and must be retested together. Measured reference: cold start 46 s, warm STT+LLM 0.6 s on L40S. A spending-limit verification task gates live use.
