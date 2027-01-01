"""Days and periods asked for in a query, shared by the pages with charts."""

from datetime import UTC, datetime
from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated

from fastapi import HTTPException, Query, status

from app.services.measurements import is_future

# A leap year
MAX_PERIOD_DAYS = 366

UserDay = Annotated[Date | None, Query(alias="date", ge=Date(2000, 1, 1))]


def _refusal(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": code, "message": message},
    )


def unavailable() -> HTTPException:
    """Build the 503 of an unreachable database."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Database unavailable",
    )


def user_day(day: Date | None) -> Date:
    """Return the day asked for, today in UTC by default; refuse the future."""
    day = day or datetime.now(UTC).date()
    if is_future(day):
        raise _refusal("future_date", "The date is in the future")
    return day


def check_period(first: Date, last: Date) -> None:
    """Refuse a reversed period, or one of more than 366 days."""
    if first > last:
        raise _refusal("invalid_period", "from is after to")
    if (last - first).days + 1 > MAX_PERIOD_DAYS:
        raise _refusal("period_too_long", f"{MAX_PERIOD_DAYS} days at most")


def check_past_period(first: Date, last: Date) -> None:
    """Check the period; its end cannot be in the future either."""
    check_period(first, last)
    user_day(last)
