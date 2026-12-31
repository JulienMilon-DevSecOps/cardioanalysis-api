"""Fitness (« Forme ») page: personal norm, under ``/v1/me``.

Feature ``readiness``. The user comes from the token only; the rules are in
``app/services/fitness.py``.
"""

from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import require_feature
from app.schemas.fitness import BaselineResponse
from app.services.accounts import Account
from app.services.db import get_repository
from app.services.fitness import personal_norm

router = APIRouter(prefix="/me", tags=["fitness"])

_readiness = require_feature("readiness")


@router.get("/baseline")
def get_baseline(account: Annotated[Account, Depends(_readiness)]) -> BaselineResponse:
    """Return the personal norm: the last measurements of the primary protocol.

    The window counts measurements, not days (7 by default, cardiolab's),
    without the poor-quality ones. Without any measurement: 200 with
    ``ready: false`` and ``null`` values.
    """
    try:
        with get_repository() as repo:
            norm = personal_norm(repo, account.user_id)
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return BaselineResponse(
        protocol=norm.protocol,
        mean_rmssd=norm.mean_rmssd,
        std_rmssd=norm.std_rmssd,
        mean_ln_rmssd=norm.mean_ln_rmssd,
        mean_hr=norm.mean_hr,
        window=norm.window,
        measurement_count=norm.measurement_count,
        first_date=norm.first_date,
        last_date=norm.last_date,
        ready=norm.ready,
    )
