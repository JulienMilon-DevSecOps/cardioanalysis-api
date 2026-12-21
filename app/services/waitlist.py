"""Waiting list of the beta: addresses to tell when registration opens again.

* **Joining** (``POST /v1/public/waitlist``, no account): only while
  registration is closed or full. The answer is the same whether the address
  is new or already listed (no enumeration); asking again renews the consent.
* **Notifying** (administrator, only while registration is open): the
  addresses are *claimed* (``notified_at``), then the e-mails leave after the
  response. Each address is deleted as soon as its e-mail has left; an
  address whose e-mail failed is released and waits for the next notify. A
  claim left by a crash is taken again after ``CLAIM_TIMEOUT_MINUTES``.
* **Retention**: an address never notified is deleted after
  ``WAITLIST_RETENTION_DAYS`` (365 by default). Expired addresses are purged
  whenever the list is read or written: no scheduled task is needed.

No address ever appears in the logs nor in the audit journal: the journal
keeps counts only (``waitlist.notify``, ``waitlist.delete``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from psycopg2 import sql

from app.config import DB_SCHEMA, WAITLIST_MAX_ENTRIES, WAITLIST_RETENTION_DAYS
from app.services import audit, notifications
from app.services.mailer import Mailer

logger = logging.getLogger(__name__)

WAITLIST_TABLE = "waitlist"
CLAIM_TIMEOUT_MINUTES = 60

# Deliberately simple: one @, no space, control character, angle bracket,
# quote or comma (they would let a display name or a second address into the
# header), and a domain name made of labels: no address in brackets. The real
# check is the e-mail itself (an address that does not exist only costs one
# failed sending).
_EMAIL = re.compile(
    r"^[^@\s<>()\[\],;:\"\\]{1,64}"
    r"@(?:[^\W_](?:(?:[^\W_]|-){0,61}[^\W_])?\.)+[^\W\d_]{2,63}$"
)


def normalize_email(value: str) -> str:
    """Return the address trimmed and in lower case.

    Raises:
        ValueError: if it does not look like an e-mail address.

    """
    email = value.strip().lower()
    if len(email) > 254 or not _EMAIL.fullmatch(email) or not email.isprintable():
        raise ValueError("not an e-mail address")
    return email


@dataclass(frozen=True)
class WaitlistEntry:
    """One address of the waiting list."""

    email: str
    consent_at: datetime
    notified_at: datetime | None


class WaitlistStore(Protocol):
    """What sending the e-mails needs from the list."""

    def remove(self, email: str) -> None:
        """Delete an address whose e-mail has left."""

    def release(self, email: str) -> None:
        """Give back an address whose e-mail failed."""


class WaitlistRepository:
    """SQL access to ``waitlist``. The caller owns the connection."""

    def __init__(
        self,
        conn,
        *,
        schema: str = DB_SCHEMA,
        table: str = WAITLIST_TABLE,
        audit_table: str = audit.AUDIT_TABLE,
        retention_days: int = WAITLIST_RETENTION_DAYS,
        max_entries: int = WAITLIST_MAX_ENTRIES,
    ) -> None:
        """Bind the repository to a connection and to the tables to use."""
        self._conn = conn
        self._table = sql.SQL("{}.{}").format(
            sql.Identifier(schema), sql.Identifier(table)
        )
        self._audit_table = audit.table(schema, audit_table)
        self._retention_days = retention_days
        self._max_entries = max_entries

    def _purge_expired(self, cur) -> int:
        cur.execute(
            sql.SQL(
                "DELETE FROM {} WHERE consent_at < now() - make_interval(days => %s)"
            ).format(self._table),
            (self._retention_days,),
        )
        return cur.rowcount

    def _run(self, work: Callable):
        """Run ``work(cursor)`` in one transaction (rolled back on error)."""
        try:
            with self._conn.cursor() as cur:
                result = work(cur)
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return result

    def add(self, email: str) -> bool:
        """Add an address, or renew its consent if it is already listed.

        Returns ``False`` only when the list is full (``max_entries``): the
        caller answers the same either way.
        """

        def work(cur) -> bool:
            self._purge_expired(cur)
            cur.execute(
                sql.SQL(
                    "INSERT INTO {table} (email, consent_at)"
                    " SELECT %s, now() WHERE (SELECT count(*) FROM {table}) < %s"
                    " ON CONFLICT (email) DO UPDATE SET consent_at = now()"
                    " RETURNING email"
                ).format(table=self._table),
                (email, self._max_entries),
            )
            if cur.fetchone() is not None:
                return True
            # Full: an address already listed still renews its consent
            cur.execute(
                sql.SQL(
                    "UPDATE {} SET consent_at = now() WHERE email = %s RETURNING email"
                ).format(self._table),
                (email,),
            )
            return cur.fetchone() is not None

        added = self._run(work)
        if not added:
            logger.warning(
                "Waitlist full (%d addresses): address not added", self._max_entries
            )
        return added

    def entries(self) -> list[WaitlistEntry]:
        """Return the addresses, oldest first (expired ones purged first)."""

        def work(cur) -> list[WaitlistEntry]:
            self._purge_expired(cur)
            cur.execute(
                sql.SQL(
                    "SELECT email, consent_at, notified_at FROM {}"
                    " ORDER BY consent_at, email"
                ).format(self._table)
            )
            return [WaitlistEntry(*row) for row in cur.fetchall()]

        return self._run(work)

    def claim(self, *, actor_id: str) -> list[str]:
        """Mark the addresses to notify and journal it (``waitlist.notify``).

        Takes the addresses not being notified, and those whose claim is older
        than ``CLAIM_TIMEOUT_MINUTES`` (a sending interrupted by a crash).
        Nothing is journaled when there is no address.
        """

        def work(cur) -> list[str]:
            self._purge_expired(cur)
            cur.execute(
                sql.SQL(
                    "UPDATE {} SET notified_at = now()"
                    " WHERE notified_at IS NULL"
                    " OR notified_at < now() - make_interval(mins => %s)"
                    " RETURNING email"
                ).format(self._table),
                (CLAIM_TIMEOUT_MINUTES,),
            )
            emails = sorted(row[0] for row in cur.fetchall())
            if emails:
                audit.insert_entry(
                    cur,
                    self._audit_table,
                    actor_id=actor_id,
                    action="waitlist.notify",
                    target=None,
                    details={"queued": len(emails)},
                )
            return emails

        return self._run(work)

    def remove(self, email: str) -> None:
        """Delete an address whose e-mail has left."""
        self._run(
            lambda cur: cur.execute(
                sql.SQL("DELETE FROM {} WHERE email = %s").format(self._table),
                (email,),
            )
        )

    def release(self, email: str) -> None:
        """Give back an address whose e-mail failed (next notify retries it)."""
        self._run(
            lambda cur: cur.execute(
                sql.SQL("UPDATE {} SET notified_at = NULL WHERE email = %s").format(
                    self._table
                ),
                (email,),
            )
        )

    def delete(self, email: str, *, actor_id: str) -> bool:
        """Delete one address on request (``waitlist.delete``, without the address).

        Returns ``False`` if it was not listed.
        """

        def work(cur) -> bool:
            cur.execute(
                sql.SQL("DELETE FROM {} WHERE email = %s").format(self._table),
                (email,),
            )
            if cur.rowcount == 0:
                return False
            audit.insert_entry(
                cur,
                self._audit_table,
                actor_id=actor_id,
                action="waitlist.delete",
                target=None,
                details={},
            )
            return True

        return self._run(work)


def send_reopening(
    emails: list[str],
    *,
    mailer: Mailer,
    open_waitlist: Callable[[], AbstractContextManager[WaitlistStore]],
) -> tuple[int, int]:
    """Send « Les inscriptions sont ouvertes » to each claimed address.

    Runs after the response, on its own connection (``open_waitlist``). Each
    address is deleted as soon as its e-mail has left, released if it failed.
    Returns the number of e-mails sent and failed; never raises.
    """
    sent = failed = 0
    try:
        with open_waitlist() as waitlist:
            for email in emails:
                if notifications.registration_reopened(email, mailer=mailer):
                    waitlist.remove(email)
                    sent += 1
                else:
                    waitlist.release(email)
                    failed += 1
    except Exception as exc:  # noqa: BLE001 — claimed addresses are retried later
        logger.error("Waitlist notify interrupted: %s", type(exc).__name__)
    logger.info("Waitlist notified: %d sent, %d failed", sent, failed)
    return sent, failed
