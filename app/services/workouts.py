"""Workouts (« Séances »): storage, load and pending data.

The load always comes from cardiolab's ``session_load``, with the method of
the profile; it is never received from the client. A workout without the data
this method needs is pending: no load, and the codes of what is missing. The
HRmax is the stored one only, never the estimate from the age, as in
cardiolab's own recomputation.

With the ``hrv`` method, the load of a day is also updated when its
measurement is imported, replaced or deleted (``app/services/measurements.py``).

The functions take an open ``HRVRepository``; those that write are called
under ``user_lock``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime

from cardiolab.analytics.training_load import (
    LoadExplanation,
    SessionEffect,
    explain_session_load,
    load_readiness_for_date,
    missing_load_data,
    session_effect,
    session_load,
)
from cardiolab.database.repository import HRVRepository

from app.services.profile import ProfileValues, load_profile

MANUAL, FROM_FILE = "manual", "file"
_LONG_AGO = datetime.min.replace(tzinfo=UTC)


class ProfileRequiredError(Exception):
    """The load method has not been chosen yet."""


class WorkoutExistsError(Exception):
    """The same workout (date, sport, duration) is already recorded."""

    def __init__(self, existing: Workout) -> None:
        """Keep the recorded workout, to show it."""
        super().__init__("The same workout is already recorded")
        self.existing = existing


class WorkoutImportedError(Exception):
    """The same file is already recorded; confirming does not change that."""

    def __init__(self, existing: Workout) -> None:
        """Keep the recorded workout, to show it."""
        super().__init__("This file has already been imported")
        self.existing = existing


@dataclass(frozen=True)
class Load:
    """Load of a workout; ``load`` is ``None`` while it is pending."""

    method: str | None
    load: float | None
    missing: list[str]


@dataclass(frozen=True)
class Workout:
    """A row of cardiolab's training sessions, with the state of its load."""

    row: dict
    load: Load


def _profile(repo: HRVRepository, user_id: str) -> ProfileValues:
    profile = load_profile(repo, user_id)
    if profile is None:
        raise ProfileRequiredError
    return profile.values


def _inputs(values: dict, profile: ProfileValues, readiness: float | None) -> dict:
    """Arguments shared by ``session_load`` and ``missing_load_data``."""
    return {
        "duration_min": values["duration_min"],
        "readiness": readiness,
        "hr_mean": values["hr_mean"],
        "hr_max": profile.hr_max,
        "hr_rest": profile.hr_rest,
        "sex": profile.sex,
        "rpe": values["rpe"],
    }


def _readiness(
    repo: HRVRepository, user_id: str, profile: ProfileValues, day: object
) -> float | None:
    """Score of a day for the main measurement, if the method uses it."""
    if profile.load_method != "hrv":
        return None
    return load_readiness_for_date(
        user_id, str(day)[:10], repo, None, profile.primary_protocol
    )


def _compute(
    repo: HRVRepository, user_id: str, profile: ProfileValues, values: dict
) -> Load:
    """Compute the load from the values of a workout (columns of cardiolab)."""
    method = profile.load_method
    readiness = _readiness(repo, user_id, profile, values["date"])
    inputs = _inputs(values, profile, readiness)
    return Load(
        method=method,
        load=session_load(method, **inputs),
        missing=missing_load_data(method, **inputs),
    )


def _with_loads(repo: HRVRepository, user_id: str, rows: list[dict]) -> list[Workout]:
    """Add to stored rows the data missing for the pending ones.

    The stored load is given as it is, never recomputed here.
    """
    profile = load_profile(repo, user_id)
    values = profile.values if profile else None
    scores: dict[str, float | None] = {}
    if (
        values
        and values.load_method == "hrv"
        and any(row["trimp"] is None for row in rows)
    ):
        scores = repo.load_readiness_scores(user_id, values.primary_protocol)
    found = []
    for row in rows:
        missing: list[str] = []
        if values and row["trimp"] is None:
            readiness = scores.get(str(row["date"])[:10])
            missing = missing_load_data(
                values.load_method, **_inputs(row, values, readiness)
            )
        method = values.load_method if values else None
        found.append(Workout(row, Load(method, row["trimp"], missing)))
    return found


def preview_load(repo: HRVRepository, user_id: str, values: dict) -> Load:
    """Compute the load a workout would have; nothing is written.

    Raises:
        ProfileRequiredError: The user has no profile.

    """
    return _compute(repo, user_id, _profile(repo, user_id), values)


def list_workouts(
    repo: HRVRepository,
    user_id: str,
    *,
    sport: str | None = None,
    first: date | None = None,
    last: date | None = None,
    pending: bool | None = None,
) -> list[dict]:
    """Return the rows found, the most recent first.

    On the same day, the latest to start (or to be recorded) comes first.
    """
    rows = [
        row
        for row in repo.load_training_sessions(user_id)
        if (sport is None or row["sport_type"] == sport)
        and (first is None or str(row["date"])[:10] >= first.isoformat())
        and (last is None or str(row["date"])[:10] <= last.isoformat())
        and (pending is None or (row["trimp"] is None) == pending)
    ]
    rows.sort(
        key=lambda row: (
            str(row["date"])[:10],
            row["start_time"] or row["created_at"] or _LONG_AGO,
            row["activity_id"],
        ),
        reverse=True,
    )
    return rows


def describe_workouts(
    repo: HRVRepository, user_id: str, rows: list[dict]
) -> list[Workout]:
    """Complete one page of ``list_workouts`` with what each load needs."""
    return _with_loads(repo, user_id, rows)


@dataclass(frozen=True)
class WorkoutDetail:
    """A workout, where its load comes from and what it changes.

    Attributes:
        workout: The recorded workout.
        explanation: Computed again with the profile and the score of today;
            ``None`` without a profile, or if an old value is out of range.
        matches_load: The explanation gives the recorded load.
        effect: Its day without and with it; ``None`` while it is pending.

    """

    workout: Workout
    explanation: LoadExplanation | None
    matches_load: bool
    effect: SessionEffect | None


def _explain(
    repo: HRVRepository, user_id: str, profile: ProfileValues, row: dict
) -> LoadExplanation | None:
    try:
        return explain_session_load(
            profile.load_method,
            **_inputs(row, profile, _readiness(repo, user_id, profile, row["date"])),
        )
    except ValueError:  # recorded before the API, out of cardiolab's ranges
        return None


def _same_load(explained: float | None, stored: float | None) -> bool:
    if explained is None or stored is None:
        return explained is stored
    return math.isclose(explained, stored, rel_tol=1e-6, abs_tol=1e-6)


def detail_workout(
    repo: HRVRepository, user_id: str, workout_id: str
) -> WorkoutDetail | None:
    """Return a workout explained, or ``None``, also for another user's."""
    sessions = repo.load_training_sessions(user_id)
    row = next((s for s in sessions if s["activity_id"] == workout_id), None)
    if row is None:
        return None
    profile = load_profile(repo, user_id)
    explanation = profile and _explain(repo, user_id, profile.values, row)
    return WorkoutDetail(
        workout=_with_loads(repo, user_id, [row])[0],
        explanation=explanation,
        matches_load=explanation is not None
        and _same_load(explanation.load, row["trimp"]),
        effect=session_effect(sessions, workout_id),
    )


def create_workout(
    repo: HRVRepository, user_id: str, values: dict, *, allow_duplicate: bool = False
) -> Workout:
    """Record a workout entered by hand, with its load.

    Raises:
        ProfileRequiredError: The user has no profile.
        WorkoutExistsError: Same date, sport and duration as a recorded one,
            without ``allow_duplicate``. Nothing is written in both cases.

    """
    profile = _profile(repo, user_id)
    if not allow_duplicate:
        day = values["date"]
        for row in list_workouts(
            repo, user_id, sport=values["sport_type"], first=day, last=day
        ):
            if row["duration_min"] == values["duration_min"]:
                raise WorkoutExistsError(_with_loads(repo, user_id, [row])[0])
    return _record(repo, user_id, profile, values, source=MANUAL)


def import_workout(
    repo: HRVRepository,
    user_id: str,
    values: dict,
    *,
    start_time: datetime,
    hr_peak: float | None,
    allow_duplicate: bool = False,
) -> Workout:
    """Record a workout read from a file, with its load.

    Raises:
        ProfileRequiredError: The user has no profile.
        WorkoutImportedError: A workout already starts at ``start_time``.
        WorkoutExistsError: A workout without a start time (entered by hand)
            has the same date and sport, without ``allow_duplicate``. Its
            duration is never exactly the one of the file, so it is not
            compared. Nothing is written in these cases.

    """
    profile = _profile(repo, user_id)
    for row in repo.load_training_sessions(user_id):
        if row["start_time"] == start_time:
            raise WorkoutImportedError(_with_loads(repo, user_id, [row])[0])
    if not allow_duplicate:
        day = values["date"]
        for row in list_workouts(
            repo, user_id, sport=values["sport_type"], first=day, last=day
        ):
            if row["start_time"] is None:
                raise WorkoutExistsError(_with_loads(repo, user_id, [row])[0])
    return _record(
        repo,
        user_id,
        profile,
        values,
        source=FROM_FILE,
        start_time=start_time,
        hr_peak=hr_peak,
    )


def _record(
    repo: HRVRepository,
    user_id: str,
    profile: ProfileValues,
    values: dict,
    **origin: object,
) -> Workout:
    computed = _compute(repo, user_id, profile, values)
    workout_id = repo.save_training_session(
        user_id,
        **{**values, "date": values["date"].isoformat()},
        trimp=computed.load,
        **origin,
    )
    return Workout(repo.load_training_session(user_id, workout_id), computed)


def update_workout(
    repo: HRVRepository, user_id: str, workout_id: str, changes: dict
) -> Workout | None:
    """Change the given fields and compute the load again.

    Returns ``None`` if the user has no such workout.

    Raises:
        ProfileRequiredError: The user has no profile; nothing is written.

    """
    row = repo.load_training_session(user_id, workout_id)
    if row is None:
        return None
    if "date" in changes:
        changes = {**changes, "date": changes["date"].isoformat()}
    computed = _compute(repo, user_id, _profile(repo, user_id), {**row, **changes})
    repo.update_training_session(user_id, workout_id, **changes, trimp=computed.load)
    return Workout(repo.load_training_session(user_id, workout_id), computed)


def delete_workout(repo: HRVRepository, user_id: str, workout_id: str) -> bool:
    """Delete a workout of the user; ``False`` if there is no such workout.

    Nothing else to update: fatigue and fitness are computed on reading.
    """
    return repo.delete_training_session(user_id, workout_id)
