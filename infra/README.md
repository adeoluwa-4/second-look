# infra/

Modal app, GPU image and version pins (`images.py`, M1-INT-07), worker entry points. Owner: Integration.

## GPU runtime (M1-INT-07)

- `images.py`: the pinned GPU image (CUDA 12.8.1 devel base, Python 3.12, vLLM 0.19.1, torch 2.10.0+cu128, transformers 4.57.6), model revisions and the `secondlook-models` Volume (weights under `/models/hf`).
- `gpu_smoke.py`: smoke test. From the repo root: `python -m modal run -m infra.gpu_smoke` (`--step download|dinov2|qwen` runs one step). Ephemeral only; never `modal deploy` it. On Windows set `PYTHONUTF8=1` first.
- Neither file is imported by the tests; both import `modal` at module level.

## Backend on Modal (`modal_app.py`, M1-INT-04)

CPU only. `min_containers=1` during the demo freeze (#154); otherwise 0 (scales to zero), restored after the demo (runbook P1). Deployed providers are `modal` (§5.6).

One-time secrets (values never go in the repo or chat):

```
python -m modal secret create second-look-supabase DATABASE_URL=<Supabase session pooler URL>
python -m modal secret create second-look-demo DEMO_TOKEN=<token>
```

Make the token with `python -c "import secrets; print(secrets.token_urlsafe(24))"` and put the same value in the app's `EXPO_PUBLIC_DEMO_TOKEN`. It is treated as public (§10); rotate it after the event. The backend refuses to start with the local value `dev-only`.

Deploy from the repo root (on Windows set `PYTHONUTF8=1` first):

```
python -m modal deploy infra/modal_app.py
curl https://<workspace>--second-look-api.modal.run/api/v1/health
```
