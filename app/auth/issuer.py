"""Startup check of ``KEYCLOAK_ISSUER``: https, except on the local machine.

The API sends the secret of its Keycloak service account to this address and
fetches the keys that verify every token from it: over plain ``http`` to
another machine, both could be read or replaced on the way. The check runs
when the application starts (not when it is imported), so that tools that
only import it, such as the generation of the front's API types, still work.

``KEYCLOAK_ALLOW_INSECURE_HTTP=true`` lets the API start anyway, with a
warning in the log at every start. It is meant for a private network without
HTTPS yet, never for a test or production environment.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class InsecureIssuerError(RuntimeError):
    """``KEYCLOAK_ISSUER`` uses plain http to another machine."""


def check_issuer(issuer: str, *, allow_insecure_http: bool) -> None:
    """Refuse a plain-http issuer on another machine.

    The value of the issuer never appears in the error or the log.

    Args:
        issuer: ``KEYCLOAK_ISSUER``; empty means Keycloak is not configured
            (the API then answers 503 ``auth_unavailable``) and is accepted.
        allow_insecure_http: ``KEYCLOAK_ALLOW_INSECURE_HTTP``.

    Raises:
        InsecureIssuerError: plain http to another host, without the override.

    """
    if not issuer:
        return
    parts = urlsplit(issuer)
    if parts.scheme == "https" or (
        parts.scheme == "http" and (parts.hostname or "") in LOCAL_HOSTS
    ):
        return
    if parts.scheme == "http" and allow_insecure_http:
        logger.warning(
            "KEYCLOAK_ISSUER uses plain http (KEYCLOAK_ALLOW_INSECURE_HTTP=true):"
            " never in a test or production environment"
        )
        return
    raise InsecureIssuerError(
        "KEYCLOAK_ISSUER must use https (plain http only on localhost)"
    )
