"""FastAPI dependency verifying Keycloak access tokens.

Tokens are RS256-signed by the Keycloak realm. Verification is local: the
realm's public keys are fetched once from its JWKS endpoint and cached, then
every request is checked without calling Keycloak. An unknown key id (key
rotation) triggers one refetch, rate-limited by ``PyJWKClient``.

Checks: RS256 only (no HS256, no ``none``: no algorithm confusion), signature,
``iss`` = the realm, ``aud`` = this API, ``typ`` = ``Bearer`` (access token,
not an ID token), and ``exp``/``iat``/``sub`` present.
"""

import jwt
from fastapi import Header, HTTPException, status

from app.auth.schemas import CurrentUser
from app.config import KEYCLOAK_AUDIENCE, KEYCLOAK_ISSUER

_ALGORITHMS = ["RS256"]
_REQUIRED_CLAIMS = ["exp", "iat", "sub", "iss", "aud"]
# Tolerated clock skew between Keycloak and the API, in seconds
_LEEWAY = 10
# Timeout of a JWKS fetch, in seconds: a slow Keycloak must not hang requests
_JWKS_TIMEOUT = 5

_jwks_client: jwt.PyJWKClient | None = None


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
    )


def _auth_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "auth_unavailable",
            "message": "Tokens cannot be verified right now",
        },
    )


def _get_jwks_client() -> jwt.PyJWKClient:
    """Return the JWKS client of the realm, created on first use."""
    global _jwks_client  # noqa: PLW0603 — single shared cache of public keys
    if _jwks_client is None:
        if not KEYCLOAK_ISSUER:
            raise _auth_unavailable()
        _jwks_client = jwt.PyJWKClient(
            f"{KEYCLOAK_ISSUER}/protocol/openid-connect/certs",
            cache_keys=True,
            timeout=_JWKS_TIMEOUT,
        )
    return _jwks_client


def _decode(token: str) -> dict:
    """Verify the token and return its claims.

    Raises:
        HTTPException: 401 if the token is invalid; 503 if the realm's keys
            cannot be fetched.

    """
    try:
        signing_key = _get_jwks_client().get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=_ALGORITHMS,
            audience=KEYCLOAK_AUDIENCE,
            issuer=KEYCLOAK_ISSUER,
            leeway=_LEEWAY,
            options={"require": _REQUIRED_CLAIMS},
        )
    except jwt.PyJWKClientConnectionError as exc:
        raise _auth_unavailable() from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized() from exc
    if claims.get("typ") != "Bearer":
        raise _unauthorized()
    return claims


async def get_current_user(
    authorization: str | None = Header(default=None),
) -> CurrentUser:
    """Resolve the authenticated user from the ``Authorization`` header.

    Args:
        authorization: Raw ``Authorization`` header, expected as
            ``Bearer <token>``.

    Returns:
        The user decoded from the token's claims (``sub`` = Keycloak user id).

    Raises:
        HTTPException: 401 if the header is missing or malformed, or the token
            is invalid, expired, or not meant for this API; 503 if Keycloak's
            public keys cannot be fetched (or Keycloak is not configured).

    """
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Authorization header",
        )
    claims = _decode(authorization.removeprefix("Bearer ").strip())
    return CurrentUser(id=claims["sub"], email=claims.get("email"))
