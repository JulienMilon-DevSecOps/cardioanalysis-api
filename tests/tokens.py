"""Test signing keys and access tokens shaped like Keycloak's.

A throwaway RSA key pair is generated once per test session; a fake JWKS
client serves its public key, so token verification runs without Keycloak.
``tests/conftest.py`` installs this fake for every test (except the ones
marked ``keycloak``, which talk to the real realm).
"""

import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "https://keycloak.test/realms/cardioanalysis"
AUDIENCE = "cardioanalysis-api"
KID = "test-key"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
# Another key, unknown to the fake JWKS: signs tokens that must be refused
OTHER_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJWKSClient:
    """Stand-in for ``jwt.PyJWKClient`` serving the test public key only.

    With ``unreachable=True``, behaves like a Keycloak that cannot be reached.
    """

    def __init__(self, *, unreachable: bool = False) -> None:
        """Serve the test public key, or fail like an unreachable Keycloak."""
        self.unreachable = unreachable
        self._keys = {KID: jwt.PyJWK.from_dict(_public_jwk(PRIVATE_KEY))}

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
        """Return the key matching the token's ``kid``, like ``PyJWKClient``."""
        if self.unreachable:
            raise jwt.PyJWKClientConnectionError("Keycloak unreachable (test)")
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in self._keys:
            raise jwt.PyJWKClientError(
                f'Unable to find a signing key that matches: "{kid}"'
            )
        return self._keys[kid]


def _public_jwk(private_key: rsa.RSAPrivateKey) -> dict:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    return {**jwk, "kid": KID, "alg": "RS256", "use": "sig"}


def make_token(
    sub: str | None = None,
    *,
    key: rsa.RSAPrivateKey = PRIVATE_KEY,
    kid: str = KID,
    omit: tuple[str, ...] = (),
    **overrides: object,
) -> str:
    """Build an RS256 access token with Keycloak's claims, signed with ``key``.

    ``overrides`` replace or add claims; ``omit`` lists claims to leave out.
    """
    now = int(time.time())
    sub = sub or str(uuid.uuid4())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": sub,
        "typ": "Bearer",
        "azp": "cardioanalysis-web",
        "email": f"{sub}@example.com",
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if k not in omit}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def auth_headers(sub: str | None = None, **overrides: object) -> dict[str, str]:
    """Return an ``Authorization`` header carrying a valid test token."""
    return {"Authorization": f"Bearer {make_token(sub, **overrides)}"}
