"""Registration periods of the beta: open, closing date, cap, approval mode.

The settings are one JSON value of ``app_settings`` (key ``registration``,
migration A007), read when an account is about to be created, so that a change
applies at once. The rule is :func:`refusal`, a pure function:

* **closed**: the administrator's switch is off, or the closing date is past;
* **full**: the accounts that hold a place (every status but ``rejected``:
  a refusal frees the place) reach ``max_accounts``.

Registration is closed when the value is missing or unreadable: a mistake
never opens it.

Keycloak's own registration switch is opened and closed by hand, alongside.
The API is the barrier that cannot be bypassed: at the user's first call, no
account is created while registration is closed or full
(``app/services/first_login.py``); the Keycloak identity is kept, and the
user's next call after a reopening creates the account normally.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum

from psycopg2 import sql
from psycopg2.extras import Json

from app.config import DB_SCHEMA
from app.services import audit
from app.services.accounts import ACCOUNTS_TABLE, AccountStatus
from app.services.settings import SETTINGS_TABLE

logger = logging.getLogger(__name__)

SETTING_KEY = "registration"


class ApprovalMode(StrEnum):
    """What happens to a new account."""

    MANUAL = "manual"  # waits for an administrator (pending)
    AUTO = "auto"  # approved at once (its email is already verified)


class RefusalReason(StrEnum):
    """Why no account can be created now."""

    CLOSED = "closed"
    FULL = "full"


@dataclass(frozen=True)
class RegistrationSettings:
    """The ``registration`` setting. The defaults are the closed state."""

    open: bool = False
    closes_at: datetime | None = None
    max_accounts: int | None = None
    approval_mode: ApprovalMode = ApprovalMode.MANUAL

    @classmethod
    def from_value(cls, value: object) -> RegistrationSettings:
        """Decode the stored JSON; missing or unreadable means closed."""
        if value is None:
            return cls()
        try:
            if not isinstance(value, dict):
                raise TypeError(type(value).__name__)
            closes_at = value.get("closes_at")
            max_accounts = value.get("max_accounts")
            if max_accounts is not None and (
                isinstance(max_accounts, bool) or not isinstance(max_accounts, int)
            ):
                raise TypeError("max_accounts")
            return cls(
                open=value.get("open") is True,
                closes_at=_aware(datetime.fromisoformat(closes_at))
                if closes_at
                else None,
                max_accounts=max_accounts,
                approval_mode=ApprovalMode(
                    value.get("approval_mode", ApprovalMode.MANUAL)
                ),
            )
        except (TypeError, ValueError) as exc:
            # The value never contains personal data: it can be named in the log
            logger.error(
                "Setting %s unreadable (%s): registration closed",
                SETTING_KEY,
                type(exc).__name__,
            )
            return cls()

    def to_value(self) -> dict:
        """Encode for ``app_settings`` (dates in ISO 8601, UTC)."""
        value = asdict(self)
        value["closes_at"] = (
            self.closes_at.astimezone(UTC).isoformat() if self.closes_at else None
        )
        value["approval_mode"] = str(self.approval_mode)
        return value


def _aware(moment: datetime) -> datetime:
    """Read a date without time zone as UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def is_open_now(settings: RegistrationSettings, now: datetime) -> bool:
    """Tell whether the switch is on and the closing date not reached."""
    return settings.open and (settings.closes_at is None or now < settings.closes_at)


def refusal(
    settings: RegistrationSettings, occupied: int, now: datetime
) -> RefusalReason | None:
    """Return why no account can be created now, or ``None`` if one can.

    ``occupied`` is the number of accounts holding a place.
    """
    if not is_open_now(settings, now):
        return RefusalReason.CLOSED
    if settings.max_accounts is not None and occupied >= settings.max_accounts:
        return RefusalReason.FULL
    return None


@dataclass(frozen=True)
class StoredRegistration:
    """The setting as stored, with its last change."""

    settings: RegistrationSettings
    updated_at: datetime | None
    updated_by: str | None


class RegistrationRepository:
    """SQL access to the ``registration`` setting and to the places taken.

    The caller owns the connection. Every change is journaled in the same
    transaction (``registration.update``).
    """

    def __init__(
        self,
        conn,
        *,
        schema: str = DB_SCHEMA,
        settings_table: str = SETTINGS_TABLE,
        accounts_table: str = ACCOUNTS_TABLE,
        audit_table: str = audit.AUDIT_TABLE,
    ) -> None:
        """Bind the repository to a connection and to the tables to use."""

        def qualified(name: str) -> sql.Composed:
            return sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(name))

        self._conn = conn
        self._settings = qualified(settings_table)
        self._accounts = qualified(accounts_table)
        self._audit_table = audit.table(schema, audit_table)

    def stored(self) -> StoredRegistration:
        """Return the setting and its last change (closed if missing)."""
        with self._conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT value, updated_at, updated_by FROM {} WHERE key = %s"
                ).format(self._settings),
                (SETTING_KEY,),
            )
            row = cur.fetchone()
        self._conn.commit()
        if row is None:
            return StoredRegistration(RegistrationSettings(), None, None)
        return StoredRegistration(
            RegistrationSettings.from_value(row[0]),
            row[1],
            str(row[2]) if row[2] else None,
        )

    def get(self) -> RegistrationSettings:
        """Return the setting (closed if missing or unreadable)."""
        return self.stored().settings

    def occupied(self) -> int:
        """Return the number of accounts holding a place (all but rejected)."""
        with self._conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE status <> %s").format(
                    self._accounts
                ),
                (str(AccountStatus.REJECTED),),
            )
            count = cur.fetchone()[0]
        self._conn.commit()
        return count

    def update(
        self, settings: RegistrationSettings, *, actor_id: str
    ) -> StoredRegistration:
        """Replace the setting and journal it; the same value changes nothing."""
        new_value = settings.to_value()
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL("SELECT value FROM {} WHERE key = %s FOR UPDATE").format(
                        self._settings
                    ),
                    (SETTING_KEY,),
                )
                row = cur.fetchone()
                previous = RegistrationSettings.from_value(row[0] if row else None)
                if row is None or previous != settings:
                    cur.execute(
                        sql.SQL(
                            "INSERT INTO {} (key, value, updated_at, updated_by)"
                            " VALUES (%s, %s, now(), %s) ON CONFLICT (key) DO UPDATE"
                            " SET value = EXCLUDED.value,"
                            " updated_at = EXCLUDED.updated_at,"
                            " updated_by = EXCLUDED.updated_by"
                        ).format(self._settings),
                        (SETTING_KEY, Json(new_value), actor_id),
                    )
                    audit.insert_entry(
                        cur,
                        self._audit_table,
                        actor_id=actor_id,
                        action="registration.update",
                        target=None,
                        details={"from": previous.to_value(), "to": new_value},
                    )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return self.stored()
