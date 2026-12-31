"""Recorded measurements: list, CSV export, detail, chart series and deletion.

Routes under ``/v1/measurements``.

Measurements are created by the import (``/v1/imports``). A measurement is
named by its protocol and its day; the user comes from the token only. The
rules are in ``app/services/measurements.py``.
"""

from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.dependencies import get_db, require_status
from app.routers.measurement_csv import measurements_csv
from app.routers.measurement_views import (
    measurement_detail,
    series_response,
    summary,
)
from app.schemas.measurements import (
    MeasurementDetail,
    MeasurementList,
    MeasurementProtocol,
    MeasurementSeries,
    SeriesKind,
    SeriesPhase,
)
from app.services.accounts import Account, AccountStatus
from app.services.db import get_repository, user_lock
from app.services.imports import RecordingRefusedError
from app.services.measurements import (
    delete_measurement,
    list_measurements,
    load_measurement,
)
from app.services.series import (
    PhaseNotAvailableError,
    RawDataMissingError,
    measurement_series,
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


def _check_period(first: Date | None, last: Date | None) -> None:
    if first and last and first > last:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_period", "message": "from is after to"},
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
    _check_period(first, last)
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


@router.get(
    "/export.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_my_measurements(
    account: Annotated[Account, Depends(_approved)],
    protocol: MeasurementProtocol,
    first: Annotated[Date | None, Query(alias="from")] = None,
    last: Annotated[Date | None, Query(alias="to")] = None,
) -> Response:
    """Return the measurements of a protocol as a CSV file, oldest first.

    Every computed value, one line per measurement; ``from`` and ``to`` are
    included. ``;`` between the cells, decimal comma, UTF-8 with a byte order
    mark: a French Excel opens it directly. Without any measurement, the file
    only has its titles.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``.
    """
    _check_period(first, last)
    try:
        with get_repository() as repo:
            found = list_measurements(repo, account.user_id, protocol, first, last)
    except psycopg2.OperationalError as exc:
        raise _UNAVAILABLE from exc
    return Response(
        measurements_csv(protocol, (stored for _, stored in reversed(found))),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="cardioanalysis-{protocol}.csv"'
        },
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


# Not async: the analysis would block the other requests
@router.get("/{protocol}/{day}/series")
def get_measurement_series(
    protocol: MeasurementProtocol,
    day: Date,
    kind: SeriesKind,
    account: Annotated[Account, Depends(_approved)],
    phase: SeriesPhase | None = None,
) -> MeasurementSeries:
    """Return the points of one chart of a measurement, computed on demand.

    ``kind``: ``rr`` or ``hr`` over the whole measurement (with the phase
    limits of a test), ``spectrum`` up to 0.4 Hz, or ``poincare``. For an
    orthostatic test, ``phase`` (``supine`` by default, or ``standing``)
    chooses the part the spectrum and the cloud are drawn from.

    Refusals: 404 ``measurement_not_found``, also for another user's; 404
    ``raw_data_missing`` without stored RR intervals; 422
    ``phase_not_available`` for a phase on a resting measurement or a series
    over time; 422 ``phases_not_detected``.
    """
    try:
        with get_repository() as repo:
            series = measurement_series(
                repo, account.user_id, protocol, day, kind, phase
            )
    except psycopg2.OperationalError as exc:
        raise _UNAVAILABLE from exc
    except PhaseNotAvailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "phase_not_available",
                "message": "A phase is only given for the spectrum or Poincaré "
                "plot of an orthostatic test",
            },
        ) from exc
    except RawDataMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "raw_data_missing", "message": "No RR intervals stored"},
        ) from exc
    except RecordingRefusedError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    if series is None:
        raise _NOT_FOUND
    return series_response(series)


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
