"""API error envelope (MASTER_SPEC §7.1)."""

from typing import Literal

from pydantic import UUID4, Field

from ._base import ERROR_MESSAGE_MAX_LENGTH, ContractModel

ErrorCode = Literal[
    "INVALID_INPUT",  # 400
    "INVALID_MEDIA",  # 415
    "UNAUTHORIZED",  # 401
    "NOT_FOUND",  # 404
    "SESSION_CLOSED",  # 409
    "PAYLOAD_TOO_LARGE",  # 413
    "RATE_LIMITED",  # 429
    "MODEL_UNAVAILABLE",  # 503
    "STORAGE_UNAVAILABLE",  # 503
    "TIMEOUT",  # 504
    "INTERNAL",  # 500
]

ERROR_HTTP_STATUS: dict[str, int] = {
    "INVALID_INPUT": 400,
    "INVALID_MEDIA": 415,
    "UNAUTHORIZED": 401,
    "NOT_FOUND": 404,
    "SESSION_CLOSED": 409,
    "PAYLOAD_TOO_LARGE": 413,
    "RATE_LIMITED": 429,
    "MODEL_UNAVAILABLE": 503,
    "STORAGE_UNAVAILABLE": 503,
    "TIMEOUT": 504,
    "INTERNAL": 500,
}


class ErrorDetail(ContractModel):
    code: ErrorCode
    message: str = Field(min_length=1, max_length=ERROR_MESSAGE_MAX_LENGTH)
    request_id: UUID4


class ErrorEnvelope(ContractModel):
    """``{"error": {"code": "...", "message": "...", "request_id": "..."}}``"""

    error: ErrorDetail
