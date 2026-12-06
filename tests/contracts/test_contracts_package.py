"""Package-level checks: version and every model importable from one place (M1-INT-01)."""

from secondlook_shared import contracts


def test_contract_version() -> None:
    assert contracts.CONTRACT_VERSION == "0.2.0"


def test_every_section_7_3_model_is_exported() -> None:
    names = {
        "Room",
        "FrameStatus",
        "FrameAccepted",
        "ScreeningDecision",
        "VisionSighting",
        "FrameAnalysis",
        "TranscribeResult",
        "Intent",
        "ParsedQuestion",
        "SightingView",
        "Outcome",
        "QueryText",
        "Source",
        "AssistantResponse",
        "ErrorEnvelope",
        "ErrorDetail",
        "ErrorCode",
        "apply_known_items",
    }
    assert names <= set(contracts.__all__)
    for name in contracts.__all__:
        assert getattr(contracts, name) is not None


def test_every_model_rejects_unknown_fields() -> None:
    models = [
        obj
        for obj in vars(contracts).values()
        if isinstance(obj, type)
        and issubclass(obj, contracts.ContractModel)
        and obj is not contracts.ContractModel
    ]
    assert len(models) == 13
    for model in models:
        assert model.model_config.get("extra") == "forbid", model.__name__
