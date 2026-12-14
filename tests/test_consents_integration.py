"""Integration tests of ``ConsentRepository`` and ``SettingsRepository`` on Postgres.

Activated when ``DB_HOST_TEST`` is set. The real tables are never touched:
isolated ``_cardioanalysis_test_*`` tables (and trigger function) are built
from the real migrations (A001, A003, A004), dropped before and after each
test.
"""

import os
import uuid

import psycopg2
import pytest

from app.services.accounts import AccountNotFoundError, AccountRepository
from app.services.consents import (
    VERSIONS_SETTING,
    ConsentRepository,
    ConsentSource,
    ConsentType,
    ConsentVersionMismatchError,
    RequiredConsentWithdrawalError,
    parse_versions,
)
from app.services.migrations import MIGRATIONS_DIR
from app.services.settings import SettingsRepository

_SCHEMA = os.getenv("DB_SCHEMA_TEST", "cardioanalysis")
_ACCOUNTS = "_cardioanalysis_test_accounts"
_SETTINGS = "_cardioanalysis_test_app_settings"
_CONSENTS = "_cardioanalysis_test_consents"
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
        for table in (_CONSENTS, _SETTINGS, _ACCOUNTS):
            cur.execute(f'DROP TABLE IF EXISTS "{_SCHEMA}"."{table}"')
        cur.execute(
            f'DROP FUNCTION IF EXISTS "{_SCHEMA}"."{_CONSENTS}_refuse_update"()'
        )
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
            _migration("A004__consents.sql")
            .replace("consents", _CONSENTS)
            .replace("accounts", _ACCOUNTS)
        )
    connection.commit()
    yield connection
    connection.rollback()
    _drop(connection)
    connection.close()


@pytest.fixture
def consents(conn) -> ConsentRepository:
    """Repository bound to the isolated tables."""
    return ConsentRepository(
        conn, schema=_SCHEMA, table=_CONSENTS, accounts_table=_ACCOUNTS
    )


@pytest.fixture
def user_id(conn) -> str:
    """Create an account in the isolated accounts table and return its id."""
    user = str(uuid.uuid4())
    AccountRepository(conn, schema=_SCHEMA, table=_ACCOUNTS).create(user, "Test")
    return user


def _record(consents: ConsentRepository, user_id: str, consent_type, granted=True):
    return consents.record(
        user_id,
        consent_type,
        granted=granted,
        version=_VERSION,
        current_version=_VERSION,
    )


def test_seeded_versions(conn) -> None:
    """The migration sets a version for every consent type."""
    settings = SettingsRepository(conn, schema=_SCHEMA, table=_SETTINGS)

    versions = parse_versions(settings.get(VERSIONS_SETTING))

    assert versions == dict.fromkeys(ConsentType, _VERSION)
    assert settings.get("unknown_key") is None


def test_changes_are_appended_newest_first(
    consents: ConsentRepository, user_id: str
) -> None:
    """Each change adds a row dated by the server; history is newest first."""
    assert _record(consents, user_id, ConsentType.HEALTH_DATA) is True
    assert _record(consents, user_id, ConsentType.NEWSLETTER) is True
    assert _record(consents, user_id, ConsentType.NEWSLETTER, granted=False) is True

    history = consents.history(user_id)

    assert [(r.consent_type, r.granted) for r in history] == [
        (ConsentType.NEWSLETTER, False),
        (ConsentType.NEWSLETTER, True),
        (ConsentType.HEALTH_DATA, True),
    ]
    assert all(r.source is ConsentSource.PROFILE for r in history)
    assert history[0].recorded_at >= history[-1].recorded_at


def test_repeating_the_state_adds_nothing(
    consents: ConsentRepository, user_id: str
) -> None:
    """The same answer for the same version is not written twice."""
    _record(consents, user_id, ConsentType.CONTACT)

    assert _record(consents, user_id, ConsentType.CONTACT) is False
    assert len(consents.history(user_id)) == 1


def test_reconsent_after_a_new_version(
    consents: ConsentRepository, user_id: str
) -> None:
    """Agreeing to a newer version of a document is recorded as a reconsent."""
    _record(consents, user_id, ConsentType.TERMS)

    consents.record(
        user_id,
        ConsentType.TERMS,
        granted=True,
        version="2027-03",
        current_version="2027-03",
    )

    assert [r.source for r in consents.history(user_id)] == [
        ConsentSource.RECONSENT,
        ConsentSource.PROFILE,
    ]


def test_refusals_write_nothing(consents: ConsentRepository, user_id: str) -> None:
    """A refused change leaves the table as it was."""
    _record(consents, user_id, ConsentType.HEALTH_DATA)

    with pytest.raises(RequiredConsentWithdrawalError):
        _record(consents, user_id, ConsentType.HEALTH_DATA, granted=False)
    with pytest.raises(ConsentVersionMismatchError):
        consents.record(
            user_id,
            ConsentType.TERMS,
            granted=True,
            version="2026-11",
            current_version=_VERSION,
        )

    assert len(consents.history(user_id)) == 1


def test_user_without_account(consents: ConsentRepository) -> None:
    """No account → AccountNotFoundError, nothing written."""
    user = str(uuid.uuid4())

    with pytest.raises(AccountNotFoundError):
        _record(consents, user, ConsentType.TERMS)

    assert consents.history(user) == []


def test_rows_cannot_be_updated(conn, consents: ConsentRepository, user_id) -> None:
    """The trigger refuses any UPDATE: the history cannot be rewritten."""
    _record(consents, user_id, ConsentType.NEWSLETTER)

    with conn.cursor() as cur, pytest.raises(psycopg2.errors.RaiseException):
        cur.execute(
            f'UPDATE "{_SCHEMA}"."{_CONSENTS}" SET granted = false'  # noqa: S608
        )
    conn.rollback()

    assert consents.history(user_id)[0].granted is True


def test_rows_go_with_the_account(conn, consents: ConsentRepository, user_id) -> None:
    """Deleting the account deletes its consents (right to erasure)."""
    other = str(uuid.uuid4())
    AccountRepository(conn, schema=_SCHEMA, table=_ACCOUNTS).create(other, "Other")
    _record(consents, user_id, ConsentType.TERMS)
    _record(consents, other, ConsentType.TERMS)

    with conn.cursor() as cur:
        cur.execute(
            f'DELETE FROM "{_SCHEMA}"."{_ACCOUNTS}" WHERE user_id = %s',  # noqa: S608
            (user_id,),
        )
    conn.commit()

    assert consents.history(user_id) == []
    assert len(consents.history(other)) == 1
