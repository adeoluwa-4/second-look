# backend/

Package `secondlook_api`: FastAPI routes, sessions, queue, storage and search (MASTER_SPEC §6.3). Owner: Integration.

## Run locally

```
pip install -e ".[dev,api]"
uvicorn --factory secondlook_api.app:create_app --reload
curl http://127.0.0.1:8000/api/v1/health
```

- Settings are read once in `create_app()` (`secondlook_shared.config`); bad config stops startup.
- Every route except `GET /api/v1/health` needs `Authorization: Bearer <DEMO_TOKEN>`: build route routers with `auth.protected_router()`. With no `DEMO_TOKEN` set, protected routes return 401.
- Errors use the §7.1 envelope (`errors.py`); raise `ApiError(code, message)` from routes.
- Logs are one JSON object per line with `request_id`, `method`, `path`, `status`, `duration_ms` (`logs.py`). Never log bodies, headers, tokens or bytes. Callers may send `X-Request-ID` (a UUID); it is echoed back.
