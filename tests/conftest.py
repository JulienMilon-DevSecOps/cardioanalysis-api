"""Shared fixtures for the test suite."""

import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import psycopg2
import pytest
from dotenv import dotenv_values, load_dotenv
from fastapi.testclient import TestClient

from app.auth import dependency as auth_dependency
from app.dependencies import get_auth_admin, get_mailer, get_registration
from app.main import app
from app.routers.registration import public_limiter
from app.services.registration import RegistrationSettings
from tests import tokens
from tests.fakes import FakeAuthAdmin, FakeMailer, FakeRegistrationRepository

pytest_plugins = ["tests.measurement_fixtures"]

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Explicit load (not relying on app.config's own load_dotenv running as an
# import side effect) so DB_*_TEST is available even to test modules that
# never import anything under app.* (e.g. a repository-only integration test).
load_dotenv(_PROJECT_ROOT / ".env", override=False)


@pytest.fixture
def client() -> Iterator[TestClient]:
    """Return a TestClient bound to the FastAPI app."""
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _test_signing_keys(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify tokens against the test key pair, independent of any real .env.

    Tests marked ``keycloak`` keep the real settings: they use real tokens.
    """
    if request.node.get_closest_marker("keycloak"):
        return
    monkeypatch.setattr(auth_dependency, "KEYCLOAK_ISSUER", tokens.ISSUER)
    monkeypatch.setattr(auth_dependency, "KEYCLOAK_AUDIENCE", tokens.AUDIENCE)
    monkeypatch.setattr(auth_dependency, "_jwks_client", tokens.FakeJWKSClient())


@pytest.fixture(autouse=True)
def identity_admin(request: pytest.FixtureRequest) -> Iterator[FakeAuthAdmin | None]:
    """Replace Keycloak's admin API by an empty in-memory fake, for every test.

    No unit test ever calls the real Keycloak. A test adds the users it needs
    (``identity_admin.add(user_id)``) or installs its own fake. Tests marked
    ``keycloak`` keep the real client.
    """
    if request.node.get_closest_marker("keycloak"):
        yield None
        return
    fake = FakeAuthAdmin()
    app.dependency_overrides[get_auth_admin] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_auth_admin, None)


@pytest.fixture(autouse=True)
def mailer() -> Iterator[FakeMailer]:
    """Replace the SMTP mailer by an in-memory fake, for every test.

    No test ever sends a real e-mail, whatever the SMTP settings of the local
    .env (tests marked ``keycloak`` included). Sent e-mails are in
    ``mailer.sent``.
    """
    fake = FakeMailer()
    app.dependency_overrides[get_mailer] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_mailer, None)


@pytest.fixture(autouse=True)
def registration() -> Iterator[FakeRegistrationRepository]:
    """Open registration (no date, no cap, manual approval), for every test.

    The real setting is closed by default (migration A007); here first calls
    create accounts unless a test changes ``registration.settings``. Places
    are counted in ``registration.accounts``: a test that checks the cap
    shares its account store with it. The rate limit of the public routes
    starts afresh.
    """
    fake = FakeRegistrationRepository(RegistrationSettings(open=True))
    app.dependency_overrides[get_registration] = lambda: fake
    public_limiter.reset()
    yield fake
    app.dependency_overrides.pop(get_registration, None)


# ── Local stack (Postgres + Keycloak), started on demand ───────────────────────
# Docker is only touched when a collected test needs it, and a service is only
# stopped again if this very session started it: the stack stays off (no
# CPU/RAM usage) the rest of the time. `stop`/`start`, never `down`: restarts
# are fast and the data is kept.
#
#   tests marked "integration" → Postgres only
#   tests marked "keycloak"    → Postgres + Keycloak (only with `pytest -m keycloak`,
#                                 deselected by default in pyproject.toml)
#
# Stack location: IDENTITY_DIR, the folder of its Docker Compose file, relative to
# the project root (or absolute); IDENTITY_ENV_FILE is relative to IDENTITY_DIR.
# Without IDENTITY_DIR nothing is started: the databases must already be running.
# Expected service names: "postgres" and "keycloak".
_identity_dir = os.getenv("IDENTITY_DIR")
IDENTITY_DIR = (
    (_PROJECT_ROOT / Path(_identity_dir).expanduser()).resolve()
    if _identity_dir
    else None
)
_IDENTITY_ENV_FILE = os.getenv("IDENTITY_ENV_FILE", ".env")
_COMPOSE_CMD = ["docker", "compose", "--env-file", _IDENTITY_ENV_FILE]
# Services that this session started (and stops again at the end): a service
# already running before pytest (e.g. started by hand) is left as it was.
_services_we_started: list[str] = []


def pytest_report_header() -> str | None:
    """Say why the local stack is not started."""
    if os.getenv("CI") or IDENTITY_DIR:
        return None
    return "IDENTITY_DIR not set: the local Postgres / Keycloak stack is not started"


@pytest.fixture(scope="session")
def identity_env() -> dict[str, str | None]:
    """Variables of the local stack's .env (empty if absent), for keycloak tests."""
    if IDENTITY_DIR is None:
        return {}
    return dotenv_values(IDENTITY_DIR / _IDENTITY_ENV_FILE)


def _running_services() -> set[str]:
    """Return the services of the stack that are currently running."""
    result = subprocess.run(  # noqa: S603
        [*_COMPOSE_CMD, "ps", "--services", "--status", "running"],
        cwd=IDENTITY_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    return set(result.stdout.split())


def _wait_until_postgres_accepts_connections(timeout: float = 30.0) -> None:
    """Retry a real connection until Postgres answers, or give up silently.

    Not fatal: the tests themselves surface the real error (or skip).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            conn = psycopg2.connect(
                host=os.environ["DB_HOST_TEST"],
                dbname=os.environ["DB_NAME_TEST"],
                user=os.environ["DB_USER_TEST"],
                password=os.environ["DB_PASSWORD_TEST"],
                port=int(os.environ.get("DB_PORT_TEST", "5432")),
                connect_timeout=3,
            )
        except (psycopg2.OperationalError, KeyError):
            time.sleep(1)
            continue
        conn.close()
        return


def pytest_collection_finish(session: pytest.Session) -> None:
    """Start the services of the local stack that the collected tests need."""
    # En CI, la base est fournie par le service postgres de la pipeline
    if os.getenv("CI") or IDENTITY_DIR is None:
        return
    needed: list[str] = []
    has_integration = any(
        item.get_closest_marker("integration") for item in session.items
    )
    if has_integration:
        needed = ["postgres"]
    if any(item.get_closest_marker("keycloak") for item in session.items):
        needed = ["postgres", "keycloak"]
    if not needed:
        return
    try:
        running = _running_services()
        missing = [s for s in needed if s not in running]
        if not missing:
            return
        subprocess.run(  # noqa: S603
            [*_COMPOSE_CMD, "up", "-d", "--wait", "--wait-timeout", "300", *missing],
            cwd=IDENTITY_DIR,
            check=False,
        )
    except FileNotFoundError:
        return  # Docker or the folder is missing — the tests' own skipif/connection error will explain why.
    _services_we_started.extend(missing)
    if has_integration and "postgres" in missing:
        _wait_until_postgres_accepts_connections()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:  # noqa: ARG001
    """Stop the services of the local stack that this session started."""
    if _services_we_started:
        subprocess.run(  # noqa: S603
            [*_COMPOSE_CMD, "stop", *_services_we_started],
            cwd=IDENTITY_DIR,
            check=False,
        )
