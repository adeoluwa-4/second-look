"""``GET /api/v1/health`` (MASTER_SPEC §7.2 route 1, FR-15, §13 item 7). No auth, no secrets.

Besides the configured providers, it reports live state for M5-INT-02 "health all warm" (#142):

- ``db_ping``: a ``SELECT 1`` on a dedicated database connection, bounded by ``PING_TIMEOUT_S``
  (1 s): ``ok``, ``timeout``, ``unreachable`` or ``not_configured``, plus ``db_ping_ms``.
- ``workers.vision_state`` / ``workers.text_state``: ``warm`` when the deployed Modal worker has at
  least one running container, ``cold`` when it has none, ``not_deployed`` when Modal has no
  such app (the parser worker may stay undeployed for the demo, #139: questions then use the
  rules parser), ``unknown`` when Modal could not be asked in time, ``mock`` on mocks.

Each probe runs on its own single worker thread; all of them share one 1 s deadline, so a hung database or
Modal API call can never hold the request, and at most one probe of each kind is in flight.
Results are cached for ``CACHE_S`` seconds: the route is public, so repeated calls never turn
into a database or Modal API call each. The Modal probe asks the control plane for the class's
container count (``get_current_stats``); it never calls the worker and never starts a container.
Error details are not reported, so no URL, DSN or token can appear in the output.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from secondlook_shared.config import Provider, Settings
from secondlook_shared.contracts import CONTRACT_VERSION

router = APIRouter()

PING_TIMEOUT_S = 1.0
CACHE_S = 5.0

DbPing = Literal["ok", "timeout", "unreachable", "not_configured"]
WorkerState = Literal["warm", "cold", "not_deployed", "unknown", "mock"]


class Workers(BaseModel):
    """Provider per component, and the live state of its worker (#142)."""

    vision: Provider
    text: Provider
    stt: Provider
    vision_state: WorkerState
    text_state: WorkerState


class HealthConfig(BaseModel):
    cap_per_min: int
    vision_model: str


class Health(BaseModel):
    status: Literal["ok"]
    # Whether DATABASE_URL is set; db_ping says whether the database answers.
    db: Literal["configured", "not_configured"]
    db_ping: DbPing
    db_ping_ms: int | None  # round trip of the ping when it succeeded
    workers: Workers
    contract_version: str
    config: HealthConfig


class _Bounded:
    """Run ``fn`` on one dedicated thread, wait at most ``timeout_s``, cache the result.

    The result is cached by the probe thread itself when it finishes, for ``cache_s``. A call
    still running from an earlier request is never started twice: the new request waits for
    it (within its own deadline) instead of piling up threads. A timeout is not cached.
    """

    def __init__(self, fn: Callable[[], object], timeout_s: float, cache_s: float, on_timeout):
        self._fn, self._timeout_s, self._cache_s = fn, timeout_s, cache_s
        self._on_timeout = on_timeout
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="health")
        self._lock = threading.Lock()
        self._future = None
        self._cached: tuple[float, object] | None = None

    def _run(self) -> object:
        try:
            value = self._fn()
        except Exception:  # noqa: BLE001 - a probe never fails the health route
            value = self._on_timeout
        with self._lock:
            self._cached = (time.monotonic(), value)
        return value

    def _fresh(self) -> bool:
        return self._cached is not None and time.monotonic() - self._cached[0] < self._cache_s

    def start(self) -> None:
        """Submit the probe unless a fresh result or a running call exists (idempotent)."""
        with self._lock:
            if not self._fresh() and (self._future is None or self._future.done()):
                self._future = self._pool.submit(self._run)

    def __call__(self, deadline: float | None = None) -> object:
        """The probe's value, waiting until ``deadline`` (monotonic) or ``timeout_s``."""
        self.start()
        with self._lock:
            if self._fresh():
                return self._cached[1]
            future = self._future
        if deadline is None:
            deadline = time.monotonic() + self._timeout_s
        try:
            return future.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout:
            return self._on_timeout


def db_pinger(database) -> Callable[[], tuple[DbPing, int | None]]:
    def ping() -> tuple[DbPing, int | None]:
        start = time.perf_counter()
        try:
            database.ping(PING_TIMEOUT_S)
        except Exception:  # noqa: BLE001 - details may hold the URL; report the state only
            return "unreachable", None
        return "ok", round((time.perf_counter() - start) * 1000)

    return ping


def modal_stats_handle(app_name: str, class_name: str, method: str):
    """A handle on the deployed class whose ``get_current_stats()`` counts its containers.

    ``modal.Function.from_name`` refuses class names (``"Cls.*"``), so this takes a method of
    a no-parameter instance: it is served by the class's own service function, and only the
    control plane is asked (no ``.remote()``, no container start).
    """
    import modal  # deployed backend image only

    return getattr(modal.Cls.from_name(app_name, class_name)(), method)


def modal_warm_probe(
    app_name: str, class_name: str, method: str, lookup=None
) -> Callable[[], WorkerState]:
    """``warm`` if the deployed class has running containers, ``cold`` if none,
    ``not_deployed`` if Modal has no such app or class.

    ``lookup(app_name, class_name, method)`` returns an object with ``get_current_stats()``;
    by default :func:`modal_stats_handle`. Any other error propagates (``unknown``).
    """
    lookup = lookup or modal_stats_handle

    def probe() -> WorkerState:
        try:
            stats = lookup(app_name, class_name, method).get_current_stats()
        except Exception as exc:
            # modal.exception.NotFoundError, matched by name: modal is not installed locally.
            if type(exc).__name__ == "NotFoundError":
                return "not_deployed"
            raise
        return "warm" if stats.num_total_runners > 0 else "cold"

    return probe


def _worker_probe(provider: str, app_name: str, class_name: str, method: str, lookup):
    if provider == "mock":
        return lambda: "mock"
    return _Bounded(
        modal_warm_probe(app_name, class_name, method, lookup),
        PING_TIMEOUT_S,
        CACHE_S,
        "unknown",
    )


@dataclass
class HealthProbes:
    db: Callable[[], tuple[DbPing, int | None]]
    vision: Callable[[], WorkerState]
    text: Callable[[], WorkerState]

    @classmethod
    def from_settings(cls, settings: Settings, database, lookup=None) -> HealthProbes:
        from .providers import TEXT_APP, TEXT_CLASS, VISION_APP, VISION_CLASS

        if settings.database_url is None:
            db = lambda: ("not_configured", None)
        else:
            db = _Bounded(db_pinger(database), PING_TIMEOUT_S, CACHE_S, ("timeout", None))
        vision = _worker_probe(
            settings.vision_provider, VISION_APP, VISION_CLASS, "analyze_frame", lookup
        )
        # The parser worker (#139) may stay undeployed for the demo: then ``not_deployed``,
        # and questions use the rules parser.
        text = _worker_probe(settings.text_provider, TEXT_APP, TEXT_CLASS, "complete_json", lookup)
        return cls(db, vision, text)


@router.get("/health", response_model=Health)
def health(request: Request) -> Health:
    s = request.app.state.settings
    probes: HealthProbes = request.app.state.health_probes
    # Both probes run at once and share one deadline: at most about PING_TIMEOUT_S in all.
    deadline = time.monotonic() + PING_TIMEOUT_S
    for probe in (probes.db, probes.vision, probes.text):
        if isinstance(probe, _Bounded):
            probe.start()

    def value(probe):
        return probe(deadline) if isinstance(probe, _Bounded) else probe()

    db_ping, db_ping_ms = value(probes.db)
    return Health(
        status="ok",
        db="configured" if s.database_url is not None else "not_configured",
        db_ping=db_ping,
        db_ping_ms=db_ping_ms,
        workers=Workers(
            vision=s.vision_provider,
            text=s.text_provider,
            stt=s.stt_provider,
            vision_state=value(probes.vision),
            text_state=value(probes.text),
        ),
        contract_version=CONTRACT_VERSION,
        config=HealthConfig(cap_per_min=s.qwen_cap_per_min, vision_model=s.vision_model),
    )
