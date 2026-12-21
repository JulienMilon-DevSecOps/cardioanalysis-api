"""Size limit of the request bodies, and security headers of every response.

Both are pure ASGI middlewares, installed by :func:`install` before CORS, so
that their responses carry the CORS headers too.

- :class:`BodyLimit` refuses a body over :data:`MAX_BODY_BYTES` with a
  ``413 request_too_large``. The import routes keep their own, larger limit
  (``app/uploads.py``).
- :class:`SecurityHeaders` adds :data:`SECURITY_HEADERS` to every response:
  no copy of health data kept by a browser or a proxy, no guessed content
  type, no address sent to the next site.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, status
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_KB = 64
MAX_BODY_BYTES = MAX_BODY_KB * 1024

# Routes that receive a file: limited by IMPORT_MAX_SIZE_MB instead
EXEMPT_PREFIXES = ("/v1/imports",)

SECURITY_HEADERS = {
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


def _too_large() -> dict:
    return {
        "code": "request_too_large",
        "message": f"The request body is larger than {MAX_BODY_KB} KB",
        "max_size_kb": MAX_BODY_KB,
    }


class BodyLimit:
    """Refuse a request body over :data:`MAX_BODY_BYTES` (413).

    The declared length is checked before anything is read; a body sent in
    chunks is counted while the route reads it.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or answer 413."""
        if scope["type"] != "http" or scope["path"].startswith(EXEMPT_PREFIXES):
            await self.app(scope, receive, send)
            return

        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            response = JSONResponse(
                {"detail": _too_large()},
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            )
            await response(scope, receive, send)
            return

        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_BODY_BYTES:
                    # Raised inside the route: FastAPI answers it as usual
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=_too_large(),
                    )
            return message

        await self.app(scope, counted, send)


class SecurityHeaders:
    """Add :data:`SECURITY_HEADERS` to every response, errors included."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on; set the headers when the response starts."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, with_headers)


def install(app: FastAPI) -> None:
    """Add both middlewares; call it before :func:`app.cors.allow_origins`."""
    app.add_middleware(BodyLimit)
    # Added last, so outside BodyLimit: its 413 carries the headers too
    app.add_middleware(SecurityHeaders)
