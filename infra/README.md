# infra/

Modal app, GPU image and version pins (`images.py`, M1-INT-07), worker entry points. Owner: Integration.

## GPU runtime (M1-INT-07)

- `images.py`: the pinned GPU image (CUDA 12.8.1 devel base, Python 3.12, vLLM 0.19.1, torch 2.10.0+cu128, transformers 4.57.6), model revisions and the `secondlook-models` Volume (weights under `/models/hf`).
- `gpu_smoke.py`: smoke test. From the repo root: `python -m modal run -m infra.gpu_smoke` (`--step download|dinov2|qwen` runs one step). Ephemeral only; never `modal deploy` it. On Windows set `PYTHONUTF8=1` first.
- Neither file is imported by the tests; both import `modal` at module level.
