"""Fitness (« Forme ») page: personal norm, readiness scores and stability.

Features ``readiness`` and ``readiness.stability``. The user comes from the token only; the rules are in
``app/services/fitness.py``.
"""

from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, Query

from app.dependencies import require_feature
from app.routers.measurement_views import finite, quality
from app.routers.periods import UserDay, check_period, unavailable, user_day
from app.schemas.fitness import (
    BaselineResponse,
    ReadinessHistory,
    ReadinessHistoryPoint,
    ReadinessParts,
    ReadinessPoint,
    ReadinessToday,
    ReadinessZoneBound,
    StabilityPoint,
    StabilityResponse,
    UsualBand,
)
from app.services.accounts import Account
from app.services.db import get_repository
from app.services.fitness import (
    BASELINE_DAYS,
    MIN_BASELINE_MEASURES,
    MIN_MEASURES,
    READINESS_WEIGHTS,
    ZONES,
    DayReadiness,
    personal_norm,
    readiness_history,
    readiness_of_day,
    stability,
)

router = APIRouter(tags=["fitness"])

_readiness = require_feature("readiness")
_stability = require_feature("readiness.stability")

_WEIGHTS = ReadinessParts(**READINESS_WEIGHTS)
_ZONES = [ReadinessZoneBound(code=code, min=low) for code, low in ZONES]


def _point(found: DayReadiness) -> dict:
    """Return the fields common to the day and to the history."""
    return {
        "date": found.day,
        "score": finite(found.score),
        "zone": found.zone,
        "quality": quality(found.quality),
        "personal": found.personal,
    }


def _parts(found: DayReadiness) -> ReadinessParts | None:
    parts = found.components
    return parts and ReadinessParts(
        ln_rmssd=parts.ln_rmssd,
        resting_hr=parts.resting_hr,
        trend=parts.trend,
        dfa_alpha1=parts.dfa_alpha1,
    )


@router.get("/me/baseline")
def get_baseline(
    account: Annotated[Account, Depends(_readiness)],
    day: UserDay = None,
) -> BaselineResponse:
    """Return the personal norm: what the score of ``date`` is compared with.

    It covers the 28 days before ``date``, this day excluded, for the primary
    protocol, without the poor-quality measurements; ``ready`` from 6 of them
    on. The site sends the user's own day; without it, today in UTC. Without
    any measurement: 200 with ``ready: false`` and ``null`` values.

    Refusals: 422 ``future_date``.
    """
    day = user_day(day)
    try:
        with get_repository() as repo:
            norm = personal_norm(repo, account.user_id, day)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return BaselineResponse(
        date=norm.day,
        protocol=norm.protocol,
        mean_rmssd=norm.mean_rmssd,
        std_rmssd=norm.std_rmssd,
        mean_ln_rmssd=norm.mean_ln_rmssd,
        mean_hr=norm.mean_hr,
        window_days=BASELINE_DAYS,
        min_measurements=MIN_BASELINE_MEASURES,
        measurement_count=norm.measurement_count,
        first_date=norm.first_date,
        last_date=norm.last_date,
        ready=norm.ready,
    )


@router.get("/readiness/today")
def get_readiness_today(
    account: Annotated[Account, Depends(_readiness)],
    day: UserDay = None,
) -> ReadinessToday:
    """Return the readiness score of ``date``, its zone and its components.

    The score is the stored one, for the primary protocol. The site sends the
    user's own day; without it, today in UTC. Without a measurement that day:
    200 with ``score: null``, and ``last`` holds the most recent one before.

    Refusals: 422 ``future_date``.
    """
    day = user_day(day)
    try:
        with get_repository() as repo:
            protocol, found, last = readiness_of_day(repo, account.user_id, day)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return ReadinessToday(
        **_point(found),
        protocol=protocol,
        components=_parts(found),
        weights=_WEIGHTS,
        last=last and ReadinessPoint(**_point(last)),
    )


@router.get("/readiness")
def get_readiness_history(
    account: Annotated[Account, Depends(_readiness)],
    first: Annotated[Date, Query(alias="from")],
    last: Annotated[Date, Query(alias="to")],
    components: bool = False,
) -> ReadinessHistory:
    """Return the stored readiness scores from ``from`` to ``to``, both included.

    One point per measured day of the primary protocol, oldest first; days
    without a measurement are absent. ``components=true`` adds the four
    components of each score.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``,
    ``period_too_long`` over 366 days.
    """
    check_period(first, last)
    try:
        with get_repository() as repo:
            protocol, found = readiness_history(
                repo, account.user_id, first, last, components=components
            )
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return ReadinessHistory(
        protocol=protocol,
        zones=_ZONES,
        weights=_WEIGHTS,
        items=[
            ReadinessHistoryPoint(**_point(item), components=_parts(item))
            for item in found
        ],
    )


@router.get("/monitoring")
def get_monitoring(
    account: Annotated[Account, Depends(_stability)],
    first: Annotated[Date, Query(alias="from")],
    last: Annotated[Date, Query(alias="to")],
) -> StabilityResponse:
    """Return the stability of lnRMSSD from ``from`` to ``to``, both included.

    One point per measured day of the primary protocol, oldest first: mean and
    variation over 7 days, usual range, and state. ``state`` is ``null`` while
    measurements are missing: ``min_count_7d`` over the last 7 days,
    ``min_band_count`` over the 28 days before them.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``,
    ``period_too_long`` over 366 days.
    """
    check_period(first, last)
    try:
        with get_repository() as repo:
            protocol, found = stability(repo, account.user_id, first, last)
    except psycopg2.OperationalError as exc:
        raise unavailable() from exc
    return StabilityResponse(
        protocol=protocol,
        min_count_7d=MIN_MEASURES,
        min_band_count=MIN_BASELINE_MEASURES,
        items=[
            StabilityPoint(
                date=point.date,
                ln_rmssd=point.ln_rmssd,
                mean_7d=finite(point.mean_7d),
                cv_7d=finite(point.cv_7d),
                count_7d=point.n_7d,
                band=point.band
                and UsualBand(
                    low=point.band.low, mean=point.band.mean, high=point.band.high
                ),
                cv_threshold=finite(point.cv_threshold),
                state=point.state,
            )
            for point in found
        ],
    )
