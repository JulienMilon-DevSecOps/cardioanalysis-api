"""Creation of the application account at a user's first authenticated call.

A valid token is not enough: Keycloak is asked, once, whether the user still
exists, is enabled and has verified its email. This is what prevents a token
still valid after ``DELETE /v1/me`` (up to its 5 minutes of life) from
creating the account again.

Registration periods (``app/services/registration.py``) are the barrier that
cannot be bypassed: while registration is closed or full, no account is
created, even for an identity created in Keycloak meanwhile (its switch is
handled by hand). The identity is kept: the user's next call after a
reopening creates the account. With automatic approval, the account is
approved at once.

The display name starts as the user's first name (Keycloak ``firstName``,
required by the realm's user profile); the user changes it with
``PATCH /v1/me``. The email is never copied into the account.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from app.services.accounts import (
    Account,
    AccountRepository,
    AccountStatus,
    RegistrationFullError,
)
from app.services.keycloak_admin import AuthAdmin
from app.services.registration import (
    ApprovalMode,
    RefusalReason,
    RegistrationSettings,
    is_open_now,
)

logger = logging.getLogger(__name__)

DEFAULT_DISPLAY_NAME = "Utilisateur"
_DISPLAY_NAME_MAX = 50


class IdentityRefusedError(Exception):
    """The identity provider does not allow creating this account.

    ``code`` is the API error code: ``account_missing`` (unknown or disabled
    user) or ``email_not_verified``.
    """

    def __init__(self, code: str) -> None:
        """Keep the API error code."""
        super().__init__(code)
        self.code = code


class RegistrationRefusedError(Exception):
    """Registration is closed or full: no account was created.

    ``code`` is the API error code: ``registration_closed`` or
    ``registration_full``.
    """

    def __init__(self, reason: RefusalReason) -> None:
        """Keep the reason and its API error code."""
        super().__init__(reason)
        self.reason = reason
        self.code = f"registration_{reason}"


def initial_display_name(first_name: str | None) -> str:
    """Return the first name, whitespace normalized and cut to 50 characters."""
    name = " ".join((first_name or "").split())[:_DISPLAY_NAME_MAX].strip()
    return name or DEFAULT_DISPLAY_NAME


def account_on_first_login(
    user_id: str,
    *,
    accounts: AccountRepository,
    auth_admin: AuthAdmin,
    registration: RegistrationSettings,
    now: datetime | None = None,
) -> Account:
    """Create (or return, after a race) the account of ``user_id``.

    In order: registration must be open (checked before asking Keycloak),
    the user must exist in Keycloak, be enabled and have verified its email,
    then the cap is checked with the creation, in one transaction. The account
    is ``pending``, or ``approved`` with automatic approval.

    Raises:
        RegistrationRefusedError: registration closed or full; nothing created.
        IdentityRefusedError: unknown, disabled or unverified user; nothing created.
        AuthAdminUnavailableError: the admin API is not configured.
        AuthAdminError: Keycloak could not be asked.

    """
    if not is_open_now(registration, now or datetime.now(UTC)):
        logger.info("Account not created: registration closed")
        raise RegistrationRefusedError(RefusalReason.CLOSED)
    identity = auth_admin.get_user(user_id)
    if identity is None or not identity.enabled:
        raise IdentityRefusedError("account_missing")
    if not identity.email_verified:
        raise IdentityRefusedError("email_not_verified")
    status = (
        AccountStatus.APPROVED
        if registration.approval_mode is ApprovalMode.AUTO
        else AccountStatus.PENDING
    )
    try:
        return accounts.create_on_first_login(
            user_id,
            initial_display_name(identity.first_name),
            status=status,
            max_accounts=registration.max_accounts,
        )
    except RegistrationFullError as exc:
        logger.info("Account not created: registration full")
        raise RegistrationRefusedError(RefusalReason.FULL) from exc
