"""Unit tests of the features: access rule, require_feature and the routes.

Accounts, features and journal live in in-memory fakes (``tests/fakes.py``).
User ids are random test UUIDs.
"""

import logging
import uuid
from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI, status
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.dependencies import (
    get_accounts,
    get_auth_admin,
    get_features,
    get_mailer,
    get_registration,
    require_agreements,
    require_feature,
)
from app.main import app
from app.services.accounts import Account, AccountRole, AccountStatus
from app.services.features import FeatureState, is_enabled
from tests.fakes import (
    FakeAccountRepository,
    FakeAuthAdmin,
    FakeFeatureRepository,
    FakeMailer,
    FakeRegistrationRepository,
    make_account,
    make_feature,
)
from tests.tokens import auth_headers

S = AccountStatus
F = FeatureState


# ── Access rule ───────────────────────────────────────────────────────────────


def _account(status: AccountStatus = S.APPROVED, role=AccountRole.USER) -> Account:
    return make_account(str(uuid.uuid4()), status=status, role=role)


class TestIsEnabled:
    """Truth table: state × role × override, then status and lock."""

    @pytest.mark.parametrize(
        ("state", "role", "override", "expected"),
        [
            (F.OFF, AccountRole.USER, None, False),
            (F.OFF, AccountRole.ADMIN, None, False),
            (F.ADMIN, AccountRole.USER, None, False),
            (F.ADMIN, AccountRole.ADMIN, None, True),
            (F.BETA, AccountRole.USER, None, True),
            (F.BETA, AccountRole.ADMIN, None, True),
            (F.ALL, AccountRole.USER, None, True),
            (F.ALL, AccountRole.ADMIN, None, True),
            # an override wins over the state, both ways
            (F.OFF, AccountRole.USER, True, True),
            (F.ADMIN, AccountRole.USER, True, True),
            (F.ALL, AccountRole.USER, False, False),
            (F.ADMIN, AccountRole.ADMIN, False, False),
        ],
    )
    def test_approved_accounts(
        self, state: FeatureState, role: AccountRole, override, expected: bool
    ) -> None:
        """For approved accounts: the override, else the state."""
        feature = make_feature("tests.vo2max", state)

        assert is_enabled(feature, _account(role=role), override) is expected

    @pytest.mark.parametrize("status", [S.PENDING, S.REJECTED, S.SUSPENDED])
    def test_other_statuses_never(self, status: AccountStatus) -> None:
        """Not approved → off, even with an override or the admin role."""
        feature = make_feature("tests.vo2max", F.ALL)
        account = _account(status, role=AccountRole.ADMIN)

        assert is_enabled(feature, account, True) is False

    @pytest.mark.parametrize("status", list(AccountStatus))
    def test_locked_feature_is_always_on(self, status: AccountStatus) -> None:
        """A locked feature (a right of the user) is on whatever the account."""
        feature = make_feature("data.export", F.ALL, locked=True)

        assert is_enabled(feature, _account(status), False) is True

    def test_unknown_feature_is_off(self) -> None:
        """A key missing from the table closes the route."""
        assert is_enabled(None, _account(role=AccountRole.ADMIN), True) is False


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def accounts() -> Iterator[FakeAccountRepository]:
    """Install an empty fake account store."""
    fake = FakeAccountRepository()
    app.dependency_overrides[get_accounts] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def features(accounts: FakeAccountRepository) -> Iterator[FakeFeatureRepository]:
    """Install a feature store sharing the accounts' journal."""
    fake = FakeFeatureRepository(
        make_feature("data.export", F.ALL, locked=True),
        make_feature("readiness", F.ALL),
        make_feature("tests.vo2max", F.BETA),
        make_feature("tests.hrr", F.ADMIN),
        make_feature("import.polar", F.OFF),
        accounts=accounts,
        journal=accounts.journal,
    )
    app.dependency_overrides[get_features] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_features, None)


def _user(
    accounts: FakeAccountRepository,
    status: AccountStatus = S.APPROVED,
    role: AccountRole = AccountRole.USER,
) -> str:
    user_id = str(uuid.uuid4())
    accounts.accounts[user_id] = make_account(user_id, status=status, role=role)
    return user_id


# ── require_feature, on a throwaway application ───────────────────────────────


@pytest.fixture
def gated(
    accounts: FakeAccountRepository,
    features: FakeFeatureRepository,
    registration: FakeRegistrationRepository,
    mailer: FakeMailer,
) -> Iterator[TestClient]:
    """Client of a small app whose routes depend on features."""
    test_app = FastAPI()

    @test_app.get("/vo2max")
    def vo2max(
        account: Annotated[Account, Depends(require_feature("tests.vo2max"))],
    ) -> dict:
        return {"ok": True}

    @test_app.get("/typo")
    def typo(
        account: Annotated[Account, Depends(require_feature("tests.vo2maxx"))],
    ) -> dict:
        return {"ok": True}

    test_app.dependency_overrides = {
        get_accounts: lambda: accounts,
        get_features: lambda: features,
        get_auth_admin: lambda: FakeAuthAdmin(),
        get_registration: lambda: registration,
        get_mailer: lambda: mailer,
    }
    with TestClient(test_app) as client:
        yield client


class TestRequireFeature:
    """The dependency the routes of v0.4.0 and later will use."""

    def test_open_feature(self, gated: TestClient, accounts) -> None:
        """Feature on for the account → the route answers."""
        response = gated.get("/vo2max", headers=auth_headers(_user(accounts)))

        assert response.status_code == status.HTTP_200_OK

    def test_switching_off_applies_at_the_next_request(
        self, gated: TestClient, accounts, features: FakeFeatureRepository
    ) -> None:
        """No cache: the state is read on every request."""
        headers = auth_headers(_user(accounts))
        assert gated.get("/vo2max", headers=headers).status_code == 200

        features.set_state("tests.vo2max", F.OFF, actor_id="admin")
        response = gated.get("/vo2max", headers=headers)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "feature_disabled"

    def test_override_wins(
        self, gated: TestClient, accounts, features: FakeFeatureRepository
    ) -> None:
        """An account closed by override is refused while the state is beta."""
        user_id = _user(accounts)
        features.set_override("tests.vo2max", user_id, enabled=False, actor_id="a")

        response = gated.get("/vo2max", headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_status_checked_first(self, gated: TestClient, accounts) -> None:
        """A pending account gets account_pending, not feature_disabled."""
        response = gated.get(
            "/vo2max", headers=auth_headers(_user(accounts, S.PENDING))
        )

        assert response.json()["detail"]["code"] == "account_pending"

    def test_unknown_key_closes_and_logs(
        self, gated: TestClient, accounts, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A typo in a route key → closed for everybody, warning in the log."""
        admin = _user(accounts, role=AccountRole.ADMIN)

        with caplog.at_level(logging.WARNING):
            response = gated.get("/typo", headers=auth_headers(admin))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert "tests.vo2maxx" in caplog.text
        assert admin not in caplog.text


# ── Guard: what features can never close ──────────────────────────────────────

# Routes that must stay reachable whatever the features: every administration
# route, the account and the GDPR rights, and the menu itself. Business routes
# under /v1/me (e.g. /v1/me/baseline later) may depend on a feature.
_ADMIN_PREFIX = "/v1/admin"
_NEVER_GATED = {
    "/v1/me",
    "/v1/me/beta-survey",
    "/v1/me/consents",
    "/v1/me/features",
    "/v1/me/onboarding/complete",
}


def _api_routes(routes, prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    """Yield (full path, route), also inside included routers (FastAPI >= 0.16x)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _api_routes(
                included.routes, prefix + route.include_context.prefix
            )


def _feature_keys(dependant: Dependant) -> set[str]:
    keys = set()
    for dependency in dependant.dependencies:
        key = getattr(dependency.call, "feature_key", None)
        if key is not None:
            keys.add(key)
        keys |= _feature_keys(dependency)
    return keys


def test_admin_and_gdpr_routes_never_depend_on_a_feature() -> None:
    """Switching features off can never lock anyone out of these routes."""
    guarded = [
        (path, route)
        for path, route in _api_routes(app.routes)
        if path.startswith(_ADMIN_PREFIX) or path in _NEVER_GATED
    ]

    paths = {path for path, _ in guarded}
    assert any(p.startswith(_ADMIN_PREFIX) for p in paths)
    assert paths >= _NEVER_GATED
    offending = {path: _feature_keys(route.dependant) for path, route in guarded}
    assert {path: keys for path, keys in offending.items() if keys} == {}


def test_the_guard_would_see_a_gated_route() -> None:
    """The walk above finds require_feature in a dependency chain."""
    test_app = FastAPI()

    @test_app.get("/x")
    def x(account: Annotated[Account, Depends(require_feature("readiness"))]) -> None:
        return None

    route = next(r for _, r in _api_routes(test_app.routes) if r.path == "/x")
    assert _feature_keys(route.dependant) == {"readiness"}


# Routes that change something other than recorded health data
_WRITES_WITHOUT_AGREEMENTS = {
    ("PATCH", "/v1/me"),
    ("DELETE", "/v1/me"),
    ("POST", "/v1/me/onboarding/complete"),
    ("POST", "/v1/me/consents"),
    ("PUT", "/v1/me/beta-survey"),
    ("DELETE", "/v1/me/beta-survey"),
    ("POST", "/v1/imports/preview"),  # records nothing
    ("POST", "/v1/workouts/load-preview"),  # records nothing
    # Erasing one's data needs no agreement, as deleting the account
    ("DELETE", "/v1/measurements/{protocol}/{day}"),
    ("DELETE", "/v1/workouts/{workout_id}"),
    ("POST", "/v1/public/waitlist"),
}


def _depends_on(dependant: Dependant, call: object) -> bool:
    return any(d.call is call or _depends_on(d, call) for d in dependant.dependencies)


def test_routes_writing_health_data_need_the_agreements() -> None:
    """A new writing route requires the agreements, or is listed above."""
    unguarded = {
        (method, path)
        for path, route in _api_routes(app.routes)
        for method in route.methods - {"GET", "HEAD", "OPTIONS"}
        if not path.startswith(_ADMIN_PREFIX)
        and not _depends_on(route.dependant, require_agreements)
    }

    assert unguarded == _WRITES_WITHOUT_AGREEMENTS


# ── GET /v1/me/features ───────────────────────────────────────────────────────


@pytest.mark.usefixtures("features")
class TestMyFeatures:
    """The menu of the user."""

    def test_user(self, client: TestClient, accounts) -> None:
        """A user sees the open features and the locked one, with beta flags."""
        response = client.get("/v1/me/features", headers=auth_headers(_user(accounts)))

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["features"] == [
            {"key": "data.export", "beta": False},
            {"key": "readiness", "beta": False},
            {"key": "tests.vo2max", "beta": True},
        ]

    def test_admin_also_sees_admin_features(self, client: TestClient, accounts) -> None:
        """State admin → visible to administrators only."""
        admin = _user(accounts, role=AccountRole.ADMIN)

        keys = [
            f["key"]
            for f in client.get("/v1/me/features", headers=auth_headers(admin)).json()[
                "features"
            ]
        ]

        assert "tests.hrr" in keys
        assert "import.polar" not in keys

    def test_override_opens_a_feature(
        self, client: TestClient, accounts, features: FakeFeatureRepository
    ) -> None:
        """A tester opened by override sees an off feature."""
        user_id = _user(accounts)
        features.set_override("import.polar", user_id, enabled=True, actor_id="a")

        body = client.get("/v1/me/features", headers=auth_headers(user_id)).json()

        assert {"key": "import.polar", "beta": False} in body["features"]

    def test_pending_account(self, client: TestClient, accounts) -> None:
        """Approved accounts only."""
        response = client.get(
            "/v1/me/features", headers=auth_headers(_user(accounts, S.PENDING))
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_pending"


# ── /v1/admin/features ────────────────────────────────────────────────────────


@pytest.fixture
def admin(accounts: FakeAccountRepository) -> str:
    """Create an approved administrator and return its id."""
    return _user(accounts, role=AccountRole.ADMIN)


@pytest.mark.usefixtures("features")
class TestAdminFeatures:
    """States and overrides, journaled."""

    def test_list(self, client: TestClient, admin: str, accounts) -> None:
        """Every feature, with its overrides."""
        user_id = _user(accounts)
        client.put(
            f"/v1/admin/features/import.polar/overrides/{user_id}",
            headers=auth_headers(admin),
            json={"enabled": True},
        )

        items = client.get("/v1/admin/features", headers=auth_headers(admin)).json()[
            "items"
        ]

        assert [i["key"] for i in items] == [
            "data.export",
            "import.polar",
            "readiness",
            "tests.hrr",
            "tests.vo2max",
        ]
        polar = next(i for i in items if i["key"] == "import.polar")
        assert polar["overrides"] == [{"user_id": user_id, "enabled": True}]
        assert next(i for i in items if i["key"] == "data.export")["locked"] is True

    def test_users_are_refused(self, client: TestClient, accounts) -> None:
        """Administrators only."""
        response = client.get(
            "/v1/admin/features", headers=auth_headers(_user(accounts))
        )

        assert response.json()["detail"]["code"] == "admin_only"

    def test_change_state_is_journaled(
        self, client: TestClient, admin: str, accounts
    ) -> None:
        """PUT state → new state returned, feature.update in the journal."""
        response = client.put(
            "/v1/admin/features/import.polar",
            headers=auth_headers(admin),
            json={"state": "admin"},
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["state"] == "admin"
        entry = accounts.journal.entries[-1]
        assert (entry.action, entry.actor_id, entry.target) == (
            "feature.update",
            admin,
            "import.polar",
        )
        assert entry.details == {"from": "off", "to": "admin"}

    def test_same_state_is_not_journaled(
        self, client: TestClient, admin: str, accounts
    ) -> None:
        """Setting the current state again changes nothing."""
        client.put(
            "/v1/admin/features/readiness",
            headers=auth_headers(admin),
            json={"state": "all"},
        )

        assert accounts.journal.entries == []

    @pytest.mark.parametrize("state", ["off", "admin", "beta"])
    def test_locked_feature_cannot_be_closed(
        self, client: TestClient, admin: str, state: str
    ) -> None:
        """data.export stays all → 409 feature_locked."""
        response = client.put(
            "/v1/admin/features/data.export",
            headers=auth_headers(admin),
            json={"state": state},
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "feature_locked"

    def test_unknown_feature(self, client: TestClient, admin: str) -> None:
        """Unknown key → 404 feature_not_found."""
        response = client.put(
            "/v1/admin/features/nope",
            headers=auth_headers(admin),
            json={"state": "all"},
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "feature_not_found"

    def test_invalid_state(self, client: TestClient, admin: str) -> None:
        """Only the four states."""
        response = client.put(
            "/v1/admin/features/readiness",
            headers=auth_headers(admin),
            json={"state": "premium"},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_override_set_and_delete(
        self, client: TestClient, admin: str, accounts
    ) -> None:
        """PUT then DELETE an override, both journaled; DELETE again → 204."""
        user_id = _user(accounts)
        url = f"/v1/admin/features/tests.vo2max/overrides/{user_id}"

        put = client.put(url, headers=auth_headers(admin), json={"enabled": False})
        first = client.delete(url, headers=auth_headers(admin))
        again = client.delete(url, headers=auth_headers(admin))

        assert put.json()["overrides"] == [{"user_id": user_id, "enabled": False}]
        assert first.status_code == again.status_code == status.HTTP_204_NO_CONTENT
        assert [e.action for e in accounts.journal.entries] == [
            "feature.override.set",
            "feature.override.delete",
        ]

    def test_override_on_locked_feature(
        self, client: TestClient, admin: str, accounts
    ) -> None:
        """No exception can take data.export away from a user."""
        response = client.put(
            f"/v1/admin/features/data.export/overrides/{_user(accounts)}",
            headers=auth_headers(admin),
            json={"enabled": False},
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "feature_locked"

    def test_override_for_unknown_account(self, client: TestClient, admin: str) -> None:
        """No account → 404 account_not_found."""
        response = client.put(
            f"/v1/admin/features/readiness/overrides/{uuid.uuid4()}",
            headers=auth_headers(admin),
            json={"enabled": True},
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "account_not_found"

    def test_override_for_unknown_feature(
        self, client: TestClient, admin: str, accounts
    ) -> None:
        """Unknown key → 404 feature_not_found."""
        response = client.put(
            f"/v1/admin/features/nope/overrides/{_user(accounts)}",
            headers=auth_headers(admin),
            json={"enabled": True},
        )

        assert response.json()["detail"]["code"] == "feature_not_found"
