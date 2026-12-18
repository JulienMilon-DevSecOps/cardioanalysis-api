"""Integration test of the erasure of cardiolab data, against a real Postgres.

Activated when ``DB_HOST_TEST`` is set. The tables are built by cardiolab's
own migrations as temporary tables: ``search_path`` is limited to ``pg_temp``,
so the real tables cannot be reached and nothing is left after the test. A
cardiolab upgrade that adds a user table is therefore covered without any
change here.
"""

import os
import uuid
from collections.abc import Iterator
from contextlib import nullcontext

import pytest
from cardiolab.database.repository import HRVRepository

from app.services import db

# Values of the required columns, by type; text columns receive the user id, so
# that keys such as activity_id differ between users.
_VALUES = {
    "date": "2026-01-15",
    "ARRAY": [800.0, 810.0],
}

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


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> Iterator[HRVRepository]:
    """Open a repository on temporary tables, used by ``erase_health_data``."""
    repository = HRVRepository(
        host=os.environ["DB_HOST_TEST"],
        database=os.environ["DB_NAME_TEST"],
        user=os.environ["DB_USER_TEST"],
        password=os.environ["DB_PASSWORD_TEST"],
        port=int(os.environ.get("DB_PORT_TEST", "5432")),
    )
    with repository as opened:
        with opened._conn.cursor() as cur:
            cur.execute("SET search_path TO pg_temp")
        opened.run_migrations()
        monkeypatch.setattr(db, "get_repository", lambda: nullcontext(opened))
        yield opened


def _user_tables(cur) -> list[str]:
    """Return every table with a ``user_id`` column, read from the database."""
    cur.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid "
        "WHERE c.relnamespace = pg_my_temp_schema() AND c.relkind = 'r' "
        "AND a.attname = 'user_id' ORDER BY 1"
    )
    return [row[0] for row in cur.fetchall()]


def _insert_row(cur, table: str, user_id: str) -> None:
    """Insert one row with only the required columns."""
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = pg_my_temp_schema()::regnamespace::text "
        "AND table_name = %s AND is_nullable = 'NO' AND column_default IS NULL",
        (table,),
    )
    values = {**_VALUES, "text": user_id}
    row = {name: values[data_type] for name, data_type in cur.fetchall()}
    columns = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    cur.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
        tuple(row.values()),
    )


def _count(cur, table: str, user_id: str) -> int:
    cur.execute(
        f"SELECT count(*) FROM {table} WHERE user_id = %s",  # noqa: S608
        (user_id,),
    )
    return cur.fetchone()[0]


def test_erasure_leaves_no_row_in_any_user_table(repo: HRVRepository) -> None:
    """One row per table for two users: only the erased user's rows go."""
    erased, kept = str(uuid.uuid4()), str(uuid.uuid4())
    with repo._conn.cursor() as cur:
        tables = _user_tables(cur)
        for table in tables:
            _insert_row(cur, table, erased)
            _insert_row(cur, table, kept)

        counts = db.erase_health_data(erased)

        assert {"hrv_autonomic_tests", "hrv_hr_max_tests"} <= set(tables)
        assert counts == dict.fromkeys(tables, 1)
        assert {t: _count(cur, t, erased) for t in tables} == dict.fromkeys(tables, 0)
        assert {t: _count(cur, t, kept) for t in tables} == dict.fromkeys(tables, 1)
