"""Modal GPU image, model pins and the weights Volume (M1-INT-07, MASTER_SPEC §9, ADR-0001).

All runtime pins live here and must be retested together (`python -m modal run
infra/gpu_smoke.py`). This module imports `modal` at import time, so nothing that
pytest imports may import it.

Pin rationale (checked 2026-12-05):
- vLLM 0.19.1 is the newest vLLM whose PyPI wheel depends on a CUDA 12.8 torch
  (torch 2.10.0, nvidia-*-cu12 12.8). vLLM 0.20+ moves to torch 2.11+ built for
  CUDA 13, which breaks the agreed CUDA 12.8 base. Qwen3-VL needs vLLM >= 0.11.
- transformers 4.57.6 is the last 4.x release (Qwen3-VL landed in 4.57); vLLM
  0.19.1 accepts >= 4.56 and excludes the early 5.x releases.
- Model revisions are pinned to Hugging Face commit hashes; both models are
  public (Apache-2.0) and need no token.
"""

from __future__ import annotations

import modal

PYTHON_VERSION = "3.12"
CUDA_BASE_IMAGE = "nvidia/cuda:12.8.1-devel-ubuntu22.04"

VLLM_VERSION = "0.19.1"
TORCH_VERSION = "2.10.0"  # what vllm==0.19.1 requires; listed so a resolver change fails loudly
TRANSFORMERS_VERSION = "4.57.6"

QWEN_VL_MODEL = "Qwen/Qwen3-VL-4B-Instruct"
QWEN_VL_REVISION = "ebb281ec70b05090aa6165b016eac8ec08e71b17"
DINOV2_MODEL = "facebook/dinov2-small"  # DINOv2 ViT-S/14, 384-dim embeddings
DINOV2_REVISION = "ed25f3a31f01632728cabb09d1542f84ab7b0056"

MODELS_DIR = "/models"
HF_HOME = f"{MODELS_DIR}/hf"

# Weights and caches. Created on first use; holds no secrets and no household data.
model_volume = modal.Volume.from_name("secondlook-models", create_if_missing=True)

gpu_image = (
    modal.Image.from_registry(CUDA_BASE_IMAGE, add_python=PYTHON_VERSION)
    .entrypoint([])
    .uv_pip_install(
        f"vllm=={VLLM_VERSION}",
        f"torch=={TORCH_VERSION}",
        f"transformers=={TRANSFORMERS_VERSION}",
        "pillow==13.0.0",
    )
    .env(
        {
            "HF_HOME": HF_HOME,
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "VLLM_NO_USAGE_STATS": "1",
            "DO_NOT_TRACK": "1",
        }
    )
)
