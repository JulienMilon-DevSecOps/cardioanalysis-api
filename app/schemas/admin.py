"""Administration endpoints request and response schemas.

No health data in any of them: administrators see accounts, never measurements,
scores or HRV profiles.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

AccountStatusValue = Literal["pending", "approved", "rejected", "suspended"]
AccountActionValue = Literal["approve", "reject", "suspend", "reactivate"]


class AdminAccountRecord(BaseModel):
    """One account in the administration list."""

    user_id: str
    display_name: str
    status: AccountStatusValue
    role: Literal["user", "admin"]
    created_at: datetime
    status_changed_at: datetime | None = None
    last_seen_at: datetime | None = None


class AdminAccountResponse(AdminAccountRecord):
    """An account after a change, or as part of its detail."""

    status_changed_by: str | None = None
    onboarding_completed: bool
    # Suspend and reject only: whether the user's Keycloak sessions were ended.
    # false = status changed anyway (it is checked on every request), but the
    # sessions are still open in Keycloak; null for the other actions.
    sessions_revoked: bool | None = None


class AdminBetaSurvey(BaseModel):
    """The account's answers to the beta survey (no health question in it)."""

    version: str
    answers: dict[str, Any]
    submitted_at: datetime
    updated_at: datetime | None = None


class AdminAccountDetail(AdminAccountResponse):
    """Detail of an account: ``beta_survey`` is ``null`` if the user did not answer.

    Optional consents: a later issue.
    """

    beta_survey: AdminBetaSurvey | None = None


class AdminAccountPage(BaseModel):
    """A page of accounts and the total matching the filters."""

    items: list[AdminAccountRecord]
    total: int
    limit: int
    offset: int


class BulkActionRequest(BaseModel):
    """Body of ``POST /v1/admin/accounts/bulk``: one action on several accounts."""

    ids: list[UUID] = Field(min_length=1, max_length=100)
    action: AccountActionValue


class BulkActionResult(BaseModel):
    """Outcome for one account of a bulk action.

    ``code`` (when ``ok`` is false): ``account_not_found``,
    ``invalid_transition``, ``own_account`` or ``admin_account``.
    """

    user_id: str
    ok: bool
    status: AccountStatusValue | None = None
    code: str | None = None
    # Successful suspend or reject only, as in ``AdminAccountResponse``
    sessions_revoked: bool | None = None


class BulkActionResponse(BaseModel):
    """Results of a bulk action, one per distinct id, in request order."""

    results: list[BulkActionResult]


class AuditRecord(BaseModel):
    """One entry of the administration journal."""

    id: int
    at: datetime
    actor_id: str | None = None
    action: str
    target: str | None = None
    details: dict


class AuditPage(BaseModel):
    """A page of journal entries, newest first."""

    items: list[AuditRecord]
    total: int
    limit: int
    offset: int
