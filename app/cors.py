"""CORS: which web sites may call the API from a browser.

The allowed sites come from ``CORS_ALLOWED_ORIGINS``; none by default. This
does not protect the API (a script ignores CORS): the access token does. No
cookie is accepted, the token travels in the ``Authorization`` header.
"""

from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
_REQUEST_HEADERS = ["Authorization", "Content-Type"]
# Response headers the site may read, besides those every browser allows.
_EXPOSED_HEADERS = ["Content-Disposition", "Location", "Retry-After"]


def parse_origins(value: str) -> list[str]:
    """Read a comma-separated list of origins (``https://app.example.com``).

    Each origin must be written exactly as browsers send it, otherwise it would
    silently never match: ``http`` or ``https``, host in lower case, a port only
    if it is not the default one, no path and no trailing slash.

    Raises:
        ValueError: If an origin is ``*`` or is not written that way.

    """
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    for origin in origins:
        if not _is_origin(origin):
            raise ValueError(
                f"CORS_ALLOWED_ORIGINS: {origin!r} is not an origin such as "
                "https://app.example.com or http://localhost:5173 "
                "(no *, no path, no trailing slash)"
            )
    return list(dict.fromkeys(origins))


def _is_origin(value: str) -> bool:
    if "*" in value or any(char.isspace() for char in value):
        return False
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    default_port = {"http": 80, "https": 443}
    if parts.scheme not in default_port or not host:
        return False
    if ":" in host:  # IPv6
        host = f"[{host}]"
    suffix = "" if port in (None, default_port[parts.scheme]) else f":{port}"
    return value == f"{parts.scheme}://{host}{suffix}"


def allow_origins(app: FastAPI, origins: list[str]) -> None:
    """Let the sites in ``origins`` call ``app``; an empty list changes nothing.

    Call it after adding the other middlewares: CORS must be the outermost, so
    that the responses of the others carry its headers too.
    """
    if not origins:
        return

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=_METHODS,
        allow_headers=_REQUEST_HEADERS,
        expose_headers=_EXPOSED_HEADERS,
        allow_credentials=False,
    )

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> PlainTextResponse:
        """Answer the usual 500, readable by the site.

        Starlette builds this response outside every middleware: without the
        header, the site would take a bug of the API for a network failure. The
        exception is still raised again, and logged by the server.
        """
        response = PlainTextResponse("Internal Server Error", status_code=500)
        origin = request.headers.get("origin")
        if origin in origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        return response
