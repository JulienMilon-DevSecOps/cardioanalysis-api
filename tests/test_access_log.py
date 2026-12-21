"""Server request lines: time, method, route and status only (spec 02, ACC-16)."""

import logging

import pytest

from app.access_log import ACCESS_LOGGER, FORMAT, AccessLogFilter, install
from app.main import app


def _line(path: str, method: str = "GET") -> str:
    """Format a request line as uvicorn does, through the installed filter."""
    from uvicorn.logging import AccessFormatter

    record = logging.LogRecord(
        ACCESS_LOGGER,
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.7:51234", method, path, "1.1", 204),
        None,
    )
    AccessLogFilter(app.routes).filter(record)
    return AccessFormatter(FORMAT, use_colors=False).format(record)


@pytest.mark.parametrize(
    ("path", "logged"),
    [
        (
            "/v1/measurements/orthostatic/2026-01-10",
            "/v1/measurements/{protocol}/{day}",
        ),
        ("/v1/measurements?protocol=resting&from=2026-01-01", "/v1/measurements?…"),
        (
            "/v1/measurements/orthostatic/2026-01-10/series?kind=hr",
            "/v1/measurements/{protocol}/{day}/series?…",
        ),
        (
            "/v1/admin/accounts/4b1e6a1e-0000-4000-8000-000000000000",
            "/v1/admin/accounts/{user_id}",
        ),
        ("/health", "/health"),
        ("/jane.doe@example.com/2026-01-10", "(unknown route)"),
    ],
)
def test_no_address_id_or_date(path: str, logged: str) -> None:
    """The route template replaces the path; the client address is dropped."""
    line = _line(path, "DELETE")

    assert f'"DELETE {logged} HTTP/1.1" 204' in line
    assert "203.0.113.7" not in line
    assert "2026" not in line.split(" ", 2)[2]  # the time is the only date


def test_time_is_written() -> None:
    """Each line starts with its time, for outages."""
    assert _line("/health")[:4].isdigit()


def test_install_once_on_uvicorn_handlers() -> None:
    """The filter is added once, the format set on uvicorn's handlers."""
    logger = logging.getLogger(ACCESS_LOGGER)
    handler = logging.StreamHandler()
    logger.addHandler(handler)
    try:
        install(app.routes)
        install(app.routes)

        assert sum(isinstance(f, AccessLogFilter) for f in logger.filters) == 1
        assert handler.formatter._fmt == FORMAT
    finally:
        logger.removeHandler(handler)
