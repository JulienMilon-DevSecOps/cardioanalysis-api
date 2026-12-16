"""Registration endpoints request and response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

ReasonValue = Literal["closed", "full"]
ApprovalModeValue = Literal["manual", "auto"]


class PublicRegistration(BaseModel):
    """Response of ``GET /v1/public/registration``: what the site shows.

    ``reason`` is set when registration is not open. ``closes_at`` is only
    given while it is open (« ouverte jusqu'au … »). The number of places is
    never public.
    """

    open: bool
    reason: ReasonValue | None = None
    closes_at: datetime | None = None


class RegistrationSettingsRequest(BaseModel):
    """Body of ``PUT /v1/admin/settings/registration``: the whole setting.

    Every field is required (``closes_at`` and ``max_accounts`` may be
    ``null``): a form that forgets one never resets it silently.
    """

    open: bool
    closes_at: AwareDatetime | None = Field(
        description="Automatic closing date, with its time zone; null for none"
    )
    max_accounts: int | None = Field(
        ge=1, le=100_000, description="Cap on the accounts; null for no cap"
    )
    approval_mode: ApprovalModeValue


class AdminRegistration(BaseModel):
    """Response of the administration routes: setting, places, effective state."""

    open: bool
    closes_at: datetime | None
    max_accounts: int | None
    approval_mode: ApprovalModeValue
    occupied: int = Field(
        description="Accounts holding a place: every status but rejected"
    )
    effective: PublicRegistration = Field(
        description="What the site shows now (closing date and cap applied)"
    )
    updated_at: datetime | None
    updated_by: str | None
