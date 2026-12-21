"""Client address behind a reverse proxy (uvicorn ``--proxy-headers``).

The limit of the public routes counts calls per client address. uvicorn reads
``X-Forwarded-For`` from the right and keeps the first address that is not in
``FORWARDED_ALLOW_IPS``: with only the proxy trusted, an address made up by the
client is ignored. These tests warn if an upgrade of uvicorn changes that.

The addresses are reserved for documentation (RFC 5737) or private.
"""

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

_PROXY = "10.0.0.1"
_MADE_UP = "192.0.2.4"  # written by the client
_REAL = "203.0.113.7"  # added by the proxy


def _client_seen(trusted: str) -> str:
    """Return the client address the API sees, behind ``_PROXY``."""
    app = FastAPI()

    @app.get("/client")
    def client(request: Request) -> dict:
        return {"host": request.client.host}

    wrapped = ProxyHeadersMiddleware(app, trusted_hosts=trusted)
    with TestClient(wrapped, client=(_PROXY, 50000)) as http:
        response = http.get(
            "/client", headers={"X-Forwarded-For": f"{_MADE_UP}, {_REAL}"}
        )
    return response.json()["host"]


def test_only_the_proxy_trusted() -> None:
    """The address added by the proxy is kept, the made-up one ignored."""
    assert _client_seen(_PROXY) == _REAL


def test_everything_trusted() -> None:
    """With ``*``, the client chooses its address: never use it."""
    assert _client_seen("*") == _MADE_UP


def test_proxy_not_trusted() -> None:
    """Without the proxy in the list, every visitor has the proxy's address."""
    assert _client_seen("127.0.0.1") == _PROXY
