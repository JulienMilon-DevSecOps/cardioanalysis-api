"""Training load (``/v1/training-load``): curves, state of the day, weeks.

Feature ``training.sessions``. The user comes from the token only; the values
are computed by cardiolab, see ``app/services/training_load.py``.
"""

from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, Query

from app.dependencies import require_feature
from app.routers.measurement_views import finite
from app.routers.periods import UserDay, check_past_period, unavailable, user_day
from app.schemas.training_load import (
    FormZoneBound,
    LoadDay,
    LoadHistory,
    LoadSummary,
    LoadWeek,
    Totals,
    WeeklyLoads,
)
from app.services.accounts import Account
from app.services.db import get_repository
from app.services.training_load import (
    MIN_HISTORY_DAYS,
    ZONES,
    DayLoad,
    LoadTotals,
    daily_loads,
    load_state,
    weekly_loads,
)

router = APIRouter(prefix="/training-load", tags=["training load"])

_Athlete = Annotated[Account, Depends(require_feature("training.sessions"))]
_From = Annotated[Date, Query(alias="from", ge=Date(2000, 1, 1))]
_To = Annotated[Date, Query(alias="to")]

_ZONES = [FormZoneBound(code=code, min=low) for code, low in ZONES]


def _day(found: DayLoad) -> LoadDay:
    return LoadDay(
        date=found.day,
        load=found.load,
        atl=found.atl,
        ctl=found.ctl,
        tsb=found.tsb,
        form_pct=finite(found.form_pct),
        zone=found.zone,
    )


def _totals(totals: LoadTotals) -> Totals:
    return Totals(**totals.to_dict())


@router.get("")
def get_training_load(account: _Athlete, first: _From, last: _To) -> LoadHistory:
    """Return the load, fatigue, fitness and freshness of each day.

    From ``from`` to ``to``, both included: one point per day, rest days
    included, none before the first workout. Pending workouts count as 0.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``,
    ``period_too_long`` over 366 days, ``future_date`` for ``to``.
    """
    check_past_period(first, last)
    try:
        with get_repository() as repo:
            method, found = daily_loads(repo, account.user_id, first, last)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return LoadHistory(
        load_method=method, zones=_ZONES, items=[_day(item) for item in found]
    )


@router.get("/summary")
def get_training_load_summary(account: _Athlete, day: UserDay = None) -> LoadSummary:
    """Return the state of ``date`` and the totals of the last 7 days.

    The site sends the user's own day; without it, today in UTC. Without any
    workout up to that day: 200 with ``state: null`` and totals of 0.

    Refusals: 422 ``future_date``.
    """
    day = user_day(day)
    try:
        with get_repository() as repo:
            found = load_state(repo, account.user_id, day)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return LoadSummary(
        date=day,
        load_method=found.method,
        state=found.state and _day(found.state),
        ctl_trend=found.ctl_trend,
        history_days=found.history_days,
        min_history_days=MIN_HISTORY_DAYS,
        last_7_days=_totals(found.last_7_days),
    )


@router.get("/weekly")
def get_weekly_load(account: _Athlete, first: _From, last: _To) -> WeeklyLoads:
    """Return the totals per week, overall and per sport.

    Weeks are whole, Monday to Sunday: those of ``from`` and ``to`` are
    complete, and a week without a workout is present, with totals of 0.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``,
    ``period_too_long`` over 366 days, ``future_date`` for ``to``.
    """
    check_past_period(first, last)
    try:
        with get_repository() as repo:
            method, weeks = weekly_loads(repo, account.user_id, first, last)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return WeeklyLoads(
        load_method=method,
        items=[
            LoadWeek(
                week_start=week.week_start,
                week_end=week.week_end,
                total=_totals(week.total),
                by_sport={
                    sport: _totals(totals) for sport, totals in week.by_sport.items()
                },
            )
            for week in weeks
        ],
    )
