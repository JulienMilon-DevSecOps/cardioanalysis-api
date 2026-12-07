"""Erasure of an account and all its data (GDPR art. 17).

Order of the steps, each one doing nothing when its data is already gone::

    1. cardiolab data      (erase_health_data, one transaction)
    2. row of accounts     (+ account.delete entry in the journal, same transaction)
    3. Supabase Auth user  (GoTrue admin API, service_role key)

If step 3 fails, steps 1 and 2 are kept: the user still has a valid token and
calling the route again finishes the erasure. The service_role key is only
sent in the request headers: it never appears in a log nor in an error.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL
from app.services.accounts import AccountRepository, LastAdminError

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 10


class AuthAdminUnavailableError(Exception):
    """The Supabase Auth admin API is not configured (no service_role key)."""


class AuthDeletionError(Exception):
    """Supabase Auth did not delete the user (network error or bad answer)."""


class AuthAdmin(Protocol):
    """What the erasure needs from Supabase Auth."""

    def ensure_configured(self) -> None:
        """Raise ``AuthAdminUnavailableError`` if users cannot be deleted."""

    def delete_user(self, user_id: str) -> bool:
        """Delete the user; ``False`` if it did not exist."""


class GoTrueAdmin:
    """Client of the GoTrue admin API (``DELETE /auth/v1/admin/users/{id}``)."""

    def __init__(
        self,
        base_url: str = SUPABASE_URL,
        service_role_key: str = SUPABASE_SERVICE_ROLE_KEY,
        timeout: float = _TIMEOUT_SECONDS,
    ) -> None:
        """Keep the gateway URL and the key; nothing is sent yet."""
        self._base_url = base_url.rstrip("/")
        self._key = service_role_key
        self._timeout = timeout

    def ensure_configured(self) -> None:
        """Check that the URL is http(s) and that the key is set.

        Raises:
            AuthAdminUnavailableError: the deletion could not be sent.

        """
        if not self._key or not self._base_url.startswith(("http://", "https://")):
            raise AuthAdminUnavailableError(
                "SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY is not configured"
            )

    def delete_user(self, user_id: str) -> bool:
        """Delete the Supabase Auth user.

        Returns:
            ``True`` if the user was deleted, ``False`` if it did not exist.

        Raises:
            AuthAdminUnavailableError: not configured.
            AuthDeletionError: any other answer, or GoTrue unreachable. The
                message holds the HTTP status only, never the key.

        """
        self.ensure_configured()
        request = urllib.request.Request(  # noqa: S310 (scheme checked above)
            f"{self._base_url}/auth/v1/admin/users/{user_id}",
            method="DELETE",
            headers={
                "apikey": self._key,
                "Authorization": f"Bearer {self._key}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout):  # noqa: S310
                return True
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return False
            raise AuthDeletionError(f"Supabase Auth answered {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AuthDeletionError(
                f"Supabase Auth unreachable ({type(exc).__name__})"
            ) from None


@dataclass(frozen=True)
class DeletionReport:
    """What was found and deleted for one user."""

    health_rows: int
    account_deleted: bool
    auth_user_deleted: bool

    @property
    def found(self) -> bool:
        """Tell whether anything existed for this user."""
        return self.health_rows > 0 or self.account_deleted or self.auth_user_deleted


def _summary(counts: dict[str, int]) -> str:
    return json.dumps(counts, sort_keys=True)


def delete_account(
    user_id: str,
    *,
    actor_id: str,
    accounts: AccountRepository,
    auth_admin: AuthAdmin,
    erase_health_data: Callable[[str], dict[str, int]],
) -> DeletionReport:
    """Erase all the data of ``user_id``, then its Supabase Auth user.

    ``actor_id`` is the user themself (``DELETE /v1/me``) or the administrator.

    Raises:
        AuthAdminUnavailableError: checked first, nothing is deleted.
        LastAdminError: the last approved administrator, nothing is deleted.
        psycopg2.Error: database error at step 1 or 2 (that step is undone).
        AuthDeletionError: step 3 failed; steps 1 and 2 are done, call again.

    """
    auth_admin.ensure_configured()
    if accounts.is_last_admin(user_id):
        raise LastAdminError(user_id)

    counts = erase_health_data(user_id)
    health_rows = sum(counts.values())
    account_deleted = accounts.delete(
        user_id, actor_id=actor_id, health_rows=health_rows
    )
    logger.info("Account erasure: database done (%s)", _summary(counts))

    try:
        auth_user_deleted = auth_admin.delete_user(user_id)
    except AuthDeletionError as exc:
        logger.error("Account erasure: Supabase Auth step failed: %s", exc)
        raise
    return DeletionReport(
        health_rows=health_rows,
        account_deleted=account_deleted,
        auth_user_deleted=auth_user_deleted,
    )


__all__ = [
    "AuthAdmin",
    "AuthAdminUnavailableError",
    "AuthDeletionError",
    "DeletionReport",
    "GoTrueAdmin",
    "LastAdminError",
    "delete_account",
]
