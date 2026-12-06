"""Provider switch (M1-INT-02): one env var per component picks mock or modal."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from secondlook_api import providers
from secondlook_shared.config import load_settings

FACTORIES = [
    ("VISION_PROVIDER", providers.get_vision_provider, providers.VisionProvider),
    ("TEXT_PROVIDER", providers.get_text_provider, providers.TextProvider),
    ("STT_PROVIDER", providers.get_stt_provider, providers.SttProvider),
]


@pytest.mark.parametrize(("env", "factory", "protocol"), FACTORIES)
@pytest.mark.usefixtures("modal_secrets")
def test_env_var_swaps_implementation(
    monkeypatch: pytest.MonkeyPatch, env, factory, protocol
) -> None:
    monkeypatch.setenv(env, "mock")
    mock = factory(load_settings())
    monkeypatch.setenv(env, "modal")
    modal = factory(load_settings())

    assert type(mock) is not type(modal)
    assert isinstance(mock, protocol) and isinstance(modal, protocol)


def test_vision_classes(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    assert isinstance(providers.get_vision_provider(load_settings()), providers._MockVisionStandIn)
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    assert isinstance(providers.get_vision_provider(load_settings()), providers.ModalVisionClient)


def test_factories_default_to_process_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # No argument: uses get_settings(), i.e. the environment (mock by default).
    assert isinstance(providers.get_vision_provider(), providers._MockVisionStandIn)
    assert isinstance(providers.get_text_provider(), providers._MockTextStandIn)


def test_components_switch_independently(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    s = load_settings()
    assert isinstance(providers.get_vision_provider(s), providers.ModalVisionClient)
    assert isinstance(providers.get_text_provider(s), providers._MockTextStandIn)


def test_modal_stubs_name_their_task(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    monkeypatch.setenv("TEXT_PROVIDER", "modal")
    s = load_settings()
    with pytest.raises(NotImplementedError, match="M2-VIS-04"):
        providers.get_vision_provider(s).analyze_frame(b"", uuid4(), uuid4(), datetime.now(UTC), 1)
    with pytest.raises(NotImplementedError, match="M2-TXT-02"):
        providers.get_text_provider(s).parse_question("where are my keys?", [])


def test_mock_stand_ins_name_their_issue() -> None:
    s = load_settings()
    with pytest.raises(NotImplementedError, match="#51"):
        providers.get_vision_provider(s).embed_images([b""])
    with pytest.raises(NotImplementedError, match="#51"):
        providers.get_text_provider(s).parse_question("where are my keys?", [])
    with pytest.raises(NotImplementedError, match="ADR-0004"):
        providers.get_stt_provider(s).transcribe(b"", "audio/m4a")
