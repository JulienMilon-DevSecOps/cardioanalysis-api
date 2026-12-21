"""Validation errors (422) that never repeat the values received.

FastAPI's own answer copies each wrong value back (``input``) with its
context (``ctx``). The value may be health data (a weight, a height), and a
value JSON cannot write (``NaN``, ``Infinity``) made that answer fail: the
error, with the whole body, ended in the server log.

The answer keeps the standard format, ``{"detail": [{"type", "loc", "msg"}]}``,
plus ``ctx`` limited to the limits of the schema (``ge``, ``max_length``,
``expected``…), and logs nothing.
"""

import math

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# Keys of ``ctx`` that come from the schema, never from the request
_LIMIT_KEYS = frozenset(
    {
        "ge",
        "gt",
        "le",
        "lt",
        "multiple_of",
        "min_length",
        "max_length",
        "max_digits",
        "decimal_places",
        "expected",
    }
)


def _is_plain(value: object) -> bool:
    """Whether ``value`` can be written as JSON as it is."""
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, int | str)


def public_error(error: dict) -> dict:
    """Return one validation error without the value received.

    Args:
        error: One item of ``RequestValidationError.errors()``.

    Returns:
        ``type``, ``loc`` and ``msg``, and ``ctx`` if the error has limits.

    """
    item = {"type": error["type"], "loc": list(error["loc"]), "msg": error["msg"]}
    limits = {
        key: value
        for key, value in (error.get("ctx") or {}).items()
        if key in _LIMIT_KEYS and _is_plain(value)
    }
    if limits:
        item["ctx"] = limits
    return item


async def validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Answer 422 with the errors, without the values received."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": [public_error(error) for error in exc.errors()]},
    )


def install(app: FastAPI) -> None:
    """Replace FastAPI's answer to invalid requests (body, query, path)."""
    app.add_exception_handler(RequestValidationError, validation_error)
