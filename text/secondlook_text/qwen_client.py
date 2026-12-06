"""Text-only Qwen completion behind the existing LlmClient boundary."""

from typing import Any


class QwenTextClient:
    """Use an engine loaded once by the Modal container."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    def complete_json(
        self, prompt: str, schema: dict[str, Any], timeout_s: float | None = None
    ) -> str:
        from vllm import SamplingParams
        from vllm.sampling_params import StructuredOutputsParams

        params = SamplingParams(
            temperature=0,
            max_tokens=256,
            structured_outputs=StructuredOutputsParams(json=schema),
        )
        result = self.engine.chat([{"role": "user", "content": prompt}], params, use_tqdm=False)[
            0
        ].outputs[0]
        if result.finish_reason == "length":
            raise ValueError("parser output truncated")
        return result.text
