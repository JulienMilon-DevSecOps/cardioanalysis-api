"""Waiting-list endpoints: leave one's address, and tell the list at the reopening.

* ``POST /v1/public/waitlist`` (no token, rate limited): only while
  registration is closed or full; same answer for a new or a known address.
* ``/v1/admin/waitlist`` (approved administrators): count and export,
  deletion of one address on request, and ``notify`` once registration is
  open again.

The rules (retention, claims, deletion after sending) are in
``app/services/waitlist.py``.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, status

from app.config import WAITLIST_RETENTION_DAYS
from app.dependencies import (
    get_mailer,
    get_registration,
    get_waitlist,
    get_waitlist_opener,
    require_admin,
)
from app.routers.registration import public_rate_limit
from app.schemas.waitlist import (
    AdminWaitlist,
    WaitlistAccepted,
    WaitlistEntryOut,
    WaitlistNotified,
    WaitlistRequest,
)
from app.services.accounts import Account
from app.services.mailer import Mailer, MailerUnavailableError
from app.services.registration import RefusalReason, RegistrationRepository, refusal
from app.services.waitlist import WaitlistRepository, normalize_email, send_reopening

public_router = APIRouter(
    prefix="/public", tags=["public"], dependencies=[Depends(public_rate_limit)]
)
admin_router = APIRouter(prefix="/admin/waitlist", tags=["admin"])

Waitlist = Annotated[WaitlistRepository, Depends(get_waitlist)]
Registration = Annotated[RegistrationRepository, Depends(get_registration)]
Admin = Annotated[Account, Depends(require_admin)]

_CLOSED_MESSAGES = {
    RefusalReason.CLOSED: "Registration to the beta is closed",
    RefusalReason.FULL: "The beta is full",
}


def _refusal_now(registration: RegistrationRepository) -> RefusalReason | None:
    settings = registration.get()
    # The places are only counted when they matter
    occupied = registration.occupied() if settings.max_accounts is not None else 0
    return refusal(settings, occupied, datetime.now(UTC))


@public_router.post("/waitlist", status_code=status.HTTP_202_ACCEPTED)
def join_waitlist(
    body: WaitlistRequest, waitlist: Waitlist, registration: Registration
) -> WaitlistAccepted:
    """Leave one's address, to receive one e-mail when registration opens again.

    The answer is the same whether the address is new or already listed;
    asking again renews the consent. The address is deleted once the e-mail
    has left, or after ``WAITLIST_RETENTION_DAYS`` without a reopening.

    Raises:
        HTTPException: 409 ``registration_open`` (the site shows the
            registration instead), 422 if ``consent`` is not ``true`` or the
            address is not valid.

    """
    if _refusal_now(registration) is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "registration_open",
                "message": "Registration is open: join the beta directly",
            },
        )
    waitlist.add(body.email)
    return WaitlistAccepted()


@admin_router.get("")
def read_waitlist(
    admin: Admin,  # noqa: ARG001 — access check only
    waitlist: Waitlist,
) -> AdminWaitlist:
    """Return the number of addresses and the addresses, oldest first."""
    entries = waitlist.entries()
    return AdminWaitlist(
        count=len(entries),
        retention_days=WAITLIST_RETENTION_DAYS,
        entries=[
            WaitlistEntryOut(
                email=e.email, consent_at=e.consent_at, notified_at=e.notified_at
            )
            for e in entries
        ],
    )


@admin_router.delete("/{email}", status_code=status.HTTP_204_NO_CONTENT)
def delete_waitlist_entry(
    email: Annotated[str, Path(max_length=320)], admin: Admin, waitlist: Waitlist
) -> None:
    """Delete one address (e.g. asked by e-mail); journaled without the address.

    Raises:
        HTTPException: 404 ``not_found`` if the address is not listed.

    """
    try:
        normalized = normalize_email(email)
    except ValueError:
        normalized = None
    if normalized is None or not waitlist.delete(normalized, actor_id=admin.user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Address not in the waiting list"},
        )


@admin_router.post("/notify", status_code=status.HTTP_202_ACCEPTED)
def notify_waitlist(
    admin: Admin,
    waitlist: Waitlist,
    registration: Registration,
    mailer: Annotated[Mailer, Depends(get_mailer)],
    open_waitlist: Annotated[
        Callable[[], AbstractContextManager[WaitlistRepository]],
        Depends(get_waitlist_opener),
    ],
    background: BackgroundTasks,
) -> WaitlistNotified:
    """Tell every address that registration is open, then delete it.

    The e-mails leave after the response; each address is deleted once its
    e-mail has left, kept for the next notify if it failed. Journaled as
    ``waitlist.notify`` (number of addresses). Calling it again while the
    e-mails leave sends nothing twice.

    Raises:
        HTTPException: 409 ``registration_closed`` / ``registration_full``
            (one would announce a reopening that is not), 503
            ``mailer_unavailable`` if e-mails cannot be sent.

    """
    reason = _refusal_now(registration)
    if reason is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": f"registration_{reason}",
                "message": _CLOSED_MESSAGES[reason],
            },
        )
    try:
        mailer.ensure_configured()
    except MailerUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "mailer_unavailable", "message": "E-mails cannot be sent"},
        ) from None
    emails = waitlist.claim(actor_id=admin.user_id)
    if emails:
        background.add_task(
            send_reopening, emails, mailer=mailer, open_waitlist=open_waitlist
        )
    return WaitlistNotified(queued=len(emails))
