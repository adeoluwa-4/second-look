from types import SimpleNamespace

import pytest
from secondlook_vision import qwen_client
from secondlook_vision.describe import VisionOutputTruncated
from secondlook_vision.qwen_client import MAX_TOKENS, QwenClient


class FakeLLM:
    def __init__(self, text: str, finish_reason: str) -> None:
        self.output = SimpleNamespace(text=text, finish_reason=finish_reason)
        self.calls = []

    def chat(self, messages, params, use_tqdm):
        self.calls.append((messages, params))
        return [SimpleNamespace(outputs=[self.output])]


@pytest.fixture(autouse=True)
def no_vllm(monkeypatch):
    # SamplingParams comes from vLLM, which only exists in the GPU image.
    monkeypatch.setattr(
        qwen_client, "_sampling_params", lambda schema, max_tokens: (schema, max_tokens)
    )


def test_complete_reply_returns_the_text():
    llm = FakeLLM('{"sightings":[]}', "stop")
    client = QwenClient(llm=llm)

    assert client.complete_json(b"jpeg", "prompt", {"type": "object"}) == '{"sightings":[]}'
    messages, params = llm.calls[0]
    assert MAX_TOKENS == 1536
    assert params == ({"type": "object"}, MAX_TOKENS)
    assert messages[0]["content"][1] == {"type": "text", "text": "prompt"}


def test_reply_cut_at_the_token_limit_raises_truncated():
    client = QwenClient(llm=FakeLLM('{"sightings":[{"item":"ke', "length"))

    with pytest.raises(VisionOutputTruncated):
        client.complete_json(b"jpeg", "prompt", {})
