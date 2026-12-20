"""Recording of the resting measurements.

One measurement per user, day and protocol. The score of a day compares it
with the previous days: adding or replacing a measurement therefore changes
the scores of the following days, recomputed here in the same transaction.

No formula here: every value comes from cardiolab, and the result is the one
of its full reprocessing (``reprocess_sessions``), which would analyse again
every later recording instead of only comparing them again.

The functions take an open ``HRVRepository``; leaving its ``with`` block
commits, an exception rolls everything back.
"""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta

from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.scoring import session_score
from cardiolab.analytics.training_load import session_load
from cardiolab.database import analyse_session
from cardiolab.database.repository import HRVRepository
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.sensors_tools import Recording
from cardiolab.sensors_tools.inspect import MIN_RESTING_SEC

from app.services.imports import RecordingRefusedError

RESTING = "resting"

# The memory of the analysis (Lomb-Scargle spectrum) grows with the square of the number
# of beats: 0.4 GB for 2,000 beats (30 min at rest), 1.5 GB for 4,000.
MAX_RESTING_BEATS = 2_000

# One analysis at a time, for the same reason
_analysis_slot = threading.Lock()


class MeasurementExistsError(Exception):
    """A measurement is already recorded for this day; nothing is written."""

    def __init__(self, existing: HRVFeatures) -> None:
        """Keep the recorded measurement, to show it before a replacement."""
        super().__init__("A measurement is already recorded for this day")
        self.existing = existing


def is_future(day: date, now: datetime | None = None) -> bool:
    """Tell whether ``day`` has not started anywhere yet.

    The server does not know the user's time zone: « today » is the date of
    the most advanced one (UTC+14).
    """
    return day > ((now or datetime.now(UTC)) + timedelta(hours=14)).date()


def analyse_resting(recording: Recording) -> HRVFeatures:
    """Compute the metrics of a resting measurement; its score is not set yet.

    Raises:
        RecordingRefusedError: ``recording_too_short``, ``recording_too_long``
            or ``unusable_signal`` (no plausible beats, or a flat signal).

    """
    if recording.n_beats > MAX_RESTING_BEATS:
        raise RecordingRefusedError("recording_too_long")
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


def record_resting(
    repo: HRVRepository,
    user_id: str,
    day: date,
    recording: Recording,
    features: HRVFeatures,
    *,
    replace: bool,
) -> tuple[HRVFeatures, bool]:
    """Store a measurement and its RR intervals, then score it and the next ones.

    Call it under ``user_lock``: two imports at the same time would both find
    the day free.

    Returns:
        The stored measurement, and whether it replaced another one.

    Raises:
        MeasurementExistsError: The day has a measurement and ``replace`` is
            false.

    """
    iso = day.isoformat()
    existing = repo.load_features_for_date(user_id, iso)
    if existing is not None and not replace:
        raise MeasurementExistsError(existing)
    repo.save_raw_session(
        recording.rr,
        user_id=user_id,
        date=iso,
        protocol=RESTING,
        source_file=None,  # never kept: it may name a person
        device="unknown",
        metadata={"method": features.method},
    )
    features.date = iso
    repo.save_features(features, user_id=user_id)
    rescore_resting(repo, user_id, since=day)
    return repo.load_features_for_date(user_id, iso), existing is not None


def rescore_resting(repo: HRVRepository, user_id: str, since: date) -> None:
    """Recompute the scores from ``since`` on, then the loads that use them.

    The metrics do not change, so the RR intervals are not analysed again.
    Like cardiolab's reprocessing, measurements stored without RR intervals
    keep their score but still count in the comparison.
    """
    first = since.isoformat()
    with_rr = {row["date"] for row in repo.list_raw_sessions(user_id, RESTING)}
    history: list[HRVFeatures] = []
    changed: list[HRVFeatures] = []
    scores: dict[str, float | None] = {first: None}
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
    _update_training_loads(repo, user_id, scores)


def _update_training_loads(
    repo: HRVRepository, user_id: str, scores: dict[str, float | None]
) -> None:
    """Recompute the loads derived from the score of their day.

    Only for users whose loads come from the resting measurement; without a
    profile the loads are left untouched, as cardiolab does.
    """
    profile = repo.load_user_profile(user_id)
    if (
        not profile
        or (profile.get("load_method") or "hrv") != "hrv"
        or (profile.get("primary_protocol") or RESTING) != RESTING
    ):
        return
    for session in repo.load_training_sessions(user_id):
        day = str(session["date"])[:10]
        if day not in scores:
            continue
        load = session_load("hrv", session["duration_min"], readiness=scores[day])
        if load != session["trimp"]:
            repo.update_training_session(session["activity_id"], trimp=load)
