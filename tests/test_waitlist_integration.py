"""Integration tests of the waiting list on a real Postgres.

Activated when ``DB_HOST_TEST`` is set. The real tables are never touched:
isolated ``_cardioanalysis_test_*`` tables are built from the real migrations
(A002 audit log, A008 waiting list), dropped before and after each test. The
mailer is the in-memory fake: no e-mail ever leaves.
"""

import os
from contextlib import contextmanager

import psycopg2
import pytest

from app.services.audit import AuditRepository
from app.services.migrations import MIGRATIONS_DIR
from app.services.waitlist import WaitlistRepository, send_reopening
from tests.fakes import FakeMailer

_SCHEMA = os.getenv("DB_SCHEMA_TEST", "cardioanalysis")
_WAITLIST = "_cardioanalysis_test_waitlist"
_AUDIT = "_cardioanalysis_test_wl_audit_log"
ACTOR = "00000000-0000-4000-8000-000000000001"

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
        for table in (_WAITLIST, _AUDIT):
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
        cur.execute(_migration("A002__audit_log.sql").replace("audit_log", _AUDIT))
        cur.execute(
            _migration("A008__waitlist.sql")
            .replace("waitlist_consent_at_idx", f"{_WAITLIST}_consent_at_idx")
            .replace("waitlist", _WAITLIST)
        )
    connection.commit()
    yield connection
    connection.rollback()
    _drop(connection)
    connection.close()


def _repo(conn, **kwargs) -> WaitlistRepository:
    return WaitlistRepository(
        conn, schema=_SCHEMA, table=_WAITLIST, audit_table=_AUDIT, **kwargs
    )


def _sql(conn, query: str, *params) -> None:
    with conn.cursor() as cur:
        cur.execute(query.replace("{t}", f'"{_SCHEMA}"."{_WAITLIST}"'), params)
    conn.commit()


def _journal(conn) -> list:
    entries, _ = AuditRepository(conn, schema=_SCHEMA, name=_AUDIT).list_entries()
    return entries


def test_add_is_idempotent_and_renews_consent(conn) -> None:
    """Asking again keeps one row and moves its consent date forward."""
    repo = _repo(conn)
    assert repo.add("alice@example.com") is True
    _sql(conn, "UPDATE {t} SET consent_at = now() - interval '30 days'")

    assert repo.add("alice@example.com") is True

    [entry] = repo.entries()
    assert entry.email == "alice@example.com"
    assert entry.notified_at is None
    # Renewed: a 1-day retention no longer purges it
    assert [e.email for e in _repo(conn, retention_days=1).entries()] == [
        "alice@example.com"
    ]


def test_table_refuses_addresses_not_normalized(conn) -> None:
    """The CHECK keeps one row per person: no upper case stored."""
    with pytest.raises(psycopg2.errors.CheckViolation):
        _sql(conn, "INSERT INTO {t} (email) VALUES (%s)", "Alice@example.com")
    conn.rollback()


def test_full_list_adds_nothing_but_renews_known(conn) -> None:
    """At max_entries: a new address is refused, a known one renews."""
    repo = _repo(conn, max_entries=1)
    assert repo.add("alice@example.com") is True

    assert repo.add("bob@example.com") is False
    assert repo.add("alice@example.com") is True
    assert [e.email for e in repo.entries()] == ["alice@example.com"]


def test_expired_addresses_are_purged(conn) -> None:
    """Past the retention, an address disappears at the next read or write."""
    repo = _repo(conn, retention_days=365)
    repo.add("old@example.com")
    repo.add("recent@example.com")
    _sql(
        conn,
        "UPDATE {t} SET consent_at = now() - interval '366 days' WHERE email = %s",
        "old@example.com",
    )

    assert [e.email for e in repo.entries()] == ["recent@example.com"]


def test_claim_journals_and_is_not_taken_twice(conn) -> None:
    """A claim marks the rows; a second notify meanwhile gets nothing."""
    repo = _repo(conn)
    repo.add("alice@example.com")
    repo.add("bob@example.com")

    assert repo.claim(actor_id=ACTOR) == ["alice@example.com", "bob@example.com"]
    assert repo.claim(actor_id=ACTOR) == []

    assert all(e.notified_at is not None for e in repo.entries())
    [entry] = _journal(conn)
    assert (entry.action, entry.actor_id, entry.target, entry.details) == (
        "waitlist.notify",
        ACTOR,
        None,
        {"queued": 2},
    )


def test_stale_claim_is_taken_again(conn) -> None:
    """A claim older than the timeout (crash during the sending) is retried."""
    repo = _repo(conn)
    repo.add("alice@example.com")
    repo.claim(actor_id=ACTOR)
    _sql(conn, "UPDATE {t} SET notified_at = now() - interval '2 hours'")

    assert repo.claim(actor_id=ACTOR) == ["alice@example.com"]


def test_sending_deletes_sent_and_releases_failed(conn) -> None:
    """With the mailer mocked: sent addresses are erased, failed ones wait."""
    repo = _repo(conn)
    repo.add("alice@example.com")
    repo.add("bob@example.com")
    emails = repo.claim(actor_id=ACTOR)

    class HalfMailer(FakeMailer):
        def send(self, email) -> None:
            self.fail = email.to.startswith("bob")
            super().send(email)

    @contextmanager
    def opened():
        other = _connect()
        try:
            yield _repo(other)
        finally:
            other.close()

    assert send_reopening(emails, mailer=HalfMailer(), open_waitlist=opened) == (1, 1)

    [left] = repo.entries()
    assert (left.email, left.notified_at) == ("bob@example.com", None)


def test_delete_journals_without_the_address(conn) -> None:
    """Deletion on request: the journal keeps no trace of the address."""
    repo = _repo(conn)
    repo.add("alice@example.com")

    assert repo.delete("alice@example.com", actor_id=ACTOR) is True
    assert repo.delete("alice@example.com", actor_id=ACTOR) is False

    assert repo.entries() == []
    [entry] = _journal(conn)
    assert entry.action == "waitlist.delete"
    assert "alice" not in str(entry.details)
