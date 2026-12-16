"""Application settings (``app_settings`` table): one JSON value per key.

Settings are read on each request that needs them, so that a change made in
the database applies at once. Keys in use:

* ``consent_versions``: version in force of each consent document
  (see ``app/services/consents.py``);
* ``survey_version``: version of the beta survey (``app/services/beta_survey.py``);
* ``registration``: registration periods, cap and approval mode
  (``app/services/registration.py``, which reads and writes it).
"""

from __future__ import annotations

from psycopg2 import sql

from app.config import DB_SCHEMA

SETTINGS_TABLE = "app_settings"


class SettingsRepository:
    """Read access to ``app_settings`` over an open psycopg2 connection."""

    def __init__(
        self, conn, *, schema: str = DB_SCHEMA, table: str = SETTINGS_TABLE
    ) -> None:
        """Bind the repository to a connection and to the table to use."""
        self._conn = conn
        self._table = sql.SQL("{}.{}").format(
            sql.Identifier(schema), sql.Identifier(table)
        )

    def get(self, key: str) -> object | None:
        """Return the value of ``key`` (decoded JSON), or ``None`` if it is not set."""
        with self._conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT value FROM {} WHERE key = %s").format(self._table),
                (key,),
            )
            row = cur.fetchone()
        self._conn.commit()
        return row[0] if row else None
