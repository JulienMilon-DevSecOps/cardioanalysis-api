"""Recording of the measurements: at rest, and orthostatic tests.

One measurement per user, day and protocol. The readiness score of a day
compares it with the previous days: adding or replacing a measurement
therefore changes the scores of the following days, recomputed here in the
same transaction. An orthostatic test is compared through its lying phase,
with the previous tests only.

No formula here: every value comes from cardiolab, and the result is the one
of its full reprocessing (``reprocess_sessions``), which would analyse again
every later recording instead of only comparing them again.

The functions take an open ``HRVRepository``; leaving its ``with`` block
commits, an exception rolls everything back.
"""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.scoring import orthostatic_readiness_score, session_score
from cardiolab.analytics.training_load import session_load
from cardiolab.database import analyse_session
from cardiolab.database.repository import HRVRepository, OrthostaticRecord
from cardiolab.protocols.orthostatic import OrthostaticResult
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.sensors_tools import Recording
from cardiolab.sensors_tools.inspect import MIN_RESTING_SEC

from app.services.imports import RecordingRefusedError

RESTING = "resting"
ORTHOSTATIC = "orthostatic"

# About 30 min at rest. The analysis time grows with the number of beats:
# under a second for 2,000.
MAX_BEATS = 2_000

# Rise of the heart rate on standing (bpm): under the first value it is low,
# over the second it is high. A reference shown to the user, not a diagnosis.
HR_RISE_LOW = 5
HR_RISE_HIGH = 30

# One analysis at a time: it uses a whole processor core
_analysis_slot = threading.Lock()

# What cardiolab computes from a recording, and what it reads back
Analysis = HRVFeatures | OrthostaticResult
Measurement = HRVFeatures | OrthostaticRecord


class MeasurementExistsError(Exception):
    """A measurement is already recorded for this day; nothing is written."""

    def __init__(self, existing: Measurement) -> None:
        """Keep the recorded measurement, to show it before a replacement."""
        super().__init__("A measurement is already recorded for this day")
        self.existing = existing


def is_future(day: date, now: datetime | None = None) -> bool:
    """Tell whether ``day`` has not started anywhere yet.

    The server does not know the user's time zone: « today » is the date of
    the most advanced one (UTC+14).
    """
    return day > ((now or datetime.now(UTC)) + timedelta(hours=14)).date()


def hr_rise_level(rise: float) -> Literal["low", "usual", "high"]:
    """Place the rise of the heart rate on standing against the references."""
    if rise < HR_RISE_LOW:
        return "low"
    return "high" if rise > HR_RISE_HIGH else "usual"


def analyse_recording(protocol: str, recording: Recording) -> Analysis:
    """Compute the metrics of a measurement; its readiness score is not set yet.

    Raises:
        RecordingRefusedError: ``workout_not_supported`` (a FIT activity with
            a sport), ``recording_too_long`` or ``unusable_signal``
            (no plausible beats, or a flat signal); ``recording_too_short``
            at rest; ``phases_not_detected`` for an orthostatic test.

    """
    if recording.suggested_type == "workout":
        # Recognised from the sport of a FIT activity; workouts come in 0.6.0
        raise RecordingRefusedError("workout_not_supported")
    if recording.n_beats > MAX_BEATS:
        raise RecordingRefusedError("recording_too_long")
    if protocol == ORTHOSTATIC:
        return _analyse_orthostatic(recording)
    return _analyse_resting(recording)


def _analyse_resting(recording: Recording) -> HRVFeatures:
    if recording.duration_sec < MIN_RESTING_SEC:
        raise RecordingRefusedError("recording_too_short")
    try:
        with _analysis_slot:
            features = analyse_session(RESTING, recording.rr)
    except ValueError as exc:
        raise RecordingRefusedError("unusable_signal") from exc
    # Impossible beats are removed by the analysis: little may be left
    if features.duration < MIN_RESTING_SEC:
        raise RecordingRefusedError("recording_too_short")
    if features.rmssd == 0:
        raise RecordingRefusedError("unusable_signal")
    return features


def _analyse_orthostatic(recording: Recording) -> OrthostaticResult:
    try:
        with _analysis_slot:
            result = analyse_session(ORTHOSTATIC, recording.rr)
    except ValueError as exc:
        # No rise of the heart rate, or a lying or standing phase under 4 min
        raise RecordingRefusedError("phases_not_detected") from exc
    phases = result.phases
    if 0 in (phases.supine.features.rmssd, phases.standing.features.rmssd):
        raise RecordingRefusedError("unusable_signal")
    # Response to standing: unlike readiness, it depends on no other day
    result.score = session_score(ORTHOSTATIC, result)
    return result


def load_measurement(
    repo: HRVRepository, user_id: str, protocol: str, day: date
) -> Measurement | None:
    """Return the measurement of a day, or ``None``."""
    if protocol == ORTHOSTATIC:
        return repo.load_orthostatic_for_date(user_id, day.isoformat())
    return repo.load_features_for_date(user_id, day.isoformat())


def list_measurements(
    repo: HRVRepository,
    user_id: str,
    protocol: str | None = None,
    first: date | None = None,
    last: date | None = None,
) -> list[tuple[str, Measurement]]:
    """Return ``(protocol, measurement)``, the most recent first, filters applied.

    ``first`` and ``last`` are included. Both protocols are read when
    ``protocol`` is ``None``; a resting measurement comes before a test of
    the same day.
    """
    loaders = {RESTING: repo.load_features, ORTHOSTATIC: repo.load_orthostatic}
    found = []
    for name, load in loaders.items():
        if protocol not in (None, name):
            continue
        for item in load(user_id):
            day = date.fromisoformat(str(item.date)[:10])
            if (first is None or day >= first) and (last is None or day <= last):
                found.append((day, name == RESTING, name, item))
    found.sort(key=lambda row: row[:2], reverse=True)
    return [(name, item) for _, _, name, item in found]


def delete_measurement(
    repo: HRVRepository, user_id: str, protocol: str, day: date
) -> bool:
    """Delete a measurement and its RR intervals, then score the next days again.

    Call it under ``user_lock``. The training load of that day, built from
    its readiness, is cleared until a new measurement, as cardiolab does.

    Returns:
        ``False`` when there was no measurement: nothing changes.

    """
    if not repo.delete_measurement(user_id, protocol, day.isoformat()):
        return False
    rescore(repo, user_id, protocol, since=day)
    return True


def record_measurement(
    repo: HRVRepository,
    user_id: str,
    protocol: str,
    day: date,
    recording: Recording,
    analysis: Analysis,
    *,
    replace: bool,
) -> tuple[Measurement, bool]:
    """Store a measurement and its RR intervals, then score it and the next ones.

    Call it under ``user_lock``: two imports at the same time would both find
    the day free.

    Returns:
        The stored measurement, and whether it replaced another one.

    Raises:
        MeasurementExistsError: The day has a measurement of this protocol and
            ``replace`` is false.

    """
    iso = day.isoformat()
    existing = load_measurement(repo, user_id, protocol, day)
    if existing is not None and not replace:
        raise MeasurementExistsError(existing)
    main = analysis.phases.supine.features if protocol == ORTHOSTATIC else analysis
    repo.save_raw_session(
        recording.rr,
        user_id=user_id,
        date=iso,
        protocol=protocol,
        source_file=None,  # never kept: it may name a person
        device="unknown",
        metadata={"method": main.method},
    )
    if protocol == ORTHOSTATIC:
        repo.save_orthostatic(analysis, user_id=user_id, date=iso)
    else:
        analysis.date = iso
        repo.save_features(analysis, user_id=user_id)
    rescore(repo, user_id, protocol, since=day)
    return load_measurement(repo, user_id, protocol, day), existing is not None


def rescore(repo: HRVRepository, user_id: str, protocol: str, since: date) -> None:
    """Recompute the readiness from ``since`` on, then the loads that use it.

    The metrics do not change, so the RR intervals are not analysed again.
    Like cardiolab's reprocessing, measurements stored without RR intervals
    keep their score but still count in the comparison.
    """
    first = since.isoformat()
    with_rr = {row["date"] for row in repo.list_raw_sessions(user_id, protocol)}
    rescore_protocol = (
        _rescore_orthostatic if protocol == ORTHOSTATIC else _rescore_resting
    )
    scores = {first: None} | rescore_protocol(repo, user_id, first, with_rr)
    _update_training_loads(repo, user_id, protocol, scores)


def _rescore_resting(
    repo: HRVRepository, user_id: str, first: str, with_rr: set[str]
) -> dict[str, float | None]:
    """Store the new scores; return those of every day from ``first`` on."""
    history: list[HRVFeatures] = []
    changed: list[HRVFeatures] = []
    scores: dict[str, float | None] = {}
    for features in repo.load_features(user_id):
        day = str(features.date)[:10]
        if day >= first:
            if day in with_rr:
                score = session_score(
                    RESTING, features, Baseline.from_features(history)
                )
                if score != features.score:
                    features.score = score
                    changed.append(features)
            scores[day] = features.score
        history.append(features)
    if changed:
        repo.save_features(changed, user_id=user_id)
    return scores


def _rescore_orthostatic(
    repo: HRVRepository, user_id: str, first: str, with_rr: set[str]
) -> dict[str, float | None]:
    """Do the same for the tests, compared through their lying phase."""
    history: list[HRVFeatures] = []
    changed: dict[str, float] = {}
    scores: dict[str, float | None] = {}
    for test in repo.load_orthostatic(user_id):
        day = str(test.date)[:10]
        if day >= first:
            scores[day] = test.readiness_score
            if day in with_rr:
                score = orthostatic_readiness_score(
                    test.supine, Baseline.from_features(history)
                )
                if score != test.readiness_score:
                    scores[day] = changed[day] = score
        history.append(test.supine)
    if changed:
        repo.update_orthostatic_readiness(user_id, changed)
    return scores


def _update_training_loads(
    repo: HRVRepository, user_id: str, protocol: str, scores: dict[str, float | None]
) -> None:
    """Recompute the loads derived from the score of their day.

    Only for users whose main measurement is this protocol; without a
    profile the loads are left untouched, as cardiolab does.
    """
    profile = repo.load_user_profile(user_id)
    if (
        not profile
        or (profile.get("load_method") or "hrv") != "hrv"
        or (profile.get("primary_protocol") or RESTING) != protocol
    ):
        return
    for session in repo.load_training_sessions(user_id):
        day = str(session["date"])[:10]
        if day not in scores:
            continue
        load = session_load("hrv", session["duration_min"], readiness=scores[day])
        if load != session["trimp"]:
            repo.update_training_session(user_id, session["activity_id"], trimp=load)
