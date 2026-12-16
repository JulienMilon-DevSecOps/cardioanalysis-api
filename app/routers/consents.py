"""Consent endpoints: the user's agreements, dated and versioned.

* ``GET /v1/me/consents`` — current state and history, whatever the status
  (a rejected or suspended user can still see what they agreed to).
* ``POST /v1/me/consents`` — agree to or withdraw one document (pending and
  approved accounts).

The rules are in ``app/services/consents.py``; this router maps their errors
to HTTP: 409 ``use_account_deletion`` (withdrawal of a required agreement),
422 ``consent_version_mismatch``, 503 ``consent_versions_unavailable``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import (
    forbidden,
    get_account,
    get_consents,
    get_settings,
    require_status,
)
from app.schemas.consents import (
    ConsentHistoryItem,
    ConsentRequest,
    ConsentsResponse,
    ConsentStateResponse,
)
from app.services.accounts import Account, AccountNotFoundError, AccountStatus
from app.services.consents import (
    VERSIONS_SETTING,
    ConsentRepository,
    ConsentType,
    ConsentVersionMismatchError,
    ConsentVersionsUnavailableError,
    RequiredConsentWithdrawalError,
    current_states,
    parse_versions,
)
from app.services.settings import SettingsRepository

router = APIRouter(prefix="/me/consents", tags=["consents"])

Consents = Annotated[ConsentRepository, Depends(get_consents)]
Settings = Annotated[SettingsRepository, Depends(get_settings)]


def _versions(settings: SettingsRepository) -> dict[ConsentType, str]:
    try:
        return parse_versions(settings.get(VERSIONS_SETTING))
    except ConsentVersionsUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "consent_versions_unavailable",
                "message": "Consents cannot be read or changed right now",
            },
        ) from exc


def _response(
    consents: ConsentRepository, user_id: str, versions: dict[ConsentType, str]
) -> ConsentsResponse:
    history = consents.history(user_id)
    return ConsentsResponse(
        current=[
            ConsentStateResponse(
                type=state.consent_type,
                required=state.required,
                granted=state.granted,
                version=state.last.version if state.last else None,
                recorded_at=state.last.recorded_at if state.last else None,
                current_version=state.current_version,
                up_to_date=state.up_to_date,
            )
            for state in current_states(history, versions)
        ],
        history=[
            ConsentHistoryItem(
                type=record.consent_type,
                granted=record.granted,
                version=record.version,
                source=record.source,
                recorded_at=record.recorded_at,
            )
            for record in history
        ],
    )


@router.get("")
def read_consents(
    account: Annotated[Account, Depends(get_account)],
    consents: Consents,
    settings: Settings,
) -> ConsentsResponse:
    """Return the current state of every agreement and the full history.

    Available whatever the account status.
    """
    return _response(consents, account.user_id, _versions(settings))


@router.post("")
def change_consent(
    body: ConsentRequest,
    account: Annotated[
        Account,
        Depends(require_status(AccountStatus.PENDING, AccountStatus.APPROVED)),
    ],
    consents: Consents,
    settings: Settings,
) -> ConsentsResponse:
    """Agree to or withdraw one document, for the version in force.

    A change adds a row dated by the server; repeating the current state adds
    nothing. Returns the new state.

    Withdrawing ``age_18``, ``terms`` or ``health_data`` is answered by 409
    ``use_account_deletion``: these agreements end with the account
    (``DELETE /v1/me``). ``contact`` and ``newsletter`` can be withdrawn at
    any time.
    """
    versions = _versions(settings)
    consent_type = ConsentType(body.type)
    try:
        consents.record(
            account.user_id,
            consent_type,
            granted=body.granted,
            version=body.version,
            current_version=versions[consent_type],
        )
    except RequiredConsentWithdrawalError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "use_account_deletion",
                "message": (
                    "This agreement is required: withdrawing it means "
                    "deleting the account"
                ),
            },
        ) from exc
    except ConsentVersionMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "consent_version_mismatch",
                "message": f"The version in force is {exc.current_version}",
            },
        ) from exc
    except AccountNotFoundError as exc:  # deleted during the request
        raise forbidden("account_missing", "No account exists for this user") from exc
    return _response(consents, account.user_id, versions)
