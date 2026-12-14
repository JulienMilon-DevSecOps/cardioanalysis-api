"""Features switched on and off without a deployment (``features`` table).

Two independent things decide whether a user sees a feature:

* its **state**, for everybody: ``off`` (nobody), ``admin`` (administrators
  only, to try it on real data), ``beta`` and ``all`` (every approved account;
  ``beta`` only adds a badge in the menu);
* an **override** for one account (``feature_overrides``), which wins over the
  state: open a feature to one tester, or close it for one account.

A **locked** feature always stays ``all`` and takes no override: it is a right
of the user (``data.export``, GDPR art. 20), not a product choice. The
database refuses an unlocked state for it; this service refuses overrides.

The rule is :func:`is_enabled`, a pure function. Routes use it through
``require_feature(key)`` (``app/dependencies.py``). Administration routes and
the GDPR routes (``/v1/me``, consents, account deletion) never depend on a
feature: an administrator cannot lock themselves out by switching features off.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from psycopg2 import sql

from app.config import DB_SCHEMA
from app.services import audit
from app.services.accounts import (
    ACCOUNTS_TABLE,
    Account,
    AccountNotFoundError,
    AccountRole,
    AccountStatus,
)

FEATURES_TABLE = "features"
OVERRIDES_TABLE = "feature_overrides"

_COLUMNS = ("key", "label", "state", "requires", "locked", "updated_at")


class FeatureState(StrEnum):
    """Who sees a feature (without override)."""

    OFF = "off"
    ADMIN = "admin"
    BETA = "beta"
    ALL = "all"


class FeatureNotFoundError(Exception):
    """No feature has this key."""


class FeatureLockedError(Exception):
    """A locked feature cannot be switched off nor overridden."""


@dataclass(frozen=True)
class Feature:
    """One row of ``features``."""

    key: str
    label: str
    state: FeatureState
    requires: str | None
    locked: bool
    updated_at: datetime


@dataclass(frozen=True)
class FeatureOverride:
    """One row of ``feature_overrides``."""

    user_id: str
    feature_key: str
    enabled: bool


def is_enabled(
    feature: Feature | None, account: Account, override: bool | None = None
) -> bool:
    """Tell whether ``account`` may use ``feature``.

    In order: an unknown feature is off (closed by default); a locked feature
    is on for everybody; otherwise only approved accounts, for which an
    override decides, then the state (``admin``: administrators only;
    ``beta`` and ``all``: everybody; ``off``: nobody).
    """
    if feature is None:
        return False
    if feature.locked:
        return True
    if account.status is not AccountStatus.APPROVED:
        return False
    if override is not None:
        return override
    if feature.state is FeatureState.ADMIN:
        return account.role is AccountRole.ADMIN
    return feature.state in (FeatureState.BETA, FeatureState.ALL)


class FeatureRepository:
    """SQL access to ``features`` and ``feature_overrides``.

    Every administration change is journaled in the same transaction. The
    caller owns the connection.
    """

    def __init__(
        self,
        conn,
        *,
        schema: str = DB_SCHEMA,
        table: str = FEATURES_TABLE,
        overrides_table: str = OVERRIDES_TABLE,
        accounts_table: str = ACCOUNTS_TABLE,
        audit_table: str = audit.AUDIT_TABLE,
    ) -> None:
        """Bind the repository to a connection and to the tables to use."""

        def qualified(name: str) -> sql.Composed:
            return sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(name))

        self._conn = conn
        self._table = qualified(table)
        self._overrides = qualified(overrides_table)
        self._accounts = qualified(accounts_table)
        self._audit_table = audit.table(schema, audit_table)
        self._columns = sql.SQL(", ").join(map(sql.Identifier, _COLUMNS))

    def _read(self, query: sql.Composable, params: tuple) -> list[tuple]:
        with self._conn.cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
        self._conn.commit()
        return rows

    def get(self, key: str) -> Feature | None:
        """Return the feature, or ``None`` if the key is unknown."""
        rows = self._read(
            sql.SQL("SELECT {} FROM {} WHERE key = %s").format(
                self._columns, self._table
            ),
            (key,),
        )
        return _to_feature(rows[0]) if rows else None

    def list_features(self) -> list[Feature]:
        """Return every feature, by key."""
        rows = self._read(
            sql.SQL("SELECT {} FROM {} ORDER BY key").format(
                self._columns, self._table
            ),
            (),
        )
        return [_to_feature(row) for row in rows]

    def list_overrides(self) -> list[FeatureOverride]:
        """Return every override, by feature then user."""
        rows = self._read(
            sql.SQL(
                "SELECT user_id, feature_key, enabled FROM {}"
                " ORDER BY feature_key, user_id"
            ).format(self._overrides),
            (),
        )
        return [FeatureOverride(str(u), k, e) for u, k, e in rows]

    def overrides_for(self, user_id: str) -> dict[str, bool]:
        """Return the user's overrides, by feature key."""
        rows = self._read(
            sql.SQL("SELECT feature_key, enabled FROM {} WHERE user_id = %s").format(
                self._overrides
            ),
            (user_id,),
        )
        return dict(rows)

    def access(self, key: str, user_id: str) -> tuple[Feature | None, bool | None]:
        """Return the feature and the user's override for it, in one query."""
        columns = sql.SQL(", ").join(
            sql.SQL("f.{}").format(sql.Identifier(c)) for c in _COLUMNS
        )
        rows = self._read(
            sql.SQL(
                "SELECT {}, o.enabled FROM {} f LEFT JOIN {} o"
                " ON o.feature_key = f.key AND o.user_id = %s WHERE f.key = %s"
            ).format(columns, self._table, self._overrides),
            (user_id, key),
        )
        if not rows:
            return None, None
        return _to_feature(rows[0][:-1]), rows[0][-1]

    def set_state(self, key: str, state: FeatureState, *, actor_id: str) -> Feature:
        """Change the state of a feature and journal it (``feature.update``).

        Setting the current state again changes and journals nothing.

        Raises:
            FeatureNotFoundError: unknown key.
            FeatureLockedError: the feature is locked and ``state`` is not ``all``.

        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL("SELECT {} FROM {} WHERE key = %s FOR UPDATE").format(
                        self._columns, self._table
                    ),
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    raise FeatureNotFoundError(key)
                feature = _to_feature(row)
                if feature.locked and state is not FeatureState.ALL:
                    raise FeatureLockedError(key)
                if feature.state is not state:
                    cur.execute(
                        sql.SQL(
                            "UPDATE {} SET state = %s, updated_at = now()"
                            " WHERE key = %s RETURNING {}"
                        ).format(self._table, self._columns),
                        (str(state), key),
                    )
                    previous, feature = feature, _to_feature(cur.fetchone())
                    audit.insert_entry(
                        cur,
                        self._audit_table,
                        actor_id=actor_id,
                        action="feature.update",
                        target=key,
                        details={"from": str(previous.state), "to": str(state)},
                    )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return feature

    def set_override(
        self, key: str, user_id: str, *, enabled: bool, actor_id: str
    ) -> FeatureOverride:
        """Create or replace the override of one account (``feature.override.set``).

        Raises:
            FeatureNotFoundError: unknown key.
            FeatureLockedError: the feature is locked.
            AccountNotFoundError: the user has no account.

        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL("SELECT locked FROM {} WHERE key = %s").format(self._table),
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    raise FeatureNotFoundError(key)
                if row[0]:
                    raise FeatureLockedError(key)
                cur.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE user_id = %s FOR SHARE").format(
                        self._accounts
                    ),
                    (user_id,),
                )
                if cur.fetchone() is None:
                    raise AccountNotFoundError(user_id)
                cur.execute(
                    sql.SQL(
                        "INSERT INTO {} (user_id, feature_key, enabled)"
                        " VALUES (%s, %s, %s) ON CONFLICT (user_id, feature_key)"
                        " DO UPDATE SET enabled = EXCLUDED.enabled"
                    ).format(self._overrides),
                    (user_id, key, enabled),
                )
                audit.insert_entry(
                    cur,
                    self._audit_table,
                    actor_id=actor_id,
                    action="feature.override.set",
                    target=user_id,
                    details={"feature": key, "enabled": enabled},
                )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return FeatureOverride(user_id, key, enabled)

    def delete_override(self, key: str, user_id: str, *, actor_id: str) -> bool:
        """Remove the override of one account; tell whether there was one.

        Only an actual removal is journaled (``feature.override.delete``).
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {} WHERE user_id = %s AND feature_key = %s"
                    ).format(self._overrides),
                    (user_id, key),
                )
                deleted = cur.rowcount > 0
                if deleted:
                    audit.insert_entry(
                        cur,
                        self._audit_table,
                        actor_id=actor_id,
                        action="feature.override.delete",
                        target=user_id,
                        details={"feature": key},
                    )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return deleted


def _to_feature(row: tuple) -> Feature:
    values = dict(zip(_COLUMNS, row, strict=True))
    values["state"] = FeatureState(values["state"])
    return Feature(**values)
