"""Creation of the application account at a user's first authenticated call.

A valid token is not enough: Keycloak is asked, once, whether the user still
exists, is enabled and has verified its email. This is what prevents a token
still valid after ``DELETE /v1/me`` (up to its 5 minutes of life) from
creating the account again.

The display name starts as the user's first name (Keycloak ``firstName``,
required by the realm's user profile); the user changes it with
``PATCH /v1/me``. The email is never copied into the account.
"""

from __future__ import annotations

from app.services.accounts import Account, AccountRepository
from app.services.keycloak_admin import AuthAdmin

DEFAULT_DISPLAY_NAME = "Utilisateur"
_DISPLAY_NAME_MAX = 50


class IdentityRefusedError(Exception):
    """The identity provider does not allow creating this account.

    ``code`` is the API error code: ``account_missing`` (unknown or disabled
    user) or ``email_not_verified``.
    """

    def __init__(self, code: str) -> None:
        """Keep the API error code."""
        super().__init__(code)
        self.code = code


def initial_display_name(first_name: str | None) -> str:
    """Return the first name, whitespace normalized and cut to 50 characters."""
    name = " ".join((first_name or "").split())[:_DISPLAY_NAME_MAX].strip()
    return name or DEFAULT_DISPLAY_NAME


def account_on_first_login(
    user_id: str, *, accounts: AccountRepository, auth_admin: AuthAdmin
) -> Account:
    """Create (or return, after a race) the ``pending`` account of ``user_id``.

    Raises:
        IdentityRefusedError: unknown, disabled or unverified user; nothing created.
        AuthAdminUnavailableError: the admin API is not configured.
        AuthAdminError: Keycloak could not be asked.

    """
    identity = auth_admin.get_user(user_id)
    if identity is None or not identity.enabled:
        raise IdentityRefusedError("account_missing")
    if not identity.email_verified:
        raise IdentityRefusedError("email_not_verified")
    return accounts.create_on_first_login(
        user_id, initial_display_name(identity.first_name)
    )
