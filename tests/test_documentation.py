"""The README documents every route, error code and setting of the code.

Compares the application with ``README.md``: a route, a ``detail.code`` or an
environment variable added without its documentation fails here.
"""

import re
from pathlib import Path

import pytest

from app.main import app
from app.services.accounts import AccountStatus
from app.services.imports import _MESSAGES

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
SOURCE = "\n".join(
    path.read_text(encoding="utf-8") for path in sorted((ROOT / "app").rglob("*.py"))
)

# Routes of the documentation pages served by FastAPI itself
_FRAMEWORK_PATHS = ("/docs", "/redoc", "/openapi.json")


def _routes() -> list[tuple[str, str]]:
    paths = app.openapi()["paths"]
    return sorted(
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if not path.startswith(_FRAMEWORK_PATHS)
    )


def _documented(path: str) -> bool:
    """Tell if the path is in the README, whole or as `` · `/last` `` after its parent."""
    if f"`{path}" in README:
        return True
    parent, last = path.rsplit("/", 1)
    return f"`{parent}/" in README and f"`/{last}`" in README


def _error_codes() -> set[str]:
    """``detail.code`` values the routes can answer."""
    patterns = (
        r'\b_error\(\s*(?:status\.\w+|\d+)\s*,\s*"([a-z][a-z_]+)"',  # routers
        r'\b(?:_refusal|_refused|forbidden)\(\s*"([a-z][a-z_]+)"',  # imports router, dependencies
        r'RefusedError\(\s*"([a-z][a-z_]+)"',  # import services
        r'"code":\s*"([a-z][a-z_]+)"',  # dependencies, handlers
    )
    codes = {code for pattern in patterns for code in re.findall(pattern, SOURCE)}
    # 403 account_<status>, built from the status of the account
    statuses = {
        f"account_{s.value}" for s in AccountStatus if s is not AccountStatus.APPROVED
    }
    return codes | set(_MESSAGES) | statuses


def _settings() -> set[str]:
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    # os.getenv("X") and the true/false variables read by _flag("X")
    return set(re.findall(r'(?:os\.getenv|_flag)\(\s*"([A-Z][A-Z0-9_]+)"', config))


@pytest.mark.parametrize(("method", "path"), _routes())
def test_every_route_is_in_the_readme(method, path):
    """Each route of the OpenAPI schema appears in the API reference."""
    assert _documented(path), f"{method} {path} is not in README.md"


def test_routes_are_found():
    """The comparison sees the routes of every router, not only the first ones."""
    assert len(_routes()) > 30


@pytest.mark.parametrize("code", sorted(_error_codes()))
def test_every_error_code_is_in_the_readme(code):
    """Each ``detail.code`` the code can answer is documented."""
    assert f"`{code}`" in README, f"{code} is not in README.md"


def test_flag_settings_are_found():
    """The search also sees the true/false variables."""
    assert {"API_DOCS_ENABLED", "KEYCLOAK_ALLOW_INSECURE_HTTP"} <= _settings()


def test_error_codes_are_found():
    """The search finds the codes of the routers and of the import."""
    codes = _error_codes()
    expected = {
        "account_missing",
        "account_pending",
        "admin_only",
        "feature_disabled",
        "measurement_exists",
        "period_too_long",
        "workout_not_supported",
    }
    assert expected <= codes


@pytest.mark.parametrize("name", sorted(_settings()))
def test_every_setting_is_documented(name):
    """Each environment variable read by app/config.py is in the README and in .env.example."""
    assert name in README, f"{name} is not in README.md"
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert name in example, f"{name} is not in .env.example"
