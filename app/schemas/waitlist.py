"""Waiting-list endpoints request and response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.waitlist import normalize_email


class WaitlistRequest(BaseModel):
    """Body of ``POST /v1/public/waitlist``.

    ``consent`` must be ``true``: the person asks to be told by e-mail.
    """

    email: str = Field(max_length=320, description="Address to tell")
    consent: Literal[True] = Field(
        description="The person agrees to receive one e-mail at the reopening"
    )

    @field_validator("email")
    @classmethod
    def _normalized(cls, value: str) -> str:
        return normalize_email(value)


class WaitlistAccepted(BaseModel):
    """Response of ``POST /v1/public/waitlist``: always the same."""

    status: Literal["accepted"] = "accepted"


class WaitlistEntryOut(BaseModel):
    """One address of the list, for the administrator."""

    email: str
    consent_at: datetime
    notified_at: datetime | None = Field(
        description="Set while its e-mail is being sent"
    )


class AdminWaitlist(BaseModel):
    """Response of ``GET /v1/admin/waitlist``: count and export."""

    count: int
    retention_days: int = Field(
        description="An address never notified is deleted after this many days"
    )
    entries: list[WaitlistEntryOut]


class WaitlistNotified(BaseModel):
    """Response of ``POST /v1/admin/waitlist/notify``."""

    queued: int = Field(description="Addresses whose e-mail leaves after the response")
