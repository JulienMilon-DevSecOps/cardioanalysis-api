"""Auth endpoints request and response schemas."""

from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from app.schemas.profile import UserProfileResponse

DisplayName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]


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
