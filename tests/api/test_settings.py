"""Settings (M1-INT-02, MASTER_SPEC §5.6)."""

import pytest
from pydantic import ValidationError
from secondlook_shared.config import Settings, SettingsError, get_settings, load_settings

FAKE_TOKEN = "fake-demo-token"


def test_defaults_need_no_env_or_dotenv() -> None:
    s = load_settings()
    assert (s.vision_provider, s.text_provider, s.stt_provider) == ("mock", "mock", "mock")
    assert s.database_url is None and s.demo_token is None
    assert s.qwen_cap_per_min == 10
    assert s.rate_limit_per_min == 120
    assert s.household_tz == "America/Chicago"
    assert s.vision_model == "Qwen/Qwen3-VL-4B-Instruct"
    assert not s.any_modal


def test_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QWEN_CAP_PER_MIN", "3")
    monkeypatch.setenv("HOUSEHOLD_TZ", "Europe/London")
    monkeypatch.setenv("TEXT_PROVIDER", "MOCK")
    s = load_settings()
    assert s.qwen_cap_per_min == 3
    assert s.household_tz == "Europe/London"
    assert s.text_provider == "mock"


def test_reads_dotenv_file_when_present(tmp_path) -> None:
    (tmp_path / ".env").write_text("QWEN_CAP_PER_MIN=5\nDATABASE_URL=\nEXPO_PUBLIC_API_URL=x\n")
    s = load_settings()  # cwd is tmp_path (conftest)
    assert s.qwen_cap_per_min == 5
    assert s.database_url is None  # empty value means unset


@pytest.mark.parametrize("tz", ["Not/AZone", "Central", "../etc/passwd", ""])
def test_household_tz_must_be_real_zone(monkeypatch: pytest.MonkeyPatch, tz: str) -> None:
    if tz == "":
        # Empty env values are ignored; pass it directly instead.
        with pytest.raises(SettingsError, match="HOUSEHOLD_TZ"):
            load_settings(household_tz=tz)
        return
    monkeypatch.setenv("HOUSEHOLD_TZ", tz)
    with pytest.raises(SettingsError, match="HOUSEHOLD_TZ: .*not an IANA time zone"):
        load_settings()


def test_unknown_provider_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "gpu")
    with pytest.raises(SettingsError, match="VISION_PROVIDER"):
        load_settings()


def test_cap_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QWEN_CAP_PER_MIN", "0")
    with pytest.raises(SettingsError, match="QWEN_CAP_PER_MIN"):
        load_settings()


def test_rate_limit_allows_zero_and_rejects_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "0")
    assert load_settings().rate_limit_per_min == 0

    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "-1")
    with pytest.raises(SettingsError, match="RATE_LIMIT_PER_MIN"):
        load_settings()


@pytest.mark.parametrize("provider", ["VISION_PROVIDER", "TEXT_PROVIDER", "STT_PROVIDER"])
def test_modal_without_secrets_fails_at_startup(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv(provider, "modal")
    with pytest.raises(SettingsError) as info:
        get_settings()  # the startup call, not a request
    message = str(info.value)
    assert f"{provider}=modal needs DATABASE_URL, DEMO_TOKEN" in message
    assert "second-look-supabase" in message


def test_modal_names_only_the_missing_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    monkeypatch.setenv("DEMO_TOKEN", FAKE_TOKEN)
    with pytest.raises(SettingsError, match=r"needs DATABASE_URL:"):
        load_settings()


def test_modal_with_secrets_loads(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    s = load_settings()
    assert s.vision_provider == "modal" and s.any_modal
    assert s.database_url is not None
    assert s.database_url.get_secret_value() == modal_secrets["DATABASE_URL"]


DEV_TOKEN_ERROR = (
    "Invalid configuration:\n  DEMO_TOKEN: the local dev value cannot be used "
    "when a provider is modal; set a real token in the Modal secret second-look-demo"
)


@pytest.mark.parametrize("provider", ["VISION_PROVIDER", "TEXT_PROVIDER", "STT_PROVIDER"])
def test_dev_token_refused_at_load_when_modal(
    monkeypatch: pytest.MonkeyPatch, modal_secrets, provider: str
) -> None:
    monkeypatch.setenv(provider, "modal")
    monkeypatch.setenv("DEMO_TOKEN", "dev-only")
    with pytest.raises(SettingsError) as info:
        get_settings()  # the startup call: fails before create_app (#143)
    assert str(info.value) == DEV_TOKEN_ERROR


def test_dev_token_refused_on_direct_construction(modal_secrets) -> None:
    with pytest.raises(ValidationError) as info:
        Settings(vision_provider="MODAL", demo_token="dev-only")
    assert [e["loc"] for e in info.value.errors()] == [("demo_token",)]


def test_dev_token_allowed_on_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_TOKEN", "dev-only")
    s = load_settings()
    assert s.demo_token is not None and s.demo_token.get_secret_value() == "dev-only"


def test_database_url_must_be_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "https://fake-db-password@example.invalid")
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert "DATABASE_URL: must be a postgresql:// URL" in str(info.value)
    assert "fake-db-password" not in str(info.value)


def test_secrets_not_in_repr_or_str(monkeypatch: pytest.MonkeyPatch, modal_secrets) -> None:
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "fake-supabase-secret")
    monkeypatch.setenv("VISION_PROVIDER", "modal")
    s = load_settings()
    for text in (repr(s), str(s), repr(s.model_dump()), s.model_dump_json()):
        assert "fake-db-password" not in text
        assert "fake-supabase-secret" not in text
        assert modal_secrets["DEMO_TOKEN"] not in text


def test_errors_never_echo_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    # Secrets set but the configuration is invalid for another reason: the
    # message (and its traceback chain) must not include their values.
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "fake-supabase-secret")
    monkeypatch.setenv("DEMO_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("TEXT_PROVIDER", "modal")
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert "fake-supabase-secret" not in str(info.value)
    assert FAKE_TOKEN not in str(info.value)


def test_settings_are_immutable() -> None:
    s = Settings(_env_file=None)
    with pytest.raises(ValidationError):
        s.vision_provider = "modal"  # type: ignore[misc]


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()
