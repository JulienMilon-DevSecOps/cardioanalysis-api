"""Registration endpoints: what the site shows, and the administrator's settings.

* ``GET /v1/public/registration`` (no token, rate limited): open or not, why,
  and until when. The site shows the registration form, the waiting list
  (closed) or « La bêta est complète » (full).
* ``/v1/admin/settings/registration`` (approved administrators): the whole
  setting, the places taken, and the effective state; every change journaled
  (``registration.update``).

The rule is in ``app/services/registration.py``. The same rule refuses the
account at the user's first call (``app/dependencies.py``), whatever Keycloak
let through.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.config import PUBLIC_RATE_LIMIT_PER_MINUTE
from app.dependencies import get_registration, require_admin
from app.schemas.registration import (
    AdminRegistration,
    PublicRegistration,
    RegistrationSettingsRequest,
)
from app.services.accounts import Account
from app.services.rate_limit import RateLimiter
from app.services.registration import (
    ApprovalMode,
    RegistrationRepository,
    RegistrationSettings,
    StoredRegistration,
    refusal,
)

public_limiter = RateLimiter(PUBLIC_RATE_LIMIT_PER_MINUTE, 60.0)


def public_rate_limit(request: Request) -> None:
    """Allow ``PUBLIC_RATE_LIMIT_PER_MINUTE`` calls per minute and per address.

    Raises:
        HTTPException: 429 ``rate_limited``, with ``Retry-After`` in seconds.

    """
    address = request.client.host if request.client else "unknown"
    wait = public_limiter.hit(address)
    if wait is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "rate_limited", "message": "Too many requests"},
            headers={"Retry-After": str(wait)},
        )


public_router = APIRouter(
    prefix="/public", tags=["public"], dependencies=[Depends(public_rate_limit)]
)
admin_router = APIRouter(prefix="/admin/settings/registration", tags=["admin"])

Registration = Annotated[RegistrationRepository, Depends(get_registration)]
Admin = Annotated[Account, Depends(require_admin)]


def _effective(settings: RegistrationSettings, occupied: int) -> PublicRegistration:
    reason = refusal(settings, occupied, datetime.now(UTC))
    if reason is not None:
        return PublicRegistration(open=False, reason=str(reason))
    return PublicRegistration(open=True, closes_at=settings.closes_at)


def _admin_view(stored: StoredRegistration, occupied: int) -> AdminRegistration:
    settings = stored.settings
    return AdminRegistration(
        open=settings.open,
        closes_at=settings.closes_at,
        max_accounts=settings.max_accounts,
        approval_mode=str(settings.approval_mode),
        occupied=occupied,
        effective=_effective(settings, occupied),
        updated_at=stored.updated_at,
        updated_by=stored.updated_by,
    )


@public_router.get("/registration")
def read_public_registration(registration: Registration) -> PublicRegistration:
    """Tell whether one can join the beta now, and if not, why.

    ``reason``: ``closed`` (switch off or closing date past) or ``full``
    (cap reached). The number of places is not given.
    """
    settings = registration.get()
    # The places are only counted when they matter
    occupied = registration.occupied() if settings.max_accounts is not None else 0
    return _effective(settings, occupied)


@admin_router.get("")
def read_registration_settings(
    admin: Admin,  # noqa: ARG001 — access check only
    registration: Registration,
) -> AdminRegistration:
    """Return the setting, the places taken (« 48 / 100 ») and the effective state."""
    return _admin_view(registration.stored(), registration.occupied())


@admin_router.put("")
def update_registration_settings(
    body: RegistrationSettingsRequest, admin: Admin, registration: Registration
) -> AdminRegistration:
    """Replace the whole setting; applies from the next first call.

    Journaled as ``registration.update`` (previous and new value); the same
    value again changes nothing. Keycloak's own registration switch is not
    changed by the API: it is opened and closed by hand, alongside.
    """
    stored = registration.update(
        RegistrationSettings(
            open=body.open,
            closes_at=body.closes_at,
            max_accounts=body.max_accounts,
            approval_mode=ApprovalMode(body.approval_mode),
        ),
        actor_id=admin.user_id,
    )
    return _admin_view(stored, registration.occupied())
