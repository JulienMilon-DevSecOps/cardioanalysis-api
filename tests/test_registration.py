"""Registration periods: the rule, the public route, the settings, the rate limit.

No database: accounts, setting and journal are in-memory fakes
(``tests/fakes.py``); ``registration`` is installed by ``tests/conftest.py``
(open, no date, no cap, manual approval). User ids are random test UUIDs.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts
from app.main import app
from app.routers import registration as registration_router
from app.services.accounts import AccountRole, AccountStatus
from app.services.rate_limit import RateLimiter
from app.services.registration import (
    ApprovalMode,
    RefusalReason,
    RegistrationSettings,
    is_open_now,
    refusal,
)
from tests.fakes import (
    FakeAccountRepository,
    FakeRegistrationRepository,
    make_account,
)
from tests.tokens import auth_headers

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
S = AccountStatus


class TestSettingValue:
    """RegistrationSettings.from_value / to_value: missing or broken means closed."""

    def test_missing_value_is_closed(self) -> None:
        """No row: closed, no date, no cap, manual approval."""
        assert RegistrationSettings.from_value(None) == RegistrationSettings()
        assert RegistrationSettings().open is False
        assert RegistrationSettings().approval_mode is ApprovalMode.MANUAL

    def test_round_trip(self) -> None:
        """What is stored is read back unchanged (date in UTC)."""
        settings = RegistrationSettings(
            open=True,
            closes_at=NOW,
            max_accounts=100,
            approval_mode=ApprovalMode.AUTO,
        )
        value = settings.to_value()
        assert value == {
            "open": True,
            "closes_at": "2026-12-15T12:00:00+00:00",
            "max_accounts": 100,
            "approval_mode": "auto",
        }
        assert RegistrationSettings.from_value(value) == settings

    def test_date_without_time_zone_is_utc(self) -> None:
        """A date stored by hand without offset is read as UTC."""
        settings = RegistrationSettings.from_value(
            {"open": True, "closes_at": "2026-12-15T12:00:00"}
        )
        assert settings.closes_at == NOW

    def test_date_with_offset_is_kept(self) -> None:
        """A date in Paris time is the same instant, stored in UTC."""
        paris = datetime.fromisoformat("2026-12-15T13:00:00+01:00")
        settings = RegistrationSettings(open=True, closes_at=paris)
        assert settings.to_value()["closes_at"] == "2026-12-15T12:00:00+00:00"

    @pytest.mark.parametrize(
        "value",
        [
            "open",
            ["open"],
            {"open": True, "approval_mode": "everybody"},
            {"open": True, "max_accounts": "100"},
            {"open": True, "max_accounts": True},
            {"open": True, "closes_at": "next week"},
            {"open": True, "closes_at": 20261215},
        ],
    )
    def test_unreadable_value_is_closed(self, value: object) -> None:
        """A broken value never opens registration."""
        assert RegistrationSettings.from_value(value) == RegistrationSettings()

    def test_only_true_opens(self) -> None:
        """``"open": "yes"`` or 1 are not ``true``: closed."""
        assert RegistrationSettings.from_value({"open": "yes"}).open is False
        assert RegistrationSettings.from_value({"open": 1}).open is False


class TestRefusal:
    """refusal(): closed (switch, date), then full (cap)."""

    def test_open_without_date_nor_cap(self) -> None:
        """Switch on, nothing else: open."""
        assert refusal(RegistrationSettings(open=True), 10_000, NOW) is None

    def test_switch_off_is_closed(self) -> None:
        """Switch off: closed, whatever the date and the places."""
        settings = RegistrationSettings(
            open=False, closes_at=NOW + timedelta(days=3), max_accounts=100
        )
        assert refusal(settings, 0, NOW) is RefusalReason.CLOSED

    def test_closing_date_reached_is_closed(self) -> None:
        """From the closing date on (included): closed."""
        settings = RegistrationSettings(open=True, closes_at=NOW)
        assert is_open_now(settings, NOW - timedelta(seconds=1))
        assert refusal(settings, 0, NOW) is RefusalReason.CLOSED
        assert refusal(settings, 0, NOW + timedelta(days=1)) is RefusalReason.CLOSED

    def test_cap_reached_is_full(self) -> None:
        """Places taken = cap: full; one place left: open."""
        settings = RegistrationSettings(open=True, max_accounts=3)
        assert refusal(settings, 2, NOW) is None
        assert refusal(settings, 3, NOW) is RefusalReason.FULL
        assert refusal(settings, 4, NOW) is RefusalReason.FULL

    def test_closed_wins_over_full(self) -> None:
        """Closed and full at once: closed (the waiting list is offered)."""
        settings = RegistrationSettings(open=False, max_accounts=1)
        assert refusal(settings, 5, NOW) is RefusalReason.CLOSED


@pytest.fixture
def accounts(registration: FakeRegistrationRepository) -> Iterator:
    """Account store shared with the registration fake (places counted there)."""
    app.dependency_overrides[get_accounts] = lambda: registration.accounts
    yield registration.accounts
    app.dependency_overrides.pop(get_accounts, None)


def _fill(accounts: FakeAccountRepository, *statuses: AccountStatus) -> None:
    for account_status in statuses:
        user = str(uuid.uuid4())
        accounts.accounts[user] = make_account(user, status=account_status)


class TestPublicRoute:
    """GET /v1/public/registration: no token, no number of places."""

    def test_open_gives_the_closing_date(
        self, client: TestClient, registration: FakeRegistrationRepository
    ) -> None:
        """Open: the site shows « ouverte jusqu'au … »."""
        closes_at = datetime.now(UTC) + timedelta(days=3)
        registration.settings = RegistrationSettings(open=True, closes_at=closes_at)

        response = client.get("/v1/public/registration")

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["open"] is True
        assert body["reason"] is None
        assert datetime.fromisoformat(body["closes_at"]) == closes_at

    def test_closed(
        self, client: TestClient, registration: FakeRegistrationRepository
    ) -> None:
        """Switch off: closed, without date."""
        registration.settings = RegistrationSettings(
            open=False, closes_at=datetime.now(UTC) + timedelta(days=3)
        )

        body = client.get("/v1/public/registration").json()

        assert body == {"open": False, "reason": "closed", "closes_at": None}

    def test_closing_date_past(
        self, client: TestClient, registration: FakeRegistrationRepository
    ) -> None:
        """Date past: closed, even with the switch on."""
        registration.settings = RegistrationSettings(
            open=True, closes_at=datetime.now(UTC) - timedelta(minutes=1)
        )

        assert client.get("/v1/public/registration").json()["reason"] == "closed"

    def test_full_and_rejected_accounts_free_their_place(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        accounts: FakeAccountRepository,
    ) -> None:
        """Pending, approved and suspended hold a place; rejected do not."""
        registration.settings = RegistrationSettings(open=True, max_accounts=3)
        _fill(accounts, S.PENDING, S.APPROVED, S.REJECTED, S.REJECTED)
        assert client.get("/v1/public/registration").json()["open"] is True

        _fill(accounts, S.SUSPENDED)
        body = client.get("/v1/public/registration").json()

        assert body == {"open": False, "reason": "full", "closes_at": None}

    def test_no_token_needed_and_no_count_given(self, client: TestClient) -> None:
        """Anonymous call: 200, and only open / reason / closes_at."""
        response = client.get("/v1/public/registration")

        assert response.status_code == status.HTTP_200_OK
        assert set(response.json()) == {"open", "reason", "closes_at"}


class TestRateLimit:
    """At most PUBLIC_RATE_LIMIT_PER_MINUTE calls per minute and per address."""

    def test_limiter_window_slides(self) -> None:
        """Third call in the window refused, with the seconds to wait."""
        clock = [0.0]
        limiter = RateLimiter(2, 60.0, clock=lambda: clock[0])

        assert limiter.hit("a") is None
        clock[0] = 10.0
        assert limiter.hit("a") is None
        assert limiter.hit("a") == 50  # the first call leaves the window at 60 s
        assert limiter.hit("b") is None  # another address has its own count
        clock[0] = 60.0
        assert limiter.hit("a") is None

    def test_limiter_forgets_old_addresses(self) -> None:
        """Past many addresses, the expired ones are dropped."""
        clock = [0.0]
        limiter = RateLimiter(1, 60.0, clock=lambda: clock[0])
        for i in range(10_001):
            limiter.hit(f"10.0.{i // 256}.{i % 256}")
        clock[0] = 61.0
        limiter.hit("new")
        assert len(limiter._calls) == 1  # noqa: SLF001 — internal state checked

    def test_route_answers_429_with_retry_after(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Over the limit: 429 rate_limited and Retry-After."""
        monkeypatch.setattr(registration_router, "public_limiter", RateLimiter(2))

        codes = [client.get("/v1/public/registration").status_code for _ in range(3)]

        assert codes == [200, 200, 429]
        response = client.get("/v1/public/registration")
        assert response.json()["detail"]["code"] == "rate_limited"
        assert int(response.headers["Retry-After"]) >= 1


@pytest.fixture
def admin(accounts: FakeAccountRepository) -> str:
    """Return an approved administrator of the shared account store."""
    user = str(uuid.uuid4())
    accounts.accounts[user] = make_account(user, role=AccountRole.ADMIN)
    return user


_FORM = {
    "open": True,
    "closes_at": "2026-12-31T23:00:00+00:00",
    "max_accounts": 100,
    "approval_mode": "manual",
}


class TestAdminSettings:
    """GET / PUT /v1/admin/settings/registration."""

    def test_read_gives_places_and_effective_state(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        accounts: FakeAccountRepository,
        admin: str,
    ) -> None:
        """« 48 / 100 »: the admin sees the setting, the places and the state."""
        registration.settings = RegistrationSettings(open=True, max_accounts=2)
        _fill(accounts, S.PENDING, S.REJECTED)  # + the admin: 2 places taken

        response = client.get(
            "/v1/admin/settings/registration", headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["occupied"] == 2
        assert body["max_accounts"] == 2
        assert body["open"] is True
        assert body["effective"] == {"open": False, "reason": "full", "closes_at": None}

    def test_update_replaces_and_journals(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        admin: str,
    ) -> None:
        """PUT: new setting, one ``registration.update`` entry by the admin."""
        registration.settings = RegistrationSettings()  # closed, as after A007
        response = client.put(
            "/v1/admin/settings/registration", json=_FORM, headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["updated_by"] == admin
        assert registration.settings == RegistrationSettings(
            open=True,
            closes_at=datetime(2026, 12, 31, 23, 0, tzinfo=UTC),
            max_accounts=100,
            approval_mode=ApprovalMode.MANUAL,
        )
        [entry] = registration.journal.entries
        assert entry.action == "registration.update"
        assert entry.actor_id == admin
        assert entry.details["from"]["open"] is False
        assert entry.details["to"]["max_accounts"] == 100

    def test_same_value_again_is_not_journaled(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        admin: str,
    ) -> None:
        """Saving the form twice: one journal entry."""
        for _ in range(2):
            client.put(
                "/v1/admin/settings/registration",
                json=_FORM,
                headers=auth_headers(admin),
            )

        assert len(registration.journal.entries) == 1

    def test_no_date_and_no_cap(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        admin: str,
    ) -> None:
        """``null`` for the date (« pas de date ») and for the cap."""
        form = {**_FORM, "closes_at": None, "max_accounts": None}

        response = client.put(
            "/v1/admin/settings/registration", json=form, headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert registration.settings.closes_at is None
        assert registration.settings.max_accounts is None

    @pytest.mark.parametrize(
        "change",
        [
            {"max_accounts": 0},
            {"max_accounts": 100_001},
            {"approval_mode": "everybody"},
            {"closes_at": "2026-12-31T23:00:00"},  # no time zone
            {"open": None},
        ],
    )
    def test_invalid_form_is_refused(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        admin: str,
        change: dict,
    ) -> None:
        """422 and nothing changed."""
        response = client.put(
            "/v1/admin/settings/registration",
            json={**_FORM, **change},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert registration.journal.entries == []

    @pytest.mark.parametrize("missing", ["closes_at", "max_accounts", "approval_mode"])
    def test_every_field_is_required(
        self, client: TestClient, admin: str, missing: str
    ) -> None:
        """A forgotten field is refused, never reset to its default."""
        form = {k: v for k, v in _FORM.items() if k != missing}

        response = client.put(
            "/v1/admin/settings/registration", json=form, headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    @pytest.mark.parametrize("method", ["get", "put"])
    def test_users_are_refused(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        accounts: FakeAccountRepository,
        method: str,
    ) -> None:
        """An approved user who is not an administrator: 403 admin_only."""
        user = str(uuid.uuid4())
        accounts.accounts[user] = make_account(user)

        response = client.request(
            method,
            "/v1/admin/settings/registration",
            json=_FORM,
            headers=auth_headers(user),
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "admin_only"
        assert registration.journal.entries == []

    def test_token_required(self, client: TestClient) -> None:
        """No token: 401."""
        response = client.get("/v1/admin/settings/registration")

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
