"""Request body limits applied before any parsing (MASTER_SPEC §7.1, §10).

FastAPI parses a multipart body before the route runs, and Starlette spools each file
part to a temporary file once it passes 1 MB. A route-level size check therefore runs
too late: an oversized frame could already be on disk. This ASGI middleware reads the
body of a limited route into memory, up to its limit, before the app sees it:

- ``Content-Length`` above the limit → 413 ``PAYLOAD_TOO_LARGE`` without reading;
- otherwise the body is read chunk by chunk (also chunked uploads) and the request is
  rejected as soon as it passes the limit;
- a body within the limit is replayed to the app. It is smaller than Starlette's
  1 MB spool size, so no part is ever written to disk.

The route's own check (300 KB for the image part) still applies.
"""

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from uuid import uuid4

from .errors import error_response
from .logs import request_id_var

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# Multipart boundaries, part headers and the three text fields of a frame upload.
MULTIPART_OVERHEAD = 16 * 1024


class BodyLimit:
    """Caps the request body of the given (method, path) pairs, in bytes."""

    def __init__(self, app: ASGIApp, limits: dict[tuple[str, str], int]) -> None:
        self.app = app
        self.limits = limits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = None
        if scope["type"] == "http":
            limit = self.limits.get((scope["method"], scope["path"]))
        if limit is None:
            await self.app(scope, receive, send)
            return

        declared = _content_length(scope)
        if declared is not None and declared > limit:
            await self._reject(scope, receive, send)
            return
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":  # client went away
                await self.app(scope, _replay([message], receive), send)
                return
            body = message.get("body", b"")
            size += len(body)
            if size > limit:
                chunks.clear()
                await self._reject(scope, receive, send)
                return
            chunks.append(body)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        chunks.clear()
        await self.app(scope, _replay([{"type": "http.request", "body": body}], receive), send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        # request_context (the outer middleware) has set it; a fresh ID is a fallback.
        request_id = request_id_var.get() or str(uuid4())
        response = error_response(request_id, "PAYLOAD_TOO_LARGE", "request body too large")
        await response(scope, receive, send)


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", []):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _replay(messages: list[Message], upstream: Receive) -> Receive:
    """Hands the buffered body to the app, then defers to the real channel (disconnects)."""

    async def receive() -> Message:
        if messages:
            return messages.pop(0)
        return await upstream()

    return receive
