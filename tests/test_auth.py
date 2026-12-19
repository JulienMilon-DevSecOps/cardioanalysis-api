"""Unit tests for the authentication layer (token verification + GET /v1/me).

Pure unit tests: access tokens are signed with a throwaway RSA key and checked
against a fake JWKS (``tests/tokens.py``, installed by ``tests/conftest.py``),
so no Keycloak is involved; the database lookup is replaced by an in-memory
fake. User ids are random test UUIDs, unrelated to any real account.
"""

import base64
import hashlib
import hmac
import json
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi import status
from fastapi.testclient import TestClient

from app.auth import dependency as auth_dependency
from app.dependencies import get_accounts
from app.main import app
from app.routers import auth as auth_router
from tests import tokens
from tests.fakes import FakeAccountRepository, make_account

_USER_WITH_PROFILE_ID = str(uuid.uuid4())
_USER_WITHOUT_PROFILE_ID = str(uuid.uuid4())


def _make_token(sub: str = _USER_WITHOUT_PROFILE_ID, **overrides: object) -> str:
    return tokens.make_token(sub, **overrides)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


@pytest.fixture(autouse=True)
def _approved_accounts():
    """Give both test users an approved account (accounts are tested elsewhere)."""
    fake = FakeAccountRepository(
        make_account(_USER_WITH_PROFILE_ID), make_account(_USER_WITHOUT_PROFILE_ID)
    )
    app.dependency_overrides[get_accounts] = lambda: fake
    yield
    app.dependency_overrides.pop(get_accounts, None)


class _FakeRepository:
    """Minimal stand-in for HRVRepository — no real database involved."""

    def __init__(self, profile: dict | None) -> None:
        """Store the canned profile this fake should return."""
        self._profile = profile

    def __enter__(self) -> "_FakeRepository":
        """Support the ``with get_repository() as repo:`` usage."""
        return self

    def __exit__(self, *exc_info: object) -> bool:
        """No-op exit — nothing to close on a fake connection."""
        return False

    def load_user_profile(self, user_id: str) -> dict | None:  # noqa: ARG002
        """Return the canned profile regardless of the requested user_id."""
        return self._profile


@pytest.fixture
def no_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make /me resolve a user with no row in user_profiles."""
    monkeypatch.setattr(auth_router, "get_repository", lambda: _FakeRepository(None))


@pytest.fixture
def with_profile(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Make /me resolve a user with an existing (fake) user_profiles row."""
    profile = {
        "primary_protocol": "orthostatic",
        "sex": "M",
        "birth_year": 1995,
        "height_cm": 192.0,
        "hr_max": None,
        "hr_rest": 55,
        "weight_kg": 78.0,
        "load_method": "hrv",
        "hr_max_source": None,
    }
    monkeypatch.setattr(auth_router, "get_repository", lambda: _FakeRepository(profile))
    return profile


class TestGetCurrentUser:
    """Unit tests for the token verification dependency, exercised via GET /v1/me."""

    def test_missing_authorization_header(
        self, client: TestClient, no_profile: None
    ) -> None:
        """No Authorization header at all must return 401."""
        response = client.get("/v1/me")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_header_without_bearer_prefix(
        self, client: TestClient, no_profile: None
    ) -> None:
        """A raw token without the 'Bearer ' prefix must return 401."""
        response = client.get("/v1/me", headers={"Authorization": _make_token()})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_malformed_token(self, client: TestClient, no_profile: None) -> None:
        """Something that is not a JWT must return 401."""
        response = client.get("/v1/me", headers=_bearer("not-a-jwt"))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_signed_by_another_key(self, client: TestClient, no_profile: None) -> None:
        """A token signed by a key the realm does not publish must return 401."""
        token = _make_token(key=tokens.OTHER_PRIVATE_KEY)
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_unknown_key_id(self, client: TestClient, no_profile: None) -> None:
        """A token whose kid is not in the realm's JWKS must return 401."""
        token = _make_token(key=tokens.OTHER_PRIVATE_KEY, kid="unknown-key")
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_hs256_signed_with_public_key_is_rejected(
        self, client: TestClient, no_profile: None
    ) -> None:
        """Algorithm confusion: HS256 keyed with the public key must return 401."""
        claims = jwt.decode(_make_token(), options={"verify_signature": False})
        public_pem = tokens.PRIVATE_KEY.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        header = {"alg": "HS256", "typ": "JWT", "kid": tokens.KID}
        signing_input = f"{_b64(header)}.{_b64(claims)}"
        mac = hmac.new(public_pem, signing_input.encode(), hashlib.sha256).digest()
        signature = base64.urlsafe_b64encode(mac).rstrip(b"=").decode()
        token = f"{signing_input}.{signature}"
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_unsigned_token_is_rejected(
        self, client: TestClient, no_profile: None
    ) -> None:
        """A token with alg 'none' and no signature must return 401."""
        claims = jwt.decode(_make_token(), options={"verify_signature": False})
        token = (
            f"{_b64({'alg': 'none', 'typ': 'JWT', 'kid': tokens.KID})}.{_b64(claims)}."
        )
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_expired_token(self, client: TestClient, no_profile: None) -> None:
        """A token past its exp claim (beyond the leeway) must return 401."""
        token = _make_token(exp=int(time.time()) - 60)
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_wrong_issuer_is_rejected(
        self, client: TestClient, no_profile: None
    ) -> None:
        """A token from another realm must return 401."""
        token = _make_token(iss="https://keycloak.test/realms/other")
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_wrong_audience_is_rejected(
        self, client: TestClient, no_profile: None
    ) -> None:
        """A token not meant for this API (e.g. an ID token) must return 401."""
        token = _make_token(aud="cardioanalysis-web")
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("claim", ["exp", "iat", "sub", "aud"])
    def test_missing_required_claim(
        self, client: TestClient, no_profile: None, claim: str
    ) -> None:
        """A token without one of the required claims must return 401."""
        token = _make_token(omit=(claim,))
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("typ", ["ID", "Refresh", None])
    def test_not_an_access_token(
        self, client: TestClient, no_profile: None, typ: str | None
    ) -> None:
        """Only access tokens (typ Bearer) are accepted."""
        token = _make_token(typ=typ) if typ else _make_token(omit=("typ",))
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_keycloak_unreachable_returns_503(
        self, client: TestClient, no_profile: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Keys that cannot be fetched are an outage (503), not a bad token."""
        monkeypatch.setattr(
            auth_dependency, "_jwks_client", tokens.FakeJWKSClient(unreachable=True)
        )
        response = client.get("/v1/me", headers=_bearer(_make_token()))
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"]["code"] == "auth_unavailable"

    def test_keycloak_not_configured_returns_503(
        self, client: TestClient, no_profile: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without KEYCLOAK_ISSUER, no token can be verified: 503."""
        monkeypatch.setattr(auth_dependency, "KEYCLOAK_ISSUER", "")
        monkeypatch.setattr(auth_dependency, "_jwks_client", None)
        response = client.get("/v1/me", headers=_bearer(_make_token()))
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

    def test_jwks_client_built_from_issuer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The JWKS URL is derived from the issuer, and the client is reused."""
        monkeypatch.setattr(auth_dependency, "_jwks_client", None)
        client = auth_dependency._get_jwks_client()
        assert client.uri == f"{tokens.ISSUER}/protocol/openid-connect/certs"
        assert auth_dependency._get_jwks_client() is client

    def test_valid_token_without_profile(
        self, client: TestClient, no_profile: None
    ) -> None:
        """A valid token for a user with no profile row returns profile: null."""
        token = _make_token(sub=_USER_WITHOUT_PROFILE_ID)
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["id"] == _USER_WITHOUT_PROFILE_ID
        assert body["email"] == f"{_USER_WITHOUT_PROFILE_ID}@example.com"
        assert "role" not in body
        assert body["profile"] is None

    def test_valid_token_with_profile(
        self, client: TestClient, with_profile: dict
    ) -> None:
        """A valid token for a user with a profile row returns it enriched."""
        token = _make_token(sub=_USER_WITH_PROFILE_ID)
        response = client.get("/v1/me", headers=_bearer(token))
        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["id"] == _USER_WITH_PROFILE_ID
        profile = body["profile"]
        assert profile["hr_max_used"] is not None
        assert profile["hr_max_source"] == "tanaka"
        assert {k: profile[k] for k in with_profile if k != "hr_max_source"} == {
            k: v for k, v in with_profile.items() if k != "hr_max_source"
        }
        assert body["account"] == {
            "status": "approved",
            "role": "user",
            "display_name": "Test",
            "onboarding_completed": False,
        }
