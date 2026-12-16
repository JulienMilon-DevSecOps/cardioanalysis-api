"""Erasure of an account and all its data (GDPR art. 17).

Order of the steps, each one doing nothing when its data is already gone::

    1. cardiolab data   (erase_health_data, one transaction)
    2. row of accounts  (+ account.delete entry in the journal, same transaction)
    3. Keycloak user    (admin API, service account limited to manage-users)

If step 3 fails, steps 1 and 2 are kept: the user still has a valid token and
calling the route again finishes the erasure.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass

from app.services.accounts import AccountRepository, LastAdminError
from app.services.keycloak_admin import (
    AuthAdmin,
    AuthAdminError,
    AuthAdminUnavailableError,
)

logger = logging.getLogger(__name__)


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
    """Erase all the data of ``user_id``, then its Keycloak user.

    ``actor_id`` is the user themself (``DELETE /v1/me``) or the administrator.

    Raises:
        AuthAdminUnavailableError: checked first, nothing is deleted.
        LastAdminError: the last approved administrator, nothing is deleted.
        psycopg2.Error: database error at step 1 or 2 (that step is undone).
        AuthAdminError: step 3 failed; steps 1 and 2 are done, call again.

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
    except AuthAdminError as exc:
        logger.error("Account erasure: Keycloak step failed: %s", exc)
        raise
    return DeletionReport(
        health_rows=health_rows,
        account_deleted=account_deleted,
        auth_user_deleted=auth_user_deleted,
    )


__all__ = [
    "AuthAdmin",
    "AuthAdminError",
    "AuthAdminUnavailableError",
    "DeletionReport",
    "LastAdminError",
    "delete_account",
]
