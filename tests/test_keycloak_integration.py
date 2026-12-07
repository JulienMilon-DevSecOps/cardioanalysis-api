"""End-to-end tests against the real Keycloak of the identity/ stack.

Deselected by default (Keycloak uses ~600 MB of RAM): run them with
``uv run pytest -m keycloak``; ``tests/conftest.py`` then starts Postgres and
Keycloak if needed, and stops what it started. Skipped when Keycloak does not
answer, or when the dev client (password grant) is disabled.

Each test creates a throwaway user through the ``cardioanalysis-admin``
service account, gets real tokens for it, and deletes it afterwards. Secrets
are read from ``identity/.env``, never copied into this project's ``.env``.
Accounts come from an in-memory fake: only token verification is tested here.
"""

import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterator

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.auth import dependency as auth_dependency
from app.dependencies import get_accounts
from app.main import app
from app.routers import auth as auth_router
from tests.fakes import FakeAccountRepository, make_account

pytestmark = pytest.mark.keycloak

_REALM = "cardioanalysis"
_TIMEOUT = 10


def _request(
    url: str,
    *,
    form: dict | None = None,
    body: dict | None = None,
    token: str | None = None,
    method: str | None = None,
) -> tuple[int, dict, dict]:
    """Send an HTTP request; return (status, headers, JSON body or {})."""
    headers = {}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 — local Keycloak URL
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:  # noqa: S310
            raw = resp.read()
            return resp.status, dict(resp.headers), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        return exc.code, dict(exc.headers), payload


class _EveryoneApproved(FakeAccountRepository):
    """Fake account store in which any user has an approved account."""

    def get(self, user_id: str):
        """Return an approved account for any user id."""
        return make_account(user_id)


class _NoProfile:
    def __enter__(self):
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def load_user_profile(self, user_id: str) -> None:  # noqa: ARG002
        return None


@pytest.fixture(scope="module")
def keycloak(identity_env: dict) -> dict[str, str]:
    """URLs and secrets of the local realm; skip if Keycloak is not usable."""
    base = (identity_env.get("KC_HOSTNAME") or "").rstrip("/")
    admin_secret = identity_env.get("KC_ADMIN_CLIENT_SECRET")
    if not base or not admin_secret:
        pytest.skip(
            "identity/.env absent ou incomplet (KC_HOSTNAME, KC_ADMIN_CLIENT_SECRET)"
        )
    if (identity_env.get("KC_DEV_CLIENT_ENABLED") or "").lower() != "true":
        pytest.skip("client cardioanalysis-dev désactivé (KC_DEV_CLIENT_ENABLED)")
    issuer = f"{base}/realms/{_REALM}"
    try:
        code, _, _ = _request(f"{issuer}/.well-known/openid-configuration")
    except OSError:
        code = 0
    if code != status.HTTP_200_OK:
        pytest.skip(f"Keycloak ne répond pas sur {issuer}")
    return {
        "issuer": issuer,
        "token_url": f"{issuer}/protocol/openid-connect/token",
        "admin_users_url": f"{base}/admin/realms/{_REALM}/users",
        "admin_secret": admin_secret,
    }


@pytest.fixture
def real_keycloak_settings(keycloak: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify tokens against the real realm (fresh JWKS cache)."""
    monkeypatch.setattr(auth_dependency, "KEYCLOAK_ISSUER", keycloak["issuer"])
    monkeypatch.setattr(auth_dependency, "KEYCLOAK_AUDIENCE", "cardioanalysis-api")
    monkeypatch.setattr(auth_dependency, "_jwks_client", None)
    monkeypatch.setattr(auth_router, "get_repository", _NoProfile)
    app.dependency_overrides[get_accounts] = lambda: _EveryoneApproved()
    yield
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def throwaway_user(keycloak: dict) -> Iterator[dict[str, str]]:
    """Create a verified user with a random password; delete it afterwards."""
    code, _, body = _request(
        keycloak["token_url"],
        form={
            "grant_type": "client_credentials",
            "client_id": "cardioanalysis-admin",
            "client_secret": keycloak["admin_secret"],
        },
    )
    assert code == status.HTTP_200_OK, "jeton du compte de service refusé"
    admin_token = body["access_token"]

    email = f"pytest-{uuid.uuid4().hex[:12]}@example.com"
    password = secrets.token_urlsafe(24)
    code, headers, _ = _request(
        keycloak["admin_users_url"],
        body={
            "username": email,
            "email": email,
            "firstName": "Pytest",
            "enabled": True,
            "emailVerified": True,
            "credentials": [
                {"type": "password", "value": password, "temporary": False}
            ],
        },
        token=admin_token,
    )
    assert code == status.HTTP_201_CREATED, f"création de l'utilisateur : {code}"
    user_id = headers["Location"].rstrip("/").rsplit("/", 1)[-1]
    try:
        yield {"id": user_id, "email": email, "password": password}
    finally:
        _request(
            f"{keycloak['admin_users_url']}/{user_id}",
            token=admin_token,
            method="DELETE",
        )


def _user_tokens(keycloak: dict, user: dict) -> dict:
    code, _, body = _request(
        keycloak["token_url"],
        form={
            "grant_type": "password",
            "client_id": "cardioanalysis-dev",
            "username": user["email"],
            "password": user["password"],
            "scope": "openid",
        },
    )
    assert code == status.HTTP_200_OK, f"connexion refusée : {body.get('error')}"
    return body


@pytest.mark.usefixtures("real_keycloak_settings")
class TestRealKeycloakTokens:
    """GET /v1/me with tokens issued by the real Keycloak realm."""

    def test_access_token_is_accepted(
        self, client: TestClient, keycloak: dict, throwaway_user: dict
    ) -> None:
        """A real access token resolves to the Keycloak user id."""
        tokens = _user_tokens(keycloak, throwaway_user)
        response = client.get(
            "/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
        )
        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["id"] == throwaway_user["id"]
        assert body["email"] == throwaway_user["email"]

    def test_id_token_is_rejected(
        self, client: TestClient, keycloak: dict, throwaway_user: dict
    ) -> None:
        """The ID token (audience = the client, typ ID) is not an API token."""
        tokens = _user_tokens(keycloak, throwaway_user)
        response = client.get(
            "/v1/me", headers={"Authorization": f"Bearer {tokens['id_token']}"}
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_refresh_token_is_rejected(
        self, client: TestClient, keycloak: dict, throwaway_user: dict
    ) -> None:
        """The refresh token is not an API token either."""
        tokens = _user_tokens(keycloak, throwaway_user)
        response = client.get(
            "/v1/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"}
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
