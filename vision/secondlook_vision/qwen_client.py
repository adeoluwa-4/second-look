"""Qwen3-VL through vLLM with schema-forced JSON (the ``DescriptionClient`` in describe.py).

vLLM is imported lazily so tests and CI never need it; it exists only in the Modal GPU
image (infra/images.py). Engine settings follow the passing smoke test in infra/gpu_smoke.py.
"""

from base64 import b64encode
from typing import Any

from .describe import QWEN_MODEL, VisionOutputTruncated

# Match the pinned runtime in infra/images.py without importing Modal.
QWEN_REVISION = "ebb281ec70b05090aa6165b016eac8ec08e71b17"
# Bounds decode time while leaving room for 20 sightings (the FrameDescription cap) with
# long details and locations. A reply that hits it raises VisionOutputTruncated.
MAX_TOKENS = 1536


def _sampling_params(schema: dict[str, Any], max_tokens: int) -> Any:
    """Schema-forced JSON at temperature 0, for either vLLM structured-output API."""
    from vllm import SamplingParams

    try:
        from vllm.sampling_params import StructuredOutputsParams

        return SamplingParams(
            temperature=0,
            max_tokens=max_tokens,
            structured_outputs=StructuredOutputsParams(json=schema),
        )
    except (ImportError, TypeError):
        from vllm.sampling_params import GuidedDecodingParams

        return SamplingParams(
            temperature=0,
            max_tokens=max_tokens,
            guided_decoding=GuidedDecodingParams(json=schema),
        )


class QwenClient:
    """Load the engine once; each call sends one image and the prompt and returns raw JSON."""

    def __init__(self, *, max_tokens: int = MAX_TOKENS, llm: Any = None) -> None:
        if llm is None:
            from vllm import LLM

            llm = LLM(
                model=QWEN_MODEL,
                revision=QWEN_REVISION,
                max_model_len=4096,
                gpu_memory_utilization=0.70,  # leaves room for DINOv2 on the same L4
                enforce_eager=True,  # ADR-0001
                limit_mm_per_prompt={"image": 1, "video": 0},
                mm_processor_kwargs={"max_pixels": 640 * 480},
                seed=0,
            )
        self._llm = llm
        self._max_tokens = max_tokens

    def complete_json(self, image: bytes, prompt: str, schema: dict[str, Any]) -> str:
        url = f"data:image/jpeg;base64,{b64encode(image).decode()}"
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": url}},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        params = _sampling_params(schema, self._max_tokens)
        output = self._llm.chat(messages, params, use_tqdm=False)[0].outputs[0]
        if output.finish_reason == "length":
            raise VisionOutputTruncated
        return output.text
