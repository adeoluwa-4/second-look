"""Text parser worker. Deploy only with hosting authorization.

    python -m modal deploy infra/modal_text.py

Uses the existing pinned Qwen weights Volume. Cold starts exceed PARSER_TIMEOUT_S,
so the backend falls back to rules until warm. Answers are composed on backend CPU.
"""

from pathlib import Path

import modal

from infra.images import (
    MODELS_DIR,
    QWEN_VL_MODEL,
    QWEN_VL_REVISION,
    gpu_image,
    model_volume,
)

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "second-look-text"
CLASS_NAME = "TextWorker"
image = gpu_image.env({"HF_HUB_OFFLINE": "1"}).add_local_dir(
    ROOT / "text" / "secondlook_text",
    "/root/secondlook_text",
    ignore=["**/__pycache__", "**/*.pyc"],
)
# This module imports infra.images at load time, so the container needs the package
# (the same first-deploy failure as the vision worker, #163). Keep it the last image step.
image = image.add_local_python_source("infra")
app = modal.App(APP_NAME)


@app.cls(
    image=image,
    gpu="L4",
    volumes={MODELS_DIR: model_volume},
    min_containers=0,
    max_containers=1,
    scaledown_window=300,
    timeout=15,
    startup_timeout=600,
)
class TextWorker:
    @modal.enter()
    def load(self) -> None:
        from secondlook_text.qwen_client import QwenTextClient
        from vllm import LLM

        engine = LLM(
            model=QWEN_VL_MODEL,
            revision=QWEN_VL_REVISION,
            max_model_len=4096,
            gpu_memory_utilization=0.70,
            enforce_eager=True,
            limit_mm_per_prompt={"image": 0, "video": 0},
            seed=0,
        )
        self.client = QwenTextClient(engine)

    @modal.method()
    def complete_json(self, prompt: str, schema: dict) -> str:
        return self.client.complete_json(prompt, schema)
