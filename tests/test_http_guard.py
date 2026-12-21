"""Tests of the size limit of the request bodies and of the security headers."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app import http_guard
from app.cors import allow_origins
from app.http_guard import MAX_BODY_BYTES, SECURITY_HEADERS

_SITE = "https://app.example.com"


class _Note(BaseModel):
    text: str


def _app() -> FastAPI:
    """Build a small app installed as the real one: guard, then CORS."""
    app = FastAPI()

    @app.post("/note")
    def note(body: _Note) -> dict:
        return {"length": len(body.text)}

    @app.get("/error/{code}")
    def error(code: int) -> None:
        raise HTTPException(code)

    @app.post("/v1/imports")
    async def upload(file: UploadFile) -> dict:
        return {"size": len(await file.read())}

    http_guard.install(app)
    allow_origins(app, [_SITE])
    return app


@pytest.fixture
def small() -> Iterator[TestClient]:
    """Client of the small app."""
    with TestClient(_app()) as client:
        yield client


def _note_of(size: int) -> bytes:
    """Return a valid JSON body of exactly ``size`` bytes."""
    shell = b'{"text": ""}'
    return shell[:-2] + b"a" * (size - len(shell)) + shell[-2:]


def _chunks(body: bytes, size: int = 8192) -> Iterator[bytes]:
    """Send ``body`` in pieces, without a declared length."""
    for start in range(0, len(body), size):
        yield body[start : start + size]


def _refused(response) -> None:
    assert response.status_code == 413
    assert response.json() == {
        "detail": {
            "code": "request_too_large",
            "message": "The request body is larger than 64 KB",
            "max_size_kb": 64,
        }
    }


class TestBodyLimit:
    """413 ``request_too_large`` over 64 KB, outside the imports."""

    def test_limit_included(self, small: TestClient) -> None:
        """Exactly the limit: read."""
        response = small.post(
            "/note",
            content=_note_of(MAX_BODY_BYTES),
            headers={"Content-Type": "application/json"},
        )

        assert response.status_code == 200
        assert response.json()["length"] == MAX_BODY_BYTES - len(b'{"text": ""}')

    def test_one_byte_over(self, small: TestClient) -> None:
        """One byte more: refused from the declared length."""
        response = small.post(
            "/note",
            content=_note_of(MAX_BODY_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )

        _refused(response)

    def test_chunked_over(self, small: TestClient) -> None:
        """Without a declared length, counted while read."""
        response = small.post(
            "/note",
            content=_chunks(_note_of(MAX_BODY_BYTES + 1)),
            headers={"Content-Type": "application/json"},
        )

        assert "content-length" not in response.request.headers
        _refused(response)

    def test_chunked_within(self, small: TestClient) -> None:
        """Without a declared length, under the limit: read."""
        response = small.post(
            "/note",
            content=_chunks(_note_of(MAX_BODY_BYTES)),
            headers={"Content-Type": "application/json"},
        )

        assert response.status_code == 200

    def test_imports_keep_their_limit(self, small: TestClient) -> None:
        """A file of 1 MB still reaches the import routes."""
        data = b"8" * (1024 * 1024)

        response = small.post("/v1/imports", files={"file": ("rr.txt", data)})

        assert response.status_code == 200
        assert response.json() == {"size": len(data)}

    @pytest.mark.parametrize("chunked", [False, True])
    def test_refusal_readable_by_the_site(
        self, small: TestClient, chunked: bool
    ) -> None:
        """The 413 carries the CORS and security headers."""
        body = _note_of(MAX_BODY_BYTES + 1)

        response = small.post(
            "/note",
            content=_chunks(body) if chunked else body,
            headers={"Content-Type": "application/json", "Origin": _SITE},
        )

        _refused(response)
        assert response.headers["access-control-allow-origin"] == _SITE
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value


class TestSecurityHeaders:
    """no-store, nosniff and no-referrer on every response."""

    @pytest.mark.parametrize("code", [400, 401, 403, 404, 500])
    def test_on_errors(self, small: TestClient, code: int) -> None:
        """An error raised by a route carries them."""
        response = small.get(f"/error/{code}")

        assert response.status_code == code
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value

    def test_on_validation_errors(self, small: TestClient) -> None:
        """A 422 carries them."""
        response = small.post("/note", json={})

        assert response.status_code == 422
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value

    def test_set_once(self, small: TestClient) -> None:
        """Each header appears once."""
        response = small.post("/note", json={"text": "x"})

        for name in SECURITY_HEADERS:
            assert len(response.headers.get_list(name)) == 1


class TestRealApplication:
    """The application installs both."""

    @pytest.mark.parametrize(
        ("path", "code"),
        [("/health", 200), ("/v1/me", 401), ("/unknown", 404)],
    )
    def test_headers(self, client: TestClient, path: str, code: int) -> None:
        """Success, refused token and unknown route."""
        response = client.get(path)

        assert response.status_code == code
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value

    def test_no_process_time(self, client: TestClient) -> None:
        """The processing time is not given away."""
        assert "x-process-time" not in client.get("/health").headers

    def test_body_limit(self, client: TestClient) -> None:
        """A large body to a JSON route is refused before the token is read."""
        response = client.put(
            "/v1/me/beta-survey",
            content=b" " * (MAX_BODY_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )

        _refused(response)
