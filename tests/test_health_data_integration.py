"""Integration tests of cardiolab data (erasure, profile), against a real Postgres.

Activated when ``DB_HOST_TEST`` is set. The tables are built by cardiolab's
own migrations as temporary tables: ``search_path`` is limited to ``pg_temp``,
so the real tables cannot be reached and nothing is left after the test. A
cardiolab upgrade that adds a user table is therefore covered without any
change here.
"""

import os
import random
import threading
import uuid
from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import psycopg2
import pytest
from cardiolab.analytics.training_load import session_load
from cardiolab.database import recompute_training_loads, reprocess_sessions
from cardiolab.database.repository import HRVRepository
from cardiolab.sensors_tools import Recording
from cardiolab.signals.quality import signal_quality
from cardiolab.signals.rr import RRSeries

from app.routers.measurement_csv import COLUMNS, measurements_csv
from app.routers.measurement_views import summary
from app.services import db
from app.services.calendar import load_calendar
from app.services.fitness import (
    personal_norm,
    readiness_history,
    readiness_of_day,
    stability,
)
from app.services.measurements import (
    MeasurementExistsError,
    analyse_recording,
    delete_measurement,
    list_measurements,
    record_measurement,
)
from app.services.profile import (
    LoadsEffect,
    Profile,
    ProfileValues,
    RecalculationRequiredError,
    load_profile,
    save_profile,
)
from app.services.series import measurement_series
from app.services.training_load import daily_loads, load_state, weekly_loads
from app.services.workouts import (
    Workout,
    WorkoutExistsError,
    WorkoutImportedError,
    create_workout,
    delete_workout,
    describe_workouts,
    detail_workout,
    import_workout,
    list_workouts,
    update_workout,
)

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


def test_profile_is_saved_and_read_back(repo: HRVRepository) -> None:
    """Every value survives the real table; the weight changes freely."""
    user_id = str(uuid.uuid4())
    values = ProfileValues(
        primary_protocol="orthostatic",
        load_method="banister",
        sex="female",
        birth_year=1990,
        height_cm=170.5,
        weight_kg=62.3,
        hr_max=188,
        hr_rest=52,
    )
    assert load_profile(repo, user_id) is None

    saved = save_profile(repo, user_id, values)

    assert load_profile(repo, user_id) == saved == Profile(values, "provided")
    lighter = replace(values, weight_kg=61.0)
    assert save_profile(repo, user_id, lighter).values == lighter


def _loads(repo: HRVRepository, user_id: str) -> list[float | None]:
    return [row["trimp"] for row in repo.load_training_sessions(user_id)]


def test_recalculation_with_the_profile(
    repo: HRVRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three methods and back, all or nothing, the other account untouched."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    day = date(2026, 1, 1)
    hrv = ProfileValues(hr_max=188, hr_rest=52, sex="female")
    for user in (user_id, other):
        save_profile(repo, user, hrv)
        _import(repo, user, day, seed=1)
        create_workout(repo, user, _workout(day, hr_mean=140.0, rpe=6))
        create_workout(repo, user, _workout(day, sport_type="yoga"))
    theirs, before = _loads(repo, other), _loads(repo, user_id)
    saved = load_profile(repo, user_id)
    repo._conn.commit()

    rpe = replace(hrv, load_method="rpe")
    with pytest.raises(RecalculationRequiredError) as caught:
        save_profile(repo, user_id, rpe)
    repo._conn.rollback()  # what leaving the block of the repository does
    assert caught.value.effect == LoadsEffect(total=2, changed=1, cleared=1)
    assert (load_profile(repo, user_id), _loads(repo, user_id)) == (saved, before)

    def fail(*_args: object) -> None:
        raise psycopg2.OperationalError

    with monkeypatch.context() as patch:
        patch.setattr(repo, "update_training_loads", fail)
        with pytest.raises(psycopg2.OperationalError):
            save_profile(repo, user_id, rpe, recalculate=True)
    repo._conn.rollback()
    assert (load_profile(repo, user_id), _loads(repo, user_id)) == (saved, before)

    save_profile(repo, user_id, rpe, recalculate=True)
    assert sorted(_loads(repo, user_id), key=str) == [360.0, None]
    save_profile(repo, user_id, replace(hrv, load_method="banister"), recalculate=True)
    assert session_load(
        "banister", 60, hr_mean=140, hr_max=188, hr_rest=52, sex="female"
    ) in _loads(repo, user_id)
    save_profile(repo, user_id, hrv, recalculate=True)
    assert _loads(repo, user_id) == before
    assert _loads(repo, other) == theirs


def _recording(seed: int, protocol: str = "resting") -> Recording:
    """Five minutes at rest, then five standing for a test; one per seed."""
    rng = random.Random(seed)  # noqa: S311 — not cryptographic
    centre, spread = rng.randint(850, 1000), rng.randint(30, 90)
    values = [centre + rng.uniform(-spread, spread) for _ in range(330)]
    if protocol == "orthostatic":
        up = centre - rng.randint(180, 260)
        values += [up + rng.uniform(-15, 15) for _ in range(450)]
    rr = RRSeries(values)
    return Recording(
        rr=rr,
        date=None,
        n_beats=len(values),
        duration_sec=float(rr.duration),
        quality=signal_quality(rr),
        suggested_type=protocol,
        reason="",
    )


def _import(
    repo,
    user_id: str,
    day: date,
    seed: int,
    *,
    replace: bool = False,
    protocol: str = "resting",
):
    recording = _recording(seed, protocol)
    analysis = analyse_recording(protocol, recording)
    return record_measurement(
        repo, user_id, protocol, day, recording, analysis, replace=replace
    )


def test_imports_give_the_scores_of_a_full_reprocessing(repo: HRVRepository) -> None:
    """Days in order, then one in the past, then a replacement.

    cardiolab's own reprocessing, which analyses everything again, finds
    nothing to change: scores of the next days and training loads included.
    """
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    start = date(2026, 1, 1)
    days = [start + timedelta(days=i) for i in range(20)]
    save_profile(repo, user_id, ProfileValues())
    activity = repo.save_training_session(user_id, days[15].isoformat(), 60)
    _import(repo, other, days[5], seed=99)
    for i, day in enumerate(days):
        if i != 7:
            _import(repo, user_id, day, seed=i)
    before = {f.date: f.score for f in repo.load_features(user_id)}

    _, replaced = _import(repo, user_id, days[7], seed=7)
    assert not replaced
    _, replaced = _import(repo, user_id, days[9], seed=1000, replace=True)
    assert replaced

    after = {f.date: f.score for f in repo.load_features(user_id)}
    assert len(after) == 20
    assert before[str(days[6])] == after[str(days[6])]
    assert before[str(days[15])] != after[str(days[15])]
    (session,) = repo.load_training_sessions(user_id)
    assert session["activity_id"] == activity
    assert session["trimp"] is not None
    report = reprocess_sessions(repo, user_id, dry_run=True)
    assert {s.status for s in report.sessions} == {"unchanged"}
    assert len(report.sessions) == 21
    assert len(repo.load_features(other)) == 1


def test_second_import_of_a_day_changes_nothing(repo: HRVRepository) -> None:
    """Without confirmation, results and RR intervals stay the first ones."""
    user_id, day = str(uuid.uuid4()), date(2026, 1, 1)
    first, _ = _import(repo, user_id, day, seed=1)
    rr = repo.load_raw_session(user_id, day.isoformat(), "resting").intervals

    with pytest.raises(MeasurementExistsError) as caught:
        _import(repo, user_id, day, seed=2)

    assert caught.value.existing == first
    assert repo.load_features(user_id) == [first]
    kept = repo.load_raw_session(user_id, day.isoformat(), "resting").intervals
    assert list(kept) == list(rr)
    (raw,) = repo.list_raw_sessions(user_id)
    assert raw["source_file"] is None


def test_orthostatic_imports_give_the_scores_of_a_full_reprocessing(
    repo: HRVRepository,
) -> None:
    """Same for the tests, main measurement here, beside resting ones."""
    user_id, start = str(uuid.uuid4()), date(2026, 1, 1)
    days = [start + timedelta(days=i) for i in range(12)]
    save_profile(repo, user_id, ProfileValues(primary_protocol="orthostatic"))
    repo.save_training_session(user_id, days[10].isoformat(), 60)
    for i, day in enumerate(days):
        _import(repo, user_id, day, seed=100 + i)
        if i != 3:
            _import(repo, user_id, day, seed=i, protocol="orthostatic")
    resting = repo.load_features(user_id)
    before = {t.date: t for t in repo.load_orthostatic(user_id)}

    _import(repo, user_id, days[3], seed=3, protocol="orthostatic")
    _, replaced = _import(
        repo, user_id, days[5], seed=1000, protocol="orthostatic", replace=True
    )
    assert replaced

    after = {t.date: t for t in repo.load_orthostatic(user_id)}
    last = str(days[11])
    assert len(after) == 12
    # repr: a value that cannot be computed (NaN) is not equal to itself
    assert repr(before[str(days[2])]) == repr(after[str(days[2])])
    assert before[last].readiness_score != after[last].readiness_score
    assert before[last].score == after[last].score
    assert repo.load_features(user_id) == resting
    (session,) = repo.load_training_sessions(user_id)
    assert session["trimp"] is not None
    report = reprocess_sessions(repo, user_id, dry_run=True)
    assert {s.status for s in report.sessions} == {"unchanged"}
    assert len(report.sessions) == 25


@pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
def test_deletion_gives_the_scores_of_a_full_reprocessing(
    repo: HRVRepository, protocol: str
) -> None:
    """One day deleted: its RR go, the next scores and the loads are recomputed.

    The other protocol of that day and the other user are not touched.
    """
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(12)]
    gone = days[5].isoformat()
    save_profile(repo, user_id, ProfileValues(primary_protocol=protocol))
    repo.save_training_session(user_id, gone, 60)
    repo.save_training_session(user_id, days[9].isoformat(), 60)
    for i, day in enumerate(days):
        _import(repo, user_id, day, seed=i, protocol=protocol)
    second = "resting" if protocol == "orthostatic" else "orthostatic"
    _import(repo, user_id, days[5], seed=50, protocol=second)
    _import(repo, other, days[5], seed=99, protocol=protocol)
    before = list_measurements(repo, user_id, protocol)
    kept = repr(list_measurements(repo, user_id, second))

    assert delete_measurement(repo, user_id, protocol, days[5])
    assert not delete_measurement(repo, user_id, protocol, days[5])

    after = list_measurements(repo, user_id, protocol)
    assert len(after) == 11
    assert gone not in {measurement.date for _, measurement in after}
    assert repr(after[-5:]) == repr(before[-5:])  # the days before
    assert repo.load_raw_session(user_id, gone, protocol) is None
    assert repr(list_measurements(repo, user_id, second)) == kept
    assert len(list_measurements(repo, other)) == 1
    loads = {s["date"]: s["trimp"] for s in repo.load_training_sessions(user_id)}
    assert loads[gone] is None
    assert loads[days[9].isoformat()] is not None
    report = reprocess_sessions(repo, user_id, dry_run=True)
    # "pending": the load of the deleted day, already cleared (nothing to write)
    pending = [s for s in report.sessions if s.status == "pending"]
    assert [(s.date, s.changed_fields) for s in pending] == [(gone, [])]
    assert {s.status for s in report.sessions} == {"unchanged", "pending"}


@pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
def test_series_show_the_stored_values(repo: HRVRepository, protocol: str) -> None:
    """RR read back from the database: the charts give the recorded values."""
    user_id, day = str(uuid.uuid4()), date(2026, 1, 1)
    stored, _ = _import(repo, user_id, day, seed=3, protocol=protocol)
    main = stored.supine if protocol == "orthostatic" else stored

    over_time = measurement_series(repo, user_id, protocol, day, "rr")
    spectrum = measurement_series(repo, user_id, protocol, day, "spectrum")
    cloud = measurement_series(repo, user_id, protocol, day, "poincare")

    duration = summary(protocol, day, stored).duration_sec
    assert over_time.analysed.rr.duration == pytest.approx(duration)
    assert (over_time.analysed.phases is None) == (protocol == "resting")
    powers = spectrum.spectrum.band_powers
    assert (powers["LF"], powers["HF"]) == pytest.approx((main.lf, main.hf))
    assert (cloud.poincare.sd1, cloud.poincare.sd2) == pytest.approx(
        (main.sd1, main.sd2)
    )
    assert measurement_series(repo, str(uuid.uuid4()), protocol, day, "rr") is None


@pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
def test_failed_import_leaves_nothing(
    repo: HRVRepository, monkeypatch: pytest.MonkeyPatch, protocol: str
) -> None:
    """An error at the last step: everything already written is undone."""
    user_id = str(uuid.uuid4())
    save_profile(repo, user_id, ProfileValues(primary_protocol=protocol))
    for day in range(1, 9):
        _import(repo, user_id, date(2026, 1, day), seed=day, protocol=protocol)
    repo.save_training_session(user_id, "2026-01-08", 60)
    repo._conn.commit()

    def state() -> list[str]:
        # repr: a value that cannot be computed (NaN) is not equal to itself
        return [
            repr(load(user_id))
            for load in (
                repo.load_features,
                repo.load_orthostatic,
                repo.list_raw_sessions,
                repo.load_training_sessions,
            )
        ]

    def fail(*_args: object, **_fields: object) -> None:
        raise psycopg2.OperationalError("connection lost")

    before = state()
    monkeypatch.setattr(repo, "update_training_session", fail)
    with pytest.raises(psycopg2.OperationalError):
        _import(repo, user_id, date(2026, 1, 2), 99, protocol=protocol, replace=True)
    assert state() != before  # written, not committed
    repo._conn.rollback()  # what leaving the ``with`` block does on an error

    assert state() == before


def test_personal_norm_reads_only_its_owner(repo: HRVRepository) -> None:
    """GET /v1/me/baseline on real tables: each athlete sees their own norm."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    start = date(2026, 1, 1)
    for i in range(9):
        _import(repo, user_id, start + timedelta(days=2 * i), seed=i)
    _import(repo, other, start + timedelta(days=5), seed=500)

    day = start + timedelta(days=30)
    mine, theirs = personal_norm(repo, user_id, day), personal_norm(repo, other, day)

    assert (mine.measurement_count, mine.ready) == (8, True)
    assert mine.first_date == start + timedelta(days=2)
    assert mine.last_date == start + timedelta(days=16)
    assert (theirs.measurement_count, theirs.ready) == (1, False)
    assert theirs.mean_rmssd != mine.mean_rmssd


@pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
def test_readiness_follows_imports_and_deletions(
    repo: HRVRepository, protocol: str
) -> None:
    """GET /v1/readiness on real tables: stored scores, components adding up."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(9)]
    for user in (user_id, other):
        save_profile(repo, user, ProfileValues(primary_protocol=protocol))
    for i, day in enumerate(days):
        _import(repo, user_id, day, seed=i, protocol=protocol)
    _import(repo, other, days[0], seed=99, protocol=protocol)

    def read(user: str = user_id):
        return readiness_history(repo, user, days[0], days[-1], components=True)

    found, before = read()
    assert (found, [p.day for p in before]) == (protocol, days)
    for point in before:
        assert point.components.score == pytest.approx(point.score)

    assert delete_measurement(repo, user_id, protocol, days[1])

    _, after = read()
    assert [p.day for p in after] == [days[0], *days[2:]]
    assert after[-1].score != before[-1].score
    for point in after:
        assert point.components.score == pytest.approx(point.score)
    _, deleted, last = readiness_of_day(repo, user_id, days[1])
    assert (deleted.score, last.day) == (None, days[0])
    assert [p.day for p in read(other)[1]] == [days[0]]


@pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
def test_stability_reads_only_its_owner(repo: HRVRepository, protocol: str) -> None:
    """GET /v1/monitoring on real tables: a state for one, a lone point for the other."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(13)]
    for user in (user_id, other):
        save_profile(repo, user, ProfileValues(primary_protocol=protocol))
    for i, day in enumerate(days):
        _import(repo, user_id, day, seed=i, protocol=protocol)
    _import(repo, other, days[-1], seed=99, protocol=protocol)

    found, mine = stability(repo, user_id, days[1], days[-1])
    _, theirs = stability(repo, other, days[0], days[-1])

    assert (found, [p.date for p in mine]) == (protocol, [str(d) for d in days[1:]])
    assert [p.state is None for p in mine] == [True] * 11 + [False]
    assert [(p.n_7d, p.state) for p in theirs] == [(1, None)]


@pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
def test_export_holds_only_its_owner(repo: HRVRepository, protocol: str) -> None:
    """GET /v1/measurements/export.csv on real tables, for each protocol."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    for i in range(3):
        _import(repo, user_id, date(2026, 1, 1 + i), seed=i, protocol=protocol)
    _import(repo, other, date(2026, 1, 9), seed=9, protocol=protocol)

    found = [item for _, item in list_measurements(repo, user_id, protocol)]
    lines = measurements_csv(protocol, found).decode("utf-8-sig").splitlines()

    assert [line.split(";")[0] for line in lines] == [
        "date",
        "2026-01-03",
        "2026-01-02",
        "2026-01-01",
    ]
    assert {len(line.split(";")) for line in lines} == {len(COLUMNS[protocol])}
    assert "" not in lines[1].split(";")


def test_user_lock_makes_the_second_request_wait() -> None:
    """Same user: one at a time. Another user is not blocked."""

    def connect():
        return psycopg2.connect(
            host=os.environ["DB_HOST_TEST"],
            dbname=os.environ["DB_NAME_TEST"],
            user=os.environ["DB_USER_TEST"],
            password=os.environ["DB_PASSWORD_TEST"],
            port=int(os.environ.get("DB_PORT_TEST", "5432")),
        )

    user_id = str(uuid.uuid4())
    first, second, third = connect(), connect(), connect()
    entered = threading.Event()

    def wait_for_lock() -> None:
        with db.user_lock(second, user_id):
            entered.set()

    thread = threading.Thread(target=wait_for_lock)
    try:
        with db.user_lock(first, user_id):
            thread.start()
            with db.user_lock(third, str(uuid.uuid4())):
                pass
            assert not entered.wait(0.5)
        assert entered.wait(5)
    finally:
        thread.join(5)
        for conn in (first, second, third):
            conn.close()


def _workout(day: date, **fields: object) -> dict:
    """Columns of a workout, as the route gives them."""
    return {
        "date": day,
        "sport_type": "running",
        "duration_min": 60.0,
        "hr_mean": None,
        "rpe": None,
        "notes": None,
        **fields,
    }


def _stored(repo: HRVRepository, user_id: str, workout_id: str) -> Workout:
    return detail_workout(repo, user_id, workout_id).workout


def test_workout_life(repo: HRVRepository) -> None:
    """Created, pending, computed by the import, changed, deleted; two accounts."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(3)]
    for user in (user_id, other):
        save_profile(repo, user, ProfileValues())

    created = create_workout(repo, user_id, _workout(days[0], notes="Côte\nvent"))
    theirs = create_workout(repo, other, _workout(days[0]))
    workout_id = created.row["activity_id"]

    assert (created.load.load, created.load.missing) == (None, ["readiness"])
    assert created.row["source"] == "manual"
    assert created.row["notes"] == "Côte\nvent"
    assert created.row["created_at"] is not None
    with pytest.raises(WorkoutExistsError) as caught:
        create_workout(repo, user_id, _workout(days[0]))
    assert caught.value.existing == created

    for i, day in enumerate(days[:2]):
        _import(repo, user_id, day, seed=i)
    found = _stored(repo, user_id, workout_id)
    score = repo.load_features_for_date(user_id, str(days[0])).score
    assert found.load.load == session_load("hrv", 60, readiness=score)
    assert found.load.missing == []
    assert _stored(repo, other, theirs.row["activity_id"]) == theirs

    moved = update_workout(
        repo, user_id, workout_id, {"date": days[1], "duration_min": 30.0, "rpe": 4}
    )
    score = repo.load_features_for_date(user_id, str(days[1])).score
    assert moved == _stored(repo, user_id, workout_id)
    assert (moved.row["date"], moved.row["rpe"]) == (str(days[1]), 4)
    assert moved.load.load == session_load("hrv", 30, readiness=score)
    report = recompute_training_loads(repo, user_id, dry_run=True)
    assert report.changed == 0

    for change in (
        detail_workout(repo, other, workout_id),
        update_workout(repo, other, workout_id, {"rpe": 9}),
        delete_workout(repo, other, workout_id),
    ):
        assert not change
    assert _stored(repo, user_id, workout_id) == moved
    assert delete_workout(repo, user_id, workout_id)
    assert list_workouts(repo, user_id) == []
    assert len(list_workouts(repo, other)) == 1


def test_imported_workout(repo: HRVRepository) -> None:
    """Recognised by its start time, per account, until it is deleted."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    day = date(2026, 1, 1)
    start = datetime(2026, 1, 1, 6, 30, tzinfo=UTC)
    for user in (user_id, other):
        save_profile(repo, user, ProfileValues(load_method="rpe"))

    def add(user: str, **options: object):
        return import_workout(
            repo, user, _workout(day, rpe=5), start_time=start, hr_peak=171.0, **options
        )

    typed = create_workout(repo, user_id, _workout(day, duration_min=58.0))
    with pytest.raises(WorkoutExistsError) as exists:
        add(user_id)
    assert exists.value.existing == typed

    found = add(user_id, allow_duplicate=True)
    assert found.row["source"] == "file"
    assert found.row["start_time"] == start
    assert found.row["hr_peak"] == 171.0
    assert found.load.load == 300
    update_workout(
        repo, user_id, found.row["activity_id"], {"date": day + timedelta(days=1)}
    )
    with pytest.raises(WorkoutImportedError):
        add(user_id, allow_duplicate=True)
    assert add(other).load.load == 300

    assert delete_workout(repo, user_id, found.row["activity_id"])
    assert add(user_id, allow_duplicate=True).row["start_time"] == start


def test_training_load(repo: HRVRepository) -> None:
    """60 days from the real tables; per account; follows a change of method."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    start, end = date(2026, 1, 1), date(2026, 3, 1)
    rpe = ProfileValues(load_method="rpe")
    for user in (user_id, other):
        save_profile(repo, user, rpe)
    for offset in range(0, 60, 2):
        day = start + timedelta(days=offset)
        create_workout(repo, user_id, _workout(day, rpe=5, hr_mean=140.0))
    create_workout(repo, other, _workout(start, rpe=1))

    method, days = daily_loads(repo, user_id, start, end)
    assert (method, len(days)) == ("rpe", 60)
    assert [d.load for d in days] == [300.0, 0.0] * 30
    assert days[-1].zone is not None
    found = load_state(repo, user_id, end)
    assert found.state == days[-1]
    assert (found.history_days, found.last_7_days.load) == (60, 900.0)
    _, weeks = weekly_loads(repo, user_id, start, end)
    assert sum(w.total.load for w in weeks) == 9000
    assert all(set(w.by_sport) == {"running"} for w in weeks)
    assert load_state(repo, other, end).last_7_days.sessions == 0

    banister = ProfileValues(load_method="banister", hr_max=188, hr_rest=52)
    save_profile(repo, user_id, banister, recalculate=True)
    method, changed = daily_loads(repo, user_id, start, end)
    assert method == "banister"
    assert 0 < changed[0].load < 300
    assert daily_loads(repo, other, start, start)[1][0].load == 60


def test_workout_detail(repo: HRVRepository) -> None:
    """Explained with the stored score; effect read from the curves; own only."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    day = date(2026, 1, 2)
    save_profile(repo, user_id, ProfileValues())
    create_workout(repo, user_id, _workout(day - timedelta(days=1)))
    for offset in range(2):
        _import(repo, user_id, day + timedelta(days=offset), seed=offset)
    workout_id = create_workout(repo, user_id, _workout(day)).row["activity_id"]

    found = detail_workout(repo, user_id, workout_id)

    assert found.matches_load
    assert found.explanation.inputs["duration_min"] == 60
    assert found.explanation.load == pytest.approx(found.workout.load.load)
    state = load_state(repo, user_id, day).state
    assert (found.effect.after.atl, found.effect.after.ctl) == (state.atl, state.ctl)
    assert found.effect.before.atl == 0  # the day before is pending
    _, scores = readiness_history(
        repo, user_id, day, day + timedelta(days=1), components=False
    )
    assert [s.day for s in scores] == [day, day + timedelta(days=1)]
    assert detail_workout(repo, other, workout_id) is None


def test_calendar(repo: HRVRepository) -> None:
    """Days of the real tables, per account, following the deletions."""
    user_id, other = str(uuid.uuid4()), str(uuid.uuid4())
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(4)]
    for user in (user_id, other):
        save_profile(repo, user, ProfileValues(load_method="rpe"))
    _import(repo, user_id, days[1], seed=1)
    _import(repo, user_id, days[3], seed=2, protocol="orthostatic")
    workout = create_workout(repo, user_id, _workout(days[1], rpe=5))

    found, regularity = load_calendar(repo, user_id, days[0], days[3])

    assert [d.day for d in found] == days
    assert [d.measurements for d in found] == [[], ["resting"], [], ["orthostatic"]]
    assert found[1].score is not None
    assert found[3].score is None  # not the main measurement
    assert [w["trimp"] for w in found[1].workouts] == [300]
    assert (regularity.measured_days, regularity.counted_days) == (2, 3)

    delete_measurement(repo, user_id, "resting", days[1])
    delete_workout(repo, user_id, workout.row["activity_id"])
    found, regularity = load_calendar(repo, user_id, days[0], days[3])
    assert (found[1].measurements, found[1].workouts) == ([], [])
    assert regularity.measured_pct == 100
    nothing, regularity = load_calendar(repo, other, days[0], days[3])
    assert not any(d.measurements or d.workouts for d in nothing)
    assert regularity.measured_pct is None


def test_workout_list(repo: HRVRepository) -> None:
    """Most recent first, filtered; the import of a day gives its loads."""
    user_id = str(uuid.uuid4())
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(3)]
    save_profile(repo, user_id, ProfileValues())
    _import(repo, user_id, days[1], seed=1)
    for day in days:
        create_workout(repo, user_id, _workout(day))
        create_workout(repo, user_id, _workout(day, sport_type="yoga"))

    rows = list_workouts(repo, user_id)
    assert [row["date"] for row in rows] == [
        str(d) for d in reversed(days) for _ in "ab"
    ]
    pending = list_workouts(repo, user_id, pending=True, sport="yoga")
    assert [row["date"] for row in pending] == [str(days[2]), str(days[0])]
    assert all(
        w.load.missing == ["readiness"]
        for w in describe_workouts(repo, user_id, pending)
    )
    within = list_workouts(repo, user_id, first=days[1], last=days[1])
    assert [w.load.missing for w in describe_workouts(repo, user_id, within)] == [
        [],
        [],
    ]
    db.erase_health_data(user_id)
    assert list_workouts(repo, user_id) == []
