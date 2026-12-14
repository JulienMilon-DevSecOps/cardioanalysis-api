"""Integration tests of ``BetaSurveyRepository`` on Postgres.

Activated when ``DB_HOST_TEST`` is set. The real tables are never touched:
isolated ``_cardioanalysis_test_*`` tables are built from the real migrations
(A001, A003, A006), dropped before and after each test.
"""

import os
import uuid

import psycopg2
import pytest

from app.services.accounts import (
    AccountNotFoundError,
    AccountRepository,
    AccountStatus,
)
from app.services.beta_survey import (
    VERSION_SETTING,
    BetaSurveyRepository,
    check_answers,
    parse_version,
)
from app.services.migrations import MIGRATIONS_DIR
from app.services.settings import SettingsRepository

_SCHEMA = os.getenv("DB_SCHEMA_TEST", "cardioanalysis")
_ACCOUNTS = "_cardioanalysis_test_accounts"
_SETTINGS = "_cardioanalysis_test_app_settings"
_SURVEYS = "_cardioanalysis_test_beta_survey_responses"
_VERSION = "2026-12"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("DB_HOST_TEST"),
        reason=(
            "Set DB_HOST_TEST (+ DB_NAME_TEST, DB_USER_TEST, DB_PASSWORD_TEST) "
            "to run integration tests"
        ),
    ),
]


def _connect():
    return psycopg2.connect(
        host=os.environ["DB_HOST_TEST"],
        dbname=os.environ["DB_NAME_TEST"],
        user=os.environ["DB_USER_TEST"],
        password=os.environ["DB_PASSWORD_TEST"],
        port=int(os.environ.get("DB_PORT_TEST", "5432")),
        connect_timeout=10,
    )


def _drop(conn) -> None:
    with conn.cursor() as cur:
        for table in (_SURVEYS, _SETTINGS, _ACCOUNTS):
            cur.execute(f'DROP TABLE IF EXISTS "{_SCHEMA}"."{table}"')
    conn.commit()


def _migration(name: str) -> str:
    return (MIGRATIONS_DIR / name).read_text(encoding="utf-8")


@pytest.fixture
def conn():
    """Open a connection with the isolated tables built from the real migrations."""
    connection = _connect()
    _drop(connection)
    with connection.cursor() as cur:
        cur.execute(f'SET search_path TO "{_SCHEMA}"')
        cur.execute(_migration("A001__accounts.sql").replace("accounts", _ACCOUNTS))
        cur.execute(
            _migration("A003__app_settings.sql").replace("app_settings", _SETTINGS)
        )
        cur.execute(
            _migration("A006__beta_survey.sql")
            .replace("beta_survey_responses", _SURVEYS)
            .replace("app_settings", _SETTINGS)
            .replace("accounts", _ACCOUNTS)
        )
    connection.commit()
    yield connection
    connection.rollback()
    _drop(connection)
    connection.close()


@pytest.fixture
def surveys(conn) -> BetaSurveyRepository:
    """Repository bound to the isolated tables."""
    return BetaSurveyRepository(
        conn, schema=_SCHEMA, table=_SURVEYS, accounts_table=_ACCOUNTS
    )


@pytest.fixture
def accounts(conn) -> AccountRepository:
    """Account repository bound to the isolated accounts table."""
    return AccountRepository(conn, schema=_SCHEMA, table=_ACCOUNTS)


@pytest.fixture
def user_id(accounts: AccountRepository) -> str:
    """Create an account and return its id."""
    user = str(uuid.uuid4())
    accounts.create(user, "Test", status=AccountStatus.PENDING)
    return user


def test_survey_version_setting(conn) -> None:
    """The migration sets a survey version the API can check."""
    settings = SettingsRepository(conn, schema=_SCHEMA, table=_SETTINGS)

    assert parse_version(settings.get(VERSION_SETTING)) == _VERSION


def test_create_read_replace(surveys: BetaSurveyRepository, user_id: str) -> None:
    """PUT twice: one row, answers replaced, first submission date kept."""
    assert surveys.get(user_id) is None
    answers = check_answers(
        _VERSION, _VERSION, {"source": "linkedin", "sports": ["trail", "cycling"]}
    )

    first = surveys.save(user_id, _VERSION, answers)
    second = surveys.save(user_id, _VERSION, {"practice": "leisure"})

    assert first.answers == {"source": "linkedin", "sports": ["trail", "cycling"]}
    assert first.updated_at is None
    assert second.answers == {"practice": "leisure"}
    assert second.submitted_at == first.submitted_at
    assert second.updated_at is not None
    assert surveys.get(user_id) == second


def test_one_row_per_user(conn, surveys: BetaSurveyRepository, user_id: str) -> None:
    """Replacing never duplicates."""
    surveys.save(user_id, _VERSION, {})
    surveys.save(user_id, _VERSION, {"source": "strava"})

    with conn.cursor() as cur:
        cur.execute(
            f'SELECT count(*) FROM "{_SCHEMA}"."{_SURVEYS}" WHERE user_id = %s',  # noqa: S608
            (user_id,),
        )
        assert cur.fetchone()[0] == 1
    conn.commit()


def test_unknown_account(surveys: BetaSurveyRepository) -> None:
    """No account: AccountNotFoundError, nothing written."""
    user = str(uuid.uuid4())

    with pytest.raises(AccountNotFoundError):
        surveys.save(user, _VERSION, {})
    assert surveys.get(user) is None


def test_answers_must_be_an_object(conn, user_id: str) -> None:
    """The database refuses answers that are not a JSON object."""
    with conn.cursor() as cur, pytest.raises(psycopg2.errors.CheckViolation):
        cur.execute(
            f'INSERT INTO "{_SCHEMA}"."{_SURVEYS}"'  # noqa: S608
            " (user_id, survey_version, answers) VALUES (%s, %s, '[]')",
            (user_id, _VERSION),
        )
    conn.rollback()


def test_delete(surveys: BetaSurveyRepository, user_id: str) -> None:
    """Delete tells whether there was a row; a second call finds none."""
    surveys.save(user_id, _VERSION, {"source": "strava"})

    assert surveys.delete(user_id) is True
    assert surveys.delete(user_id) is False
    assert surveys.get(user_id) is None


def test_deleted_with_the_account(
    conn, surveys: BetaSurveyRepository, user_id: str
) -> None:
    """Deleting the account deletes the answers (ON DELETE CASCADE)."""
    surveys.save(user_id, _VERSION, {"source": "strava"})

    with conn.cursor() as cur:
        cur.execute(
            f'DELETE FROM "{_SCHEMA}"."{_ACCOUNTS}" WHERE user_id = %s',  # noqa: S608
            (user_id,),
        )
    conn.commit()

    assert surveys.get(user_id) is None
