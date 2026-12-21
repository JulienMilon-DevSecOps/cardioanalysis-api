"""Auth endpoints request and response schemas."""

from typing import Literal

from pydantic import BaseModel

from app.schemas.profile import UserProfileResponse
from app.schemas.text import plain_text

DisplayName = plain_text(50)


class AccountResponse(BaseModel):
    """Application account of the user: beta status, role, display name."""

    status: Literal["pending", "approved", "rejected", "suspended"]
    role: Literal["user", "admin"]
    display_name: str
    onboarding_completed: bool


class MeResponse(BaseModel):
    """Response for ``GET /v1/me`` — identity, account and HRV profile.

    ``profile`` is ``null`` when the user has none, and always for a rejected
    or suspended account (status only).
    """

    id: str
    email: str | None = None
    account: AccountResponse
    profile: UserProfileResponse | None = None


class UpdateMeRequest(BaseModel):
    """Body of ``PATCH /v1/me``. Email and password are changed through Keycloak."""

    display_name: DisplayName
