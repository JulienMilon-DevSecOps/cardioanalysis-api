"""Erasure shared by ``DELETE /v1/me`` and ``DELETE /v1/admin/accounts/{id}``.

Maps the errors of the erasure service to HTTP:

- 409 ``last_admin``: the only approved administrator, nothing deleted;
- 502 ``auth_deletion_failed``: data deleted, Supabase Auth user not yet,
  call again to finish;
- 503 ``auth_admin_unavailable``: service_role key missing, nothing deleted;
- 503 database unavailable.
"""

from collections.abc import Callable

import psycopg2
from fastapi import HTTPException, status

from app.services.account_deletion import (
    AuthAdmin,
    AuthAdminUnavailableError,
    AuthDeletionError,
    DeletionReport,
    LastAdminError,
    delete_account,
)
from app.services.accounts import AccountRepository


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message}
    )


def erase(
    user_id: str,
    *,
    actor_id: str,
    accounts: AccountRepository,
    auth_admin: AuthAdmin,
    erase_health_data: Callable[[str], dict[str, int]],
) -> DeletionReport:
    """Run the erasure and turn its errors into HTTP errors."""
    try:
        return delete_account(
            user_id,
            actor_id=actor_id,
            accounts=accounts,
            auth_admin=auth_admin,
            erase_health_data=erase_health_data,
        )
    except AuthAdminUnavailableError as exc:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "auth_admin_unavailable",
            "Account deletion is not available right now",
        ) from exc
    except LastAdminError as exc:
        raise _error(
            status.HTTP_409_CONFLICT,
            "last_admin",
            "The last administrator cannot be deleted",
        ) from exc
    except AuthDeletionError as exc:
        raise _error(
            status.HTTP_502_BAD_GATEWAY,
            "auth_deletion_failed",
            "Data deleted but not the login; call again to finish",
        ) from exc
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
