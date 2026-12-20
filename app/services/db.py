"""Database access: connections built from the app settings.

Builds an :class:`HRVRepository` configured from the app settings. Routers
call this factory and handle the connection lifecycle (``with``) and any
``psycopg2`` errors themselves — this module returns a native cardiolab
object, it never touches FastAPI's request/response cycle.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg2
from cardiolab.database.repository import HRVRepository

from app.config import DB_HOST, DB_NAME, DB_PASSWORD, DB_PORT, DB_USER


def get_repository() -> HRVRepository:
    """Build an ``HRVRepository`` configured from the app settings."""
    return HRVRepository(
        host=DB_HOST,
        database=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        port=DB_PORT,
    )


def erase_health_data(user_id: str) -> dict[str, int]:
    """Delete every cardiolab row of ``user_id``, in one transaction.

    Returns the number of deleted rows per table (all 0 when nothing is left).
    """
    with get_repository() as repo:
        return repo.delete_user_data(user_id)


@contextmanager
def user_lock(conn, user_id: str) -> Iterator[None]:
    """Let one request at a time change the health data of ``user_id``.

    ``conn`` is another connection than the repository's: the lock is released
    when the block ends, once the repository has committed. Nothing else may
    be pending on ``conn``.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"health-data:{user_id}",),
        )
    try:
        yield
    finally:
        conn.rollback()


def get_connection():
    """Open a plain ``psycopg2`` connection from the app settings.

    For the API's own SQL (migrations, API tables); the caller closes it.
    """
    return psycopg2.connect(
        host=DB_HOST,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        port=DB_PORT,
        connect_timeout=10,
    )
