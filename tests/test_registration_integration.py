"""Integration tests of the registration setting and of the cap, on a real Postgres.

Activated when ``DB_HOST_TEST`` is set. The real tables are never touched:
isolated ``_cardioanalysis_test_*`` tables are built from the real migrations
(A001 accounts, A002 audit log, A003 settings, A007 registration), dropped
before and after each test.
"""

import os
import threading
import uuid
from datetime import UTC, datetime

import psycopg2
import pytest
from psycopg2 import sql

from app.services.accounts import (
    AccountRepository,
    AccountStatus,
    RegistrationFullError,
)
from app.services.audit import AuditRepository
from app.services.migrations import MIGRATIONS_DIR
from app.services.registration import (
    ApprovalMode,
    RegistrationRepository,
    RegistrationSettings,
)

_SCHEMA = os.getenv("DB_SCHEMA_TEST", "cardioanalysis")
_ACCOUNTS = "_cardioanalysis_test_reg_accounts"
_AUDIT = "_cardioanalysis_test_reg_audit_log"
_SETTINGS = "_cardioanalysis_test_reg_app_settings"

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
    connection = psycopg2.connect(
        host=os.environ["DB_HOST_TEST"],
        dbname=os.environ["DB_NAME_TEST"],
        user=os.environ["DB_USER_TEST"],
        password=os.environ["DB_PASSWORD_TEST"],
        port=int(os.environ.get("DB_PORT_TEST", "5432")),
        connect_timeout=10,
    )
    with connection.cursor() as cur:
        cur.execute(f'SET search_path TO "{_SCHEMA}"')
    connection.commit()
    return connection


def _drop(conn) -> None:
    with conn.cursor() as cur:
        for table in (_ACCOUNTS, _AUDIT, _SETTINGS):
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
        cur.execute(_migration("A001__accounts.sql").replace("accounts", _ACCOUNTS))
        cur.execute(_migration("A002__audit_log.sql").replace("audit_log", _AUDIT))
        cur.execute(
            _migration("A003__app_settings.sql").replace("app_settings", _SETTINGS)
        )
        cur.execute(
            _migration("A007__registration.sql").replace("app_settings", _SETTINGS)
        )
    connection.commit()
    yield connection
    connection.rollback()
    _drop(connection)
    connection.close()


def _registration(conn) -> RegistrationRepository:
    return RegistrationRepository(
        conn,
        schema=_SCHEMA,
        settings_table=_SETTINGS,
        accounts_table=_ACCOUNTS,
        audit_table=_AUDIT,
    )


def _accounts(conn) -> AccountRepository:
    return AccountRepository(conn, schema=_SCHEMA, table=_ACCOUNTS, audit_table=_AUDIT)


def _audit(conn) -> AuditRepository:
    return AuditRepository(conn, schema=_SCHEMA, name=_AUDIT)


def test_migration_leaves_registration_closed(conn) -> None:
    """After A007: closed, no date, no cap, manual approval, set by no one."""
    stored = _registration(conn).stored()

    assert stored.settings == RegistrationSettings()
    assert stored.updated_by is None


def test_update_is_journaled_once(conn) -> None:
    """A change: value, author, one entry; the same value again: nothing."""
    registration = _registration(conn)
    admin = str(uuid.uuid4())
    settings = RegistrationSettings(
        open=True,
        closes_at=datetime(2026, 12, 31, 23, 0, tzinfo=UTC),
        max_accounts=100,
        approval_mode=ApprovalMode.AUTO,
    )

    stored = registration.update(settings, actor_id=admin)
    registration.update(settings, actor_id=admin)

    assert stored.settings == settings
    assert stored.updated_by == admin
    assert stored.updated_at is not None
    entries, total = _audit(conn).list_entries(action="registration.update")
    assert total == 1
    assert entries[0].actor_id == admin
    assert entries[0].target is None
    assert entries[0].details["from"]["open"] is False
    assert entries[0].details["to"] == settings.to_value()


def test_update_recreates_a_missing_row(conn) -> None:
    """Row deleted by hand: read as closed, written back by the next change."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("DELETE FROM {} WHERE key = 'registration'").format(
                sql.Identifier(_SCHEMA, _SETTINGS)
            )
        )
    conn.commit()
    registration = _registration(conn)
    assert registration.get() == RegistrationSettings()

    registration.update(RegistrationSettings(open=True), actor_id=str(uuid.uuid4()))

    assert registration.get().open is True


def test_occupied_counts_every_status_but_rejected(conn) -> None:
    """Pending, approved and suspended hold a place; rejected do not."""
    accounts = _accounts(conn)
    for account_status in (
        AccountStatus.PENDING,
        AccountStatus.APPROVED,
        AccountStatus.SUSPENDED,
        AccountStatus.REJECTED,
    ):
        accounts.create(str(uuid.uuid4()), "Test", status=account_status)

    assert _registration(conn).occupied() == 3


def test_cap_refuses_the_next_account(conn) -> None:
    """Cap 2: two accounts created, the third refused and not written."""
    accounts = _accounts(conn)
    for _ in range(2):
        accounts.create_on_first_login(str(uuid.uuid4()), "Test", max_accounts=2)
    refused = str(uuid.uuid4())

    with pytest.raises(RegistrationFullError):
        accounts.create_on_first_login(refused, "Test", max_accounts=2)

    assert accounts.get(refused) is None
    assert _audit(conn).list_entries(action="account.create")[1] == 2


def test_rejected_account_frees_its_place(conn) -> None:
    """One rejected under a cap of 1: the next account is created."""
    accounts = _accounts(conn)
    accounts.create(str(uuid.uuid4()), "Test", status=AccountStatus.REJECTED)

    user = str(uuid.uuid4())
    accounts.create_on_first_login(user, "Test", max_accounts=1)

    assert accounts.get(user) is not None


def test_automatic_approval_dates_the_status(conn) -> None:
    """Created approved: dated like any status change, journaled as such."""
    accounts = _accounts(conn)
    user = str(uuid.uuid4())

    account = accounts.create_on_first_login(
        user, "Test", status=AccountStatus.APPROVED
    )

    assert account.status is AccountStatus.APPROVED
    assert account.status_changed_at is not None
    [entry], _ = _audit(conn).list_entries(action="account.create")
    assert entry.details["status"] == "approved"


def test_concurrent_first_calls_never_exceed_the_cap(conn) -> None:
    """Eight users racing for three places: exactly three accounts."""
    places, users = 3, 8
    start = threading.Barrier(users)
    created: list[str] = []
    refused: list[str] = []
    lock = threading.Lock()

    def first_call() -> None:
        connection = _connect()
        try:
            user = str(uuid.uuid4())
            start.wait()
            try:
                _accounts(connection).create_on_first_login(
                    user, "Test", max_accounts=places
                )
                outcome = created
            except RegistrationFullError:
                outcome = refused
            with lock:
                outcome.append(user)
        finally:
            connection.close()

    threads = [threading.Thread(target=first_call) for _ in range(users)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(created) == places
    assert len(refused) == users - places
    assert _registration(conn).occupied() == places
