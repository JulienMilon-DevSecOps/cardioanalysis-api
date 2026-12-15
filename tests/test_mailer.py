"""Unit tests of the e-mails: SMTP mailer, templates, notifications and routes.

No SMTP server: ``smtplib`` is replaced by a recorder, and the routes use the
in-memory ``FakeMailer`` installed by ``tests/conftest.py``. Keycloak is the
``FakeAuthAdmin`` of conftest. User ids are random test UUIDs; addresses use
``example.com``.
"""

import logging
import smtplib
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts, get_audit_log
from app.main import app
from app.routers import auth as auth_router
from app.services import mail_templates, notifications
from app.services import mailer as mailer_module
from app.services.accounts import AccountRole, AccountStatus
from app.services.mailer import (
    Email,
    MailerUnavailableError,
    SmtpMailer,
    SmtpSettings,
    build_message,
)
from tests.fakes import (
    FakeAccountRepository,
    FakeAuditRepository,
    FakeAuthAdmin,
    FakeMailer,
    make_account,
)
from tests.tokens import auth_headers

_SECRET = "not-a-real-password"  # noqa: S105 — fake value for the tests
_EMAIL = Email(to="user@example.com", subject="Sujet", text="Texte", html="<p>H</p>")


def _settings(**changes) -> SmtpSettings:
    values = {
        "host": "smtp.example.com",
        "port": 465,
        "security": "ssl",
        "user": "no-reply@example.com",
        "password": _SECRET,
        "sender": "no-reply@example.com",
        "reply_to": "contact@example.com",
    }
    values.update(changes)
    return SmtpSettings(**values)


# ── SMTP mailer ───────────────────────────────────────────────────────────────


class _Recorder:
    """Stands in for smtplib.SMTP / SMTP_SSL and records the calls."""

    instances: list["_Recorder"] = []

    def __init__(self, host: str, port: int, **kwargs: object) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[str] = []
        self.messages: list = []
        _Recorder.instances.append(self)

    def __enter__(self) -> "_Recorder":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        self.calls.append("quit")
        return False

    def starttls(self, **kwargs: object) -> None:  # noqa: ARG002
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:  # noqa: ARG002
        self.calls.append("login")

    def send_message(self, message) -> None:
        self.calls.append("send")
        self.messages.append(message)


class _SslRecorder(_Recorder):
    pass


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[_Recorder]:
    """Replace smtplib's clients by recorders."""
    _Recorder.instances = []
    monkeypatch.setattr(mailer_module.smtplib, "SMTP", _Recorder)
    monkeypatch.setattr(mailer_module.smtplib, "SMTP_SSL", _SslRecorder)
    return _Recorder


class TestSmtpMailer:
    """Connection modes, refusals and message headers."""

    @pytest.mark.parametrize(
        "settings",
        [
            _settings(host=""),
            _settings(sender=""),
            _settings(security="tls"),
            _settings(security="none", port=1025),
        ],
        ids=["no-host", "no-sender", "unknown-mode", "password-in-clear"],
    )
    def test_unusable_settings(self, smtp: type[_Recorder], settings) -> None:
        """Missing or unsafe settings: nothing is sent, no connection is opened."""
        with pytest.raises(MailerUnavailableError) as exc:
            SmtpMailer(settings).send(_EMAIL)

        assert _SECRET not in str(exc.value)
        assert smtp.instances == []

    def test_ssl(self, smtp: type[_Recorder]) -> None:
        """ssl: TLS connection from the start, login, one message."""
        SmtpMailer(_settings()).send(_EMAIL)

        (client,) = smtp.instances
        assert isinstance(client, _SslRecorder)
        assert (client.host, client.port) == ("smtp.example.com", 465)
        assert client.kwargs["context"] is not None
        assert client.calls == ["login", "send", "quit"]

    def test_starttls(self, smtp: type[_Recorder]) -> None:
        """starttls: TLS is set up before the login."""
        SmtpMailer(_settings(security="starttls", port=587)).send(_EMAIL)

        (client,) = smtp.instances
        assert not isinstance(client, _SslRecorder)
        assert client.calls == ["starttls", "login", "send", "quit"]

    def test_none_for_mailpit(self, smtp: type[_Recorder]) -> None:
        """None (local Mailpit): no TLS and no login."""
        SmtpMailer(_settings(security="none", port=1025, user="", password="")).send(
            _EMAIL
        )

        (client,) = smtp.instances
        assert client.calls == ["send", "quit"]

    def test_password_is_not_in_the_settings_repr(self) -> None:
        """Printing the settings never shows the password."""
        assert _SECRET not in repr(_settings())


class TestBuildMessage:
    """Headers and parts of the MIME message."""

    def test_headers(self) -> None:
        """Sender with name, reply address, no automatic replies."""
        message = build_message(_EMAIL, _settings())

        assert message["From"] == "cardioanalysis <no-reply@example.com>"
        assert message["To"] == "user@example.com"
        assert message["Reply-To"] == "contact@example.com"
        assert message["Auto-Submitted"] == "auto-generated"
        assert message["Message-ID"].endswith("@example.com>")
        assert message["Date"]

    def test_text_and_html_parts(self) -> None:
        """A plain text part and its HTML alternative."""
        message = build_message(_EMAIL, _settings())

        assert message.get_content_type() == "multipart/alternative"
        types = [part.get_content_type() for part in message.iter_parts()]
        assert types == ["text/plain", "text/html"]

    def test_no_reply_to_when_not_set(self) -> None:
        """Without MAIL_REPLY_TO, no Reply-To header."""
        assert build_message(_EMAIL, _settings(reply_to=""))["Reply-To"] is None


# ── Templates ─────────────────────────────────────────────────────────────────


class TestTemplates:
    """French content, escaping and links."""

    def test_display_name_is_escaped_in_html(self) -> None:
        """A display name cannot inject HTML."""
        content = mail_templates.account_approved("<b>Alice</b>", "https://example.com")

        assert "<b>Alice</b>" not in content.html
        assert "&lt;b&gt;Alice&lt;/b&gt;" in content.html
        assert "<b>Alice</b>" in content.text

    def test_link_only_with_a_site_address(self) -> None:
        """The button needs APP_URL."""
        with_link = mail_templates.account_approved("Alice", "https://example.com")
        without = mail_templates.account_approved("Alice", "")

        assert 'href="https://example.com"' in with_link.html
        assert "https://example.com" in with_link.text
        assert "href" not in without.html

    @pytest.mark.parametrize(
        "template",
        [mail_templates.new_request, mail_templates.account_opened_automatically],
        ids=["new-request", "opened-automatically"],
    )
    def test_subject_stays_on_one_line(self, template) -> None:
        """A display name never breaks the Subject header."""
        content = template("Alice\nBcc: x@example.com")

        assert "\n" not in content.subject
        message = build_message(
            Email("admin@example.com", content.subject, content.text, content.html),
            _settings(),
        )
        assert message["Bcc"] is None

    def test_admin_notice_escapes_the_display_name(self) -> None:
        """The automatic-approval notice cannot inject HTML either."""
        content = mail_templates.account_opened_automatically("<b>Alice</b>")

        assert "<b>Alice</b>" not in content.html
        assert "&lt;b&gt;Alice&lt;/b&gt;" in content.html

    @pytest.mark.parametrize(
        ("content", "words"),
        [
            (mail_templates.account_approved("Alice"), "compte est ouvert"),
            (mail_templates.account_rejected("Alice"), "pas été retenue"),
            (mail_templates.new_request("Alice"), "rejoindre la bêta"),
            (
                mail_templates.account_opened_automatically("Alice"),
                "validation automatique",
            ),
            (mail_templates.registration_reopened(), "effacée"),
        ],
        ids=["approved", "rejected", "new-request", "opened-automatically", "reopened"],
    )
    def test_french_content(self, content, words: str) -> None:
        """Each e-mail says what it is about, in both parts."""
        assert words in content.text
        assert words in content.html
        assert content.html.startswith("<!DOCTYPE html>")


# ── Notifications ─────────────────────────────────────────────────────────────


def _identity(email: str | None = "user@example.com") -> tuple[FakeAuthAdmin, str]:
    keycloak = FakeAuthAdmin()
    user_id = str(uuid.uuid4())
    keycloak.add(user_id, email=email)
    return keycloak, user_id


class TestNotifications:
    """Who receives what; failures never raise and never log an address."""

    def test_sent_to_the_keycloak_address(self) -> None:
        """The address is read from Keycloak when sending."""
        keycloak, user_id = _identity()
        fake = FakeMailer()

        sent = notifications.account_approved(
            user_id, "Alice", mailer=fake, auth_admin=keycloak
        )

        assert sent is True
        assert [m.to for m in fake.sent] == ["user@example.com"]
        assert fake.sent[0].subject == "Votre compte cardioanalysis est ouvert"

    def test_not_configured(self) -> None:
        """No SMTP: nothing sent, Keycloak not even asked."""
        keycloak, user_id = _identity()

        sent = notifications.account_rejected(
            user_id, "Alice", mailer=FakeMailer(configured=False), auth_admin=keycloak
        )

        assert sent is False
        assert keycloak.lookups == []

    def test_no_address(self) -> None:
        """A Keycloak user without address (or gone): nothing sent."""
        keycloak, user_id = _identity(email=None)
        fake = FakeMailer()

        assert not notifications.account_approved(
            user_id, "Alice", mailer=fake, auth_admin=keycloak
        )
        assert not notifications.account_approved(
            str(uuid.uuid4()), "Alice", mailer=fake, auth_admin=keycloak
        )
        assert fake.sent == []

    def test_keycloak_down(self, caplog: pytest.LogCaptureFixture) -> None:
        """Keycloak failing: logged, nothing raised."""
        keycloak, user_id = _identity()
        keycloak.fail = True

        with caplog.at_level(logging.ERROR):
            sent = notifications.account_approved(
                user_id, "Alice", mailer=FakeMailer(), auth_admin=keycloak
            )

        assert sent is False
        assert "address lookup failed" in caplog.text

    def test_smtp_refusal_logs_no_address(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An SMTP error is logged by type only: no address, no user id."""
        keycloak, user_id = _identity()
        fake = FakeMailer()
        fake.fail = True

        with caplog.at_level(logging.INFO):
            sent = notifications.account_approved(
                user_id, "Alice", mailer=fake, auth_admin=keycloak
            )

        assert sent is False
        assert "SMTPRecipientsRefused" in caplog.text
        assert "user@example.com" not in caplog.text
        assert user_id not in caplog.text

    def test_new_request_needs_an_admin_address(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MAIL_ADMIN_TO empty: no notification; set: one e-mail to it."""
        fake = FakeMailer()
        monkeypatch.setattr(notifications, "MAIL_ADMIN_TO", "")
        assert notifications.new_request("Alice", mailer=fake) is False

        monkeypatch.setattr(notifications, "MAIL_ADMIN_TO", "admin@example.com")
        assert notifications.new_request("Alice", mailer=fake) is True
        assert [m.to for m in fake.sent] == ["admin@example.com"]

    def test_automatic_opening_needs_an_admin_address(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same rule for the automatic-approval notice."""
        fake = FakeMailer()
        monkeypatch.setattr(notifications, "MAIL_ADMIN_TO", "")
        assert notifications.account_opened_automatically("Alice", mailer=fake) is False

        monkeypatch.setattr(notifications, "MAIL_ADMIN_TO", "admin@example.com")
        assert notifications.account_opened_automatically("Alice", mailer=fake) is True
        assert [m.subject for m in fake.sent] == ["Nouveau compte bêta ouvert : Alice"]


# ── Routes ────────────────────────────────────────────────────────────────────


@pytest.fixture
def store():
    """Fake accounts and journal installed for the request."""
    fake = FakeAccountRepository(journal=FakeAuditRepository())
    app.dependency_overrides[get_accounts] = lambda: fake
    app.dependency_overrides[get_audit_log] = lambda: fake.journal
    yield fake
    app.dependency_overrides.pop(get_accounts, None)
    app.dependency_overrides.pop(get_audit_log, None)


def _account(
    store: FakeAccountRepository,
    identity_admin: FakeAuthAdmin,
    account_status: AccountStatus = AccountStatus.PENDING,
    *,
    role: AccountRole = AccountRole.USER,
    name: str = "Alice",
) -> str:
    user_id = str(uuid.uuid4())
    store.accounts[user_id] = make_account(
        user_id,
        status=account_status,
        role=role,
        display_name=name,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    identity_admin.add(user_id, email=f"{name.lower()}@example.com")
    return user_id


@pytest.fixture
def admin(store: FakeAccountRepository, identity_admin: FakeAuthAdmin) -> str:
    """Id of an approved administrator."""
    return _account(
        store,
        identity_admin,
        AccountStatus.APPROVED,
        role=AccountRole.ADMIN,
        name="Bob",
    )


class TestAdminRoutesSendMails:
    """Approve and reject tell the user; the other actions send nothing."""

    def test_approve(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        mailer: FakeMailer,
    ) -> None:
        """Approve: « Votre compte est ouvert » to the user's address."""
        user = _account(store, identity_admin)

        response = client.post(
            f"/v1/admin/accounts/{user}/approve", headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert [(m.to, m.subject) for m in mailer.sent] == [
            ("alice@example.com", "Votre compte cardioanalysis est ouvert")
        ]

    def test_reject(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        mailer: FakeMailer,
    ) -> None:
        """Reject: « Votre demande d'accès à la bêta » to the user's address."""
        user = _account(store, identity_admin)

        client.post(f"/v1/admin/accounts/{user}/reject", headers=auth_headers(admin))

        assert [(m.to, m.subject) for m in mailer.sent] == [
            ("alice@example.com", "Votre demande d'accès à la bêta")
        ]

    def test_suspend_and_reactivate_send_nothing(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        mailer: FakeMailer,
    ) -> None:
        """Suspension and reactivation: no e-mail."""
        user = _account(store, identity_admin, AccountStatus.APPROVED)

        client.post(f"/v1/admin/accounts/{user}/suspend", headers=auth_headers(admin))
        client.post(
            f"/v1/admin/accounts/{user}/reactivate", headers=auth_headers(admin)
        )

        assert mailer.sent == []

    def test_refused_transition_sends_nothing(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        mailer: FakeMailer,
    ) -> None:
        """Approving an already approved account: 409, no e-mail."""
        user = _account(store, identity_admin, AccountStatus.APPROVED)

        response = client.post(
            f"/v1/admin/accounts/{user}/approve", headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert mailer.sent == []

    def test_bulk(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        mailer: FakeMailer,
    ) -> None:
        """Bulk approval: one e-mail per approved account, none for the others."""
        first = _account(store, identity_admin, name="Alice")
        second = _account(store, identity_admin, name="Carol")
        done = _account(store, identity_admin, AccountStatus.APPROVED, name="Dan")

        client.post(
            "/v1/admin/accounts/bulk",
            headers=auth_headers(admin),
            json={"ids": [first, second, done], "action": "approve"},
        )

        assert sorted(m.to for m in mailer.sent) == [
            "alice@example.com",
            "carol@example.com",
        ]

    def test_failed_mail_keeps_the_approval(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        admin: str,
        mailer: FakeMailer,
    ) -> None:
        """SMTP refusing the e-mail: the account is approved anyway."""
        user = _account(store, identity_admin)
        mailer.fail = True

        response = client.post(
            f"/v1/admin/accounts/{user}/approve", headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        assert store.accounts[user].status is AccountStatus.APPROVED


class _NoProfile:
    def __enter__(self):
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def load_user_profile(self, user_id: str) -> None:  # noqa: ARG002
        return None


class TestFirstCallNotifiesTheAdministrator:
    """A new pending account: « Nouvelle demande » to MAIL_ADMIN_TO."""

    @pytest.fixture(autouse=True)
    def _setup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(auth_router, "get_repository", _NoProfile)
        monkeypatch.setattr(notifications, "MAIL_ADMIN_TO", "admin@example.com")

    def test_new_account(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        mailer: FakeMailer,
    ) -> None:
        """First call: one e-mail to the administrator, with the display name."""
        user = str(uuid.uuid4())
        identity_admin.add(user, first_name="Alice", email="alice@example.com")

        client.get("/v1/me", headers=auth_headers(user))
        client.get("/v1/me", headers=auth_headers(user))

        assert [(m.to, m.subject) for m in mailer.sent] == [
            ("admin@example.com", "Nouvelle demande d'accès à la bêta : Alice")
        ]
        assert "alice@example.com" not in mailer.sent[0].text

    def test_refused_identity_sends_nothing(
        self,
        client: TestClient,
        store: FakeAccountRepository,
        identity_admin: FakeAuthAdmin,
        mailer: FakeMailer,
    ) -> None:
        """Unverified e-mail: no account, no notification."""
        user = str(uuid.uuid4())
        identity_admin.add(user, email_verified=False)

        response = client.get("/v1/me", headers=auth_headers(user))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert mailer.sent == []


def test_smtp_errors_are_exceptions() -> None:
    """The fake raises what smtplib raises (guards the fake's realism)."""
    fake = FakeMailer()
    fake.fail = True
    with pytest.raises(smtplib.SMTPException):
        fake.send(_EMAIL)
