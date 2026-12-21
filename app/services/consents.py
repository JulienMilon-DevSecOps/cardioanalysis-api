"""User agreements (``consents`` table): dated, versioned, append only.

Each change adds a row (type, document version, granted, server time,
source); the current state of a consent is its latest row. The rules of a
change are in :func:`decide`, a pure function:

* only the version in force of the document can be agreed to or withdrawn;
* the required agreements (``age_18``, ``terms``, ``health_data``) cannot be
  withdrawn: leaving them means leaving the service, through the account
  deletion (``DELETE /v1/me``), which also erases these rows;
* a request that changes nothing writes nothing.

The versions in force are the ``consent_versions`` setting
(``app/services/settings.py``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from psycopg2 import sql

from app.config import DB_SCHEMA
from app.services.accounts import ACCOUNTS_TABLE, AccountNotFoundError

CONSENTS_TABLE = "consents"
VERSIONS_SETTING = "consent_versions"

_COLUMNS = ("consent_type", "version", "granted", "source", "recorded_at")


class ConsentType(StrEnum):
    """Document the user agrees to."""

    AGE_18 = "age_18"
    TERMS = "terms"
    HEALTH_DATA = "health_data"
    CONTACT = "contact"
    NEWSLETTER = "newsletter"


# Agreements without which the service cannot be used
REQUIRED_CONSENTS = frozenset(
    {ConsentType.AGE_18, ConsentType.TERMS, ConsentType.HEALTH_DATA}
)


class ConsentSource(StrEnum):
    """Where a consent row comes from."""

    SIGNUP = "signup"
    PROFILE = "profile"
    RECONSENT = "reconsent"


class ConsentVersionsUnavailableError(Exception):
    """The ``consent_versions`` setting is missing or incomplete."""


class ConsentVersionMismatchError(Exception):
    """The version sent is not the version in force of the document."""

    def __init__(self, consent_type: ConsentType, current_version: str) -> None:
        """Keep the version in force for the error response."""
        super().__init__(f"{consent_type}: version in force is {current_version}")
        self.consent_type = consent_type
        self.current_version = current_version


class RequiredConsentWithdrawalError(Exception):
    """A required agreement cannot be withdrawn: delete the account instead."""


@dataclass(frozen=True)
class ConsentRecord:
    """One row of ``consents``."""

    consent_type: ConsentType
    version: str
    granted: bool
    source: ConsentSource
    recorded_at: datetime


@dataclass(frozen=True)
class ConsentState:
    """Current state of one consent type for a user."""

    consent_type: ConsentType
    current_version: str
    last: ConsentRecord | None

    @property
    def required(self) -> bool:
        """Tell whether the service cannot be used without this agreement."""
        return self.consent_type in REQUIRED_CONSENTS

    @property
    def granted(self) -> bool | None:
        """Latest answer; ``None`` if the user never answered."""
        return self.last.granted if self.last else None

    @property
    def up_to_date(self) -> bool:
        """Tell whether the latest answer is about the version in force."""
        return self.last is not None and self.last.version == self.current_version


def parse_versions(value: object) -> dict[ConsentType, str]:
    """Check the ``consent_versions`` setting and return it by consent type.

    Raises:
        ConsentVersionsUnavailableError: missing, not an object, or without a
            non-empty version for every type.

    """
    if not isinstance(value, dict):
        raise ConsentVersionsUnavailableError(VERSIONS_SETTING)
    versions: dict[ConsentType, str] = {}
    for consent_type in ConsentType:
        version = value.get(str(consent_type))
        if not isinstance(version, str) or not version:
            raise ConsentVersionsUnavailableError(f"{VERSIONS_SETTING}.{consent_type}")
        versions[consent_type] = version
    return versions


def current_states(
    history: Sequence[ConsentRecord], versions: Mapping[ConsentType, str]
) -> list[ConsentState]:
    """Return the state of every consent type, in ``ConsentType`` order.

    ``history`` is newest first: the first record of a type is its state.
    """
    latest: dict[ConsentType, ConsentRecord] = {}
    for record in history:
        latest.setdefault(record.consent_type, record)
    return [
        ConsentState(consent_type, versions[consent_type], latest.get(consent_type))
        for consent_type in ConsentType
    ]


def has_agreed(history: Sequence[ConsentRecord], consent_type: ConsentType) -> bool:
    """Tell whether the latest answer is an agreement, whatever its version.

    ``history`` is newest first.
    """
    return next((r.granted for r in history if r.consent_type == consent_type), False)


def missing_agreement(history: Sequence[ConsentRecord]) -> ConsentType | None:
    """Return the first required agreement not given, in ``ConsentType`` order.

    ``None`` when all of them are given, whatever their version. ``history``
    is newest first.
    """
    return next(
        (
            t
            for t in ConsentType
            if t in REQUIRED_CONSENTS and not has_agreed(history, t)
        ),
        None,
    )


def decide(
    consent_type: ConsentType,
    *,
    granted: bool,
    version: str,
    current_version: str,
    last: ConsentRecord | None,
) -> ConsentSource | None:
    """Check a change and return the source of the row to add, or ``None``.

    ``None`` means the request repeats the current state: nothing to write.
    A new agreement to a document whose previous answer was about another
    version is a ``reconsent``; any other change comes from the ``profile``.

    Raises:
        RequiredConsentWithdrawalError: ``granted`` is false for a required
            agreement.
        ConsentVersionMismatchError: ``version`` is not ``current_version``.

    """
    if not granted and consent_type in REQUIRED_CONSENTS:
        raise RequiredConsentWithdrawalError(consent_type)
    if version != current_version:
        raise ConsentVersionMismatchError(consent_type, current_version)
    if last is not None and last.granted == granted and last.version == version:
        return None
    if granted and last is not None and last.version != version:
        return ConsentSource.RECONSENT
    return ConsentSource.PROFILE


class ConsentRepository:
    """SQL access to ``consents`` over an open psycopg2 connection.

    Rows are only ever inserted. The caller owns the connection.
    """

    def __init__(
        self,
        conn,
        *,
        schema: str = DB_SCHEMA,
        table: str = CONSENTS_TABLE,
        accounts_table: str = ACCOUNTS_TABLE,
    ) -> None:
        """Bind the repository to a connection and to the tables to use."""
        self._conn = conn
        self._table = sql.SQL("{}.{}").format(
            sql.Identifier(schema), sql.Identifier(table)
        )
        self._accounts = sql.SQL("{}.{}").format(
            sql.Identifier(schema), sql.Identifier(accounts_table)
        )
        self._columns = sql.SQL(", ").join(map(sql.Identifier, _COLUMNS))

    def history(self, user_id: str) -> list[ConsentRecord]:
        """Return every row of the user, newest first."""
        with self._conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT {} FROM {} WHERE user_id = %s"
                    " ORDER BY recorded_at DESC, id DESC"
                ).format(self._columns, self._table),
                (user_id,),
            )
            rows = cur.fetchall()
        self._conn.commit()
        return [_to_record(row) for row in rows]

    def record(
        self,
        user_id: str,
        consent_type: ConsentType,
        *,
        granted: bool,
        version: str,
        current_version: str,
    ) -> bool:
        """Apply a change checked by :func:`decide`; tell whether a row was added.

        The account row is locked meanwhile, so that two requests of the same
        user are applied one after the other.

        Raises:
            AccountNotFoundError: the user has no account.
            RequiredConsentWithdrawalError, ConsentVersionMismatchError: see
                :func:`decide`; nothing is written.

        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE user_id = %s FOR UPDATE").format(
                        self._accounts
                    ),
                    (user_id,),
                )
                if cur.fetchone() is None:
                    raise AccountNotFoundError(user_id)
                cur.execute(
                    sql.SQL(
                        "SELECT {} FROM {} WHERE user_id = %s AND consent_type = %s"
                        " ORDER BY recorded_at DESC, id DESC LIMIT 1"
                    ).format(self._columns, self._table),
                    (user_id, str(consent_type)),
                )
                row = cur.fetchone()
                source = decide(
                    consent_type,
                    granted=granted,
                    version=version,
                    current_version=current_version,
                    last=_to_record(row) if row else None,
                )
                if source is not None:
                    cur.execute(
                        sql.SQL(
                            "INSERT INTO {} (user_id, consent_type, version, granted,"
                            " source) VALUES (%s, %s, %s, %s, %s)"
                        ).format(self._table),
                        (user_id, str(consent_type), version, granted, str(source)),
                    )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return source is not None


def _to_record(row: tuple) -> ConsentRecord:
    values = dict(zip(_COLUMNS, row, strict=True))
    return ConsentRecord(
        consent_type=ConsentType(values["consent_type"]),
        version=values["version"],
        granted=values["granted"],
        source=ConsentSource(values["source"]),
        recorded_at=values["recorded_at"],
    )
