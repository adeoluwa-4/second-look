"""Structured JSON logging (MASTER_SPEC §5.5).

One JSON object per line. Fields come only from an allow-list, so a stray
``extra=`` can never put a request body, header, token or media bytes in the
logs. The current ``request_id`` is added to every record logged while a
request is being handled.
"""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

LOGGER_NAME = "secondlook_api"

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# The only extra fields a record may carry into the output (§5.5). Never add
# body, headers, authorization, image, audio or any bytes field here.
ALLOWED_FIELDS = (
    "request_id",
    "method",
    "path",
    "status",
    "duration_ms",
    "session_id",
    "frame_id",
    "stage",
    "outcome",
    "count",  # a number only, e.g. stale frames marked failed by the worker sweep
    "error_type",
    "traceback",
)


class RequestIdFilter(logging.Filter):
    """Stamp the current request_id on records that do not carry one."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "request_id", None) is None:
            record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for name in ALLOWED_FIELDS:
            value = getattr(record, name, None)
            if value is not None:
                entry[name] = value
        return json.dumps(entry, default=str)


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Attach one JSON stdout handler to the ``secondlook_api`` logger. Idempotent."""
    logger = get_logger()
    logger.setLevel(level)
    if not any(isinstance(f, RequestIdFilter) for f in logger.filters):
        logger.addFilter(RequestIdFilter())
    if not any(getattr(h, "_secondlook_json", False) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler._secondlook_json = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
    return logger
