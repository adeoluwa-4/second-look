"""Bearer demo-token auth (MASTER_SPEC §7.1, §10).

Every route except ``GET /api/v1/health`` requires
``Authorization: Bearer <DEMO_TOKEN>``. Route modules get this by building
their router with ``protected_router()``. With no ``DEMO_TOKEN`` configured,
protected routes refuse every request (fail closed).
"""

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Request

from .errors import ApiError

_SCHEME = "bearer"


def require_demo_token(request: Request) -> None:
    expected = request.app.state.settings.demo_token
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    if (
        expected is None
        or scheme.lower() != _SCHEME
        or not hmac.compare_digest(
            presented.strip().encode(), expected.get_secret_value().encode()
        )
    ):
        raise ApiError("UNAUTHORIZED", "missing or invalid bearer token")


def protected_router(**kwargs: Any) -> APIRouter:
    """An APIRouter whose routes all require the demo token."""
    dependencies = [Depends(require_demo_token), *kwargs.pop("dependencies", [])]
    return APIRouter(dependencies=dependencies, **kwargs)
