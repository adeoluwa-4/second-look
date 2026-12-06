# infra/

Modal app, GPU image and version pins (`images.py`, M1-INT-07), worker entry points. Owner: Integration.

## GPU runtime (M1-INT-07)

- `images.py`: the pinned GPU image (CUDA 12.8.1 devel base, Python 3.12, vLLM 0.19.1, torch 2.10.0+cu128, transformers 4.57.6), model revisions and the `secondlook-models` Volume (weights under `/models/hf`).
- `gpu_smoke.py`: smoke test. From the repo root: `python -m modal run -m infra.gpu_smoke` (`--step download|dinov2|qwen` runs one step). Ephemeral only; never `modal deploy` it. On Windows set `PYTHONUTF8=1` first.
- Neither file is imported by the tests; both import `modal` at module level.

## Backend on Modal (`modal_app.py`, M1-INT-04)

CPU only. `min_containers=1` for the demo freeze (#154, set by #156 and deployed at about 14:01 UTC on 2026-12-06, #157); it goes back to 0 (scales to zero) after the demo (runbook P1). Deployed providers are `modal` (§5.6).

**Demo freeze spend (#154, #156).** The $5 Modal spend limit is the whole budget, and
earlier GPU runs (#58 first deploy, #59 proof run, the F4 readiness probes) already count
against it. Warm, the vision L4 bills about $0.80/h even when idle (Ali's figure, not checked
against Modal's price list); the CPU backend adds a little. #156 is merged and both apps have
been warm since the 14:01 UTC deploy (#157), so they bill until P1. If the limit is hit, Modal
stops the apps. The Text parser app (`modal_text.py`) stays at `min_containers=0` and is not
deployed; rules answer (§11). Chipo runs P1 (both files back to 0, redeploy) right after
judging.

One-time secrets (values never go in the repo or chat):

```
python -m modal secret create second-look-supabase DATABASE_URL=<Supabase session pooler URL>
python -m modal secret create second-look-demo DEMO_TOKEN=<token>
```

Make the token with `python -c "import secrets; print(secrets.token_urlsafe(24))"` and put the same value in the app's `EXPO_PUBLIC_DEMO_TOKEN`. It is treated as public (§10); rotate it after the event. The backend refuses to start with the local value `dev-only`.

Deploy from the repo root (on Windows set `PYTHONUTF8=1` first):

```
python -m modal deploy infra/modal_app.py
curl https://<workspace>--second-look-api.us-east.modal.run/api/v1/health
```

## Text parser worker

`infra/modal_text.py` defines `second-look-text.TextWorker.complete_json`. It loads the
existing pinned Qwen3-VL-4B weights from `secondlook-models` and produces text-only guided
JSON. The backend applies the existing parser validation, copy checks and rules fallback.
The deterministic answer composer stays on backend CPU.

After review and hosting approval, Integration can deploy from the repo root with
`python -m modal deploy infra/modal_text.py`, then redeploy `infra/modal_app.py` with the
provider change. Missing deployment, worker errors, invalid output and the configured
`PARSER_TIMEOUT_S` deadline all preserve the rules-parser path. Calls that fail or exceed
their deadline are cancelled. A late submission is cancelled when its handle arrives.

The Text worker scales to zero and has at most one L4 container. Cold starts (90-100 s)
exceed the parser deadline (`PARSER_TIMEOUT_S`, 1.5 s). Warm it before testing the LLM path, and include it
in the reviewed warm-container configuration for the demo. A separate Text container can
consume another L4 alongside Vision, so Integration must check the hosting budget first.
No additional database credential is supplied to Text.

Demo decision (Ade, #139): the Text app stays undeployed for the demo unless Integration
approves the hosting cost; typed questions then answer through the rules parser (§11), which
is what the C3 run used. It is not deployed: the 14:01 UTC deploy reports
`text_state: not_deployed` (#157). Until deployed, the backend remembers a missing or unreachable
worker for 10 seconds, so questions do not each pay a lookup round trip. Cost of a warm
Text container: one more L4 for each warm hour. Check current Modal pricing before deciding;
this document does not state a price.

Local fake-worker tests cover provider output validation, cancellation and fallback.
Actual pinned-model schema decoding, hosted cancellation and warm/cold latency remain
pending a separately authorized GPU run. Verify `parser="llm"` in a direct parser check,
since a successful answer through fallback alone does not demonstrate LLM parsing.
