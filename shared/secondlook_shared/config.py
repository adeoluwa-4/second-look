"""Typed settings (MASTER_SPEC §5.6).

Values come from environment variables, then from a local ``.env`` file if one
exists (it is never required). Defaults run everything against mocks, so a
fresh clone needs no secrets.

Call ``get_settings()`` once at startup: a bad or incomplete configuration
raises ``SettingsError`` there, never at the first request. Secrets are
``SecretStr`` and never appear in ``repr``, logs or error messages.
"""

from functools import lru_cache
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    Field,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["mock", "modal"]

# What a full frame queue does when the incoming frame has the same priority as
# the lowest queued group (backend/secondlook_api/queue.py). Open decision O5.
QueueFullPolicy = Literal["drop_oldest", "drop_new"]

_PROVIDER_FIELDS = ("vision_provider", "text_provider", "stt_provider")

# Settings a deployed (modal) backend cannot start without. Locally they come
# from .env; on Modal from the secret ``second-look-supabase`` (DATABASE_URL)
# and the demo-token secret.
_REQUIRED_WHEN_MODAL = ("database_url", "demo_token")

# The local default in .env.example; never valid on a deployed backend.
DEV_DEMO_TOKEN = "dev-only"


class SettingsError(ValueError):
    """Configuration is invalid or incomplete. The message names each setting
    and the problem; it never contains a setting's value."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `DATABASE_URL=` in .env means "not set"
        extra="ignore",  # .env also holds app-only keys (EXPO_PUBLIC_*)
        frozen=True,
    )

    # Which implementation the backend uses: mock (laptop) or modal (deployed).
    vision_provider: Provider = "mock"
    text_provider: Provider = "mock"
    stt_provider: Provider = "mock"

    # Database: Supabase session pooler URL (Connect -> Session pooler).
    database_url: SecretStr | None = None
    supabase_url: str | None = None
    supabase_secret_key: SecretStr | None = None

    # Behaviour
    qwen_cap_per_min: int = Field(default=10, ge=1)
    # Per-token sliding-window limit per route group (/assistant/query and /rooms*); 0 disables.
    rate_limit_per_min: int = Field(default=120, ge=0)
    household_tz: str = "America/Chicago"
    demo_token: SecretStr | None = None  # treated as public (§10) but kept out of logs
    vision_model: str = Field(default="Qwen/Qwen3-VL-4B-Instruct", min_length=1)
    # LLM parser wait before the rules parser answers instead (#50, §11 "Parser LLM down").
    # 1.5 s keeps a slow-model fallback inside NFR-1 (2 s question to answer). Capped
    # at 10 s so the rules answer still lands before the app's 15 s request timeout;
    # a cold worker (90-100 s) falls back.
    parser_timeout_s: float = Field(default=1.5, gt=0, le=10)

    # Frame queue (M2-INT-03). Provisional starting values: depth, expiry and the
    # equal-priority policy are open decision O5 (Vision, M2-VIS-06, #60).
    queue_max_depth: int = Field(default=10, ge=1)  # about one minute of work at 10 calls/min
    queue_expiry_s: float = Field(default=90.0, gt=0)  # seconds a frame may wait in the queue
    queue_full_policy: QueueFullPolicy = "drop_oldest"
    # Worker calls running at once; checked before a token is taken, so a stuck worker
    # cannot pile up tasks and image bytes.
    queue_max_in_flight: int = Field(default=2, ge=1)
    # Deadline for one worker call; a call that runs longer is cancelled and recorded as
    # failed. Warm calls take about 3.4 s (#44); a cold start (90-100 s) fails its first
    # frames, which are disposable. Also the shutdown grace period.
    worker_timeout_s: float = Field(default=60.0, gt=0)
    # Client-side wait for one Modal vision call (#58). Below WORKER_TIMEOUT_S, so a slow
    # call comes back as a failed frame (and is cancelled on Modal) before the deadline.
    vision_call_timeout_s: float = Field(default=50.0, gt=0)

    @field_validator(*_PROVIDER_FIELDS, mode="before")
    @classmethod
    def _lowercase_provider(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("household_tz")
    @classmethod
    def _real_time_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"{value!r} is not an IANA time zone (example: America/Chicago)"
            ) from None
        return value

    @field_validator("database_url")
    @classmethod
    def _postgres_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(
            ("postgresql://", "postgres://")
        ):
            raise ValueError("must be a postgresql:// URL (Supabase Connect -> Session pooler)")
        return value

    @field_validator("demo_token")
    @classmethod
    def _no_dev_token_on_modal(
        cls, value: SecretStr | None, info: ValidationInfo
    ) -> SecretStr | None:
        # A field validator (not a model one) so the error is reported as DEMO_TOKEN.
        # The provider fields are declared above demo_token, so info.data holds them.
        on_modal = any(info.data.get(f) == "modal" for f in _PROVIDER_FIELDS)
        if on_modal and value is not None and value.get_secret_value() == DEV_DEMO_TOKEN:
            raise ValueError(
                "the local dev value cannot be used when a provider is modal; "
                "set a real token in the Modal secret second-look-demo"
            )
        return value

    @model_validator(mode="after")
    def _vision_call_inside_worker_deadline(self) -> "Settings":
        # Checked only when the modal vision client is used, so a short WORKER_TIMEOUT_S
        # with mocks (tests, local runs) needs no second setting.
        if self.vision_provider == "modal" and self.vision_call_timeout_s >= self.worker_timeout_s:
            raise ValueError(
                "VISION_CALL_TIMEOUT_S must be below WORKER_TIMEOUT_S, so a slow vision call "
                "fails the frame itself (and is cancelled) before the worker deadline"
            )
        return self

    @model_validator(mode="after")
    def _modal_needs_secrets(self) -> "Settings":
        modal = [f.upper() for f in _PROVIDER_FIELDS if getattr(self, f) == "modal"]
        if not modal:
            return self
        missing = [f.upper() for f in _REQUIRED_WHEN_MODAL if getattr(self, f) in (None, "")]
        if missing:
            raise ValueError(
                f"{', '.join(modal)}=modal needs {', '.join(missing)}: set them in .env "
                "locally, or in the Modal secret second-look-supabase when deployed"
            )
        return self

    @property
    def any_modal(self) -> bool:
        return any(getattr(self, f) == "modal" for f in _PROVIDER_FIELDS)


def load_settings(**overrides: Any) -> Settings:
    """Build settings, turning validation errors into one readable
    ``SettingsError`` that never echoes a value."""
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        lines = []
        for err in exc.errors(include_url=False, include_input=False, include_context=False):
            name = ".".join(str(part) for part in err["loc"]).upper() or "settings"
            msg = err["msg"].removeprefix("Value error, ")
            lines.append(f"  {name}: {msg}")
        # `from None`: the chained ValidationError would print raw input values.
        raise SettingsError("Invalid configuration:\n" + "\n".join(lines)) from None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Call at startup so errors surface immediately."""
    return load_settings()
