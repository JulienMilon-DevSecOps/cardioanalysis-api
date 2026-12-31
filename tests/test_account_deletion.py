"""Unit tests of the erasure: service, DELETE /v1/me and admin.

No database and no Keycloak: accounts, cardiolab data and Keycloak users are
in-memory fakes (``tests/fakes.py``) sharing one ``calls`` list, so that the
order of the steps can be checked.
"""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import (
    get_accounts,
    get_audit_log,
    get_auth_admin,
    get_health_eraser,
)
from app.main import app
from app.services.account_deletion import (
    AuthAdminError,
    AuthAdminUnavailableError,
    LastAdminError,
    delete_account,
)
from app.services.accounts import AccountRole, AccountStatus
from tests.fakes import (
    FakeAccountRepository,
    FakeAuditRepository,
    FakeAuthAdmin,
    FakeHealthData,
    make_account,
)
from tests.tokens import auth_headers

S = AccountStatus


def _headers(sub: str) -> dict[str, str]:
    return auth_headers(sub)


class World:
    """Accounts, journal, cardiolab data and Keycloak users of one test."""

    def __init__(self) -> None:
        """Start empty, with one shared list of calls."""
        self.journal = FakeAuditRepository()
        self.accounts = FakeAccountRepository(journal=self.journal)
        self.calls = self.accounts.calls
        self.health = FakeHealthData(self.calls)
        self.auth = FakeAuthAdmin(self.calls)

    def user(
        self,
        account_status: AccountStatus = S.APPROVED,
        *,
        role: AccountRole = AccountRole.USER,
        rows: int = 3,
        account: bool = True,
    ) -> str:
        """Add a user: Keycloak login, health rows and (optionally) account."""
        user_id = str(uuid.uuid4())
        self.auth.add(user_id)
        self.health.rows[user_id] = rows
        if account:
            self.accounts.accounts[user_id] = make_account(
                user_id, status=account_status, role=role
            )
        return user_id

    def gone(self, user_id: str) -> bool:
        """Tell whether nothing is left of ``user_id``."""
        return (
            user_id not in self.accounts.accounts
            and user_id not in self.health.rows
            and user_id not in self.auth.users
        )

    def delete(self, user_id: str, actor_id: str | None = None):
        """Call the service directly."""
        return delete_account(
            user_id,
            actor_id=actor_id or user_id,
            accounts=self.accounts,
            auth_admin=self.auth,
            erase_health_data=self.health,
        )


@pytest.fixture
def world():
    """Build a fresh world and plug it into the app's dependencies."""
    w = World()
    app.dependency_overrides[get_accounts] = lambda: w.accounts
    app.dependency_overrides[get_audit_log] = lambda: w.journal
    app.dependency_overrides[get_auth_admin] = lambda: w.auth
    app.dependency_overrides[get_health_eraser] = lambda: w.health
    yield w
    for dep in (get_accounts, get_audit_log, get_auth_admin, get_health_eraser):
        app.dependency_overrides.pop(dep, None)


class TestDeletionService:
    """delete_account(): order of the steps, guards, failure and retry."""

    def test_steps_run_in_order_and_erase_everything(self, world: World) -> None:
        """Cardiolab data, then the account, then the Keycloak user: nothing is left."""
        user = world.user(rows=5)
        report = world.delete(user)
        assert world.calls == ["health", "account", "auth"]
        assert world.gone(user)
        assert report.health_rows == 5
        assert report.account_deleted
        assert report.auth_user_deleted
        assert report.found

    def test_other_users_are_kept(self, world: World) -> None:
        """Only the targeted user is erased."""
        user, other = world.user(), world.user()
        world.delete(user)
        assert not world.gone(other)
        assert other in world.accounts.accounts

    def test_second_call_finds_nothing_and_does_not_fail(self, world: World) -> None:
        """A second erasure finds nothing and raises nothing."""
        user = world.user()
        world.delete(user)
        report = world.delete(user)
        assert not report.found
        assert report.health_rows == 0

    def test_not_configured_deletes_nothing(self, world: World) -> None:
        """Without the Keycloak client secret, nothing is deleted at all."""
        user = world.user()
        world.auth.configured = False
        with pytest.raises(AuthAdminUnavailableError):
            world.delete(user)
        assert world.calls == []
        assert user in world.accounts.accounts

    def test_last_admin_deletes_nothing(self, world: World) -> None:
        """The only approved administrator is refused before any deletion."""
        admin = world.user(role=AccountRole.ADMIN)
        with pytest.raises(LastAdminError):
            world.delete(admin)
        assert world.calls == []
        assert admin in world.accounts.accounts

    def test_admin_with_another_admin_can_be_deleted(self, world: World) -> None:
        """An administrator can go when another approved one remains."""
        admin = world.user(role=AccountRole.ADMIN)
        world.user(role=AccountRole.ADMIN)
        world.delete(admin)
        assert world.gone(admin)

    def test_suspended_admin_does_not_count(self, world: World) -> None:
        """A suspended administrator does not count as a remaining one."""
        # the only *approved* administrator stays protected
        admin = world.user(role=AccountRole.ADMIN)
        world.user(S.SUSPENDED, role=AccountRole.ADMIN)
        with pytest.raises(LastAdminError):
            world.delete(admin)

    def test_auth_failure_keeps_database_steps_then_retry_finishes(
        self, world: World
    ) -> None:
        """A Keycloak failure keeps the database steps; a retry finishes."""
        user = world.user()
        world.auth.fail = True
        with pytest.raises(AuthAdminError):
            world.delete(user)
        assert user not in world.accounts.accounts
        assert user not in world.health.rows
        assert user in world.auth.users

        world.auth.fail = False
        report = world.delete(user)
        assert report.auth_user_deleted
        assert world.gone(user)

    def test_journal_entry_has_no_personal_data(self, world: World) -> None:
        """The journal entry holds ids and counts only."""
        user = world.user(rows=2)
        world.delete(user)
        (entry,) = world.journal.entries
        assert entry.action == "account.delete"
        assert entry.actor_id == user
        assert entry.target == user
        assert entry.details == {"by": "self", "account": True, "health_rows": 2}


class TestDeleteMe:
    """DELETE /v1/me: every status, retry, guards."""

    @pytest.mark.parametrize("account_status", list(AccountStatus))
    def test_any_status_can_delete(
        self, client: TestClient, world: World, account_status: AccountStatus
    ) -> None:
        """The right to erasure does not depend on the status."""
        user = world.user(account_status)
        response = client.delete("/v1/me", headers=_headers(user))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert response.content == b""
        assert world.gone(user)
        assert world.journal.entries[-1].details["by"] == "self"

    def test_without_account_row(self, client: TestClient, world: World) -> None:
        """A Keycloak user without account can erase themself."""
        user = world.user(account=False)
        response = client.delete("/v1/me", headers=_headers(user))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert world.gone(user)
        assert world.journal.entries[-1].details["account"] is False

    def test_second_call_is_204(self, client: TestClient, world: World) -> None:
        """Calling twice is safe."""
        user = world.user()
        client.delete("/v1/me", headers=_headers(user))
        response = client.delete("/v1/me", headers=_headers(user))
        assert response.status_code == status.HTTP_204_NO_CONTENT

    def test_auth_failure_then_retry(self, client: TestClient, world: World) -> None:
        """502 when Keycloak fails, then 204 on the retry."""
        user = world.user()
        world.auth.fail = True
        response = client.delete("/v1/me", headers=_headers(user))
        assert response.status_code == status.HTTP_502_BAD_GATEWAY
        assert response.json()["detail"]["code"] == "auth_deletion_failed"

        world.auth.fail = False
        response = client.delete("/v1/me", headers=_headers(user))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert world.gone(user)

    def test_admin_deletes_own_account(self, client: TestClient, world: World) -> None:
        """CPT-31 leaves DELETE /v1/me alone: another administrator remains."""
        world.user(role=AccountRole.ADMIN)
        admin = world.user(role=AccountRole.ADMIN)
        response = client.delete("/v1/me", headers=_headers(admin))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert world.gone(admin)

    def test_last_admin_is_refused(self, client: TestClient, world: World) -> None:
        """409 last_admin, and the account stays."""
        admin = world.user(role=AccountRole.ADMIN)
        response = client.delete("/v1/me", headers=_headers(admin))
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "last_admin"
        assert admin in world.accounts.accounts

    def test_not_configured_is_503(self, client: TestClient, world: World) -> None:
        """503 auth_admin_unavailable, and nothing is deleted."""
        user = world.user()
        world.auth.configured = False
        response = client.delete("/v1/me", headers=_headers(user))
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"]["code"] == "auth_admin_unavailable"
        assert user in world.accounts.accounts

    def test_subject_not_a_uuid(self, client: TestClient, world: World) -> None:
        """A token subject that is not a user id is refused."""
        response = client.delete("/v1/me", headers=_headers("not-a-uuid"))
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_missing"
        assert world.calls == []

    def test_without_token(self, client: TestClient, world: World) -> None:
        """No token, 401, nothing deleted."""
        response = client.delete("/v1/me")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert world.calls == []

    def test_account_gone_means_no_more_access(
        self, client: TestClient, world: World
    ) -> None:
        """A still valid token gets 403 account_missing afterwards."""
        # the token stays valid up to its expiry, but the account is gone
        user = world.user()
        headers = _headers(user)
        client.delete("/v1/me", headers=headers)
        response = client.patch("/v1/me", headers=headers, json={"display_name": "X"})
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_missing"


class TestAdminDelete:
    """DELETE /v1/admin/accounts/{user_id}."""

    @pytest.fixture
    def admin(self, world: World) -> str:
        """Return the id of an approved administrator."""
        return world.user(role=AccountRole.ADMIN)

    def test_deletes_and_journals(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """The account is erased and the journal names the administrator."""
        user = world.user(S.PENDING, rows=4)
        response = client.delete(f"/v1/admin/accounts/{user}", headers=_headers(admin))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert world.gone(user)
        entry = world.journal.entries[-1]
        assert entry.actor_id == admin
        assert entry.target == user
        assert entry.details == {"by": "admin", "account": True, "health_rows": 4}

    def test_keycloak_user_without_account(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """A Keycloak user without account can be erased."""
        user = world.user(account=False)
        response = client.delete(f"/v1/admin/accounts/{user}", headers=_headers(admin))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert world.gone(user)

    def test_nothing_found_is_404(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """404 when nothing at all exists for this id."""
        unknown = uuid.uuid4()
        response = client.delete(
            f"/v1/admin/accounts/{unknown}", headers=_headers(admin)
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "account_not_found"

    def test_retry_after_auth_failure(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """502 then 204: the administrator can finish an erasure."""
        user = world.user()
        world.auth.fail = True
        url = f"/v1/admin/accounts/{user}"
        assert client.delete(url, headers=_headers(admin)).status_code == 502
        world.auth.fail = False
        assert client.delete(url, headers=_headers(admin)).status_code == 204
        assert world.gone(user)

    def test_own_account_is_refused(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """An administrator erases themself with DELETE /v1/me only."""
        response = client.delete(f"/v1/admin/accounts/{admin}", headers=_headers(admin))
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "own_account"
        assert world.calls == []

    @pytest.mark.parametrize(
        "other_status", [AccountStatus.APPROVED, AccountStatus.SUSPENDED]
    )
    def test_another_admin_is_refused(
        self,
        client: TestClient,
        world: World,
        admin: str,
        other_status: AccountStatus,
    ) -> None:
        """CPT-31: 409 admin_account before any erasure, whatever its status."""
        other = world.user(other_status, role=AccountRole.ADMIN)
        response = client.delete(f"/v1/admin/accounts/{other}", headers=_headers(admin))
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "admin_account"
        assert world.calls == []
        assert other in world.accounts.accounts

    def test_former_admin_can_be_deleted(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """Once the role is removed (command line), the erasure goes through."""
        other = world.user(role=AccountRole.ADMIN)
        world.accounts.set_role(other, AccountRole.USER)
        response = client.delete(f"/v1/admin/accounts/{other}", headers=_headers(admin))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert world.gone(other)

    def test_reserved_to_administrators(self, client: TestClient, world: World) -> None:
        """A user without the admin role gets 403 admin_only."""
        user, target = world.user(), world.user()
        response = client.delete(f"/v1/admin/accounts/{target}", headers=_headers(user))
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "admin_only"
        assert world.calls == []

    def test_invalid_id_is_422(
        self, client: TestClient, world: World, admin: str
    ) -> None:
        """An id that is not a UUID is rejected by validation."""
        response = client.delete("/v1/admin/accounts/nope", headers=_headers(admin))
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
