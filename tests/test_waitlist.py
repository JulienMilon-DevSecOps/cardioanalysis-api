"""Waiting list: the address check, the public route, the administration, the sending.

No database: list, accounts, setting and journal are in-memory fakes
(``tests/fakes.py``); ``registration`` (open) and ``mailer`` are installed by
``tests/conftest.py``. Test addresses use the reserved domain example.com.
"""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts, get_waitlist, get_waitlist_opener
from app.main import app
from app.routers import registration as registration_router
from app.services.accounts import AccountRole
from app.services.rate_limit import RateLimiter
from app.services.registration import RegistrationSettings
from app.services.waitlist import normalize_email, send_reopening
from tests.fakes import (
    FakeAccountRepository,
    FakeMailer,
    FakeRegistrationRepository,
    FakeWaitlistRepository,
    make_account,
)
from tests.tokens import auth_headers

CLOSED = RegistrationSettings()
OPEN = RegistrationSettings(open=True)
JOIN = "/v1/public/waitlist"


@pytest.fixture
def waitlist() -> Iterator[FakeWaitlistRepository]:
    """Install an empty waiting list (also used by the sending after the response)."""
    fake = FakeWaitlistRepository()
    app.dependency_overrides[get_waitlist] = lambda: fake
    app.dependency_overrides[get_waitlist_opener] = lambda: fake.opened
    yield fake
    app.dependency_overrides.pop(get_waitlist, None)
    app.dependency_overrides.pop(get_waitlist_opener, None)


@pytest.fixture
def closed(registration: FakeRegistrationRepository) -> FakeRegistrationRepository:
    """Close registration, as after migration A007."""
    registration.settings = CLOSED
    return registration


@pytest.fixture
def accounts(registration: FakeRegistrationRepository) -> Iterator:
    """Account store shared with the registration fake (places counted there)."""
    app.dependency_overrides[get_accounts] = lambda: registration.accounts
    yield registration.accounts
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def admin(accounts: FakeAccountRepository) -> str:
    """Return an approved administrator."""
    user = str(uuid.uuid4())
    accounts.accounts[user] = make_account(user, role=AccountRole.ADMIN)
    return user


def _join(client: TestClient, email: str = "alice@example.com", **extra):
    return client.post(JOIN, json={"email": email, "consent": True, **extra})


class TestNormalizeEmail:
    """normalize_email: trimmed, lower case, deliberately simple check."""

    def test_trims_and_lowers(self) -> None:
        """The same person always gives the same key."""
        assert (
            normalize_email("  Alice.Martin@Example.COM ") == "alice.martin@example.com"
        )

    @pytest.mark.parametrize(
        "value",
        ["a.b+beta@mail.example.fr", "a_b-c@sub.my-domain.co", "élise@exemple.fr"],
    )
    def test_accepts_ordinary_addresses(self, value: str) -> None:
        """Dots, plus, dashes, accents: kept as typed, in lower case."""
        assert normalize_email(value) == value.lower()

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "alice",
            "alice@",
            "@example.com",
            "alice@example",
            "alice@@example.com",
            "alice smith@example.com",
            "alice@example.com\r\nBcc: eve@example.com",
            "alice\x00@example.com",
            "a" * 65 + "@example.com",
            "alice@" + "b" * 250 + ".com",
            "<alice@example.com>",
            "Alice <alice@example.com>",
            "alice@example.com, eve@example.com",
            '"alice"@example.com',
            "alice@[127.0.0.1]",
            "alice@-example.com",
            "alice@exa_mple.com",
            "alice@example.c0m",
        ],
    )
    def test_refuses_what_is_not_an_address(self, value: str) -> None:
        """No header injection, no control character, sane lengths."""
        with pytest.raises(ValueError, match="not an e-mail address"):
            normalize_email(value)


class TestJoin:
    """POST /v1/public/waitlist: no token, same answer every time."""

    def test_closed_accepts_and_stores_normalized(
        self, client: TestClient, closed, waitlist: FakeWaitlistRepository
    ) -> None:
        """202 accepted; the address is kept trimmed and in lower case."""
        response = _join(client, " Alice@Example.com ")

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"status": "accepted"}
        assert list(waitlist.rows) == ["alice@example.com"]

    def test_same_answer_for_a_known_address(
        self, client: TestClient, closed, waitlist: FakeWaitlistRepository
    ) -> None:
        """No enumeration: new and known addresses get the same code and body."""
        first = _join(client)
        second = _join(client, "ALICE@example.com")

        assert (first.status_code, first.json()) == (second.status_code, second.json())
        assert len(waitlist.rows) == 1

    def test_asking_again_renews_the_consent(
        self, client: TestClient, closed, waitlist: FakeWaitlistRepository
    ) -> None:
        """The retention starts again from the last request."""
        _join(client)
        before = waitlist.rows["alice@example.com"].consent_at
        _join(client)
        assert waitlist.rows["alice@example.com"].consent_at >= before

    def test_full_beta_accepts(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        waitlist: FakeWaitlistRepository,
    ) -> None:
        """Full: the site offers the list too."""
        registration.settings = RegistrationSettings(open=True, max_accounts=1)
        user = str(uuid.uuid4())
        registration.accounts.accounts[user] = make_account(user)

        assert _join(client).status_code == status.HTTP_202_ACCEPTED
        assert "alice@example.com" in waitlist.rows

    def test_open_refuses_and_stores_nothing(
        self, client: TestClient, waitlist: FakeWaitlistRepository
    ) -> None:
        """Open: 409 registration_open, the site shows the registration instead."""
        response = _join(client)

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "registration_open"
        assert waitlist.rows == {}

    def test_full_list_gives_the_same_answer(
        self, client: TestClient, closed, waitlist: FakeWaitlistRepository
    ) -> None:
        """List full: same 202, the address is not added (logged, without it)."""
        waitlist.max_entries = 1
        _join(client, "alice@example.com")

        response = _join(client, "bob@example.com")

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"status": "accepted"}
        assert list(waitlist.rows) == ["alice@example.com"]

    @pytest.mark.parametrize(
        "body",
        [
            {"email": "alice@example.com"},
            {"email": "alice@example.com", "consent": False},
            {"email": "alice@example.com", "consent": "yes"},
            {"email": "alice@example.com", "consent": None},
            {"email": "not-an-address", "consent": True},
            {"consent": True},
        ],
    )
    def test_invalid_body_is_422(
        self, client: TestClient, closed, waitlist: FakeWaitlistRepository, body: dict
    ) -> None:
        """Consent missing or not true, or a bad address: 422, nothing stored."""
        assert client.post(JOIN, json=body).status_code == 422
        assert waitlist.rows == {}

    def test_rate_limited_with_the_other_public_routes(
        self,
        client: TestClient,
        closed,
        waitlist: FakeWaitlistRepository,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """One count per address for every /v1/public route."""
        monkeypatch.setattr(registration_router, "public_limiter", RateLimiter(2))

        assert client.get("/v1/public/registration").status_code == 200
        assert _join(client).status_code == 202
        response = _join(client, "bob@example.com")

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert response.json()["detail"]["code"] == "rate_limited"
        assert "bob@example.com" not in waitlist.rows


class TestAdminList:
    """GET and DELETE /v1/admin/waitlist."""

    def test_count_and_export(
        self, client: TestClient, admin: str, waitlist: FakeWaitlistRepository
    ) -> None:
        """The administrator sees how many, and which addresses."""
        waitlist.add("bob@example.com")
        waitlist.add("alice@example.com")

        response = client.get("/v1/admin/waitlist", headers=auth_headers(admin))

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["count"] == 2
        assert body["retention_days"] == 365
        assert {e["email"] for e in body["entries"]} == {
            "alice@example.com",
            "bob@example.com",
        }
        assert all(e["notified_at"] is None for e in body["entries"])

    def test_reserved_to_administrators(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        waitlist: FakeWaitlistRepository,
    ) -> None:
        """An approved user who is not an administrator: 403 admin_only."""
        user = str(uuid.uuid4())
        accounts.accounts[user] = make_account(user)
        headers = auth_headers(user)

        assert client.get("/v1/admin/waitlist", headers=headers).status_code == 403
        notify = client.post("/v1/admin/waitlist/notify", headers=headers)
        assert notify.json()["detail"]["code"] == "admin_only"
        delete = client.delete("/v1/admin/waitlist/a@example.com", headers=headers)
        assert delete.status_code == 403

    def test_delete_one_address_without_journaling_it(
        self, client: TestClient, admin: str, waitlist: FakeWaitlistRepository
    ) -> None:
        """Deletion on request: 204, journaled without the address; then 404."""
        waitlist.add("alice@example.com")
        url = "/v1/admin/waitlist/Alice@Example.com"

        assert client.delete(url, headers=auth_headers(admin)).status_code == 204
        assert waitlist.rows == {}
        [entry] = waitlist.journal.entries
        assert (entry.action, entry.target, entry.details) == (
            "waitlist.delete",
            None,
            {},
        )
        again = client.delete(url, headers=auth_headers(admin))
        assert again.status_code == status.HTTP_404_NOT_FOUND
        assert again.json()["detail"]["code"] == "not_found"

    def test_delete_bad_address_is_404(
        self, client: TestClient, admin: str, waitlist: FakeWaitlistRepository
    ) -> None:
        """Not an address: simply not in the list."""
        response = client.delete(
            "/v1/admin/waitlist/nothing", headers=auth_headers(admin)
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND


class TestNotify:
    """POST /v1/admin/waitlist/notify: open only, then send and delete."""

    def test_sends_then_deletes(
        self,
        client: TestClient,
        admin: str,
        waitlist: FakeWaitlistRepository,
        mailer: FakeMailer,
    ) -> None:
        """202 with the count; one e-mail per address; the list is empty."""
        waitlist.add("alice@example.com")
        waitlist.add("bob@example.com")

        response = client.post("/v1/admin/waitlist/notify", headers=auth_headers(admin))

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"queued": 2}
        assert sorted(m.to for m in mailer.sent) == [
            "alice@example.com",
            "bob@example.com",
        ]
        assert {m.subject for m in mailer.sent} == {
            "Les inscriptions à la bêta cardioanalysis sont ouvertes"
        }
        assert waitlist.rows == {}
        [entry] = waitlist.journal.entries
        assert (entry.action, entry.actor_id, entry.details) == (
            "waitlist.notify",
            admin,
            {"queued": 2},
        )

    def test_empty_list_sends_nothing(
        self,
        client: TestClient,
        admin: str,
        waitlist: FakeWaitlistRepository,
        mailer: FakeMailer,
    ) -> None:
        """Nobody waits: 202 queued 0, nothing journaled."""
        response = client.post("/v1/admin/waitlist/notify", headers=auth_headers(admin))

        assert response.json() == {"queued": 0}
        assert mailer.sent == []
        assert waitlist.journal.entries == []

    def test_failed_addresses_stay_for_the_next_notify(
        self,
        client: TestClient,
        admin: str,
        waitlist: FakeWaitlistRepository,
        mailer: FakeMailer,
    ) -> None:
        """SMTP refuses: the address is released, the next notify retries it."""
        waitlist.add("alice@example.com")
        mailer.fail = True

        client.post("/v1/admin/waitlist/notify", headers=auth_headers(admin))

        assert waitlist.rows["alice@example.com"].notified_at is None
        mailer.fail = False
        response = client.post("/v1/admin/waitlist/notify", headers=auth_headers(admin))
        assert response.json() == {"queued": 1}
        assert [m.to for m in mailer.sent] == ["alice@example.com"]
        assert waitlist.rows == {}

    @pytest.mark.parametrize(
        ("settings", "code"),
        [
            (CLOSED, "registration_closed"),
            (RegistrationSettings(open=True, max_accounts=1), "registration_full"),
        ],
    )
    def test_refused_unless_registration_is_open(
        self,
        client: TestClient,
        registration: FakeRegistrationRepository,
        admin: str,
        waitlist: FakeWaitlistRepository,
        mailer: FakeMailer,
        settings: RegistrationSettings,
        code: str,
    ) -> None:
        """Closed or full (the admin holds the only place): 409, nothing claimed."""
        registration.settings = settings
        waitlist.add("alice@example.com")

        response = client.post("/v1/admin/waitlist/notify", headers=auth_headers(admin))

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == code
        assert mailer.sent == []
        assert waitlist.rows["alice@example.com"].notified_at is None

    def test_mailer_not_configured_is_503(
        self,
        client: TestClient,
        admin: str,
        waitlist: FakeWaitlistRepository,
        mailer: FakeMailer,
    ) -> None:
        """No SMTP: 503 mailer_unavailable, the addresses are not claimed."""
        mailer.configured = False
        waitlist.add("alice@example.com")

        response = client.post("/v1/admin/waitlist/notify", headers=auth_headers(admin))

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"]["code"] == "mailer_unavailable"
        assert waitlist.rows["alice@example.com"].notified_at is None


class TestSendReopening:
    """send_reopening: after the response, never raises, no address in the logs."""

    def test_logs_counts_only(self, caplog: pytest.LogCaptureFixture) -> None:
        """One sent, one failed: counts in the log, no address."""
        waitlist = FakeWaitlistRepository()
        waitlist.add("alice@example.com")
        waitlist.add("bob@example.com")
        emails = waitlist.claim(actor_id="x")

        class HalfMailer(FakeMailer):
            def send(self, email) -> None:
                self.fail = email.to.startswith("bob")
                super().send(email)

        with caplog.at_level(logging.INFO):
            result = send_reopening(
                emails, mailer=HalfMailer(), open_waitlist=waitlist.opened
            )

        assert result == (1, 1)
        assert list(waitlist.rows) == ["bob@example.com"]
        assert "example.com" not in caplog.text
        assert "1 sent, 1 failed" in caplog.text

    def test_database_down_does_not_raise(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No connection after the response: logged, claims retried later."""

        @contextmanager
        def broken():
            raise OSError("connection refused")
            yield  # pragma: no cover

        result = send_reopening(
            ["alice@example.com"], mailer=FakeMailer(), open_waitlist=broken
        )

        assert result == (0, 0)
        assert "interrupted: OSError" in caplog.text
