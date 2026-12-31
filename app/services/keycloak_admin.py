"""Client of Keycloak's admin REST API, with the least privilege.

The API authenticates as the service account of the ``cardioanalysis-admin``
client (client credentials), which only holds ``manage-users`` on the realm:
it can read, delete and log out users, nothing else. Its token is cached and
shared by all requests until shortly before it expires.

The client secret is only sent in the token request body: it never appears in
a log, an exception message nor a response.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from app.config import (
    KEYCLOAK_ADMIN_CLIENT_ID,
    KEYCLOAK_ADMIN_CLIENT_SECRET,
    KEYCLOAK_ISSUER,
)

_TIMEOUT_SECONDS = 10
# The cached token is renewed this many seconds before it expires
_TOKEN_MARGIN_SECONDS = 30


class AuthAdminUnavailableError(Exception):
    """The admin API is not configured (no issuer or no client secret)."""


class AuthAdminError(Exception):
    """Keycloak did not answer as expected (network error or bad status).

    The message holds the operation and the HTTP status only, never a secret.
    """


@dataclass(frozen=True)
class IdentityUser:
    """What the API needs to know about a user of the identity provider."""

    user_id: str
    enabled: bool
    email_verified: bool
    first_name: str | None = None
    # Read only to send an e-mail at that moment, never stored by the API
    email: str | None = None


class AuthAdmin(Protocol):
    """What the API needs from the identity provider's admin API."""

    def ensure_configured(self) -> None:
        """Raise ``AuthAdminUnavailableError`` if the admin API cannot be used."""

    def get_user(self, user_id: str) -> IdentityUser | None:
        """Return the user, or ``None`` if it does not exist."""

    def delete_user(self, user_id: str) -> bool:
        """Delete the user; ``False`` if it did not exist."""

    def logout(self, user_id: str) -> None:
        """End all the sessions of the user (refresh tokens included)."""


class KeycloakAdmin:
    """Client of ``{base}/admin/realms/{realm}``, derived from the issuer."""

    def __init__(
        self,
        issuer: str = KEYCLOAK_ISSUER,
        client_id: str = KEYCLOAK_ADMIN_CLIENT_ID,
        client_secret: str = KEYCLOAK_ADMIN_CLIENT_SECRET,
        timeout: float = _TIMEOUT_SECONDS,
    ) -> None:
        """Keep the settings; nothing is sent yet."""
        self._issuer = issuer.rstrip("/")
        self._client_id = client_id
        self._secret = client_secret
        self._timeout = timeout
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._lock = threading.Lock()

    # ── configuration and URLs ──────────────────────────────────────────────

    def ensure_configured(self) -> None:
        """Check that the issuer is an http(s) realm URL and the secret is set.

        Raises:
            AuthAdminUnavailableError: the admin API cannot be called.

        """
        if (
            not self._secret
            or not self._client_id
            or not self._issuer.startswith(("http://", "https://"))
            or "/realms/" not in self._issuer
        ):
            raise AuthAdminUnavailableError(
                "KEYCLOAK_ISSUER or KEYCLOAK_ADMIN_CLIENT_SECRET is not configured"
            )

    def _users_url(self, user_id: str, suffix: str = "") -> str:
        self.ensure_configured()  # before parsing the issuer
        base, realm = self._issuer.rsplit("/realms/", 1)
        quoted = urllib.parse.quote(user_id, safe="")
        return f"{base}/admin/realms/{realm}/users/{quoted}{suffix}"

    # ── service account token ───────────────────────────────────────────────

    def _service_token(self) -> str:
        """Return the cached service account token, fetching a new one if needed."""
        with self._lock:
            if self._token and time.monotonic() < self._token_expires_at:
                return self._token
            body = urllib.parse.urlencode(
                {
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._secret,
                }
            ).encode()
            request = urllib.request.Request(  # noqa: S310 (scheme checked)  # nosec B310
                f"{self._issuer}/protocol/openid-connect/token",
                data=body,
                method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            try:
                payload = self._send(request, "token request")
            except _HTTPStatusError as exc:
                raise AuthAdminError(
                    f"Keycloak token request answered {exc.code}"
                ) from None
            try:
                data = json.loads(payload)
                token = data["access_token"]
                lifetime = float(data.get("expires_in", 60))
            except (ValueError, KeyError, TypeError):
                raise AuthAdminError("Keycloak token request: bad answer") from None
            self._token = token
            self._token_expires_at = time.monotonic() + max(
                lifetime - _TOKEN_MARGIN_SECONDS, 0
            )
            return token

    def _drop_token(self) -> None:
        with self._lock:
            self._token = None
            self._token_expires_at = 0.0

    # ── HTTP ────────────────────────────────────────────────────────────────

    def _send(self, request: urllib.request.Request, operation: str) -> bytes:
        """Send a request; return the body. Errors carry no secret."""
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as resp:  # noqa: S310  # nosec B310
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise _HTTPStatusError(operation, exc.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AuthAdminError(
                f"Keycloak unreachable during {operation} ({type(exc).__name__})"
            ) from None

    def _admin_call(self, method: str, url: str, operation: str) -> bytes | None:
        """Call the admin API; ``None`` on 404. A 401 renews the token once."""
        self.ensure_configured()
        for attempt in (1, 2):
            request = urllib.request.Request(  # noqa: S310 (scheme checked)  # nosec B310
                url,
                method=method,
                headers={"Authorization": f"Bearer {self._service_token()}"},
            )
            try:
                return self._send(request, operation)
            except _HTTPStatusError as exc:
                if exc.code == 404:  # noqa: PLR2004
                    return None
                if exc.code == 401 and attempt == 1:  # noqa: PLR2004
                    self._drop_token()
                    continue
                raise AuthAdminError(
                    f"Keycloak {operation} answered {exc.code}"
                ) from None
        raise AuthAdminError(f"Keycloak {operation} answered 401")  # pragma: no cover

    # ── operations ──────────────────────────────────────────────────────────

    def get_user(self, user_id: str) -> IdentityUser | None:
        """Read the user; ``None`` if Keycloak does not know it."""
        body = self._admin_call("GET", self._users_url(user_id), "user lookup")
        if body is None:
            return None
        try:
            data = json.loads(body)
        except ValueError:
            raise AuthAdminError("Keycloak user lookup: bad answer") from None
        return IdentityUser(
            user_id=str(data.get("id", user_id)),
            enabled=bool(data.get("enabled", False)),
            email_verified=bool(data.get("emailVerified", False)),
            first_name=data.get("firstName"),
            email=data.get("email") or None,
        )

    def delete_user(self, user_id: str) -> bool:
        """Delete the user; ``False`` if it did not exist."""
        body = self._admin_call("DELETE", self._users_url(user_id), "user deletion")
        return body is not None

    def logout(self, user_id: str) -> None:
        """End all the sessions of the user; nothing to do if it does not exist."""
        self._admin_call("POST", self._users_url(user_id, "/logout"), "user logout")


class _HTTPStatusError(Exception):
    """Internal: an HTTP status to interpret (404, 401) before failing."""

    def __init__(self, operation: str, code: int) -> None:
        super().__init__(f"Keycloak {operation} answered {code}")
        self.code = code


_shared: KeycloakAdmin | None = None


def shared_keycloak_admin() -> KeycloakAdmin:
    """Return the process-wide client, so its token cache is shared."""
    global _shared  # noqa: PLW0603 — one token cache per process
    if _shared is None:
        _shared = KeycloakAdmin()
    return _shared


__all__ = [
    "AuthAdmin",
    "AuthAdminError",
    "AuthAdminUnavailableError",
    "IdentityUser",
    "KeycloakAdmin",
    "shared_keycloak_admin",
]
