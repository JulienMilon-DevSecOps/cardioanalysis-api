"""Fitness (« Forme ») page: personal norm, readiness scores and stability.

The norm covers the same measurements as the reference of the morning score:
those of the 28 days before a given day, this day excluded, for the primary
protocol of the profile (the lying phase for the orthostatic test), ``poor``
ones left out. The score is personal from 6 of them on, so at the 7th
measurement. Both numbers are cardiolab's (``BASELINE_DAYS``,
``MIN_BASELINE_MEASURES``). The default window of ``Baseline``, 7 sessions,
is **not** the one of the score.

The scores are those stored by the import, never recomputed here. Their four
components are not stored: they are computed on reading, only when asked.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, timedelta

from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.monitoring import (
    BASELINE_DAYS,
    MIN_BASELINE_MEASURES,
    MIN_MEASURES,
    MonitoringPoint,
    daily_ln_rmssd,
    monitoring_series,
)
from cardiolab.analytics.scoring import (
    LOWEST_READINESS_ZONE,
    READINESS_WEIGHTS,
    READINESS_ZONES,
    ReadinessComponents,
    readiness_components,
    readiness_zone,
)
from cardiolab.database.repository import HRVRepository
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.signals.quality import SignalQuality

from app.services.measurements import ORTHOSTATIC, RESTING

__all__ = [
    "BASELINE_DAYS",
    "MIN_BASELINE_MEASURES",
    "MIN_MEASURES",
    "READINESS_WEIGHTS",
    "ZONES",
    "DayReadiness",
    "PersonalNorm",
    "personal_norm",
    "stability",
    "readiness_history",
    "readiness_of_day",
]

# (code, lowest score), from the best zone to the lowest
ZONES = (*((code, low) for low, code in READINESS_ZONES), (LOWEST_READINESS_ZONE, 0.0))

# The components look back 35 days at most: the 28 days before the previous week
_COMPONENT_DAYS = 45


@dataclass(frozen=True)
class PersonalNorm:
    """The norm of one athlete before ``day``, as the score of ``day`` uses it."""

    day: date
    protocol: str
    mean_rmssd: float | None
    std_rmssd: float | None
    mean_ln_rmssd: float | None
    mean_hr: float | None
    measurement_count: int
    first_date: date | None
    last_date: date | None

    @property
    def ready(self) -> bool:
        """Tell whether the score of ``day`` compares with this norm."""
        return self.measurement_count >= MIN_BASELINE_MEASURES


def primary_protocol(repo: HRVRepository, user_id: str) -> str:
    """Return the primary protocol of the profile (``resting`` without one)."""
    profile = repo.load_user_profile(user_id) or {}
    protocol = profile.get("primary_protocol") or RESTING
    return protocol if protocol in (RESTING, ORTHOSTATIC) else RESTING


def _day(value: object) -> date:
    return date.fromisoformat(str(value)[:10])


@dataclass(frozen=True)
class _Session:
    """A measurement of the primary protocol, as the score sees it."""

    day: date
    features: HRVFeatures  # the lying phase of an orthostatic test
    score: float | None
    quality: SignalQuality | None


def _sessions(repo: HRVRepository, user_id: str, protocol: str) -> list[_Session]:
    """Return the measurements of the primary protocol, oldest first."""
    if protocol == ORTHOSTATIC:
        found = [
            _Session(_day(t.date), t.supine, t.readiness_score, t.quality)
            for t in repo.load_orthostatic(user_id)
        ]
    else:
        found = [
            _Session(_day(f.date), f, f.score, f.quality)
            for f in repo.load_features(user_id)
        ]
    return sorted(found, key=lambda session: session.day)


def _before(sessions: list[_Session], day: date, days: int) -> list[HRVFeatures]:
    """Return the measurements of the ``days`` days before ``day``, itself excluded."""
    first = bisect_left(sessions, day - timedelta(days=days), key=lambda s: s.day)
    end = bisect_left(sessions, day, key=lambda s: s.day)
    return [session.features for session in sessions[first:end]]


def _reference(sessions: list[_Session], day: date) -> Baseline:
    """Return what the score of ``day`` is compared with."""
    # One measurement a day at most: the window never cuts the period
    return Baseline(history=_before(sessions, day, BASELINE_DAYS), window=BASELINE_DAYS)


def personal_norm(repo: HRVRepository, user_id: str, day: date) -> PersonalNorm:
    """Build the norm ``user_id`` has on ``day``, from their own measurements.

    A measurement of ``day`` itself does not count: it is the one compared.
    """
    protocol = primary_protocol(repo, user_id)
    baseline = _reference(_sessions(repo, user_id, protocol), day)
    used = baseline.recent
    return PersonalNorm(
        day=day,
        protocol=protocol,
        mean_rmssd=baseline.mean_rmssd(),
        std_rmssd=baseline.std_rmssd(),
        mean_ln_rmssd=baseline.mean_ln_rmssd(),
        mean_hr=baseline.mean_hr(),
        measurement_count=len(used),
        first_date=_day(used[0].date) if used else None,
        last_date=_day(used[-1].date) if used else None,
    )


@dataclass(frozen=True)
class DayReadiness:
    """The stored readiness score of a day, and what explains it."""

    day: date
    score: float | None
    quality: SignalQuality | None
    personal: bool  # enough measurements before: not a neutral 50 by default
    components: ReadinessComponents | None

    @property
    def zone(self) -> str | None:
        """Code of the zone of the exact score."""
        return readiness_zone(self.score)


def _first_usable(sessions: list[_Session]) -> HRVFeatures | None:
    """Return the oldest measurement the trend of the week may count from."""
    for session in sessions:
        # The quality of the lying phase, as Baseline does, not of the whole test
        quality = session.features.quality
        poor = quality is not None and quality.grade == "poor"
        if not poor and daily_ln_rmssd([session.features]):
            return session.features
    return None


def _describe(
    sessions: list[_Session],
    session: _Session,
    *,
    components: bool,
    oldest: HRVFeatures | None = None,
) -> DayReadiness:
    """Describe a measurement, compared with those before it."""
    detail = None
    if components:
        history = _before(sessions, session.day, _COMPONENT_DAYS)
        # The trend needs two weeks since the very first measurement: without
        # it, a return after a long break would look like a beginning.
        if oldest is not None and _day(oldest.date) < session.day:
            history = [oldest, *(f for f in history if f is not oldest)]
        detail = readiness_components(session.features, Baseline(history=history))
    return DayReadiness(
        day=session.day,
        score=session.score,
        quality=session.quality,
        personal=len(_reference(sessions, session.day).recent) >= MIN_BASELINE_MEASURES,
        components=detail,
    )


def readiness_of_day(
    repo: HRVRepository, user_id: str, day: date
) -> tuple[str, DayReadiness, DayReadiness | None]:
    """Return the primary protocol, the readiness of ``day`` and the last one.

    Without a measurement on ``day``, its score is ``None`` and the last one is
    that of the most recent measurement before, if any. Otherwise the last one
    is ``None``.
    """
    protocol = primary_protocol(repo, user_id)
    sessions = _sessions(repo, user_id, protocol)
    past = [session for session in sessions if session.day <= day]
    if past and past[-1].day == day:
        found = _describe(
            sessions, past[-1], components=True, oldest=_first_usable(sessions)
        )
        return protocol, found, None
    nothing = DayReadiness(
        day=day,
        score=None,
        quality=None,
        personal=len(_reference(sessions, day).recent) >= MIN_BASELINE_MEASURES,
        components=None,
    )
    last = _describe(sessions, past[-1], components=False) if past else None
    return protocol, nothing, last


def readiness_history(
    repo: HRVRepository, user_id: str, first: date, last: date, *, components: bool
) -> tuple[str, list[DayReadiness]]:
    """Return the primary protocol and its measured days, both ends included."""
    protocol = primary_protocol(repo, user_id)
    sessions = _sessions(repo, user_id, protocol)
    oldest = _first_usable(sessions) if components else None
    return protocol, [
        _describe(sessions, session, components=components, oldest=oldest)
        for session in sessions
        if first <= session.day <= last
    ]


def stability(
    repo: HRVRepository, user_id: str, first: date, last: date
) -> tuple[str, list[MonitoringPoint]]:
    """Return the primary protocol and its monitoring points, both ends included.

    cardiolab computes the series over the full history, so that the first days
    of the period are compared with those before. ``poor`` measurements have no
    point: cardiolab leaves them out.
    """
    protocol = primary_protocol(repo, user_id)
    history = [session.features for session in _sessions(repo, user_id, protocol)]
    return protocol, [
        point
        for point in monitoring_series(Baseline(history=history))
        if first <= _day(point.date) <= last
    ]
