"""Sports profile endpoint: ``PUT /v1/me/profile``.

The profile is read with the rest of the user by ``GET /v1/me``. The rules are
in ``app/services/profile.py``; this router maps their errors to HTTP.
"""

from dataclasses import asdict
from datetime import date
from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import get_db, require_agreements
from app.schemas.profile import ProfileRequest, UserProfileResponse
from app.services.accounts import Account
from app.services.db import get_repository, user_lock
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
    account: Annotated[Account, Depends(require_agreements)],
    conn: Annotated[object, Depends(get_db)],
    *,
    recalculate: bool = False,
) -> UserProfileResponse:
    """Create or replace the sports profile (approved accounts).

    Needs the three required agreements: 403 ``consent_required`` otherwise.
    Every field is required, ``null`` is accepted for physical data.

    The load method, the main measurement, the heart rates and the sex change
    the training loads: all are computed again with the profile, or nothing is
    written. If an existing load would change or be cleared, the answer is 409
    ``recalculation_required`` with the number of ``workouts`` concerned
    (``total``, ``changed``, ``cleared``). Send the request again with
    ``recalculate=true`` once the user has confirmed.
    """
    try:
        # An error leaves the block: profile and loads are rolled back together
        with user_lock(conn, account.user_id), get_repository() as repo:
            profile = save_profile(
                repo,
                account.user_id,
                ProfileValues(**body.model_dump()),
                recalculate=recalculate,
            )
    except RecalculationRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "recalculation_required",
                "message": str(exc),
                "workouts": asdict(exc.effect),
            },
        ) from exc
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return profile_response(profile)
