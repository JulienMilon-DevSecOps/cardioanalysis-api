"""Tests of CORS: allowed sites, refused sites, error responses."""

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.cors import allow_origins, parse_origins

_SITE = "https://app.example.com"
_OTHER = "https://evil.example.com"
_ALLOW = "access-control-allow-origin"


def _app(origins: list[str]) -> FastAPI:
    """Build a small app with one route per kind of response."""
    app = FastAPI()

    @app.put("/ok")
    @app.get("/ok")
    def ok() -> dict:
        return {"ok": True}

    @app.get("/error/{code}")
    def error(code: int) -> None:
        raise HTTPException(code, headers={"Retry-After": "3"})

    @app.get("/bug")
    def bug() -> None:
        raise RuntimeError("bug")

    allow_origins(app, origins)
    return app


@pytest.fixture
def site() -> Iterator[TestClient]:
    """Client of an app that allows ``_SITE``; a bug gives a 500, as in production."""
    with TestClient(_app([_SITE]), raise_server_exceptions=False) as client:
        yield client


def _preflight(client: TestClient, origin: str, method: str = "PUT"):
    return client.options(
        "/ok",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )


class TestParseOrigins:
    """Reading of CORS_ALLOWED_ORIGINS."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("", []),
            (" , ", []),
            (_SITE, [_SITE]),
            (
                f" {_SITE} ,http://localhost:5173,{_SITE}",
                [_SITE, "http://localhost:5173"],
            ),
            ("http://[::1]:5173", ["http://[::1]:5173"]),
        ],
    )
    def test_valid(self, value: str, expected: list[str]) -> None:
        """Spaces, empty items and duplicates are dropped."""
        assert parse_origins(value) == expected

    @pytest.mark.parametrize(
        "origin",
        [
            "*",
            "https://*.example.com",
            "null",
            "app.example.com",
            "localhost:5173",
            "ftp://example.com",
            "https://",
            f"{_SITE}/",
            f"{_SITE}/login",
            f"{_SITE}?a=1",
            "https://user@app.example.com",
            "https://App.example.com",
            "https://app.example.com:443",
            "http://localhost:port",
            "https://a.example.com https://b.example.com",
        ],
    )
    def test_refused(self, origin: str) -> None:
        """An origin that no browser would send stops the start."""
        with pytest.raises(ValueError, match="CORS_ALLOWED_ORIGINS"):
            parse_origins(f"{_SITE},{origin}")


class TestAllowedSite:
    """Calls from an allowed site."""

    def test_preflight(self, site: TestClient) -> None:
        """The browser may send the token and JSON, without cookies."""
        response = _preflight(site, _SITE)

        assert response.status_code == 200
        assert response.headers[_ALLOW] == _SITE
        assert "PUT" in response.headers["access-control-allow-methods"]
        allowed = response.headers["access-control-allow-headers"].lower()
        assert {"authorization", "content-type"} <= set(allowed.split(", "))
        assert "access-control-allow-credentials" not in response.headers

    def test_simple_call(self, site: TestClient) -> None:
        """The response is readable, Retry-After included."""
        response = site.get("/ok", headers={"Origin": _SITE})

        assert response.headers[_ALLOW] == _SITE
        exposed = response.headers["access-control-expose-headers"]
        assert exposed == "Content-Disposition, Location, Retry-After"

    @pytest.mark.parametrize("path", ["/error/401", "/error/403", "/error/429", "/bug"])
    def test_errors_are_readable(self, site: TestClient, path: str) -> None:
        """Error responses carry the header too, unexpected errors included."""
        response = site.get(path, headers={"Origin": _SITE})

        assert response.status_code >= 400
        assert response.headers[_ALLOW] == _SITE

    def test_unexpected_error_is_still_raised(self) -> None:
        """The exception reaches the server, which logs it."""
        with (
            TestClient(_app([_SITE])) as client,
            pytest.raises(RuntimeError, match="bug"),
        ):
            client.get("/bug", headers={"Origin": _SITE})


class TestOtherCallers:
    """Other sites, calls outside a browser, CORS not configured."""

    def test_other_site(self, site: TestClient) -> None:
        """Nothing allows another site to read a response."""
        assert _ALLOW not in _preflight(site, _OTHER).headers
        for path in ("/ok", "/error/403", "/bug"):
            assert _ALLOW not in site.get(path, headers={"Origin": _OTHER}).headers

    def test_unused_method_is_refused(self, site: TestClient) -> None:
        """Only the methods of the API are allowed."""
        assert _preflight(site, _SITE, method="TRACE").status_code == 400

    def test_without_origin(self, site: TestClient) -> None:
        """Scripts and monitoring are not affected."""
        response = site.get("/ok")

        assert response.status_code == 200
        assert _ALLOW not in response.headers

    def test_no_origin_configured(self) -> None:
        """An empty list adds nothing to the app."""
        app = _app([])

        assert app.user_middleware == []
        assert Exception not in app.exception_handlers


def _start(origins: str) -> subprocess.CompletedProcess:
    """Import the real application in a new process, with this setting."""
    code = "from app.main import app; print(app.user_middleware[0].cls.__name__)"
    return subprocess.run(  # noqa: S603 — fixed command
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parent.parent,
        env={**os.environ, "CORS_ALLOWED_ORIGINS": origins},
        capture_output=True,
        text=True,
        check=False,
    )


def test_application_puts_cors_outermost() -> None:
    """The real application reads the variable, and CORS wraps the rest."""
    assert _start(_SITE).stdout.strip() == CORSMiddleware.__name__


def test_application_refuses_to_start_with_a_wildcard() -> None:
    """``*`` is a configuration error, not a permission for everybody."""
    result = _start("*")

    assert result.returncode != 0
    assert "CORS_ALLOWED_ORIGINS" in result.stderr
