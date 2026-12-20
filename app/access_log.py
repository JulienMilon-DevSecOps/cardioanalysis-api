"""Request lines of the server logs, without personal data.

uvicorn writes one line per request with the client address and the full
path, query included: an address, an account id, the date of a measurement.
Each line keeps its time, method, route template and status instead, for
example ``DELETE /v1/measurements/{protocol}/{day}`` (spec 02, ACC-16).

Installed when the application is imported, whatever the uvicorn command.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Sequence
from functools import cached_property

from starlette.routing import BaseRoute, compile_path
from uvicorn.logging import AccessFormatter

ACCESS_LOGGER = "uvicorn.access"
FORMAT = '%(asctime)s %(levelprefix)s "%(request_line)s" %(status_code)s'

# Path that matches no route: scans, typos. Never written as received
UNKNOWN_ROUTE = "(unknown route)"


def route_templates(routes: Sequence[BaseRoute], prefix: str = "") -> Iterator[str]:
    """Yield the full path of every route, also inside included routers."""
    for route in routes:
        included = getattr(route, "original_router", None)  # FastAPI >= 0.16x
        if included is not None:
            yield from route_templates(
                included.routes, prefix + route.include_context.prefix
            )
        elif isinstance(path := getattr(route, "path", None), str):
            yield prefix + path


class AccessLogFilter(logging.Filter):
    """Replace the client address and the path of uvicorn's request lines."""

    def __init__(self, routes: Sequence[BaseRoute]) -> None:
        """Keep the routes of the application, read at the first request."""
        super().__init__()
        self._routes = routes

    @cached_property
    def _patterns(self) -> list[tuple[re.Pattern, str]]:
        return [
            (compile_path(template)[0], template)
            for template in route_templates(self._routes)
        ]

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record; never drop it."""
        if isinstance(record.args, tuple) and len(record.args) == 5:
            _client, method, full_path, http_version, status_code = record.args
            record.args = (
                "-",
                method,
                self.template(str(full_path)),
                http_version,
                status_code,
            )
        return True

    def template(self, full_path: str) -> str:
        """Return the route template of a path, ``?…`` for any query."""
        path, has_query, _ = full_path.partition("?")
        for pattern, template in self._patterns:
            if pattern.match(path):
                return template + ("?…" if has_query else "")
        return UNKNOWN_ROUTE


def install(routes: Sequence[BaseRoute]) -> None:
    """Filter uvicorn's request lines and add their time; safe to call again."""
    logger = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, AccessLogFilter) for f in logger.filters):
        logger.addFilter(AccessLogFilter(routes))
    for handler in logger.handlers:
        handler.setFormatter(AccessFormatter(FORMAT))
