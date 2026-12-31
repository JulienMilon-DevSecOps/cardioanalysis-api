"""Fitness (« Forme ») page: personal norm, under ``/v1/me``.

Feature ``readiness``. The user comes from the token only; the rules are in
``app/services/fitness.py``.
"""

from datetime import UTC, datetime
from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import require_feature
from app.schemas.fitness import BaselineResponse
from app.services.accounts import Account
from app.services.db import get_repository
from app.services.fitness import (
    BASELINE_DAYS,
    MIN_BASELINE_MEASURES,
    personal_norm,
)
from app.services.measurements import is_future

router = APIRouter(prefix="/me", tags=["fitness"])

_readiness = require_feature("readiness")


@router.get("/baseline")
def get_baseline(
    account: Annotated[Account, Depends(_readiness)],
    day: Annotated[Date | None, Query(alias="date", ge=Date(2000, 1, 1))] = None,
) -> BaselineResponse:
    """Return the personal norm: what the score of ``date`` is compared with.

    It covers the 28 days before ``date``, this day excluded, for the primary
    protocol, without the poor-quality measurements; ``ready`` from 6 of them
    on. The site sends the user's own day; without it, today in UTC. Without
    any measurement: 200 with ``ready: false`` and ``null`` values.

    Refusals: 422 ``future_date``.
    """
    day = day or datetime.now(UTC).date()
    if is_future(day):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "future_date", "message": "The date is in the future"},
        )
    try:
        with get_repository() as repo:
            norm = personal_norm(repo, account.user_id, day)
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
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
