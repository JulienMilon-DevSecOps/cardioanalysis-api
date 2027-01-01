"""FastAPI dependencies that combine authentication and the database.

``app/auth/`` only verifies the JWT (no SQL); this module chains it with the
account read from the database. Order of the chain::

    get_current_user  → JWT → CurrentUser             (401)
    get_account       → + row of accounts, created at the first call if
                        registration is open and Keycloak agrees
                        (403 registration_closed / registration_full,
                         403 account_missing / email_not_verified,
                         503 auth_admin_unavailable)
    require_status()  → + allowed statuses            (403 account_<status>)
    require_admin     → + approved and role admin     (403 account_<status>, admin_only)
    require_agreements → + approved and required agreements given
                                                      (403 account_<status>,
                                                       consent_required)
    require_feature() → + approved and feature on      (403 account_<status>,
                                                         feature_disabled)

Administration routes and the account / GDPR routes (/v1/me, consents, beta
survey, account deletion) never use require_feature: switching features off can never lock an
administrator or a user out of them (checked by tests/test_features.py).

One database connection per request (``get_db``), shared by the repositories.

Errors are returned as ``{"detail": {"code": "...", "message": "..."}}`` so
that the front can branch on ``detail.code``.
"""

import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Annotated

import psycopg2
from fastapi import BackgroundTasks, Depends, HTTPException, status

from app.auth.dependency import get_current_user
from app.auth.schemas import CurrentUser
from app.services import notifications
from app.services.accounts import (
    Account,
    AccountRepository,
    AccountRole,
    AccountStatus,
)
from app.services.audit import AuditRepository
from app.services.beta_survey import BetaSurveyRepository
from app.services.consents import ConsentRepository, missing_agreement
from app.services.db import erase_health_data, get_connection
from app.services.features import FeatureRepository, is_enabled
from app.services.first_login import (
    IdentityRefusedError,
    RegistrationRefusedError,
    account_on_first_login,
)
from app.services.keycloak_admin import (
    AuthAdmin,
    AuthAdminError,
    AuthAdminUnavailableError,
    shared_keycloak_admin,
)
from app.services.mailer import Mailer, shared_mailer
from app.services.registration import RegistrationRepository
from app.services.settings import SettingsRepository
from app.services.waitlist import WaitlistRepository

logger = logging.getLogger(__name__)

_STATUS_MESSAGES = {
    AccountStatus.PENDING: "Your account is waiting for approval",
    AccountStatus.REJECTED: "Your account request was not accepted",
    AccountStatus.SUSPENDED: "Your account is suspended",
    AccountStatus.APPROVED: "Your account is approved",
}


def forbidden(code: str, message: str) -> HTTPException:
    """Build a 403 whose ``detail.code`` tells the front what to display."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": code, "message": message},
    )


def get_db() -> Iterator:
    """Provide a database connection, closed after the request.

    Raises:
        HTTPException: 503 if the database cannot be reached.

    """
    try:
        conn = get_connection()
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    try:
        yield conn
    finally:
        conn.close()


def get_accounts(conn: Annotated[object, Depends(get_db)]) -> AccountRepository:
    """Provide an ``AccountRepository`` on the request's connection."""
    return AccountRepository(conn)


def get_audit_log(conn: Annotated[object, Depends(get_db)]) -> AuditRepository:
    """Provide an ``AuditRepository`` on the request's connection."""
    return AuditRepository(conn)


def get_beta_surveys(
    conn: Annotated[object, Depends(get_db)],
) -> BetaSurveyRepository:
    """Provide a ``BetaSurveyRepository`` on the request's connection."""
    return BetaSurveyRepository(conn)


def get_consents(conn: Annotated[object, Depends(get_db)]) -> ConsentRepository:
    """Provide a ``ConsentRepository`` on the request's connection."""
    return ConsentRepository(conn)


def get_features(conn: Annotated[object, Depends(get_db)]) -> FeatureRepository:
    """Provide a ``FeatureRepository`` on the request's connection."""
    return FeatureRepository(conn)


def get_settings(conn: Annotated[object, Depends(get_db)]) -> SettingsRepository:
    """Provide a ``SettingsRepository`` on the request's connection."""
    return SettingsRepository(conn)


def get_registration(
    conn: Annotated[object, Depends(get_db)],
) -> RegistrationRepository:
    """Provide a ``RegistrationRepository`` on the request's connection."""
    return RegistrationRepository(conn)


def get_waitlist(conn: Annotated[object, Depends(get_db)]) -> WaitlistRepository:
    """Provide a ``WaitlistRepository`` on the request's connection."""
    return WaitlistRepository(conn)


@contextmanager
def _open_waitlist() -> Iterator[WaitlistRepository]:
    conn = get_connection()
    try:
        yield WaitlistRepository(conn)
    finally:
        conn.close()


def get_waitlist_opener() -> Callable[[], AbstractContextManager[WaitlistRepository]]:
    """Provide a way to open the list on a new connection, after the response.

    The request's connection is closed before background tasks run.
    """
    return _open_waitlist


def get_auth_admin() -> AuthAdmin:
    """Provide the Keycloak admin client (one per process: shared token cache)."""
    return shared_keycloak_admin()


def get_mailer() -> Mailer:
    """Provide the SMTP mailer (one per process; sends nothing if not configured)."""
    return shared_mailer()


def get_health_eraser() -> Callable[[str], dict[str, int]]:
    """Provide the function erasing a user's cardiolab data."""
    return erase_health_data


def valid_user_id(user: Annotated[CurrentUser, Depends(get_current_user)]) -> str:
    """Return the token subject if it is a user id (UUID), whatever the account.

    Raises:
        HTTPException: 403 ``account_missing`` if the subject is not a UUID.

    """
    try:
        uuid.UUID(user.id)
    except ValueError:
        raise forbidden("account_missing", "No account exists for this user") from None
    return user.id


_REFUSAL_MESSAGES = {
    "account_missing": "No account exists for this user",
    "email_not_verified": "Verify your email address first",
    "registration_closed": "Registration to the beta is closed",
    "registration_full": "The beta is full",
}


def get_account(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    accounts: Annotated[AccountRepository, Depends(get_accounts)],
    auth_admin: Annotated[AuthAdmin, Depends(get_auth_admin)],
    registration: Annotated[RegistrationRepository, Depends(get_registration)],
    mailer: Annotated[Mailer, Depends(get_mailer)],
    background: BackgroundTasks,
) -> Account:
    """Return the account of the authenticated user, whatever its status.

    At the user's first call, the account is created if registration is open
    and not full, once Keycloak has confirmed that the user exists, is
    enabled and has verified its email (``app/services/first_login.py``).
    Later calls read neither the registration settings nor Keycloak. E-mails
    are sent after the response (rarely twice if two first calls race):
    manual approval tells the administrator (``MAIL_ADMIN_TO``) that a request
    waits; automatic approval tells the user that the account is open, and
    the administrator that it was opened. Also records the user's activity
    (``last_seen_at``, at most once a minute).

    Raises:
        HTTPException: 403 ``registration_closed`` / ``registration_full``
            (no account created; the Keycloak identity is kept), 403
            ``account_missing`` (subject not a user id, or user unknown or
            disabled in Keycloak: e.g. a token still valid after
            ``DELETE /v1/me``), 403 ``email_not_verified``, 503
            ``auth_admin_unavailable`` if Keycloak cannot be asked.

    """
    try:
        uuid.UUID(user.id)
    except ValueError:
        raise forbidden(
            "account_missing", _REFUSAL_MESSAGES["account_missing"]
        ) from None
    account = accounts.get(user.id)
    if account is None:
        try:
            account = account_on_first_login(
                user.id,
                accounts=accounts,
                auth_admin=auth_admin,
                registration=registration.get(),
            )
        except (RegistrationRefusedError, IdentityRefusedError) as exc:
            raise forbidden(exc.code, _REFUSAL_MESSAGES[exc.code]) from exc
        except (AuthAdminUnavailableError, AuthAdminError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "auth_admin_unavailable",
                    "message": "Account creation is not available right now",
                },
            ) from exc
        if account.status is AccountStatus.APPROVED:
            background.add_task(
                notifications.account_approved,
                account.user_id,
                account.display_name,
                mailer=mailer,
                auth_admin=auth_admin,
            )
            background.add_task(
                notifications.account_opened_automatically,
                account.display_name,
                mailer=mailer,
            )
        else:
            background.add_task(
                notifications.new_request, account.display_name, mailer=mailer
            )
    accounts.touch_last_seen(user.id)
    return account


def require_status(*allowed: AccountStatus) -> Callable[..., Account]:
    """Build a dependency that only lets accounts with an allowed status through.

    Usage: ``account: Annotated[Account, Depends(require_status(APPROVED))]``.

    The 403 code is ``account_<status>`` (e.g. ``account_pending``).
    """

    def dependency(account: Annotated[Account, Depends(get_account)]) -> Account:
        if account.status not in allowed:
            raise forbidden(
                f"account_{account.status}", _STATUS_MESSAGES[account.status]
            )
        return account

    return dependency


def require_admin(account: Annotated[Account, Depends(get_account)]) -> Account:
    """Let only approved administrators through.

    The role is read from ``accounts.role`` on every request, never from the
    JWT. A suspended administrator loses access at once.

    Raises:
        HTTPException: 403 ``account_<status>`` if the account is not approved,
            403 ``admin_only`` if it is not an administrator.

    """
    if account.status is not AccountStatus.APPROVED:
        raise forbidden(f"account_{account.status}", _STATUS_MESSAGES[account.status])
    if account.role is not AccountRole.ADMIN:
        raise forbidden("admin_only", "Reserved to administrators")
    return account


def has_feature(features: FeatureRepository, account: Account, key: str) -> bool:
    """Tell whether ``key`` is on for an account; an unknown key is off.

    For a route that answers without a part whose feature is off.
    """
    feature, override = features.access(key, account.user_id)
    if feature is None:
        logger.warning("Unknown feature key %r: route closed", key)
    return is_enabled(feature, account, override)


def check_feature(features: FeatureRepository, account: Account, key: str) -> None:
    """Refuse an account for which ``key`` is off; an unknown key is off.

    For a route whose feature depends on the request (the format of a file);
    otherwise use :func:`require_feature`.

    Raises:
        HTTPException: 403 ``feature_disabled``.

    """
    if not has_feature(features, account, key):
        raise forbidden("feature_disabled", "This feature is not available")


def require_feature(key: str) -> Callable[..., Account]:
    """Build a dependency that only lets approved accounts with ``key`` on through.

    Usage: ``account: Annotated[Account, Depends(require_feature("tests.vo2max"))]``.
    The state is read on every request: switching a feature off applies at
    once. An unknown key counts as off (and is logged: a typo in a route).
    Never use it on administration or GDPR routes.

    Raises:
        HTTPException: 403 ``account_<status>`` if the account is not
            approved, 403 ``feature_disabled`` if the feature is off for it.

    """
    approved = require_status(AccountStatus.APPROVED)

    def dependency(
        account: Annotated[Account, Depends(approved)],
        features: Annotated[FeatureRepository, Depends(get_features)],
    ) -> Account:
        check_feature(features, account, key)
        return account

    # Lets tests find which routes depend on a feature
    dependency.feature_key = key  # type: ignore[attr-defined]
    return dependency


def require_agreements(
    account: Annotated[Account, Depends(require_status(AccountStatus.APPROVED))],
    consents: Annotated[ConsentRepository, Depends(get_consents)],
) -> Account:
    """Let only approved accounts that gave every required agreement through.

    To use on every route that writes health data. An agreement to an older
    version of the document is enough.

    Raises:
        HTTPException: 403 ``account_<status>`` if the account is not
            approved, 403 ``consent_required`` if an agreement is missing or
            withdrawn; ``consent_type`` tells the front which one to ask for
            (the first one, in ``ConsentType`` order).

    """
    missing = missing_agreement(consents.history(account.user_id))
    if missing is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "consent_required",
                "message": "An agreement is needed first",
                "consent_type": str(missing),
            },
        )
    return account
