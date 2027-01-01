"""Calendar (``/v1/calendar``): measured mornings and workouts, day by day.

No feature is required, as for the list of the measurements: the parts whose
feature is off are ``null``. The user comes from the token only.
"""

from datetime import date as Date  # noqa: N812 — a query field is a date
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, Query

from app.dependencies import get_features, has_feature, require_status
from app.routers.measurement_views import finite
from app.routers.periods import check_past_period, unavailable
from app.schemas.calendar import (
    CalendarDay,
    CalendarResponse,
    CalendarWorkout,
    Regularity,
)
from app.services.accounts import Account, AccountStatus
from app.services.calendar import load_calendar
from app.services.db import get_repository
from app.services.features import FeatureRepository

router = APIRouter(tags=["calendar"])


def _workout(row: dict) -> CalendarWorkout:
    return CalendarWorkout(
        id=row["activity_id"],
        sport=row["sport_type"],
        duration_min=row["duration_min"],
        load=row["trimp"],
    )


@router.get("/calendar")
def get_calendar(
    account: Annotated[Account, Depends(require_status(AccountStatus.APPROVED))],
    features: Annotated[FeatureRepository, Depends(get_features)],
    first: Annotated[Date, Query(alias="from", ge=Date(2000, 1, 1))],
    last: Annotated[Date, Query(alias="to")],
) -> CalendarResponse:
    """Return the measurements and the workouts of each day.

    From ``from`` to ``to``, both included, empty days included.
    ``regularity`` counts the measured mornings, from the very first
    measurement on. Without the feature ``readiness``, ``score`` and ``zone``
    are ``null``; without ``training.sessions``, ``workouts`` is.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``,
    ``period_too_long`` over 366 days, ``future_date`` for ``to``.
    """
    check_past_period(first, last)
    scores = has_feature(features, account, "readiness")
    workouts = has_feature(features, account, "training.sessions")
    try:
        with get_repository() as repo:
            days, regularity = load_calendar(repo, account.user_id, first, last)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return CalendarResponse(
        regularity=Regularity(
            measured_days=regularity.measured_days,
            counted_days=regularity.counted_days,
            measured_pct=regularity.measured_pct,
        ),
        days=[
            CalendarDay(
                date=day.day,
                measurements=day.measurements,
                score=finite(day.score) if scores else None,
                zone=day.zone if scores else None,
                workouts=[_workout(row) for row in day.workouts] if workouts else None,
            )
            for day in days
        ],
    )
