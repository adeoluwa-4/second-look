"""Contract test suite (M1-INT-06, checkpoint C2, MASTER_SPEC §7, §12.1 "Contract").

CI fails when any component drifts from the agreed shapes:

1. Every Vision and Text fixture validates against the contracts; every invalid Vision
   fixture is rejected.
2. Every mock's output validates after a JSON round trip: ``secondlook_vision.mock``
   (#70) and ``secondlook_text`` mock, rules, LLM parser and composer (#45, #71).
3. Drift: the JSON schema of every contract model, the limits and the error table are
   compared with ``snapshots/contracts.schema.json``. Changing a contract field without
   updating the snapshot (and the fixtures) fails.
4. OpenAPI: the backend's ``/api/v1/openapi.json`` is compared with
   ``snapshots/openapi.json``. Never skipped: a missing or broken backend import fails.

Regenerate the snapshots after an agreed contract change (bump CONTRACT_VERSION, and
get the §8.3 approvals):

    UPDATE_SNAPSHOTS=1 pytest tests/contracts/test_contract_suite.py
"""

import json
import os
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError, create_model
from secondlook_shared import contracts as C
from secondlook_text import mock as text_mock
from secondlook_text import parse as text_parse
from secondlook_text import rules as text_rules
from secondlook_text.compose import compose_answer
from secondlook_vision import mock as vision_mock

SNAPSHOTS = Path(__file__).parent / "snapshots"
CONTRACTS_SNAPSHOT = SNAPSHOTS / "contracts.schema.json"
OPENAPI_SNAPSHOT = SNAPSHOTS / "openapi.json"
UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"

FIXTURES = files("secondlook_shared").joinpath("fixtures")
VISION_DIR = Path(str(FIXTURES.joinpath("vision")))
TEXT_DIR = Path(str(FIXTURES.joinpath("text")))

VISION_CASES = sorted(p.stem for p in VISION_DIR.glob("*.json"))
VISION_INVALID = sorted(p.name for p in (VISION_DIR / "invalid").glob("*.json"))

FRAME_ID = UUID("00000000-0000-4000-8000-00000000f001")
SESSION_ID = UUID("00000000-0000-4000-8000-00000000f002")
CAPTURED_AT = datetime.fromisoformat("2026-12-05T14:30:12-06:00")


def _text(name: str) -> dict:
    return json.loads((TEXT_DIR / name).read_text(encoding="utf-8"))


QUESTIONS = _text("questions.json")
SEQUENCES = _text("clarification_sequences.json")
ANSWERS = _text("answers.json")


def round_trip(model: BaseModel) -> BaseModel:
    """What a consumer on the other side of JSON sees: must validate unchanged."""
    again = type(model).model_validate_json(model.model_dump_json())
    assert again == model
    return again


# ---------------------------------------------------------------- 1. fixtures


def test_there_are_fixtures_to_check() -> None:
    assert len(VISION_CASES) >= 7
    assert VISION_INVALID
    assert QUESTIONS["cases"] and SEQUENCES["sequences"] and ANSWERS["cases"]


@pytest.mark.parametrize("name", VISION_CASES)
def test_vision_fixture_validates(name: str) -> None:
    round_trip(C.FrameAnalysis.model_validate_json((VISION_DIR / f"{name}.json").read_bytes()))


@pytest.mark.parametrize("name", VISION_INVALID)
def test_invalid_vision_fixture_is_rejected(name: str) -> None:
    with pytest.raises(ValidationError):
        C.FrameAnalysis.model_validate_json((VISION_DIR / "invalid" / name).read_bytes())


@pytest.mark.parametrize("parser", ["llm", "rules"])
@pytest.mark.parametrize("case", QUESTIONS["cases"], ids=[c["id"] for c in QUESTIONS["cases"]])
def test_question_fixture_validates(case: dict, parser: str) -> None:
    round_trip(C.ParsedQuestion.model_validate({**case["expected"], "parser": parser}))
    C.QueryText(text=case["text"], input_mode="typed")


def _sequence_steps() -> list[tuple[str, dict]]:
    return [
        (f"{s['id']}[{i}]", step)
        for s in SEQUENCES["sequences"]
        for i, step in enumerate(s["steps"])
    ]


@pytest.mark.parametrize(("sid", "step"), _sequence_steps(), ids=[s for s, _ in _sequence_steps()])
def test_clarification_step_parse_is_a_valid_partial_parse(sid: str, step: dict) -> None:
    # expected_parse lists only the fields the step is about; the rest take defaults.
    C.ParsedQuestion.model_validate({**step["expected_parse"], "parser": "rules"})
    pending = step.get("pending_after")
    assert pending is None or pending in SEQUENCES["known_items"], sid


@pytest.mark.parametrize("case", ANSWERS["cases"], ids=[c["id"] for c in ANSWERS["cases"]])
def test_answer_fixture_validates(case: dict) -> None:
    if case.get("view") is not None:
        round_trip(C.SightingView.model_validate(case["view"]))
    assert case["outcome"] in C.Outcome.__args__  # type: ignore[attr-defined]
    assert 1 <= len(case["expected"]) <= C.ANSWER_MAX_LENGTH


# ---------------------------------------------------------------- 2. mock outputs


@pytest.mark.parametrize(
    "image", [f"mock:{name}".encode() for name in VISION_CASES] + [b"\xff\xd8 ordinary jpeg", b""]
)
def test_vision_mock_analyze_frame_output_validates(image: bytes) -> None:
    out = vision_mock.analyze_frame(image, FRAME_ID, SESSION_ID, CAPTURED_AT, 2)
    assert isinstance(out, C.FrameAnalysis)
    round_trip(out)
    assert (out.frame_id, out.session_id, out.refs_version) == (FRAME_ID, SESSION_ID, 2)
    assert out.status != "failed" or out.sightings == []


def test_vision_mock_embed_images_shape() -> None:
    vectors = vision_mock.embed_images([b"a", b"b", b"a"])
    assert len(vectors) == 3
    assert all(len(v) == 384 and all(isinstance(x, float) for x in v) for v in vectors)
    assert vectors[0] == vectors[2]


KNOWN = QUESTIONS["known_items"]
PARSERS = {
    "mock": lambda text: text_mock.parse_question(text, KNOWN),
    "rules": lambda text: text_rules.parse_question(text, KNOWN),
    "parse-no-llm": lambda text: text_parse.parse_question(text, KNOWN),
}


@pytest.mark.parametrize("parser", sorted(PARSERS))
@pytest.mark.parametrize("case", QUESTIONS["cases"], ids=[c["id"] for c in QUESTIONS["cases"]])
def test_text_parser_output_validates(case: dict, parser: str) -> None:
    out = PARSERS[parser](case["text"])
    assert isinstance(out, C.ParsedQuestion)
    round_trip(out)
    assert out.parser == "rules"


class _EchoLlm:
    """Returns the table's expected parse as the model output (a well-behaved model)."""

    def __init__(self, expected: dict) -> None:
        self.raw = json.dumps(expected)

    def complete_json(self, prompt: str, schema: dict[str, Any], timeout_s: float | None) -> str:
        return self.raw


class _JunkLlm:
    def complete_json(self, prompt: str, schema: dict[str, Any], timeout_s: float | None) -> str:
        return '{"intent": "dance", "item": 7}'


@pytest.mark.parametrize("llm", ["echo", "junk"])
@pytest.mark.parametrize("case", QUESTIONS["cases"], ids=[c["id"] for c in QUESTIONS["cases"]])
def test_llm_parser_output_validates_good_or_bad_model(case: dict, llm: str) -> None:
    client = _EchoLlm(case["expected"]) if llm == "echo" else _JunkLlm()
    out = text_parse.parse_question(case["text"], KNOWN, llm=client, timeout_s=5.0)
    round_trip(out)
    if llm == "junk":
        assert out.parser == "rules"


@pytest.mark.parametrize("case", ANSWERS["cases"], ids=[c["id"] for c in ANSWERS["cases"]])
def test_composer_output_fits_the_response_contract(case: dict) -> None:
    view = C.SightingView.model_validate(case["view"]) if case.get("view") else None
    kwargs = {"item": case["item"]} if "item" in case else {}
    answer = text_mock.compose_answer(
        view,
        case["outcome"],
        case["tz"],
        datetime.fromisoformat(case["now"]),
        case["still_processing"],
        **kwargs,
    )
    assert answer == compose_answer(
        view,
        case["outcome"],
        case["tz"],
        datetime.fromisoformat(case["now"]),
        case["still_processing"],
        **kwargs,
    )
    # The sentence goes into AssistantResponse.answer unchanged.
    round_trip(
        C.AssistantResponse(
            request_id=FRAME_ID,
            conversation_id=SESSION_ID,
            transcript="where are my keys",
            input_mode="typed",
            outcome=case["outcome"],
            answer=answer,
            intent="find_item",
            item=view.item if view else None,
            attributes=[],
            sources=[],
            has_more_matches=False,
            still_processing=case["still_processing"],
        )
    )


# ---------------------------------------------------------------- 3. drift snapshot


def contract_models() -> dict[str, type[BaseModel]]:
    return {
        name: obj
        for name in C.__all__
        if isinstance(obj := getattr(C, name), type)
        and issubclass(obj, BaseModel)
        and obj is not C.ContractModel
    }


def contract_surface(models: dict[str, type[BaseModel]] | None = None) -> dict[str, Any]:
    """Everything other components rely on, in a stable JSON form."""
    models = contract_models() if models is None else models
    limits = {n: getattr(C, n) for n in C.__all__ if n.isupper() and isinstance(getattr(C, n), int)}
    return {
        "contract_version": C.CONTRACT_VERSION,
        "limits": limits,
        "error_http_status": dict(sorted(C.ERROR_HTTP_STATUS.items())),
        "models": {
            name: {
                "validation": m.model_json_schema(mode="validation"),
                "serialization": m.model_json_schema(mode="serialization"),
            }
            for name, m in sorted(models.items())
        },
    }


def drift(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Top-level keys and model names whose shape differs."""
    out = []
    for key in sorted(set(expected) | set(actual)):
        if key == "models":
            em, am = expected.get("models", {}), actual.get("models", {})
            out += [f"models.{n}" for n in sorted(set(em) | set(am)) if em.get(n) != am.get(n)]
        elif expected.get(key) != actual.get(key):
            out.append(key)
    return out


def _dump(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_contracts_match_snapshot() -> None:
    surface = contract_surface()
    if UPDATE:
        SNAPSHOTS.mkdir(exist_ok=True)
        CONTRACTS_SNAPSHOT.write_text(_dump(surface), encoding="utf-8")
    assert CONTRACTS_SNAPSHOT.exists(), "run with UPDATE_SNAPSHOTS=1 to create the snapshot"
    expected = json.loads(CONTRACTS_SNAPSHOT.read_text(encoding="utf-8"))
    changed = drift(expected, json.loads(_dump(surface)))
    assert not changed, (
        f"contract drift in {changed}. If the change is agreed (MASTER_SPEC §8.3): bump "
        "CONTRACT_VERSION, update fixtures, mocks and app/src/api/types.ts, then "
        "UPDATE_SNAPSHOTS=1 pytest tests/contracts/test_contract_suite.py"
    )


def test_snapshot_covers_every_contract_model() -> None:
    expected = json.loads(CONTRACTS_SNAPSHOT.read_text(encoding="utf-8"))
    assert set(expected["models"]) == set(contract_models())
    assert len(expected["models"]) >= 13


def test_drift_detector_catches_an_added_removed_or_retyped_field() -> None:
    base = contract_models()
    reference = json.loads(_dump(contract_surface(base)))

    added = create_model("Room", __base__=C.Room, floor=(int, 0))
    assert drift(reference, json.loads(_dump(contract_surface({**base, "Room": added})))) == [
        "models.Room"
    ]

    retyped = create_model("FrameAccepted", __base__=C.FrameAccepted, is_anchor=(str, ...))
    assert drift(
        reference, json.loads(_dump(contract_surface({**base, "FrameAccepted": retyped})))
    ) == ["models.FrameAccepted"]

    removed = {k: v for k, v in base.items() if k != "Source"}
    assert drift(reference, json.loads(_dump(contract_surface(removed)))) == ["models.Source"]


def test_fixture_drift_fails_validation() -> None:
    """A fixture left behind by a contract change no longer validates."""
    raw = json.loads((VISION_DIR / "multiple_items.json").read_text(encoding="utf-8"))
    raw["sightings"][0]["placement"] = raw["sightings"][0].pop("location")  # renamed field
    with pytest.raises(ValidationError):
        C.FrameAnalysis.model_validate(raw)


# ---------------------------------------------------------------- 4. OpenAPI snapshot


def test_openapi_matches_snapshot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # In CI (which installs the api extra) there is no skip: a missing module or a broken
    # import inside the app fails here (Ade on #74). Only a local `.[dev]`-only run skips.
    if os.environ.get("CI") != "true":
        pytest.importorskip("fastapi")
    from secondlook_api.app import create_app
    from secondlook_shared.config import load_settings

    for name in ("VISION_PROVIDER", "TEXT_PROVIDER", "STT_PROVIDER", "DATABASE_URL", "DEMO_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # no developer .env
    schema = create_app(load_settings()).openapi()
    if UPDATE:
        SNAPSHOTS.mkdir(exist_ok=True)
        OPENAPI_SNAPSHOT.write_text(_dump(schema), encoding="utf-8")
    if not OPENAPI_SNAPSHOT.exists():
        pytest.fail("no OpenAPI snapshot: run UPDATE_SNAPSHOTS=1 pytest tests/contracts")
    expected = json.loads(OPENAPI_SNAPSHOT.read_text(encoding="utf-8"))
    assert json.loads(_dump(schema)) == expected, (
        "OpenAPI changed: if agreed, regenerate with UPDATE_SNAPSHOTS=1 and update "
        "app/src/api/types.ts in the same PR"
    )
