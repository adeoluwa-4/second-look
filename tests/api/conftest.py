"""Isolate settings tests from the developer's shell and any local .env."""

import sys

import pytest
from secondlook_shared.config import get_settings

SETTINGS_ENV = (
    "VISION_PROVIDER",
    "TEXT_PROVIDER",
    "STT_PROVIDER",
    "DATABASE_URL",
    "SUPABASE_URL",
    "SUPABASE_SECRET_KEY",
    "QWEN_CAP_PER_MIN",
    "HOUSEHOLD_TZ",
    "DEMO_TOKEN",
    "VISION_MODEL",
    "PARSER_TIMEOUT_S",
    "QUEUE_MAX_DEPTH",
    "QUEUE_EXPIRY_S",
    "QUEUE_FULL_POLICY",
    "QUEUE_MAX_IN_FLIGHT",
    "WORKER_TIMEOUT_S",
    "VISION_CALL_TIMEOUT_S",
)

# Fake values only; never a real URL or key.
FAKE_DB_URL = "postgresql://postgres.fake:fake-db-password@localhost:5432/postgres"
FAKE_TOKEN = "fake-demo-token"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    for name in SETTINGS_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here, so only the test's env applies
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def modal_secrets(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Set the secrets a modal provider needs to fake values; returns them."""
    values = {"DATABASE_URL": FAKE_DB_URL, "DEMO_TOKEN": FAKE_TOKEN}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


@pytest.fixture(autouse=True)
def no_modal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``import modal`` fail, as on CI where modal is not installed.

    The /health warm probe's default lookup imports modal. On a machine logged in to Modal
    (``~/.modal.toml``) it would ask the deployed app for its runner count and get "cold" or
    "warm" where the tests expect "unknown". Tests that need a state pass their own ``lookup``
    or install a fake ``modal`` module (tests/api/test_health.py), which overrides this.
    """
    monkeypatch.setitem(sys.modules, "modal", None)
