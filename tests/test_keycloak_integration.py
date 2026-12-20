"""End-to-end tests against the real Keycloak of the local stack.

Deselected by default (Keycloak uses ~600 MB of RAM): run them with
``uv run pytest -m keycloak``; ``tests/conftest.py`` then starts Postgres and
Keycloak if needed, and stops what it started. Skipped when Keycloak does not
answer, or when the dev client (password grant) is disabled.

Each test creates a throwaway user through the ``cardioanalysis-admin``
service account, gets real tokens for it, and deletes it afterwards. Secrets
are read from the stack's ``.env``, never copied into this project's ``.env``.
Accounts come from an in-memory fake: only token verification is tested here.
"""

import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.auth import dependency as auth_dependency
from app.dependencies import (
    get_accounts,
    get_audit_log,
    get_auth_admin,
    get_health_eraser,
)
from app.main import app
from app.routers import auth as auth_router
from app.services.accounts import AccountRole, AccountStatus
from app.services.keycloak_admin import KeycloakAdmin
from tests.fakes import FakeAccountRepository, FakeHealthData, make_account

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
            "IDENTITY_DIR absent, ou .env de la stack incomplet (KC_HOSTNAME, KC_ADMIN_CLIENT_SECRET)"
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


def _service_token(keycloak: dict) -> str:
    code, _, body = _request(
        keycloak["token_url"],
        form={
            "grant_type": "client_credentials",
            "client_id": "cardioanalysis-admin",
            "client_secret": keycloak["admin_secret"],
        },
    )
    assert code == status.HTTP_200_OK, "jeton du compte de service refusé"
    return body["access_token"]


@pytest.fixture
def make_user(keycloak: dict) -> Iterator[Callable[[], dict[str, str]]]:
    """Create verified users with a random password; delete them all afterwards."""
    admin_token = _service_token(keycloak)
    created: list[str] = []

    def create() -> dict[str, str]:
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
        created.append(user_id)
        return {"id": user_id, "email": email, "password": password}

    yield create
    for user_id in created:  # already gone after a deletion test: 404, ignored
        _request(
            f"{keycloak['admin_users_url']}/{user_id}",
            token=admin_token,
            method="DELETE",
        )


@pytest.fixture
def throwaway_user(make_user: Callable[[], dict[str, str]]) -> dict[str, str]:
    """One verified user, deleted afterwards."""
    return make_user()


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


@pytest.fixture
def real_identity(keycloak: dict, monkeypatch: pytest.MonkeyPatch):
    """Real tokens and real admin API; accounts and health data in memory."""
    monkeypatch.setattr(auth_dependency, "KEYCLOAK_ISSUER", keycloak["issuer"])
    monkeypatch.setattr(auth_dependency, "KEYCLOAK_AUDIENCE", "cardioanalysis-api")
    monkeypatch.setattr(auth_dependency, "_jwks_client", None)
    monkeypatch.setattr(auth_router, "get_repository", _NoProfile)
    store = FakeAccountRepository()
    eraser = FakeHealthData(store.calls)
    admin_api = KeycloakAdmin(
        keycloak["issuer"], "cardioanalysis-admin", keycloak["admin_secret"]
    )
    app.dependency_overrides[get_accounts] = lambda: store
    app.dependency_overrides[get_audit_log] = lambda: store.journal
    app.dependency_overrides[get_auth_admin] = lambda: admin_api
    app.dependency_overrides[get_health_eraser] = lambda: eraser
    yield store
    for dep in (get_accounts, get_audit_log, get_auth_admin, get_health_eraser):
        app.dependency_overrides.pop(dep, None)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestRealAdminApi:
    """First call, deletion and suspension against the real Keycloak."""

    def test_first_call_creates_a_pending_account(
        self,
        client: TestClient,
        keycloak: dict,
        throwaway_user: dict,
        real_identity: FakeAccountRepository,
    ) -> None:
        """Keycloak confirms the user: pending account named after firstName."""
        token = _user_tokens(keycloak, throwaway_user)["access_token"]
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["account"]["status"] == "pending"
        assert response.json()["account"]["display_name"] == "Pytest"
        assert throwaway_user["id"] in real_identity.accounts

    def test_delete_me_removes_the_keycloak_user(
        self,
        client: TestClient,
        keycloak: dict,
        throwaway_user: dict,
        real_identity: FakeAccountRepository,
    ) -> None:
        """Erased in Keycloak: no login, and the old token recreates nothing."""
        token = _user_tokens(keycloak, throwaway_user)["access_token"]
        assert client.get("/v1/me", headers=_bearer(token)).status_code == 200  # noqa: PLR2004

        response = client.delete("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_204_NO_CONTENT

        code, _, _ = _request(
            f"{keycloak['admin_users_url']}/{throwaway_user['id']}",
            token=_service_token(keycloak),
        )
        assert code == status.HTTP_404_NOT_FOUND
        code, _, body = _request(
            keycloak["token_url"],
            form={
                "grant_type": "password",
                "client_id": "cardioanalysis-dev",
                "username": throwaway_user["email"],
                "password": throwaway_user["password"],
            },
        )
        assert code == status.HTTP_400_BAD_REQUEST, body
        assert body.get("error") == "invalid_grant"
        # the access token lives up to 5 minutes: it must not recreate the account
        again = client.get("/v1/me", headers=_bearer(token))
        assert again.status_code == status.HTTP_403_FORBIDDEN
        assert again.json()["detail"]["code"] == "account_missing"
        assert throwaway_user["id"] not in real_identity.accounts

    def test_suspension_ends_the_keycloak_sessions(
        self,
        client: TestClient,
        keycloak: dict,
        make_user: Callable[[], dict[str, str]],
        real_identity: FakeAccountRepository,
    ) -> None:
        """After a suspension, the user's refresh token is refused by Keycloak."""
        admin, target = make_user(), make_user()
        real_identity.accounts[admin["id"]] = make_account(
            admin["id"], status=AccountStatus.APPROVED, role=AccountRole.ADMIN
        )
        real_identity.accounts[target["id"]] = make_account(
            target["id"], status=AccountStatus.APPROVED
        )
        admin_token = _user_tokens(keycloak, admin)["access_token"]
        target_refresh = _user_tokens(keycloak, target)["refresh_token"]

        response = client.post(
            f"/v1/admin/accounts/{target['id']}/suspend", headers=_bearer(admin_token)
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["sessions_revoked"] is True

        code, _, body = _request(
            keycloak["token_url"],
            form={
                "grant_type": "refresh_token",
                "client_id": "cardioanalysis-dev",
                "refresh_token": target_refresh,
            },
        )
        assert code == status.HTTP_400_BAD_REQUEST
        assert body.get("error") == "invalid_grant"
