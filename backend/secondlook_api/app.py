"""FastAPI app factory (MASTER_SPEC §5.1, §6.3, §7.1).

Run locally: ``uvicorn --factory secondlook_api.app:create_app``.
On Modal: ``infra/modal_app.py``.
"""

import logging
import time
import traceback
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from fastapi import FastAPI, Request, Response
from secondlook_shared.config import Settings, SettingsError, get_settings
from secondlook_shared.contracts import CONTRACT_VERSION

from .assistant import router as assistant_router
from .body_limit import MULTIPART_OVERHEAD, PART_OVERHEAD, BodyLimit
from .errors import REQUEST_ID_HEADER, error_response, install_error_handlers
from .health import HealthProbes
from .health import router as health_router
from .intake import MAX_FRAME_BYTES, SessionScreening, default_screening
from .intake import router as intake_router
from .logs import configure_logging, request_id_var
from .providers import get_text_provider, get_vision_provider
from .queue import FrameQueue
from .routes import rooms
from .sessions import MemorySessionStore
from .sessions import router as sessions_router
from .store.db import Database
from .store.frames import PgSessionStore
from .store.pg import Pg
from .store.rooms import DINOV2_MODEL, PgRoomStore
from .store.writes import MemoryWriteStore, PgWriteStore
from .worker import worker_lifespan

API_PREFIX = "/api/v1"

# The local default in .env.example; never valid on a deployed backend.
DEV_DEMO_TOKEN = "dev-only"


def check_deploy_settings(settings: Settings) -> None:
    """Startup guards on top of ``Settings`` validation.

    TODO(config): move into ``secondlook_shared.config`` (Settings validator).
    """
    token = settings.demo_token
    if settings.any_modal and token is not None and token.get_secret_value() == DEV_DEMO_TOKEN:
        raise SettingsError(
            "Invalid configuration:\n  DEMO_TOKEN: the local dev value cannot be used "
            "when a provider is modal; set a real token in the Modal secret second-look-demo"
        )


def _request_id(header: str | None) -> str:
    """Reuse the caller's X-Request-ID if it is a UUID, else make a new one."""
    if header:
        try:
            return str(UUID(header))
        except ValueError:
            pass
    return str(uuid4())


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Reads settings once here, so bad config fails at startup."""
    settings = settings if settings is not None else get_settings()
    check_deploy_settings(settings)
    logger = configure_logging()

    app = FastAPI(
        title="SecondLook API",
        version=CONTRACT_VERSION,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        lifespan=worker_lifespan,
    )
    app.state.settings = settings
    # Rooms (M2-INT-01, #125), capture state and write path (M2-INT-02..04): Postgres
    # when DATABASE_URL is set, on one shared connection; else in memory (local runs and
    # tests). The vision mock maps its fixture rooms onto these rooms (#51);
    # refs_version goes to every frame (§7.4).
    if settings.database_url is not None:
        pg = Pg(settings.database_url)
        embed_model = "mock" if settings.vision_provider == "mock" else DINOV2_MODEL
        app.state.room_store = PgRoomStore(pg, embed_model)
        app.state.session_store = PgSessionStore(pg)
        app.state.write_store = PgWriteStore(pg)
    else:
        app.state.room_store = rooms.MemoryRoomStore()
        memory = MemorySessionStore()
        app.state.session_store = memory
        app.state.write_store = MemoryWriteStore(memory, room_ids=app.state.room_store.room_ids)
    app.state.vision = get_vision_provider(settings, room_ids=app.state.room_store.room_ids)
    app.state.refs_version = lambda: app.state.room_store.refs_version
    app.state.frame_queue = FrameQueue.from_settings(settings)
    app.state.screening = SessionScreening(*default_screening())
    # /assistant/query (M2-INT-06): text provider and database stores; it reads the
    # frame queue above for still_processing.
    app.state.text = get_text_provider(settings)
    app.state.database = Database(settings)
    app.state.query_stores = app.state.database.stores
    # GET /health live state (#142): bounded DB ping and Modal warm/cold, cached briefly.
    app.state.health_probes = HealthProbes.from_settings(settings, app.state.database)
    install_error_handlers(app)
    # Added before request_context, so it runs inside it (request ID and logging apply).
    # Upload bodies are capped before multipart parsing (§7.1, §10).
    app.add_middleware(
        BodyLimit,
        limits={
            ("POST", f"{API_PREFIX}/vision/frames"): MAX_FRAME_BYTES + MULTIPART_OVERHEAD,
            ("POST", f"{API_PREFIX}/rooms/{{room_id}}/reference-frames"): (
                rooms.MAX_REFERENCE_BATCH * (rooms.MAX_REFERENCE_BYTES + PART_OVERHEAD)
                + MULTIPART_OVERHEAD
            ),
        },
        # Per photo: a single oversized part never reaches the parser (#107).
        part_limits={
            ("POST", f"{API_PREFIX}/rooms/{{room_id}}/reference-frames"): (
                rooms.MAX_REFERENCE_BYTES
            ),
        },
    )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = _request_id(request.headers.get(REQUEST_ID_HEADER))
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception as exc:  # noqa: BLE001 -- last resort: anything not handled becomes INTERNAL
                _log_unexpected(logger, exc)
                response = error_response(request_id, "INTERNAL", "internal error")
            response.headers[REQUEST_ID_HEADER] = request_id
            # Method, path and status only: never bodies, query values or headers.
            logger.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                },
            )
            return response
        finally:
            request_id_var.reset(token)

    app.include_router(health_router, prefix=API_PREFIX)
    app.include_router(sessions_router, prefix=API_PREFIX)
    app.include_router(intake_router, prefix=API_PREFIX)
    app.include_router(assistant_router, prefix=API_PREFIX)
    # Every other route module builds its router with auth.protected_router() and is
    # included here as it lands (M2).
    app.include_router(rooms.router, prefix=API_PREFIX)
    return app


def _log_unexpected(logger: logging.Logger, exc: Exception) -> None:
    # Type and stack only: the exception message can carry input values.
    logger.error(
        "unhandled error",
        extra={
            "error_type": type(exc).__name__,
            "traceback": "".join(traceback.format_tb(exc.__traceback__)),
        },
    )
