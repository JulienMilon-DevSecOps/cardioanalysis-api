"""Integration tests of ``FeatureRepository`` against a real Postgres.

Activated when ``DB_HOST_TEST`` is set. The real tables are never touched:
isolated ``_cardioanalysis_test_*`` tables are built from the real migrations
(A001, A002, A005), dropped before and after each test.
"""

import os
import uuid

import psycopg2
import pytest

from app.services.accounts import AccountNotFoundError, AccountRepository
from app.services.audit import AuditRepository
from app.services.features import (
    FeatureLockedError,
    FeatureNotFoundError,
    FeatureRepository,
    FeatureState,
)
from app.services.migrations import MIGRATIONS_DIR

_SCHEMA = os.getenv("DB_SCHEMA_TEST", "cardioanalysis")
_ACCOUNTS = "_cardioanalysis_test_accounts"
_AUDIT = "_cardioanalysis_test_audit_log"
_FEATURES = "_cardioanalysis_test_features"
_OVERRIDES = "_cardioanalysis_test_feature_overrides"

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
        for table in (_OVERRIDES, _FEATURES, _AUDIT, _ACCOUNTS):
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
        cur.execute(f'SET search_path TO "{_SCHEMA}"')
        cur.execute(_migration("A001__accounts.sql").replace("accounts", _ACCOUNTS))
        cur.execute(_migration("A002__audit_log.sql").replace("audit_log", _AUDIT))
        cur.execute(
            _migration("A005__features.sql")
            .replace("feature_overrides", _OVERRIDES)
            .replace("features", _FEATURES)
            .replace("accounts", _ACCOUNTS)
        )
    connection.commit()
    yield connection
    connection.rollback()
    _drop(connection)
    connection.close()


@pytest.fixture
def features(conn) -> FeatureRepository:
    """Repository bound to the isolated tables."""
    return FeatureRepository(
        conn,
        schema=_SCHEMA,
        table=_FEATURES,
        overrides_table=_OVERRIDES,
        accounts_table=_ACCOUNTS,
        audit_table=_AUDIT,
    )


@pytest.fixture
def journal(conn) -> AuditRepository:
    """Journal reader bound to the isolated audit table."""
    return AuditRepository(conn, schema=_SCHEMA, name=_AUDIT)


def _account(conn) -> str:
    user_id = str(uuid.uuid4())
    AccountRepository(conn, schema=_SCHEMA, table=_ACCOUNTS, audit_table=_AUDIT).create(
        user_id, "Test"
    )
    return user_id


def _sql(conn, query: str, params: tuple = ()) -> None:
    with conn.cursor() as cur:
        cur.execute(query, params)
    conn.commit()


def test_initial_list(features: FeatureRepository) -> None:
    """Every feature starts off, except data.export: all and locked."""
    listed = features.list_features()

    assert len(listed) == 19
    assert [f.key for f in listed] == sorted(f.key for f in listed)
    export = features.get("data.export")
    assert (export.state, export.locked) == (FeatureState.ALL, True)
    others = [f for f in listed if f.key != "data.export"]
    assert {f.state for f in others} == {FeatureState.OFF}
    assert not any(f.locked for f in others)
    assert features.get("tests.thresholds").requires == "cardiolab>=0.6.0"


def test_database_keeps_a_locked_feature_on(conn) -> None:
    """Even in SQL, data.export cannot be switched off."""
    with pytest.raises(psycopg2.errors.CheckViolation):
        _sql(
            conn,
            f'UPDATE "{_SCHEMA}"."{_FEATURES}" SET state = %s'  # noqa: S608
            " WHERE key = 'data.export'",
            ("off",),
        )
    conn.rollback()


def test_key_format_is_checked(conn) -> None:
    """Keys are lowercase dotted names."""
    with pytest.raises(psycopg2.errors.CheckViolation):
        _sql(
            conn,
            f'INSERT INTO "{_SCHEMA}"."{_FEATURES}" (key, label)'  # noqa: S608
            " VALUES ('Tests VO2', 'x')",
        )
    conn.rollback()


def test_set_state_is_journaled(features: FeatureRepository, journal) -> None:
    """A change is journaled with the previous state; repeating it is not."""
    actor = str(uuid.uuid4())

    updated = features.set_state("tests.vo2max", FeatureState.BETA, actor_id=actor)
    features.set_state("tests.vo2max", FeatureState.BETA, actor_id=actor)

    assert updated.state is FeatureState.BETA
    entries, total = journal.list_entries(action="feature.update")
    assert total == 1
    assert (entries[0].target, entries[0].details) == (
        "tests.vo2max",
        {"from": "off", "to": "beta"},
    )


def test_set_state_refusals(features: FeatureRepository) -> None:
    """Unknown key and locked feature are refused, nothing changes."""
    with pytest.raises(FeatureNotFoundError):
        features.set_state("nope", FeatureState.ALL, actor_id="a")
    with pytest.raises(FeatureLockedError):
        features.set_state("data.export", FeatureState.OFF, actor_id="a")

    assert features.get("data.export").state is FeatureState.ALL


def test_overrides(conn, features: FeatureRepository, journal) -> None:
    """Set, replace, read in one query, delete once; all journaled."""
    user_id = _account(conn)
    actor = str(uuid.uuid4())

    features.set_override("import.polar", user_id, enabled=True, actor_id=actor)
    features.set_override("import.polar", user_id, enabled=False, actor_id=actor)
    feature, override = features.access("import.polar", user_id)
    listed = features.list_overrides()
    mine = features.overrides_for(user_id)
    first = features.delete_override("import.polar", user_id, actor_id=actor)
    again = features.delete_override("import.polar", user_id, actor_id=actor)

    assert (feature.key, override) == ("import.polar", False)
    assert [(o.user_id, o.feature_key, o.enabled) for o in listed] == [
        (user_id, "import.polar", False)
    ]
    assert mine == {"import.polar": False}
    assert (first, again) == (True, False)
    assert features.access("import.polar", user_id)[1] is None
    actions = [e.action for e in journal.list_entries()[0]]
    assert actions == [
        "feature.override.delete",
        "feature.override.set",
        "feature.override.set",
    ]


def test_access_without_override_and_unknown_key(features: FeatureRepository) -> None:
    """No override → None; unknown key → (None, None)."""
    feature, override = features.access("readiness", str(uuid.uuid4()))

    assert feature.key == "readiness"
    assert override is None
    assert features.access("nope", str(uuid.uuid4())) == (None, None)


def test_override_refusals(conn, features: FeatureRepository) -> None:
    """Locked feature, unknown feature, user without account."""
    user_id = _account(conn)

    with pytest.raises(FeatureLockedError):
        features.set_override("data.export", user_id, enabled=False, actor_id="a")
    with pytest.raises(FeatureNotFoundError):
        features.set_override("nope", user_id, enabled=True, actor_id="a")
    with pytest.raises(AccountNotFoundError):
        features.set_override(
            "readiness", str(uuid.uuid4()), enabled=True, actor_id="a"
        )

    assert features.list_overrides() == []


def test_overrides_go_with_the_account(conn, features: FeatureRepository) -> None:
    """Deleting the account deletes its overrides (right to erasure)."""
    user_id = _account(conn)
    features.set_override(
        "readiness", user_id, enabled=True, actor_id=str(uuid.uuid4())
    )

    _sql(
        conn,
        f'DELETE FROM "{_SCHEMA}"."{_ACCOUNTS}" WHERE user_id = %s',  # noqa: S608
        (user_id,),
    )

    assert features.list_overrides() == []


def test_garmin_csv_feature_is_removed(conn, features: FeatureRepository) -> None:
    """A009: the key goes with its overrides; the other features stay."""
    user_id = _account(conn)
    actor = str(uuid.uuid4())
    features.set_override("import.garmin_csv", user_id, enabled=True, actor_id=actor)
    features.set_override("import.polar", user_id, enabled=True, actor_id=actor)
    before = {f.key for f in features.list_features()}

    with conn.cursor() as cur:
        cur.execute(
            _migration("A009__remove_garmin_csv_feature.sql").replace(
                "features", _FEATURES
            )
        )

    after = {f.key for f in features.list_features()}
    assert before - after == {"import.garmin_csv"}
    assert "import.garmin_fit" in after
    assert features.overrides_for(user_id) == {"import.polar": True}
