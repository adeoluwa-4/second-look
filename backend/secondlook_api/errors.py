"""Error envelope for every API error (MASTER_SPEC §7.1, §11).

``{"error": {"code": "...", "message": "...", "request_id": "..."}}`` with the
HTTP status from ``ERROR_HTTP_STATUS``. Messages never echo request input:
validation errors name the field and the problem, not the value.
"""

from collections.abc import Mapping
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from secondlook_shared.contracts import (
    ERROR_HTTP_STATUS,
    ERROR_MESSAGE_MAX_LENGTH,
    ErrorCode,
    ErrorDetail,
    ErrorEnvelope,
)
from starlette.exceptions import HTTPException as StarletteHTTPException

from .store.pg import StorageUnavailable

REQUEST_ID_HEADER = "X-Request-ID"

# HTTP status -> envelope code for errors raised by the framework itself
# (unknown route, wrong method, ...). Unlisted 4xx become INVALID_INPUT.
_STATUS_CODE: dict[int, ErrorCode] = {
    400: "INVALID_INPUT",
    401: "UNAUTHORIZED",
    404: "NOT_FOUND",
    409: "SESSION_CLOSED",
    413: "PAYLOAD_TOO_LARGE",
    415: "INVALID_MEDIA",
    429: "RATE_LIMITED",
    504: "TIMEOUT",
}


class ApiError(Exception):
    """Raise from a route or dependency to answer with the envelope."""

    def __init__(
        self, code: ErrorCode, message: str, *, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = ERROR_HTTP_STATUS[code]
        self.headers = dict(headers) if headers else {}


def request_id_of(request: Request) -> str:
    return getattr(request.state, "request_id", None) or str(uuid4())


def error_response(
    request_id: str,
    code: ErrorCode,
    message: str,
    status: int | None = None,
    *,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=message[:ERROR_MESSAGE_MAX_LENGTH] or code,
            request_id=UUID(request_id),
        )
    )
    resp_headers = {REQUEST_ID_HEADER: request_id}
    if headers:
        resp_headers.update(headers)
    if code == "UNAUTHORIZED":
        resp_headers["WWW-Authenticate"] = "Bearer"
    if code == "RATE_LIMITED" and "Retry-After" not in resp_headers:
        resp_headers["Retry-After"] = "1"
    return JSONResponse(
        envelope.model_dump(mode="json"),
        status_code=status or ERROR_HTTP_STATUS[code],
        headers=resp_headers,
    )


def _validation_message(exc: RequestValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path"))
        parts.append(f"{loc or 'request'}: {err.get('msg', 'invalid')}")
    return "; ".join(parts) or "invalid request"


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(request_id_of(request), exc.code, exc.message, headers=exc.headers)


async def _storage_error(request: Request, exc: Exception) -> JSONResponse:
    # Reason class only (e.g. OperationalError); never the URL or driver message.
    return error_response(request_id_of(request), "STORAGE_UNAVAILABLE", "storage unavailable")


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return error_response(request_id_of(request), "INVALID_INPUT", _validation_message(exc))


async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    status = exc.status_code
    code = _STATUS_CODE.get(status, "INTERNAL" if status >= 500 else "INVALID_INPUT")
    message = exc.detail if isinstance(exc.detail, str) else code
    return error_response(request_id_of(request), code, message, status=status)


def install_error_handlers(app: FastAPI) -> None:
    """Unexpected exceptions are turned into INTERNAL by the request middleware."""
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(StorageUnavailable, _storage_error)
