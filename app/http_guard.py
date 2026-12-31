"""Size limit of the bodies, accepted host names, security headers.

All three are pure ASGI middlewares, installed by :func:`install` before
CORS, so that their responses carry the CORS headers too.

- :class:`BodyLimit` refuses a body over :data:`MAX_BODY_BYTES` with a
  ``413 request_too_large``. The import routes keep their own, larger limit
  (``app/uploads.py``).
- :class:`TrustedHosts` refuses a ``Host`` header outside ``ALLOWED_HOSTS``
  with a ``400 invalid_host``; ``/health`` is exempt (Docker and Kubernetes
  probes call it by address). An empty list checks nothing.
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


def parse_hosts(value: str) -> tuple[str, ...]:
    """Split ``ALLOWED_HOSTS``: comma separated, lower case, blanks ignored."""
    return tuple(h.strip().lower() for h in value.split(",") if h.strip())


def _hostname(host: str) -> str:
    """Return the name of a ``Host`` header, without its port."""
    host = host.strip().lower()
    if host.startswith("["):  # [::1]:8000
        return host[1:].split("]", 1)[0]
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    """Tell whether ``host`` matches a name of ``allowed``.

    ``*.example.com`` matches every sub-domain of ``example.com``, not
    ``example.com`` itself.
    """
    name = _hostname(host)
    if not name:
        return False
    for pattern in allowed:
        if pattern.startswith("*."):
            if name.endswith(pattern[1:]):
                return True
        elif name == pattern:
            return True
    return False


class TrustedHosts:
    """Refuse a ``Host`` header that is not in the accepted names (400)."""

    EXEMPT_PATHS = ("/health",)

    def __init__(self, app: ASGIApp, allowed: tuple[str, ...] = ()) -> None:
        """Wrap ``app``; an empty ``allowed`` checks nothing."""
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or answer 400."""
        if (
            not self.allowed
            or scope["type"] != "http"
            or scope["path"] in self.EXEMPT_PATHS
        ):
            await self.app(scope, receive, send)
            return
        host = dict(scope["headers"]).get(b"host", b"").decode("latin-1")
        if host_allowed(host, self.allowed):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": {"code": "invalid_host", "message": "Unknown host name"}},
            status_code=status.HTTP_400_BAD_REQUEST,
        )
        await response(scope, receive, send)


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


def install(app: FastAPI, allowed_hosts: tuple[str, ...] = ()) -> None:
    """Add the middlewares; call it before :func:`app.cors.allow_origins`."""
    app.add_middleware(BodyLimit)
    # Outside BodyLimit: an unknown host is refused before its body is read
    app.add_middleware(TrustedHosts, allowed=allowed_hosts)
    # Added last, so outside BodyLimit: its 413 carries the headers too
    app.add_middleware(SecurityHeaders)
