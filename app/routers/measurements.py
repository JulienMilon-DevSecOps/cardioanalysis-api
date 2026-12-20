"""Recorded measurements: list, detail and deletion (``/v1/measurements``).

Measurements are created by the import (``/v1/imports``). A measurement is
named by its protocol and its day; the user comes from the token only. The
rules are in ``app/services/measurements.py``.
"""

from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.dependencies import get_db, require_status
from app.routers.measurement_views import measurement_detail, summary
from app.schemas.measurements import (
    MeasurementDetail,
    MeasurementList,
    MeasurementProtocol,
)
from app.services.accounts import Account, AccountStatus
from app.services.db import get_repository, user_lock
from app.services.measurements import (
    delete_measurement,
    list_measurements,
    load_measurement,
)

router = APIRouter(prefix="/measurements", tags=["measurements"])

# No feature: reading and deleting one's data stays possible when the import is closed
_approved = require_status(AccountStatus.APPROVED)

_NOT_FOUND = HTTPException(
    status_code=status.HTTP_404_NOT_FOUND,
    detail={"code": "measurement_not_found", "message": "No such measurement"},
)
_UNAVAILABLE = HTTPException(
    status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable"
)


@router.get("")
def list_my_measurements(
    account: Annotated[Account, Depends(_approved)],
    protocol: MeasurementProtocol | None = None,
    first: Annotated[Date | None, Query(alias="from")] = None,
    last: Annotated[Date | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MeasurementList:
    """List the user's measurements, the most recent first.

    ``from`` and ``to`` (included) and ``protocol`` filter them; ``total``
    counts all those found, ``items`` holds the requested page. Each item is
    the summary returned by the import.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``.
    """
    if first and last and first > last:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_period", "message": "from is after to"},
        )
    try:
        with get_repository() as repo:
            found = list_measurements(repo, account.user_id, protocol, first, last)
    except psycopg2.OperationalError as exc:
        raise _UNAVAILABLE from exc
    page = found[offset : offset + limit]
    return MeasurementList(
        items=[summary(p, Date.fromisoformat(str(m.date)[:10]), m) for p, m in page],
        total=len(found),
        limit=limit,
        offset=offset,
    )


@router.get("/{protocol}/{day}")
def get_measurement(
    protocol: MeasurementProtocol,
    day: Date,
    account: Annotated[Account, Depends(_approved)],
) -> MeasurementDetail:
    """Return a measurement with every computed value, and their units.

    Refusals: 404 ``measurement_not_found``, also for another user's.
    """
    try:
        with get_repository() as repo:
            found = load_measurement(repo, account.user_id, protocol, day)
    except psycopg2.OperationalError as exc:
        raise _UNAVAILABLE from exc
    if found is None:
        raise _NOT_FOUND
    return measurement_detail(protocol, day, found)


@router.delete("/{protocol}/{day}", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_measurement(
    protocol: MeasurementProtocol,
    day: Date,
    account: Annotated[Account, Depends(_approved)],
    conn: Annotated[object, Depends(get_db)],
) -> Response:
    """Delete a measurement and its RR intervals: 204. It cannot be undone.

    The readiness of the following days is recomputed; the training load of
    that day, if it was built from this readiness, is cleared.

    Refusals: 404 ``measurement_not_found``, also for another user's or when
    already deleted.
    """
    try:
        with user_lock(conn, account.user_id), get_repository() as repo:
            deleted = delete_measurement(repo, account.user_id, protocol, day)
    except psycopg2.OperationalError as exc:
        raise _UNAVAILABLE from exc
    if not deleted:
        raise _NOT_FOUND
    return Response(status_code=status.HTTP_204_NO_CONTENT)
