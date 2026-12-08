"""Creation of the account at the first call (``get_account`` + Keycloak check).

No database and no Keycloak: the account store and Keycloak's admin API are
in-memory fakes (``identity_admin`` is installed by ``tests/conftest.py``).
"""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts
from app.main import app
from app.routers import auth as auth_router
from app.services.accounts import AccountStatus
from app.services.first_login import DEFAULT_DISPLAY_NAME, initial_display_name
from tests.fakes import FakeAccountRepository, FakeAuthAdmin, make_account
from tests.tokens import auth_headers


class _NoProfile:
    def __enter__(self):
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def load_user_profile(self, user_id: str) -> None:  # noqa: ARG002
        return None


@pytest.fixture(autouse=True)
def _no_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_router, "get_repository", _NoProfile)


@pytest.fixture
def accounts():
    """Install an empty fake account store."""
    fake = FakeAccountRepository()
    app.dependency_overrides[get_accounts] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_accounts, None)


def _me(client: TestClient, user_id: str):
    return client.get("/v1/me", headers=auth_headers(user_id))


class TestFirstCall:
    """A new Keycloak user gets a pending account at its first call."""

    def test_account_created_pending_with_first_name(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """First call: 200, pending account named after the first name, journaled."""
        user = str(uuid.uuid4())
        identity_admin.add(user, first_name="Nana")

        response = _me(client, user)

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["account"]["status"] == "pending"
        assert response.json()["account"]["display_name"] == "Nana"
        assert accounts.accounts[user].status is AccountStatus.PENDING
        assert accounts.audit_sources == ["first_login"]

    def test_later_calls_do_not_ask_keycloak(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """Keycloak is asked once; afterwards the account is read from the base."""
        user = str(uuid.uuid4())
        identity_admin.add(user)
        for _ in range(3):
            assert _me(client, user).status_code == status.HTTP_200_OK
        assert identity_admin.lookups == [user]
        assert accounts.audit_sources == ["first_login"]

    def test_existing_account_never_asks_keycloak(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """A user with an account is served even if Keycloak is down."""
        user = str(uuid.uuid4())
        accounts.accounts[user] = make_account(user)
        identity_admin.fail = True
        assert _me(client, user).status_code == status.HTTP_200_OK
        assert identity_admin.lookups == []

    def test_works_on_any_protected_route(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """Created by get_account, so also on a route reserved to approved users."""
        user = str(uuid.uuid4())
        identity_admin.add(user)
        response = client.patch(
            "/v1/me", headers=auth_headers(user), json={"display_name": "X"}
        )
        assert response.json()["detail"]["code"] == "account_pending"
        assert user in accounts.accounts


class TestRefusals:
    """Nothing is created when Keycloak does not vouch for the user."""

    def test_token_still_valid_after_deletion(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """User deleted from Keycloak, token still valid: 403, no account recreated."""
        user = str(uuid.uuid4())  # not in Keycloak
        response = _me(client, user)
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_missing"
        assert accounts.accounts == {}

    def test_disabled_user(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """A user disabled in Keycloak gets no account."""
        user = str(uuid.uuid4())
        identity_admin.add(user, enabled=False)
        assert _me(client, user).json()["detail"]["code"] == "account_missing"
        assert accounts.accounts == {}

    def test_email_not_verified(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
    ) -> None:
        """Unverified email: 403 email_not_verified, nothing created."""
        user = str(uuid.uuid4())
        identity_admin.add(user, email_verified=False)
        response = _me(client, user)
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "email_not_verified"
        assert accounts.accounts == {}

    @pytest.mark.parametrize("problem", ["down", "not_configured"])
    def test_keycloak_unavailable(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        problem: str,
    ) -> None:
        """Keycloak down or admin API not configured: 503, nothing created."""
        user = str(uuid.uuid4())
        identity_admin.add(user)
        if problem == "down":
            identity_admin.fail = True
        else:
            identity_admin.configured = False
        response = _me(client, user)
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"]["code"] == "auth_admin_unavailable"
        assert accounts.accounts == {}


class TestRace:
    """Two first calls at the same time create one account."""

    def test_second_creation_returns_the_first_account(self) -> None:
        """create_on_first_login is idempotent (real SQL: integration tests)."""
        store = FakeAccountRepository()
        user = str(uuid.uuid4())
        first = store.create_on_first_login(user, "A")
        second = store.create_on_first_login(user, "B")
        assert second == first
        assert store.audit_sources == ["first_login"]


@pytest.mark.parametrize(
    ("first_name", "expected"),
    [
        ("Juju", "Juju"),
        ("  Marie   Claire ", "Marie Claire"),
        ("x" * 80, "x" * 50),
        ("", DEFAULT_DISPLAY_NAME),
        ("   ", DEFAULT_DISPLAY_NAME),
        (None, DEFAULT_DISPLAY_NAME),
    ],
)
def test_initial_display_name(first_name: str | None, expected: str) -> None:
    """First name normalized, cut to 50 characters, or a neutral default."""
    assert initial_display_name(first_name) == expected
