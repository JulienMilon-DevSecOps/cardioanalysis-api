"""Administration endpoints: accounts and journal, approved administrators only.

Every route depends on ``require_admin``. Status changes are checked and
journaled by the account service; this router only maps its errors to HTTP:
404 ``account_not_found``, 409 ``own_account`` / ``admin_account`` /
``invalid_transition``. No status change and no deletion is possible on an
administrator account: its role is removed first, from the command line.

Suspending or rejecting also ends the user's Keycloak sessions. If Keycloak
fails, the status change is kept (the API checks the status on every request)
and the response says ``sessions_revoked: false``; the failure is logged.

Approving and rejecting send the user an e-mail after the response
(``app/services/notifications.py``); a failed e-mail is logged and never
cancels the status change.
"""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status

from app.dependencies import (
    get_accounts,
    get_audit_log,
    get_auth_admin,
    get_beta_surveys,
    get_health_eraser,
    get_mailer,
    require_admin,
)
from app.routers.erasure import erase
from app.schemas.admin import (
    AccountStatusValue,
    AdminAccountDetail,
    AdminAccountPage,
    AdminAccountRecord,
    AdminAccountResponse,
    AdminBetaSurvey,
    AuditPage,
    AuditRecord,
    BulkActionRequest,
    BulkActionResponse,
    BulkActionResult,
)
from app.schemas.text import PlainCheck
from app.services import notifications
from app.services.accounts import (
    Account,
    AccountAction,
    AccountNotFoundError,
    AccountRepository,
    AccountStatus,
    AdminAccountError,
    InvalidTransitionError,
    OwnAccountError,
)
from app.services.audit import AuditRepository
from app.services.beta_survey import BetaSurveyRepository
from app.services.keycloak_admin import (
    AuthAdmin,
    AuthAdminError,
    AuthAdminUnavailableError,
)
from app.services.mailer import Mailer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])

Admin = Annotated[Account, Depends(require_admin)]
Accounts = Annotated[AccountRepository, Depends(get_accounts)]
IdentityAdmin = Annotated[AuthAdmin, Depends(get_auth_admin)]
Mail = Annotated[Mailer, Depends(get_mailer)]

# E-mail sent to the user after each action (none for suspend / reactivate)
_ACTION_MAILS = {
    AccountAction.APPROVE: notifications.account_approved,
    AccountAction.REJECT: notifications.account_rejected,
}

# Actions after which the user's Keycloak sessions are ended
_REVOKING_ACTIONS = {AccountAction.SUSPEND, AccountAction.REJECT}
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message, **extra}
    )


def _record(account: Account) -> AdminAccountRecord:
    return AdminAccountRecord(
        user_id=account.user_id,
        display_name=account.display_name,
        status=account.status,
        role=account.role,
        created_at=account.created_at,
        status_changed_at=account.status_changed_at,
        last_seen_at=account.last_seen_at,
    )


def _detail(account: Account) -> AdminAccountResponse:
    return AdminAccountResponse(
        **_record(account).model_dump(),
        status_changed_by=account.status_changed_by,
        onboarding_completed=account.onboarding_completed,
    )


@router.get("/accounts")
def list_accounts(
    admin: Admin,
    accounts: Accounts,
    account_status: Annotated[AccountStatusValue | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=100), PlainCheck] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> AdminAccountPage:
    """List accounts, oldest first, filtered by status and search.

    ``q`` searches the display name and the start of the user id (emails are
    not searchable: they are not copied from Keycloak into the accounts).
    """
    items, total = accounts.search(
        status=AccountStatus(account_status) if account_status else None,
        q=q,
        limit=limit,
        offset=offset,
    )
    return AdminAccountPage(
        items=[_record(a) for a in items], total=total, limit=limit, offset=offset
    )


@router.get("/accounts/{user_id}")
def read_account(
    user_id: UUID,
    admin: Admin,
    accounts: Accounts,
    surveys: Annotated[BetaSurveyRepository, Depends(get_beta_surveys)],
) -> AdminAccountDetail:
    """Return one account, with its answers to the beta survey."""
    account = accounts.get(str(user_id))
    if account is None:
        raise _error(
            status.HTTP_404_NOT_FOUND, "account_not_found", "No account for this user"
        )
    survey = surveys.get(account.user_id)
    return AdminAccountDetail(
        **_detail(account).model_dump(),
        beta_survey=AdminBetaSurvey(
            version=survey.version,
            answers=survey.answers,
            submitted_at=survey.submitted_at,
            updated_at=survey.updated_at,
        )
        if survey
        else None,
    )


def _change_status(
    accounts: AccountRepository, user_id: str, action: AccountAction, admin: Account
) -> Account:
    """Apply an action, mapping the service errors to HTTP errors."""
    try:
        return accounts.change_status(user_id, action, actor_id=admin.user_id)
    except AccountNotFoundError as exc:
        raise _error(
            status.HTTP_404_NOT_FOUND, "account_not_found", "No account for this user"
        ) from exc
    except OwnAccountError as exc:
        raise _error(
            status.HTTP_409_CONFLICT,
            "own_account",
            "Administrators cannot change their own status",
        ) from exc
    except AdminAccountError as exc:
        raise _error(
            status.HTTP_409_CONFLICT,
            "admin_account",
            "Remove the administrator role first, from the command line",
        ) from exc
    except InvalidTransitionError as exc:
        raise _error(
            status.HTTP_409_CONFLICT,
            "invalid_transition",
            str(exc),
            current_status=str(exc.current),
        ) from exc


def _queue_mail(
    background: BackgroundTasks,
    action: AccountAction,
    user_id: str,
    display_name: str,
    *,
    mailer: Mailer,
    auth_admin: AuthAdmin,
) -> None:
    """Send the action's e-mail to the user after the response, if it has one."""
    send = _ACTION_MAILS.get(action)
    if send is not None:
        background.add_task(
            send, user_id, display_name, mailer=mailer, auth_admin=auth_admin
        )


def _revoke_sessions(auth_admin: AuthAdmin, user_id: str) -> bool:
    """End the user's Keycloak sessions; ``False`` (logged) if Keycloak failed."""
    try:
        auth_admin.logout(user_id)
    except (AuthAdminUnavailableError, AuthAdminError) as exc:
        # No user id in the log (same rule as the erasure); the admin sees
        # sessions_revoked: false in the response
        logger.error("Keycloak sessions not ended: %s", exc)
        return False
    return True


def _change_status_and_revoke(
    accounts: AccountRepository,
    auth_admin: AuthAdmin,
    user_id: str,
    action: AccountAction,
    admin: Account,
) -> AdminAccountResponse:
    """Change the status, then end the sessions (the status change is kept)."""
    account = _change_status(accounts, user_id, action, admin)
    revoked = _revoke_sessions(auth_admin, user_id)
    return _detail(account).model_copy(update={"sessions_revoked": revoked})


@router.post("/accounts/{user_id}/approve")
def approve_account(
    user_id: UUID,
    admin: Admin,
    accounts: Accounts,
    auth_admin: IdentityAdmin,
    mailer: Mail,
    background: BackgroundTasks,
) -> AdminAccountResponse:
    """Approve a pending account; the user gets « Votre compte est ouvert »."""
    account = _change_status(accounts, str(user_id), AccountAction.APPROVE, admin)
    _queue_mail(
        background,
        AccountAction.APPROVE,
        account.user_id,
        account.display_name,
        mailer=mailer,
        auth_admin=auth_admin,
    )
    return _detail(account)


@router.post("/accounts/{user_id}/reject")
def reject_account(
    user_id: UUID,
    admin: Admin,
    accounts: Accounts,
    auth_admin: IdentityAdmin,
    mailer: Mail,
    background: BackgroundTasks,
) -> AdminAccountResponse:
    """Reject a pending account, end its Keycloak sessions and tell the user."""
    response = _change_status_and_revoke(
        accounts, auth_admin, str(user_id), AccountAction.REJECT, admin
    )
    _queue_mail(
        background,
        AccountAction.REJECT,
        response.user_id,
        response.display_name,
        mailer=mailer,
        auth_admin=auth_admin,
    )
    return response


@router.post("/accounts/{user_id}/suspend")
def suspend_account(
    user_id: UUID, admin: Admin, accounts: Accounts, auth_admin: IdentityAdmin
) -> AdminAccountResponse:
    """Suspend an approved account: its access is cut at the next request.

    Its Keycloak sessions are ended too, so it cannot silently renew its token.
    """
    return _change_status_and_revoke(
        accounts, auth_admin, str(user_id), AccountAction.SUSPEND, admin
    )


@router.post("/accounts/{user_id}/reactivate")
def reactivate_account(
    user_id: UUID, admin: Admin, accounts: Accounts
) -> AdminAccountResponse:
    """Reactivate a suspended account."""
    return _detail(
        _change_status(accounts, str(user_id), AccountAction.REACTIVATE, admin)
    )


@router.delete("/accounts/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    user_id: UUID,
    admin: Admin,
    accounts: Accounts,
    auth_admin: IdentityAdmin,
    erase_health_data: Annotated[object, Depends(get_health_eraser)],
) -> None:
    """Delete an account, all its data and its login (right to erasure).

    Also deletes a Keycloak user without account, and finishes an erasure
    whose Keycloak step had failed. 404 only when nothing at all was
    found; 409 ``own_account``: use ``DELETE /v1/me``; 409 ``admin_account``:
    the target is an administrator, nothing is deleted.
    """
    target = str(user_id)
    if target == admin.user_id:
        raise _error(
            status.HTTP_409_CONFLICT,
            "own_account",
            "Administrators delete their own account with DELETE /v1/me",
        )
    if accounts.is_admin(target):
        raise _error(
            status.HTTP_409_CONFLICT,
            "admin_account",
            "Remove the administrator role first, from the command line",
        )
    report = erase(
        target,
        actor_id=admin.user_id,
        accounts=accounts,
        auth_admin=auth_admin,
        erase_health_data=erase_health_data,
    )
    if not report.found:
        raise _error(
            status.HTTP_404_NOT_FOUND, "account_not_found", "No account for this user"
        )


@router.post("/accounts/bulk")
def bulk_action(
    body: BulkActionRequest,
    admin: Admin,
    accounts: Accounts,
    auth_admin: IdentityAdmin,
    mailer: Mail,
    background: BackgroundTasks,
) -> BulkActionResponse:
    """Apply one action to several accounts, each one independently.

    An account that cannot change (already processed, missing, own account)
    does not stop the others: each result says what happened. Each approved
    or rejected account gets its e-mail, as with the single routes.
    """
    action = AccountAction(body.action)
    results: list[BulkActionResult] = []
    for user_id in dict.fromkeys(str(i) for i in body.ids):
        try:
            account = accounts.change_status(user_id, action, actor_id=admin.user_id)
        except AccountNotFoundError:
            results.append(
                BulkActionResult(user_id=user_id, ok=False, code="account_not_found")
            )
        except OwnAccountError:
            results.append(
                BulkActionResult(user_id=user_id, ok=False, code="own_account")
            )
        except AdminAccountError:
            results.append(
                BulkActionResult(user_id=user_id, ok=False, code="admin_account")
            )
        except InvalidTransitionError as exc:
            results.append(
                BulkActionResult(
                    user_id=user_id,
                    ok=False,
                    status=exc.current,
                    code="invalid_transition",
                )
            )
        else:
            revoked = (
                _revoke_sessions(auth_admin, user_id)
                if action in _REVOKING_ACTIONS
                else None
            )
            _queue_mail(
                background,
                action,
                account.user_id,
                account.display_name,
                mailer=mailer,
                auth_admin=auth_admin,
            )
            results.append(
                BulkActionResult(
                    user_id=user_id,
                    ok=True,
                    status=account.status,
                    sessions_revoked=revoked,
                )
            )
    return BulkActionResponse(results=results)


@router.get("/audit")
def list_audit(
    admin: Admin,
    journal: Annotated[AuditRepository, Depends(get_audit_log)],
    action: Annotated[str | None, Query(max_length=50), PlainCheck] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> AuditPage:
    """Return the administration journal, newest first (``action`` filter)."""
    entries, total = journal.list_entries(action=action, limit=limit, offset=offset)
    return AuditPage(
        items=[AuditRecord(**vars(e)) for e in entries],
        total=total,
        limit=limit,
        offset=offset,
    )
