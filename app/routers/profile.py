"""Sports profile endpoint: ``PUT /v1/me/profile``.

The profile is read with the rest of the user by ``GET /v1/me``. The rules are
in ``app/services/profile.py``; this router maps their errors to HTTP.
"""

from datetime import date
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import require_consent
from app.schemas.profile import ProfileRequest, UserProfileResponse
from app.services.accounts import Account
from app.services.consents import ConsentType
from app.services.db import get_repository
from app.services.profile import (
    Profile,
    ProfileValues,
    RecalculationRequiredError,
    save_profile,
)

router = APIRouter(prefix="/me/profile", tags=["profile"])


def profile_response(profile: Profile) -> UserProfileResponse:
    """Build the response shared by this route and ``GET /v1/me``."""
    used, source = profile.hr_max_used(date.today())
    return UserProfileResponse(
        **vars(profile.values), hr_max_used=used, hr_max_source=source
    )


@router.put("")
def replace_profile(
    body: ProfileRequest,
    account: Annotated[Account, Depends(require_consent(ConsentType.HEALTH_DATA))],
) -> UserProfileResponse:
    """Create or replace the sports profile (approved accounts).

    Needs the ``health_data`` agreement: 403 ``consent_required`` otherwise.
    Every field is required, ``null`` is accepted for physical data.

    The main measurement and the load method can change while the user has no
    training session; then the answer is 409 ``recalculation_required`` and
    nothing is written.
    """
    try:
        with get_repository() as repo:
            profile = save_profile(
                repo, account.user_id, ProfileValues(**body.model_dump())
            )
    except RecalculationRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "recalculation_required",
                "message": (
                    "The main measurement and the load method cannot change "
                    "once training sessions are recorded"
                ),
            },
        ) from exc
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return profile_response(profile)
