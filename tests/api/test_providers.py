"""Provider switch (M1-INT-02): one env var per component picks mock or modal."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from secondlook_api import providers
from secondlook_shared.config import SettingsError, load_settings
from secondlook_shared.contracts import FrameAnalysis, ParsedQuestion, SightingView
from secondlook_text import parse as text_parse
from secondlook_vision import mock as vision_mock

KNOWN = ["keys", "wallet", "glasses", "remote", "mug", "phone"]
NOW = datetime(2026, 12, 5, 18, 0, tzinfo=UTC)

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
    assert isinstance(providers.get_vision_provider(load_settings()), providers.MockVisionProvider)
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    assert isinstance(providers.get_vision_provider(load_settings()), providers.ModalVisionClient)


def test_factories_default_to_process_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # No argument: uses get_settings(), i.e. the environment (mock by default).
    assert isinstance(providers.get_vision_provider(), providers.MockVisionProvider)
    assert isinstance(providers.get_text_provider(), providers.MockTextProvider)


def test_components_switch_independently(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    s = load_settings()
    assert isinstance(providers.get_vision_provider(s), providers.ModalVisionClient)
    assert isinstance(providers.get_text_provider(s), providers.MockTextProvider)


def test_modal_vision_client_is_lazy(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    # Building the provider looks nothing up on Modal; the first call does (#58).
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    monkeypatch.setenv("VISION_CALL_TIMEOUT_S", "42")
    client = providers.get_vision_provider(load_settings())
    assert client.timeout_s == 42 and client._worker is None


def test_modal_text_client_falls_back_to_rules(
    monkeypatch: pytest.MonkeyPatch, modal_secrets
) -> None:
    # §11 "Parser LLM down": until M2-TXT-02 wires the worker, /ask still answers.
    monkeypatch.setenv("TEXT_PROVIDER", "modal")
    out = providers.get_text_provider(load_settings()).parse_question("where are my keys?", KNOWN)
    assert (out.intent, out.item, out.parser) == ("find_item", "keys", "rules")


def test_stt_mock_stays_a_stand_in() -> None:
    with pytest.raises(NotImplementedError, match="ADR-0004"):
        providers.get_stt_provider(load_settings()).transcribe(b"", "audio/m4a")


# --- #51 acceptance: package mocks behind the providers ------------------------


def test_mock_text_provider_parses_with_rules() -> None:
    out = providers.get_text_provider(load_settings()).parse_question("where are my keys?", KNOWN)
    assert isinstance(out, ParsedQuestion)
    assert (out.intent, out.item, out.parser) == ("find_item", "keys", "rules")


def test_mock_text_provider_composes() -> None:
    view = SightingView(
        sighting_id=UUID("7d1c6ec6-f54a-4d06-89aa-aaf89d11f26d"),
        item="wallet",
        detail="brown leather",
        room_name="living room",
        room_tentative=False,
        location="on the couch",
        first_seen_at=datetime(2026, 12, 5, 21, 10, tzinfo=UTC),
        seen_at=datetime(2026, 12, 5, 21, 10, tzinfo=UTC),
    )
    text = providers.get_text_provider(load_settings()).compose_answer(
        view, "answered", "America/Chicago", NOW, False
    )
    assert text == "I last saw the brown leather wallet on the couch in the living room at 3:10 PM."
    no_match = providers.get_text_provider(load_settings()).compose_answer(
        None, "no_match", "America/Chicago", NOW, False, item="umbrella"
    )
    assert "umbrella" in no_match


@pytest.mark.parametrize("provider", ["mock", "modal"])
def test_parser_timeout_setting_is_always_passed(
    monkeypatch: pytest.MonkeyPatch, modal_secrets, provider: str
) -> None:
    monkeypatch.setenv("PARSER_TIMEOUT_S", "2.5")
    monkeypatch.setenv("TEXT_PROVIDER", provider)
    p = providers.get_text_provider(load_settings())
    assert p.timeout_s == 2.5
    seen: dict = {}

    def spy(text, known_items, *, llm=None, timeout_s=None):
        seen["timeout_s"] = timeout_s
        return ParsedQuestion(intent="unknown", parser="rules")

    monkeypatch.setattr(text_parse, "parse_question", spy)
    p.parse_question("where are my keys?", KNOWN)
    assert seen == {"timeout_s": 2.5}


def test_parser_timeout_default_and_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_settings().parser_timeout_s == 1.5
    monkeypatch.setenv("PARSER_TIMEOUT_S", "10")
    assert load_settings().parser_timeout_s == 10.0
    for bad in ("0", "-1", "10.5", "15", "30"):
        monkeypatch.setenv("PARSER_TIMEOUT_S", bad)
        with pytest.raises(SettingsError, match="PARSER_TIMEOUT_S"):
            load_settings()


def test_modal_text_client_composes_in_process(
    monkeypatch: pytest.MonkeyPatch, modal_secrets
) -> None:
    monkeypatch.setenv("TEXT_PROVIDER", "modal")
    p = providers.get_text_provider(load_settings())
    assert "umbrella" in p.compose_answer(
        None, "no_match", "America/Chicago", NOW, False, item="umbrella"
    )


def _analyze(p, image: bytes) -> FrameAnalysis:
    return p.analyze_frame(image, uuid4(), uuid4(), NOW, 4)


def test_mock_vision_returns_valid_frame_analysis() -> None:
    out = _analyze(providers.get_vision_provider(load_settings()), b"jpeg-like bytes")
    assert isinstance(out, FrameAnalysis) and out.refs_version == 4
    FrameAnalysis.model_validate_json(out.model_dump_json())


def test_markers_still_select_their_case() -> None:
    p = providers.get_vision_provider(load_settings())
    assert _analyze(p, b"mock:failed").status == "failed"
    assert _analyze(p, b"mock:empty").sightings == []
    assert len(_analyze(p, b"mock:same_label").sightings) == 2


def test_markers_cover_every_mock_case() -> None:
    cases = set(providers.MOCK_IMAGE_CASES) | {"failed"}
    assert {k.decode().removeprefix("mock:") for k in vision_mock._CASES} == cases


def test_ordinary_bytes_pick_a_completed_case_deterministically() -> None:
    p = providers.get_vision_provider(load_settings())
    seen = set()
    for i in range(200):
        image = f"jpeg-{i}".encode()
        case = providers.mock_case_for(image)
        assert case == providers.mock_case_for(image)
        assert case != "failed"
        seen.add(case)
        a, b = _analyze(p, image), _analyze(p, image)
        assert a.status == "completed"
        assert a.sightings == b.sightings
    assert seen == set(providers.MOCK_IMAGE_CASES)  # not always empty


def test_fixture_rooms_become_null_without_real_rooms() -> None:
    p = providers.get_vision_provider(load_settings())
    for marker in (b"mock:tentative_room", b"mock:multiple_items", b"mock:same_label"):
        out = _analyze(p, marker)
        assert out.sightings
        assert all(s.room_id is None and not s.room_tentative for s in out.sightings)


def test_fixture_rooms_map_to_real_rooms_stably() -> None:
    rooms = [
        UUID("00000000-0000-4000-8000-00000000000a"),
        UUID("00000000-0000-4000-8000-00000000000b"),
    ]
    p = providers.get_vision_provider(load_settings(), room_ids=lambda: rooms)
    first = _analyze(p, b"mock:multiple_items")
    again = _analyze(p, b"mock:multiple_items")
    assert all(s.room_id in rooms for s in first.sightings)
    assert [s.room_id for s in first.sightings] == [s.room_id for s in again.sightings]
    # Same fixture room -> same real room; tentative flag kept when a room exists.
    tentative = _analyze(p, b"mock:tentative_room").sightings[0]
    assert tentative.room_id in rooms and tentative.room_tentative
    doorway = _analyze(p, b"mock:doorway").sightings[0]
    assert doorway.room_id is None


def test_mock_embed_images() -> None:
    vectors = providers.get_vision_provider(load_settings()).embed_images([b"a", b"b"])
    assert len(vectors) == 2 and all(len(v) == 384 for v in vectors)
