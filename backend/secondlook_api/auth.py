"""Bearer demo-token auth and per-token rate limiting (MASTER_SPEC §7.1, §10).

Every route except ``GET /api/v1/health`` requires
``Authorization: Bearer <DEMO_TOKEN>``. Route modules get this by building
their router with ``protected_router()``. With no ``DEMO_TOKEN`` configured,
protected routes refuse every request (fail closed).

``/assistant/query`` and ``/rooms*`` also enforce separate per-token sliding-window
budgets (``RATE_LIMIT_PER_MIN``, 0 disables) after the bearer token is verified,
so 401 responses never consume the budget.
"""

import hashlib
import hmac
import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request

from .errors import ApiError

_SCHEME = "bearer"
DEFAULT_RATE_LIMIT_WINDOW_S = 60.0
RateLimitGroup = Literal["query", "rooms"]


class TokenRateLimiter:
    """In-memory per-token sliding-window rate limiter with independent route budgets."""

    def __init__(
        self,
        per_min: int,
        *,
        window_s: float = DEFAULT_RATE_LIMIT_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = per_min
        self._window_s = window_s
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, bytes], deque[float]] = defaultdict(deque)

    def check(self, group: str, token: str) -> int | None:
        """Record one request if under budget, else return integer Retry-After seconds."""
        if self._limit <= 0:
            return None
        key = (group, hashlib.sha256(token.encode("utf-8")).digest())
        with self._lock:
            now = self._clock()
            cutoff = now - self._window_s
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._limit:
                return max(1, math.ceil((bucket[0] + self._window_s) - now))
            bucket.append(now)
            return None


def require_demo_token(request: Request) -> str:
    """Verify Authorization: Bearer <DEMO_TOKEN> and return the verified token."""
    expected = request.app.state.settings.demo_token
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    token = presented.strip()
    if (
        expected is None
        or scheme.lower() != _SCHEME
        or not hmac.compare_digest(token.encode(), expected.get_secret_value().encode())
    ):
        raise ApiError("UNAUTHORIZED", "missing or invalid bearer token")
    return token


def _rate_limit_dependency(group: RateLimitGroup) -> Callable[..., None]:
    def check_rate_limit(
        request: Request,
        token: str = Depends(require_demo_token),
    ) -> None:
        limiter: TokenRateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            return
        retry_after = limiter.check(group, token)
        if retry_after is not None:
            raise ApiError(
                "RATE_LIMITED",
                f"rate limit exceeded; retry after {retry_after} s",
                headers={"Retry-After": str(retry_after)},
            )

    return check_rate_limit


def protected_router(
    *, rate_limit_group: RateLimitGroup | None = None, **kwargs: Any
) -> APIRouter:
    """An APIRouter whose routes all require the demo token (and optional rate limit)."""
    deps: list[Any] = [Depends(require_demo_token)]
    if rate_limit_group is not None:
        deps.append(Depends(_rate_limit_dependency(rate_limit_group)))
    deps.extend(kwargs.pop("dependencies", []))
    return APIRouter(dependencies=deps, **kwargs)
