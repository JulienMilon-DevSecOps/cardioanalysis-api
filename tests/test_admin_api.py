"""Unit tests of the administration: transition rules, require_admin, /v1/admin.

Accounts and journal live in in-memory fakes (``tests/fakes.py``) that use the
real transition rules. User ids are random test UUIDs.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts, get_audit_log, get_beta_surveys
from app.main import app
from app.routers import auth as auth_router
from app.services.accounts import (
    AccountAction,
    AccountRole,
    AccountStatus,
    AdminAccountError,
    InvalidTransitionError,
    OwnAccountError,
    escape_like,
    next_status,
)
from tests.fakes import (
    FakeAccountRepository,
    FakeAuditRepository,
    FakeAuthAdmin,
    FakeBetaSurveyRepository,
    make_account,
)
from tests.tokens import auth_headers

S = AccountStatus
USER = AccountRole.USER


def _headers(sub: str) -> dict[str, str]:
    return auth_headers(sub)


class TestTransitionRules:
    """next_status(): the four actions and the own-account guard, no HTTP."""

    @pytest.mark.parametrize(
        ("action", "current", "expected"),
        [
            (AccountAction.APPROVE, S.PENDING, S.APPROVED),
            (AccountAction.REJECT, S.PENDING, S.REJECTED),
            (AccountAction.SUSPEND, S.APPROVED, S.SUSPENDED),
            (AccountAction.REACTIVATE, S.SUSPENDED, S.APPROVED),
        ],
    )
    def test_allowed_transitions(
        self, action: AccountAction, current: AccountStatus, expected: AccountStatus
    ) -> None:
        """Each action leads from its only starting status to its target."""
        assert (
            next_status(action, current, role=USER, user_id="a", actor_id="b")
            == expected
        )

    @pytest.mark.parametrize(
        ("action", "current"),
        [
            (action, current)
            for action in AccountAction
            for current in AccountStatus
            if (action, current)
            not in {
                (AccountAction.APPROVE, S.PENDING),
                (AccountAction.REJECT, S.PENDING),
                (AccountAction.SUSPEND, S.APPROVED),
                (AccountAction.REACTIVATE, S.SUSPENDED),
            }
        ],
    )
    def test_every_other_transition_is_refused(
        self, action: AccountAction, current: AccountStatus
    ) -> None:
        """The 12 other (action, status) pairs raise InvalidTransitionError."""
        with pytest.raises(InvalidTransitionError) as raised:
            next_status(action, current, role=USER, user_id="a", actor_id="b")
        assert raised.value.current == current

    def test_own_account_is_refused_before_the_transition(self) -> None:
        """An administrator cannot act on their own account, whatever the action."""
        with pytest.raises(OwnAccountError):
            next_status(
                AccountAction.APPROVE, S.PENDING, role=USER, user_id="a", actor_id="a"
            )

    @pytest.mark.parametrize("action", list(AccountAction))
    @pytest.mark.parametrize("current", list(AccountStatus))
    def test_administrator_account_is_refused(
        self, action: AccountAction, current: AccountStatus
    ) -> None:
        """CPT-31: no action on an administrator, whatever its status."""
        with pytest.raises(AdminAccountError):
            next_status(
                action, current, role=AccountRole.ADMIN, user_id="a", actor_id="b"
            )

    def test_own_account_comes_before_administrator_account(self) -> None:
        """On their own account, the administrator gets own_account."""
        with pytest.raises(OwnAccountError):
            next_status(
                AccountAction.SUSPEND,
                S.APPROVED,
                role=AccountRole.ADMIN,
                user_id="a",
                actor_id="a",
            )

    def test_escape_like(self) -> None:
        """Search wildcards typed by the admin are matched literally."""
        assert escape_like(r"50%_a\b") == r"50\%\_a\\b"


@pytest.fixture
def journal() -> FakeAuditRepository:
    """Shared in-memory journal."""
    return FakeAuditRepository()


@pytest.fixture
def store(journal: FakeAuditRepository):
    """Fake stores with an approved administrator; overrides the dependencies."""
    fake = FakeAccountRepository(journal=journal)
    app.dependency_overrides[get_accounts] = lambda: fake
    app.dependency_overrides[get_audit_log] = lambda: journal
    yield fake
    app.dependency_overrides.pop(get_accounts, None)
    app.dependency_overrides.pop(get_audit_log, None)


@pytest.fixture(autouse=True)
def surveys():
    """Empty in-memory beta survey answers (read by the account detail)."""
    fake = FakeBetaSurveyRepository()
    app.dependency_overrides[get_beta_surveys] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_beta_surveys, None)


def _add(
    store: FakeAccountRepository,
    account_status: AccountStatus = S.PENDING,
    *,
    role: AccountRole = AccountRole.USER,
    name: str = "Test",
    days: int = 0,
) -> str:
    user_id = str(uuid.uuid4())
    store.accounts[user_id] = make_account(
        user_id,
        status=account_status,
        role=role,
        display_name=name,
        created_at=datetime(2026, 11, 1, tzinfo=UTC) + timedelta(days=days),
    )
    return user_id


@pytest.fixture
def admin(store: FakeAccountRepository) -> str:
    """Id of an approved administrator."""
    return _add(store, S.APPROVED, role=AccountRole.ADMIN, name="Admin", days=-1)


class TestRequireAdmin:
    """Every /v1/admin route is reserved to approved administrators."""

    @pytest.mark.parametrize(
        "path",
        [
            "/v1/admin/accounts",
            f"/v1/admin/accounts/{uuid.uuid4()}",
            "/v1/admin/audit",
        ],
    )
    def test_approved_user_gets_admin_only(
        self, client: TestClient, store: FakeAccountRepository, path: str
    ) -> None:
        """A plain user, even approved → 403 admin_only."""
        user = _add(store, S.APPROVED)

        response = client.get(path, headers=_headers(user))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "admin_only"

    def test_suspended_admin_loses_access(
        self, client: TestClient, store: FakeAccountRepository
    ) -> None:
        """An administrator whose account is suspended → 403 account_suspended."""
        suspended_admin = _add(store, S.SUSPENDED, role=AccountRole.ADMIN)

        response = client.get("/v1/admin/accounts", headers=_headers(suspended_admin))

        assert response.json()["detail"]["code"] == "account_suspended"

    def test_post_routes_are_protected_too(
        self, client: TestClient, store: FakeAccountRepository
    ) -> None:
        """A plain user cannot approve, even a pending account."""
        user = _add(store, S.APPROVED)
        target = _add(store, S.PENDING)

        response = client.post(
            f"/v1/admin/accounts/{target}/approve", headers=_headers(user)
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert store.get(target).status == S.PENDING


class TestListAccounts:
    """GET /v1/admin/accounts: filters, search, pagination."""

    def test_list_filters_by_status(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """status=pending returns only the pending accounts, with the total."""
        pending = _add(store, S.PENDING, days=1)
        _add(store, S.APPROVED, days=2)

        body = client.get(
            "/v1/admin/accounts?status=pending", headers=_headers(admin)
        ).json()

        assert [a["user_id"] for a in body["items"]] == [pending]
        assert body["total"] == 1

    def test_search_by_name_and_id_prefix(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """Search on the display name or on the start of the user id."""
        alice = _add(store, name="Alice", days=1)
        other = _add(store, name="Other", days=2)

        by_name = client.get("/v1/admin/accounts?q=lic", headers=_headers(admin))
        by_id = client.get(f"/v1/admin/accounts?q={other[:8]}", headers=_headers(admin))

        assert [a["user_id"] for a in by_name.json()["items"]] == [alice]
        assert other in [a["user_id"] for a in by_id.json()["items"]]

    @pytest.mark.parametrize(
        "url", ["/v1/admin/accounts?q=a%00b", "/v1/admin/audit?action=a%00b"]
    )
    def test_hidden_characters_in_filters(
        self, client: TestClient, admin: str, url: str
    ) -> None:
        """A NUL in a search → 422, never a database error (S4)."""
        response = client.get(url, headers=_headers(admin))

        assert response.status_code == 422

    def test_pagination(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """limit/offset return one page; total counts every match."""
        ids = [_add(store, days=i + 1) for i in range(3)]

        body = client.get(
            "/v1/admin/accounts?status=pending&limit=2&offset=1",
            headers=_headers(admin),
        ).json()

        assert [a["user_id"] for a in body["items"]] == ids[1:]
        assert (body["total"], body["limit"], body["offset"]) == (3, 2, 1)

    @pytest.mark.parametrize(
        "query", ["limit=0", "limit=201", "offset=-1", "status=deleted"]
    )
    def test_invalid_parameters(
        self, client: TestClient, store: FakeAccountRepository, admin: str, query: str
    ) -> None:
        """Out-of-range pagination or unknown status → 422."""
        response = client.get(f"/v1/admin/accounts?{query}", headers=_headers(admin))

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_no_health_data_in_the_response(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """The administration list holds account fields only."""
        _add(store, days=1)

        item = client.get("/v1/admin/accounts", headers=_headers(admin)).json()[
            "items"
        ][0]

        assert set(item) == {
            "user_id",
            "display_name",
            "status",
            "role",
            "created_at",
            "status_changed_at",
            "last_seen_at",
        }


class TestReadAccount:
    """GET /v1/admin/accounts/{user_id}."""

    def test_detail(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """The detail adds who changed the status and the onboarding flag."""
        user = _add(store, name="Alice")

        body = client.get(f"/v1/admin/accounts/{user}", headers=_headers(admin)).json()

        assert body["display_name"] == "Alice"
        assert body["onboarding_completed"] is False
        assert body["status_changed_by"] is None
        assert body["beta_survey"] is None

    def test_detail_with_beta_survey(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        admin: str,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """The detail shows the answers to the beta survey."""
        user = _add(store)
        surveys.save(user, "2026-12", {"source": "linkedin", "sports": ["trail"]})

        body = client.get(f"/v1/admin/accounts/{user}", headers=_headers(admin)).json()

        assert body["beta_survey"]["version"] == "2026-12"
        assert body["beta_survey"]["answers"] == {
            "source": "linkedin",
            "sports": ["trail"],
        }
        assert body["beta_survey"]["submitted_at"]

    def test_list_has_no_beta_survey(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        admin: str,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """The answers are only in the detail, not in the list."""
        user = _add(store)
        surveys.save(user, "2026-12", {"source": "linkedin"})

        body = client.get("/v1/admin/accounts", headers=_headers(admin)).json()

        assert all("beta_survey" not in item for item in body["items"])

    def test_unknown_account(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """No account → 404 account_not_found."""
        response = client.get(
            f"/v1/admin/accounts/{uuid.uuid4()}", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "account_not_found"

    def test_id_must_be_a_uuid(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """A malformed id in the path → 422, before any database access."""
        response = client.get("/v1/admin/accounts/bob", headers=_headers(admin))

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class TestStatusActions:
    """POST /v1/admin/accounts/{user_id}/approve|reject|suspend|reactivate."""

    @pytest.mark.parametrize(
        ("action", "current", "expected"),
        [
            ("approve", S.PENDING, S.APPROVED),
            ("reject", S.PENDING, S.REJECTED),
            ("suspend", S.APPROVED, S.SUSPENDED),
            ("reactivate", S.SUSPENDED, S.APPROVED),
        ],
    )
    def test_action_changes_the_status_and_is_journaled(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        journal: FakeAuditRepository,
        admin: str,
        action: str,
        current: AccountStatus,
        expected: AccountStatus,
    ) -> None:
        """The account changes, records who did it, and a journal entry is added."""
        user = _add(store, current)

        response = client.post(
            f"/v1/admin/accounts/{user}/{action}", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["status"] == expected
        assert response.json()["status_changed_by"] == admin
        entry = journal.entries[-1]
        assert (entry.actor_id, entry.action, entry.target) == (
            admin,
            f"account.{action}",
            user,
        )
        assert entry.details == {"from": str(current), "to": str(expected)}

    def test_invalid_transition(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        journal: FakeAuditRepository,
        admin: str,
    ) -> None:
        """Approving a rejected account → 409 with the current status, no entry."""
        user = _add(store, S.REJECTED)

        response = client.post(
            f"/v1/admin/accounts/{user}/approve", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "invalid_transition"
        assert response.json()["detail"]["current_status"] == "rejected"
        assert journal.entries == []

    def test_admin_cannot_suspend_themselves(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """Own account → 409 own_account, the admin stays approved."""
        response = client.post(
            f"/v1/admin/accounts/{admin}/suspend", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "own_account"
        assert store.get(admin).status == S.APPROVED

    @pytest.mark.parametrize(
        ("action", "current"),
        [
            ("approve", S.PENDING),
            ("reject", S.PENDING),
            ("suspend", S.APPROVED),
            ("reactivate", S.SUSPENDED),
        ],
    )
    def test_other_administrator_is_refused(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        journal: FakeAuditRepository,
        admin: str,
        action: str,
        current: AccountStatus,
    ) -> None:
        """CPT-31: 409 admin_account, status unchanged, nothing journaled."""
        other = _add(store, current, role=AccountRole.ADMIN)

        response = client.post(
            f"/v1/admin/accounts/{other}/{action}", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "admin_account"
        assert store.get(other).status == current
        assert journal.entries == []

    def test_former_administrator_can_be_suspended(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """Once the role is removed (command line), the suspension goes through."""
        other = _add(store, S.APPROVED, role=AccountRole.ADMIN)
        store.set_role(other, AccountRole.USER)

        response = client.post(
            f"/v1/admin/accounts/{other}/suspend", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert store.get(other).status == S.SUSPENDED

    def test_unknown_account(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """No account → 404 account_not_found."""
        response = client.post(
            f"/v1/admin/accounts/{uuid.uuid4()}/approve", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_suspension_applies_to_the_next_request(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        admin: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A suspended user is refused at once, with the same token."""
        monkeypatch.setattr(auth_router, "_load_profile", lambda user_id: None)
        user = _add(store, S.APPROVED)
        headers = _headers(user)
        before = client.patch("/v1/me", headers=headers, json={"display_name": "A"})

        client.post(f"/v1/admin/accounts/{user}/suspend", headers=_headers(admin))
        after = client.patch("/v1/me", headers=headers, json={"display_name": "B"})

        assert before.status_code == status.HTTP_200_OK
        assert after.status_code == status.HTTP_403_FORBIDDEN
        assert after.json()["detail"]["code"] == "account_suspended"


class TestBulkAction:
    """POST /v1/admin/accounts/bulk: each account processed independently."""

    def test_mixed_results(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """Approved, invalid, missing and own account in one call, in order."""
        pending = _add(store, S.PENDING)
        approved = _add(store, S.APPROVED)
        missing = str(uuid.uuid4())

        response = client.post(
            "/v1/admin/accounts/bulk",
            headers=_headers(admin),
            json={"ids": [pending, approved, missing, admin], "action": "approve"},
        )

        assert response.status_code == status.HTTP_200_OK
        assert [
            (r["user_id"], r["ok"], r["status"], r["code"])
            for r in response.json()["results"]
        ] == [
            (pending, True, "approved", None),
            (approved, False, "approved", "invalid_transition"),
            (missing, False, None, "account_not_found"),
            (admin, False, None, "own_account"),
        ]
        assert store.get(pending).status == S.APPROVED

    def test_administrator_in_a_bulk_action(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """CPT-31 and CPT-25: the administrator is refused, the others go through."""
        first = _add(store, S.APPROVED)
        other_admin = _add(store, S.APPROVED, role=AccountRole.ADMIN)
        last = _add(store, S.APPROVED)

        results = client.post(
            "/v1/admin/accounts/bulk",
            headers=_headers(admin),
            json={"ids": [first, other_admin, last], "action": "suspend"},
        ).json()["results"]

        assert [(r["user_id"], r["ok"], r["code"]) for r in results] == [
            (first, True, None),
            (other_admin, False, "admin_account"),
            (last, True, None),
        ]
        assert store.get(other_admin).status == S.APPROVED

    def test_duplicate_ids_are_processed_once(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """The same id twice gives one result, not a second invalid transition."""
        pending = _add(store, S.PENDING)

        results = client.post(
            "/v1/admin/accounts/bulk",
            headers=_headers(admin),
            json={"ids": [pending, pending], "action": "approve"},
        ).json()["results"]

        assert len(results) == 1

    @pytest.mark.parametrize(
        "body",
        [
            {"ids": [], "action": "approve"},
            {"ids": ["not-a-uuid"], "action": "approve"},
            {"ids": [str(uuid.uuid4())], "action": "delete"},
            {"ids": [str(uuid.uuid4()) for _ in range(101)], "action": "approve"},
        ],
    )
    def test_invalid_body(
        self, client: TestClient, store: FakeAccountRepository, admin: str, body: dict
    ) -> None:
        """Empty list, bad id, unknown action or more than 100 ids → 422."""
        response = client.post(
            "/v1/admin/accounts/bulk", headers=_headers(admin), json=body
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class TestSessionRevocation:
    """Suspend and reject end the Keycloak sessions; a failure keeps the status."""

    @pytest.mark.parametrize(
        ("action", "current"), [("suspend", S.APPROVED), ("reject", S.PENDING)]
    )
    def test_sessions_are_ended(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        action: str,
        current: AccountStatus,
    ) -> None:
        """The user's sessions are ended and the response says so."""
        user = _add(store, current)
        response = client.post(
            f"/v1/admin/accounts/{user}/{action}", headers=_headers(admin)
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["sessions_revoked"] is True
        assert identity_admin.logged_out == [user]

    @pytest.mark.parametrize("problem", ["down", "not_configured"])
    def test_keycloak_failure_keeps_the_suspension(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        problem: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Keycloak fails: suspended anyway, sessions_revoked false, logged without id."""
        user = _add(store, S.APPROVED)
        if problem == "down":
            identity_admin.fail = True
        else:
            identity_admin.configured = False

        response = client.post(
            f"/v1/admin/accounts/{user}/suspend", headers=_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["status"] == "suspended"
        assert response.json()["sessions_revoked"] is False
        assert store.get(user).status == S.SUSPENDED
        assert "Keycloak sessions not ended" in caplog.text
        assert user not in caplog.text

    @pytest.mark.parametrize(
        ("action", "current"), [("approve", S.PENDING), ("reactivate", S.SUSPENDED)]
    )
    def test_other_actions_do_not_touch_sessions(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        action: str,
        current: AccountStatus,
    ) -> None:
        """Approve and reactivate: no logout, sessions_revoked null."""
        user = _add(store, current)
        response = client.post(
            f"/v1/admin/accounts/{user}/{action}", headers=_headers(admin)
        )
        assert response.json()["sessions_revoked"] is None
        assert identity_admin.logged_out == []

    def test_refused_transition_does_not_touch_sessions(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
    ) -> None:
        """A suspension refused (409) ends no session."""
        user = _add(store, S.PENDING)
        response = client.post(
            f"/v1/admin/accounts/{user}/suspend", headers=_headers(admin)
        )
        assert response.status_code == status.HTTP_409_CONFLICT
        assert identity_admin.logged_out == []

    def test_bulk_suspend(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
    ) -> None:
        """Bulk: sessions ended for each suspended account only."""
        approved = _add(store, S.APPROVED)
        pending = _add(store, S.PENDING)
        response = client.post(
            "/v1/admin/accounts/bulk",
            headers=_headers(admin),
            json={"ids": [approved, pending], "action": "suspend"},
        )
        results = response.json()["results"]
        assert [(r["ok"], r["sessions_revoked"]) for r in results] == [
            (True, True),
            (False, None),
        ]
        assert identity_admin.logged_out == [approved]

    def test_bulk_approve_does_not_touch_sessions(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
    ) -> None:
        """Bulk approve: sessions_revoked null, no logout."""
        pending = _add(store, S.PENDING)
        response = client.post(
            "/v1/admin/accounts/bulk",
            headers=_headers(admin),
            json={"ids": [pending], "action": "approve"},
        )
        assert response.json()["results"][0]["sessions_revoked"] is None
        assert identity_admin.logged_out == []


class TestAuditJournal:
    """GET /v1/admin/audit."""

    def test_journal_lists_actions_newest_first(
        self, client: TestClient, store: FakeAccountRepository, admin: str
    ) -> None:
        """Two actions → two entries, the last one first; action filter."""
        user = _add(store, S.PENDING)
        client.post(f"/v1/admin/accounts/{user}/approve", headers=_headers(admin))
        client.post(f"/v1/admin/accounts/{user}/suspend", headers=_headers(admin))

        body = client.get("/v1/admin/audit", headers=_headers(admin)).json()
        filtered = client.get(
            "/v1/admin/audit?action=account.approve", headers=_headers(admin)
        ).json()

        assert [e["action"] for e in body["items"]] == [
            "account.suspend",
            "account.approve",
        ]
        assert body["total"] == 2
        assert [e["action"] for e in filtered["items"]] == ["account.approve"]
