"""Request body limits applied before any parsing (MASTER_SPEC §7.1, §10).

FastAPI parses a multipart body before the route runs, and Starlette spools each file
part to a temporary file once it passes 1 MB. A route-level size check therefore runs
too late: an oversized frame could already be on disk. This ASGI middleware reads the
body of a limited route into memory, up to its limit, before the app sees it:

- ``Content-Length`` above the limit → 413 ``PAYLOAD_TOO_LARGE`` without reading;
- otherwise the body is read chunk by chunk (also chunked uploads) and the request is
  rejected as soon as it passes the limit;
- a body within the limit is replayed to the app. A frame body is smaller than
  Starlette's 1 MB spool size, so it is never written to disk. A reference batch
  (20 photos of at most 300 KB) can be larger in total, but Starlette spools per
  part, so the route also gets a per-part cap: the buffered body is measured with
  the same multipart parser Starlette uses (same Content-Type option parsing and
  boundary), and any part over the cap is rejected with 413 before parsing. No part
  that reaches the parser can pass 1 MB.

The route's own check (300 KB for the image part) still applies.
"""

import contextlib
import re
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from uuid import uuid4

from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header

from .errors import error_response
from .logs import request_id_var

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# Multipart boundaries, part headers and the three text fields of a frame upload.
MULTIPART_OVERHEAD = 16 * 1024
# Boundary and headers of one more file part (name, filename, content type).
PART_OVERHEAD = 1024


def _path_pattern(template: str) -> re.Pattern[str]:
    """``/rooms/{room_id}/x`` -> a regex where each ``{param}`` is one path segment."""
    parts = re.split(r"\{[^/{}]+\}", template)
    return re.compile("[^/]+".join(re.escape(p) for p in parts) + r"\Z")


class BodyLimit:
    """Caps the request body of the given (method, path template) pairs, in bytes. A
    template may hold ``{param}`` segments, as in the route paths.

    ``part_limits`` (same keys) also caps each multipart part of a buffered body, so a
    route whose total cap is above Starlette's 1 MB spool size still never has a part
    written to disk.
    """

    def __init__(
        self,
        app: ASGIApp,
        limits: dict[tuple[str, str], int],
        part_limits: dict[tuple[str, str], int] | None = None,
    ) -> None:
        self.app = app
        parts = part_limits or {}
        self.limits = [
            (method, _path_pattern(template), limit, parts.get((method, template)))
            for (method, template), limit in limits.items()
        ]

    def _limits_for(self, method: str, path: str) -> tuple[int, int | None] | None:
        for m, pattern, limit, part_limit in self.limits:
            if m == method and pattern.match(path):
                return limit, part_limit
        return None

    def _limit_for(self, method: str, path: str) -> int | None:
        found = self._limits_for(method, path)
        return found[0] if found else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        found = None
        if scope["type"] == "http":
            found = self._limits_for(scope["method"], scope["path"])
        if found is None:
            await self.app(scope, receive, send)
            return
        limit, part_limit = found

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
        if (
            part_limit is not None
            and _largest_part(body, _header(scope, b"content-type")) > part_limit
        ):
            await self._reject(scope, receive, send)
            return
        await self.app(scope, _replay([{"type": "http.request", "body": body}], receive), send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        # request_context (the outer middleware) has set it; a fresh ID is a fallback.
        request_id = request_id_var.get() or str(uuid4())
        response = error_response(request_id, "PAYLOAD_TOO_LARGE", "request body too large")
        await response(scope, receive, send)


def _header(scope: Scope, wanted: bytes) -> bytes | None:
    for name, value in scope.get("headers", []):
        if name == wanted:
            return value
    return None


def _content_length(scope: Scope) -> int | None:
    value = _header(scope, b"content-length")
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _largest_part(body: bytes, content_type: bytes | None) -> int:
    """Size of the largest part of a buffered multipart body, as Starlette will see it.

    Uses the same steps as Starlette's form parsing (``Request._get_form`` and
    ``MultiPartParser.parse``): ``parse_options_header`` on the Content-Type, only
    ``multipart/form-data`` is parsed, the exact ``boundary`` option, and
    ``python_multipart.MultipartParser`` for the part boundaries. 0 when Starlette would
    not parse the body as multipart. If the parser fails part way, the parts measured up
    to that point count, since Starlette would have written those too.
    """
    if content_type is None:
        return 0
    ctype, options = parse_options_header(content_type.decode("latin-1"))
    boundary = options.get(b"boundary")
    if ctype != b"multipart/form-data" or not boundary:
        return 0
    current = 0
    largest = 0

    def on_part_begin() -> None:
        nonlocal current
        current = 0

    def on_part_data(data: bytes, start: int, end: int) -> None:
        nonlocal current, largest
        current += end - start
        largest = max(largest, current)

    parser = MultipartParser(
        boundary, {"on_part_begin": on_part_begin, "on_part_data": on_part_data}
    )
    # Malformed body: Starlette reports it itself; keep what was measured up to there.
    with contextlib.suppress(FormParserError):
        parser.write(body)
        parser.finalize()
    return largest


def _replay(messages: list[Message], upstream: Receive) -> Receive:
    """Hands the buffered body to the app, then defers to the real channel (disconnects)."""

    async def receive() -> Message:
        if messages:
            return messages.pop(0)
        return await upstream()

    return receive
