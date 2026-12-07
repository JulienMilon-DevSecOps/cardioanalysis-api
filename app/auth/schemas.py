"""Pydantic schemas for the authenticated user."""

from pydantic import BaseModel


class CurrentUser(BaseModel):
    """Authenticated user, decoded from a verified Keycloak access token.

    No role here: the role is read from ``accounts.role`` on every request.
    """

    id: str
    email: str | None = None
