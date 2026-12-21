"""Unit tests of the 422 answer: never the values received, never a 500.

A small application stands for the routes; the real profile route is tested
in ``tests/test_profile.py``.
"""

import logging
from typing import Annotated

import pytest
from fastapi import FastAPI, Query
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from app import validation

_SECRET = 123.456  # a value that must never come back


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weight_kg: Annotated[float, Field(ge=25, le=300)]
    name: Annotated[str, Field(max_length=10)] = "x"
    tags: list[str] = []


def _app() -> FastAPI:
    app = FastAPI()
    validation.install(app)

    @app.put("/items/{item_id}")
    def put_item(item_id: int, body: _Body, limit: Annotated[int, Query(le=50)] = 10):
        return {"ok": True}

    return app


@pytest.fixture
def client() -> TestClient:
    """Return a client that raises the errors of the server, as a 500 would."""
    return TestClient(_app())


def _put(client: TestClient, raw: str, path: str = "/items/1") -> dict:
    response = client.put(
        path, content=raw, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    return response.json()


class TestNonFiniteValues:
    """NaN and Infinity, which JSON cannot write, give a 422."""

    @pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
    @pytest.mark.parametrize(
        "body",
        [
            '{{"weight_kg": {v}}}',
            '{{"weight_kg": 60, "name": {v}}}',
            '{{"weight_kg": 60, "tags": ["a", {v}]}}',
        ],
    )
    def test_refused_without_500(
        self, client: TestClient, value: str, body: str
    ) -> None:
        """Every field type: number, string, list item."""
        detail = _put(client, body.format(v=value))["detail"]

        assert detail
        assert all("input" not in error for error in detail)

    def test_nothing_logged(
        self, client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Neither the value nor the body reach the log."""
        with caplog.at_level(logging.DEBUG):
            _put(client, f'{{"weight_kg": NaN, "name": "{_SECRET}"}}')

        assert str(_SECRET) not in caplog.text
        assert "NaN" not in caplog.text


class TestAnswer:
    """Standard format, limits kept, values left out."""

    def test_value_not_repeated(self, client: TestClient) -> None:
        """A wrong value is not copied back, its limit is."""
        (error,) = _put(client, '{"weight_kg": 301.5}')["detail"]

        assert error == {
            "type": "less_than_equal",
            "loc": ["body", "weight_kg"],
            "msg": "Input should be less than or equal to 300",
            "ctx": {"le": 300},
        }
        assert "301.5" not in str(error)

    def test_length_limit(self, client: TestClient) -> None:
        """A text too long gives its maximum length."""
        (error,) = _put(client, '{"weight_kg": 60, "name": "abcdefghijk"}')["detail"]

        assert error["ctx"] == {"max_length": 10}
        assert "abcdefghijk" not in str(error)

    def test_unknown_field(self, client: TestClient) -> None:
        """An unknown field is named by its place, its value is left out."""
        (error,) = _put(client, f'{{"weight_kg": 60, "extra": {_SECRET}}}')["detail"]

        assert error["loc"] == ["body", "extra"]
        assert set(error) == {"type", "loc", "msg"}

    def test_query_and_path(self, client: TestClient) -> None:
        """Query and path parameters get the same answer."""
        detail = _put(client, '{"weight_kg": 60}', path="/items/abc?limit=99")["detail"]

        assert [error["loc"] for error in detail] == [
            ["path", "item_id"],
            ["query", "limit"],
        ]
        assert all(set(error) <= {"type", "loc", "msg", "ctx"} for error in detail)

    def test_malformed_json(self, client: TestClient) -> None:
        """A body that is not JSON keeps the standard answer."""
        (error,) = _put(client, '{"weight_kg": ')["detail"]

        assert error["type"] == "json_invalid"
        assert "input" not in error


class TestPublicError:
    """Context items that cannot be written as they are."""

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), object(), None])
    def test_unwritable_limit_dropped(self, value: object) -> None:
        """A limit that is not a plain number or text is left out."""
        error = {
            "type": "x",
            "loc": ("body", "a"),
            "msg": "m",
            "input": 1,
            "ctx": {"ge": value},
        }

        assert validation.public_error(error) == {
            "type": "x",
            "loc": ["body", "a"],
            "msg": "m",
        }

    def test_other_context_dropped(self) -> None:
        """Context that is not a limit of the schema is left out."""
        error = {
            "type": "x",
            "loc": ("body",),
            "msg": "m",
            "ctx": {"error": ValueError("v")},
        }

        assert "ctx" not in validation.public_error(error)
