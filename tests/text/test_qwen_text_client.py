"""Check the pinned vLLM adapter with a fake engine and sampling module."""

import sys
import types

import pytest
from secondlook_text.qwen_client import QwenTextClient


@pytest.mark.parametrize("finish_reason", ["stop", "length"])
def test_text_completion_uses_schema_and_rejects_truncation(monkeypatch, finish_reason):
    monkeypatch.setitem(
        sys.modules, "vllm", types.SimpleNamespace(SamplingParams=lambda **kwargs: kwargs)
    )
    monkeypatch.setitem(
        sys.modules,
        "vllm.sampling_params",
        types.SimpleNamespace(StructuredOutputsParams=lambda **kwargs: kwargs),
    )
    schema = {"type": "object"}

    def chat(messages, params, use_tqdm):
        assert messages == [{"role": "user", "content": "question"}]
        assert params["structured_outputs"] == {"json": schema}
        assert params["temperature"] == 0 and params["max_tokens"] == 256
        assert use_tqdm is False
        return [
            types.SimpleNamespace(
                outputs=[types.SimpleNamespace(finish_reason=finish_reason, text='{"item":"keys"}')]
            )
        ]

    client = QwenTextClient(types.SimpleNamespace(chat=chat))
    if finish_reason == "length":
        with pytest.raises(ValueError, match="truncated"):
            client.complete_json("question", schema)
    else:
        assert client.complete_json("question", schema) == '{"item":"keys"}'
