"""Current user endpoints: identity, account and HRV profile."""

from typing import Annotated

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.dependency import get_current_user
from app.auth.schemas import CurrentUser
from app.dependencies import (
    get_account,
    get_accounts,
    get_auth_admin,
    get_health_eraser,
    require_status,
    valid_user_id,
)
from app.routers.erasure import erase
from app.routers.profile import profile_response
from app.schemas.auth import (
    AccountResponse,
    MeResponse,
    UpdateMeRequest,
)
from app.schemas.profile import UserProfileResponse
from app.services.account_deletion import AuthAdmin
from app.services.accounts import Account, AccountRepository, AccountStatus
from app.services.db import get_repository
from app.services.profile import load_profile

router = APIRouter(tags=["auth"])

# Statuses whose /me shows the HRV profile; rejected and suspended see their
# status only
_PROFILE_STATUSES = {AccountStatus.PENDING, AccountStatus.APPROVED}

ApprovedAccount = Annotated[Account, Depends(require_status(AccountStatus.APPROVED))]


def _load_profile(user_id: str) -> UserProfileResponse | None:
    """Read the HRV profile through cardiolab; ``None`` if the user has none."""
    try:
        with get_repository() as repo:
            profile = load_profile(repo, user_id)
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return profile_response(profile) if profile else None


def _me_response(user: CurrentUser, account: Account) -> MeResponse:
    profile = _load_profile(user.id) if account.status in _PROFILE_STATUSES else None
    return MeResponse(
        id=user.id,
        email=user.email,
        account=AccountResponse(
            status=account.status,
            role=account.role,
            display_name=account.display_name,
            onboarding_completed=account.onboarding_completed,
        ),
        profile=profile,
    )


@router.get("/me")
def read_current_user(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    account: Annotated[Account, Depends(get_account)],
) -> MeResponse:
    """Return the authenticated user, their account and HRV profile.

    Available whatever the account status, so that the front can show the
    right page (waiting for approval, rejected, suspended). A missing profile
    is not an error: ``profile`` is ``null``.
    """
    return _me_response(user, account)


@router.patch("/me")
def update_current_user(
    body: UpdateMeRequest,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    account: ApprovedAccount,
    accounts: Annotated[AccountRepository, Depends(get_accounts)],
) -> MeResponse:
    """Change the display name (approved accounts).

    Email and password are changed through Keycloak, not here.
    """
    updated = accounts.update_display_name(account.user_id, body.display_name)
    return _me_response(user, updated or account)


@router.post("/me/onboarding/complete", status_code=status.HTTP_204_NO_CONTENT)
def complete_onboarding(
    account: ApprovedAccount,
    accounts: Annotated[AccountRepository, Depends(get_accounts)],
) -> None:
    """Record that the welcome screens were seen, for every device of the user."""
    accounts.complete_onboarding(account.user_id)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_current_user(
    user_id: Annotated[str, Depends(valid_user_id)],
    accounts: Annotated[AccountRepository, Depends(get_accounts)],
    auth_admin: Annotated[AuthAdmin, Depends(get_auth_admin)],
    erase_health_data: Annotated[object, Depends(get_health_eraser)],
) -> None:
    """Delete the account, all its data and the login (right to erasure).

    Allowed whatever the status, and even without an account row (a retry
    after a failed Keycloak step, or a Keycloak user without account): a valid
    token is enough. Calling it again is safe.
    """
    erase(
        user_id,
        actor_id=user_id,
        accounts=accounts,
        auth_admin=auth_admin,
        erase_health_data=erase_health_data,
    )
