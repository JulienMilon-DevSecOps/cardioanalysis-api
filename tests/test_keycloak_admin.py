"""Unit tests of ``KeycloakAdmin``: requests sent, token cache, answers, secrecy.

``urllib.request.urlopen`` is replaced by a scripted fake: no network.
"""

import io
import json
import urllib.error
import urllib.parse

import pytest

from app.services import keycloak_admin
from app.services.keycloak_admin import (
    AuthAdminError,
    AuthAdminUnavailableError,
    KeycloakAdmin,
    shared_keycloak_admin,
)

_ISSUER = "https://kc.test/realms/demo"
_SECRET = "client-secret-must-never-leak"  # noqa: S105
_USER = "8f14e45f-ceea-467f-a9b0-5c2f1e7a0d11"
_USERS_URL = f"https://kc.test/admin/realms/demo/users/{_USER}"
_TOKEN_URL = f"{_ISSUER}/protocol/openid-connect/token"


class _Response(io.BytesIO):
    """Minimal answer of urlopen, usable as a context manager."""


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("url", code, "error", {}, io.BytesIO(b"{}"))


class FakeKeycloak:
    """Scripted urlopen: token endpoint plus queued admin answers."""

    def __init__(self, *admin_answers: object, token_lifetime: int = 300) -> None:
        """Queue the admin answers (bytes, or an exception to raise)."""
        self.admin_answers = list(admin_answers)
        self.token_lifetime = token_lifetime
        self.requests: list[urllib.request.Request] = []
        self.tokens_issued = 0

    def __call__(self, request, timeout):  # noqa: ARG002
        """Answer like urlopen: a token, or the next queued admin answer."""
        self.requests.append(request)
        if request.full_url == _TOKEN_URL:
            self.tokens_issued += 1
            body = {
                "access_token": f"svc-token-{self.tokens_issued}",
                "expires_in": self.token_lifetime,
            }
            return _Response(json.dumps(body).encode())
        answer = self.admin_answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)

    def admin_requests(self) -> list[urllib.request.Request]:
        """Return the requests sent to the admin API (token requests excluded)."""
        return [r for r in self.requests if r.full_url != _TOKEN_URL]


@pytest.fixture
def client() -> KeycloakAdmin:
    """Return a configured client (no request sent yet)."""
    return KeycloakAdmin(_ISSUER, "cardioanalysis-admin", _SECRET, timeout=3)


def _install(monkeypatch: pytest.MonkeyPatch, fake: FakeKeycloak) -> FakeKeycloak:
    monkeypatch.setattr(keycloak_admin.urllib.request, "urlopen", fake)
    return fake


class TestRequests:
    """What is sent to Keycloak."""

    def test_token_request_uses_client_credentials(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """The service account token comes from a client_credentials grant."""
        fake = _install(monkeypatch, FakeKeycloak(b""))
        client.delete_user(_USER)
        token_request = fake.requests[0]
        assert token_request.full_url == _TOKEN_URL
        assert token_request.get_method() == "POST"
        form = urllib.parse.parse_qs(token_request.data.decode())
        assert form == {
            "grant_type": ["client_credentials"],
            "client_id": ["cardioanalysis-admin"],
            "client_secret": [_SECRET],
        }

    def test_delete_sends_delete_with_the_service_token(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """DELETE on the admin URL, derived from the issuer, bearer token."""
        fake = _install(monkeypatch, FakeKeycloak(b""))
        assert client.delete_user(_USER) is True
        (request,) = fake.admin_requests()
        assert request.get_method() == "DELETE"
        assert request.full_url == _USERS_URL
        assert request.get_header("Authorization") == "Bearer svc-token-1"

    def test_logout_posts_on_the_logout_route(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """Ending the sessions is a POST on .../users/{id}/logout."""
        fake = _install(monkeypatch, FakeKeycloak(b""))
        client.logout(_USER)
        (request,) = fake.admin_requests()
        assert request.get_method() == "POST"
        assert request.full_url == f"{_USERS_URL}/logout"

    def test_user_id_is_escaped_in_the_url(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """An id cannot change the path (defense in depth: ids are UUIDs)."""
        fake = _install(monkeypatch, FakeKeycloak(b""))
        client.delete_user("../../roles")
        (request,) = fake.admin_requests()
        assert request.full_url.endswith("/users/..%2F..%2Froles")


class TestAnswers:
    """How Keycloak's answers are read."""

    def test_get_user_reads_status_first_name_and_email(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """enabled, emailVerified, firstName and email are read.

        The email is only used to send an e-mail at once: the API never stores it.
        """
        body = {
            "id": _USER,
            "enabled": True,
            "emailVerified": False,
            "firstName": "Bob",
            "email": "bob@example.com",
        }
        _install(monkeypatch, FakeKeycloak(json.dumps(body).encode()))
        user = client.get_user(_USER)
        assert user is not None
        assert (user.user_id, user.enabled, user.email_verified, user.first_name) == (
            _USER,
            True,
            False,
            "Bob",
        )
        assert user.email == "bob@example.com"

    def test_unknown_user(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """A 404 means unknown: None for get_user, False for delete_user."""
        _install(monkeypatch, FakeKeycloak(_http_error(404), _http_error(404)))
        assert client.get_user(_USER) is None
        assert client.delete_user(_USER) is False

    def test_bad_json_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """An unreadable user answer raises AuthAdminError."""
        _install(monkeypatch, FakeKeycloak(b"not json"))
        with pytest.raises(AuthAdminError):
            client.get_user(_USER)


class TestTokenCache:
    """The service account token is reused, renewed when needed."""

    def test_token_is_reused(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """Three calls, one token request."""
        fake = _install(monkeypatch, FakeKeycloak(b"", b"", b""))
        for _ in range(3):
            client.logout(_USER)
        assert fake.tokens_issued == 1

    def test_short_lived_token_is_renewed(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """A token within the safety margin of its expiry is not reused."""
        fake = _install(monkeypatch, FakeKeycloak(b"", b"", token_lifetime=10))
        client.logout(_USER)
        client.logout(_USER)
        assert fake.tokens_issued == 2  # noqa: PLR2004

    def test_401_renews_the_token_once(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """A token revoked on Keycloak's side: renewed, then the call succeeds."""
        fake = _install(monkeypatch, FakeKeycloak(_http_error(401), b""))
        assert client.delete_user(_USER) is True
        assert fake.tokens_issued == 2  # noqa: PLR2004
        assert fake.admin_requests()[-1].get_header("Authorization") == (
            "Bearer svc-token-2"
        )

    def test_second_401_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """Two 401 in a row (rights removed): AuthAdminError, no loop."""
        _install(monkeypatch, FakeKeycloak(_http_error(401), _http_error(401)))
        with pytest.raises(AuthAdminError, match="401"):
            client.delete_user(_USER)

    def test_bad_token_answer_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin
    ) -> None:
        """A token answer without access_token raises AuthAdminError."""

        def fake_urlopen(request, timeout):  # noqa: ARG001
            return _Response(b'{"error": "nope"}')

        monkeypatch.setattr(keycloak_admin.urllib.request, "urlopen", fake_urlopen)
        with pytest.raises(AuthAdminError, match="token"):
            client.logout(_USER)


class TestFailuresAndSecrecy:
    """Failures raise AuthAdminError; the secret never leaks."""

    @pytest.mark.parametrize(
        "error",
        [
            _http_error(500),
            _http_error(403),
            urllib.error.URLError("connection refused"),
            TimeoutError(),
        ],
    )
    def test_admin_failures_carry_no_secret(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin, error: Exception
    ) -> None:
        """Status or error type only; no secret, no token, no chained cause."""
        _install(monkeypatch, FakeKeycloak(error))
        with pytest.raises(AuthAdminError) as info:
            client.delete_user(_USER)
        assert _SECRET not in str(info.value)
        assert "svc-token" not in str(info.value)
        assert info.value.__cause__ is None

    @pytest.mark.parametrize(
        "error", [_http_error(401), urllib.error.URLError("refused")]
    )
    def test_token_failures_carry_no_secret(
        self, monkeypatch: pytest.MonkeyPatch, client: KeycloakAdmin, error: Exception
    ) -> None:
        """A refused or unreachable token endpoint: no secret in the error."""

        def fake_urlopen(request, timeout):  # noqa: ARG001
            raise error

        monkeypatch.setattr(keycloak_admin.urllib.request, "urlopen", fake_urlopen)
        with pytest.raises(AuthAdminError) as info:
            client.logout(_USER)
        assert _SECRET not in str(info.value)
        assert info.value.__cause__ is None

    @pytest.mark.parametrize(
        ("issuer", "secret"),
        [
            (_ISSUER, ""),
            ("", _SECRET),
            ("file:///etc/passwd", _SECRET),
            ("https://kc.test/no-realm-here", _SECRET),
        ],
    )
    def test_not_configured(self, issuer: str, secret: str) -> None:
        """Missing secret or unusable issuer: refused before sending anything."""
        client = KeycloakAdmin(issuer, "cardioanalysis-admin", secret)
        with pytest.raises(AuthAdminUnavailableError):
            client.ensure_configured()
        with pytest.raises(AuthAdminUnavailableError):
            client.get_user(_USER)


def test_shared_client_is_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    """One client per process, so its token cache is shared by requests."""
    monkeypatch.setattr(keycloak_admin, "_shared", None)
    first = shared_keycloak_admin()
    assert shared_keycloak_admin() is first
