"""Creation of the account at the first call (``get_account`` + Keycloak check).

No database and no Keycloak: the account store and Keycloak's admin API are
in-memory fakes (``identity_admin`` is installed by ``tests/conftest.py``).
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts
from app.main import app
from app.routers import auth as auth_router
from app.services import notifications
from app.services.accounts import AccountStatus
from app.services.first_login import DEFAULT_DISPLAY_NAME, initial_display_name
from app.services.registration import ApprovalMode, RegistrationSettings
from tests.fakes import (
    FakeAccountRepository,
    FakeAuthAdmin,
    FakeMailer,
    FakeRegistrationRepository,
    make_account,
)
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
        identity_admin.add(user, first_name="Alice")

        response = _me(client, user)

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["account"]["status"] == "pending"
        assert response.json()["account"]["display_name"] == "Alice"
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


class TestRegistrationBarrier:
    """Closed or full: no account, whatever Keycloak let through."""

    def test_closed_creates_nothing_and_does_not_ask_keycloak(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
        mailer: FakeMailer,
    ) -> None:
        """Switch off: 403 registration_closed, no account, no e-mail."""
        registration.settings = RegistrationSettings(open=False)
        user = str(uuid.uuid4())
        identity_admin.add(user)

        response = _me(client, user)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "registration_closed"
        assert accounts.accounts == {}
        assert identity_admin.lookups == []
        assert mailer.sent == []

    def test_closing_date_past(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
    ) -> None:
        """Switch on but date past: closed."""
        registration.settings = RegistrationSettings(
            open=True, closes_at=datetime.now(UTC) - timedelta(seconds=1)
        )
        user = str(uuid.uuid4())
        identity_admin.add(user)

        response = _me(client, user)

        assert response.json()["detail"]["code"] == "registration_closed"
        assert accounts.accounts == {}

    def test_identity_kept_account_created_after_reopening(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
    ) -> None:
        """Refused while closed; the same user gets its account once reopened."""
        registration.settings = RegistrationSettings(open=False)
        user = str(uuid.uuid4())
        identity_admin.add(user)
        assert _me(client, user).status_code == status.HTTP_403_FORBIDDEN

        registration.settings = RegistrationSettings(open=True)
        response = _me(client, user)

        assert response.status_code == status.HTTP_200_OK
        assert user in identity_admin.users
        assert accounts.accounts[user].status is AccountStatus.PENDING

    def test_existing_accounts_are_not_affected(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        registration: FakeRegistrationRepository,
    ) -> None:
        """Closed and full only stop new accounts."""
        registration.settings = RegistrationSettings(open=False, max_accounts=1)
        user = str(uuid.uuid4())
        accounts.accounts[user] = make_account(user)

        assert _me(client, user).status_code == status.HTTP_200_OK

    def test_full_creates_nothing(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
    ) -> None:
        """Cap reached: 403 registration_full, no account."""
        registration.settings = RegistrationSettings(open=True, max_accounts=2)
        for account_status in (AccountStatus.PENDING, AccountStatus.SUSPENDED):
            other = str(uuid.uuid4())
            accounts.accounts[other] = make_account(other, status=account_status)
        user = str(uuid.uuid4())
        identity_admin.add(user)

        response = _me(client, user)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "registration_full"
        assert user not in accounts.accounts

    def test_rejected_accounts_free_their_place(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
    ) -> None:
        """One pending + one rejected under a cap of 2: one place left."""
        registration.settings = RegistrationSettings(open=True, max_accounts=2)
        for account_status in (AccountStatus.PENDING, AccountStatus.REJECTED):
            other = str(uuid.uuid4())
            accounts.accounts[other] = make_account(other, status=account_status)
        user = str(uuid.uuid4())
        identity_admin.add(user)

        assert _me(client, user).status_code == status.HTTP_200_OK
        assert user in accounts.accounts


class TestApprovalMode:
    """Manual: pending + « Nouvelle demande »; automatic: approved + two e-mails."""

    @pytest.fixture(autouse=True)
    def _admin_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(notifications, "MAIL_ADMIN_TO", "admin@example.com")

    def test_manual(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        mailer: FakeMailer,
    ) -> None:
        """Default: pending, the administrator is asked to decide."""
        user = str(uuid.uuid4())
        identity_admin.add(user, first_name="Alice", email="alice@example.com")

        _me(client, user)

        assert accounts.accounts[user].status is AccountStatus.PENDING
        assert [(m.to, m.subject) for m in mailer.sent] == [
            ("admin@example.com", "Nouvelle demande d'accès à la bêta : Alice")
        ]

    def test_automatic(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
        mailer: FakeMailer,
    ) -> None:
        """Approved at once; « compte ouvert » to the user, a notice to the admin."""
        registration.settings = RegistrationSettings(
            open=True, approval_mode=ApprovalMode.AUTO
        )
        user = str(uuid.uuid4())
        identity_admin.add(user, first_name="Alice", email="alice@example.com")

        response = _me(client, user)

        assert response.json()["account"]["status"] == "approved"
        assert accounts.accounts[user].status is AccountStatus.APPROVED
        assert sorted((m.to, m.subject) for m in mailer.sent) == [
            ("admin@example.com", "Nouveau compte bêta ouvert : Alice"),
            ("alice@example.com", "Votre compte cardioanalysis est ouvert"),
        ]

    def test_automatic_still_requires_a_verified_email(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        registration: FakeRegistrationRepository,
    ) -> None:
        """Automatic approval never skips the email check."""
        registration.settings = RegistrationSettings(
            open=True, approval_mode=ApprovalMode.AUTO
        )
        user = str(uuid.uuid4())
        identity_admin.add(user, email_verified=False)

        response = _me(client, user)

        assert response.json()["detail"]["code"] == "email_not_verified"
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

    def test_cap_does_not_refuse_the_same_user_twice(self) -> None:
        """Last place taken by this user: its second call returns its account."""
        store = FakeAccountRepository()
        user = str(uuid.uuid4())
        first = store.create_on_first_login(user, "A", max_accounts=1)
        assert store.create_on_first_login(user, "A", max_accounts=1) == first


@pytest.mark.parametrize(
    ("first_name", "expected"),
    [
        ("Bob", "Bob"),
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
