"""Fitness (« Forme ») page: the personal norm of the athlete.

The norm covers the same measurements as the reference of the morning score:
those of the 28 days before a given day, this day excluded, for the primary
protocol of the profile (the lying phase for the orthostatic test), ``poor``
ones left out. The score is personal from 6 of them on, so at the 7th
measurement. Both numbers are cardiolab's (``BASELINE_DAYS``,
``MIN_BASELINE_MEASURES``). The default window of ``Baseline``, 7 sessions,
is **not** the one of the score.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.monitoring import BASELINE_DAYS, MIN_BASELINE_MEASURES
from cardiolab.database.repository import HRVRepository

from app.services.measurements import ORTHOSTATIC, RESTING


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


def personal_norm(repo: HRVRepository, user_id: str, day: date) -> PersonalNorm:
    """Build the norm ``user_id`` has on ``day``, from their own measurements.

    A measurement of ``day`` itself does not count: it is the one compared.
    """
    protocol = primary_protocol(repo, user_id)
    if protocol == ORTHOSTATIC:
        history = [test.supine for test in repo.load_orthostatic(user_id)]
    else:
        history = list(repo.load_features(user_id))
    first = day - timedelta(days=BASELINE_DAYS)
    # One measurement a day at most: the window never cuts the period
    baseline = Baseline(
        history=[f for f in history if first <= _day(f.date) < day],
        window=BASELINE_DAYS,
    )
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
