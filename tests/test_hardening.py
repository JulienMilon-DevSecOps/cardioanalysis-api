"""Hardening before deployment: API docs switch, host names, Keycloak issuer."""

import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import app.main as main
from app import http_guard
from app.auth.issuer import InsecureIssuerError, check_issuer
from app.cors import allow_origins
from app.http_guard import SECURITY_HEADERS, host_allowed, parse_hosts

ROOT = Path(__file__).resolve().parents[1]
_SITE = "https://app.example.com"


# ── API documentation ────────────────────────────────────────────────────────

_PROBE = """
import json
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
paths = ("/docs", "/redoc", "/openapi.json")
print(json.dumps({
    "status": {p: client.get(p).status_code for p in paths},
    "schema_paths": len(app.openapi()["paths"]),
}))
"""


def _probe_docs(enabled: str | None) -> dict:
    """Import the app in a fresh interpreter, without the real settings."""
    env = {k: v for k, v in os.environ.items() if k != "API_DOCS_ENABLED"}
    env["ENV_FILE"] = "/dev/null"
    if enabled is not None:
        env["API_DOCS_ENABLED"] = enabled
    result = subprocess.run(  # noqa: S603 (fixed command, no outside input)
        [sys.executable, "-c", _PROBE],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_docs_are_off_by_default() -> None:
    """Without API_DOCS_ENABLED: /docs, /redoc and /openapi.json answer 404."""
    probe = _probe_docs(None)
    assert probe["status"] == {"/docs": 404, "/redoc": 404, "/openapi.json": 404}


def test_schema_stays_available_for_the_front_types() -> None:
    """app.openapi() still works with the docs off (pnpm api:types)."""
    assert _probe_docs("false")["schema_paths"] > 0


@pytest.mark.parametrize("value", ["true", "1", "yes", "TRUE"])
def test_docs_can_be_turned_on(value: str) -> None:
    """API_DOCS_ENABLED=true publishes the three addresses."""
    probe = _probe_docs(value)
    assert probe["status"] == {"/docs": 200, "/redoc": 200, "/openapi.json": 200}


# ── Host names ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("api.example.org", True),
        ("API.Example.org:443", True),
        ("eu.example.net", True),
        ("a.b.example.net", True),
        ("example.net", False),
        ("evil-example.net", False),
        ("api.example.org.evil.com", False),
        ("127.0.0.1:8000", False),
        ("[::1]:8000", False),
        ("", False),
    ],
)
def test_host_matching(host: str, expected: bool) -> None:
    """Exact names, sub-domains for « *. », ports ignored, case ignored."""
    allowed = parse_hosts(" api.example.org , *.example.net ,")
    assert host_allowed(host, allowed) is expected


def test_ipv6_host_can_be_listed() -> None:
    """An IPv6 address in brackets matches its listed form."""
    assert host_allowed("[::1]:8000", ("::1",))


def _app(allowed: tuple[str, ...]) -> FastAPI:
    """Small app installed as the real one: guard, then CORS."""
    app = FastAPI()

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/v1/thing")
    def thing() -> dict:
        return {"ok": True}

    @app.get("/v1/error")
    def error() -> None:
        raise HTTPException(404)

    http_guard.install(app, allowed)
    allow_origins(app, [_SITE])
    return app


@pytest.fixture
def guarded() -> Iterator[TestClient]:
    """Client of an app that accepts only api.example.org."""
    with TestClient(_app(("api.example.org",)), base_url="http://api.example.org") as c:
        yield c


def test_listed_host_passes(guarded: TestClient) -> None:
    """The accepted name reaches the route."""
    assert guarded.get("/v1/thing").json() == {"ok": True}


def test_unknown_host_is_refused(guarded: TestClient) -> None:
    """400 invalid_host, with the security and CORS headers."""
    response = guarded.get(
        "/v1/thing", headers={"host": "10.0.0.5:8000", "origin": _SITE}
    )
    assert response.status_code == 400
    assert response.json() == {
        "detail": {"code": "invalid_host", "message": "Unknown host name"}
    }
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert response.headers["access-control-allow-origin"] == _SITE


def test_health_is_exempt(guarded: TestClient) -> None:
    """Docker and Kubernetes probes call /health by address."""
    for host in ("127.0.0.1:8000", "10.0.0.5:8000"):
        assert guarded.get("/health", headers={"host": host}).status_code == 200


def test_empty_list_checks_nothing() -> None:
    """ALLOWED_HOSTS empty (local machine, tests): every host is accepted."""
    with TestClient(_app(())) as client:
        response = client.get("/v1/thing", headers={"host": "anything.invalid"})
    assert response.status_code == 200


# ── Keycloak issuer ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "issuer",
    [
        "",
        "https://auth.example.org/realms/r",
        "http://localhost:8080/realms/r",
        "http://127.0.0.1:8080/realms/r",
        "http://[::1]:8080/realms/r",
    ],
)
def test_accepted_issuers(issuer: str) -> None:
    """Accept https anywhere, plain http on the local machine, or no issuer."""
    check_issuer(issuer, allow_insecure_http=False)


@pytest.mark.parametrize(
    "issuer",
    [
        "http://auth.example.org/realms/r",
        "http://10.0.0.5:8080/realms/r",
        "http://localhost.example.org/realms/r",
        "ftp://auth.example.org/realms/r",
        "auth.example.org/realms/r",
    ],
)
def test_refused_issuers(issuer: str) -> None:
    """Anything else stops the start; the message never shows the address."""
    with pytest.raises(InsecureIssuerError) as raised:
        check_issuer(issuer, allow_insecure_http=False)
    assert "example.org" not in str(raised.value)
    assert "10.0.0.5" not in str(raised.value)
    assert "KEYCLOAK_ISSUER" in str(raised.value)


def test_insecure_http_can_be_allowed(caplog: pytest.LogCaptureFixture) -> None:
    """KEYCLOAK_ALLOW_INSECURE_HTTP: the API starts and warns, without the URL."""
    with caplog.at_level(logging.WARNING):
        check_issuer("http://auth.example.org/realms/r", allow_insecure_http=True)
    assert "KEYCLOAK_ALLOW_INSECURE_HTTP" in caplog.text
    assert "example.org" not in caplog.text


def test_override_does_not_accept_other_schemes() -> None:
    """The override only concerns http, never another scheme."""
    with pytest.raises(InsecureIssuerError):
        check_issuer("ftp://auth.example.org/realms/r", allow_insecure_http=True)


def test_application_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check runs at startup: the lifespan raises before serving."""
    monkeypatch.setattr(main, "KEYCLOAK_ISSUER", "http://auth.example.org/realms/r")
    monkeypatch.setattr(main, "KEYCLOAK_ALLOW_INSECURE_HTTP", False)
    with pytest.raises(InsecureIssuerError), TestClient(main.app):
        pass


def test_import_does_not_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without startup (no lifespan), the app is usable: tools only import it."""
    monkeypatch.setattr(main, "KEYCLOAK_ISSUER", "http://auth.example.org/realms/r")
    assert TestClient(main.app).get("/health").status_code == 200
