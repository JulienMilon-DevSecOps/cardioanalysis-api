"""Fitness (« Forme ») page: the personal norm of the athlete.

The norm is exactly the reference the morning score is computed against: a
cardiolab :class:`~cardiolab.analytics.baseline.Baseline` built from every
measurement of the primary protocol of the profile (the lying phase for the
orthostatic test). Its window counts **measurements**, not days, ``poor``
ones left out; its size is cardiolab's (7 by default), never set here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from cardiolab.analytics.baseline import Baseline
from cardiolab.database.repository import HRVRepository

from app.services.measurements import ORTHOSTATIC, RESTING


@dataclass(frozen=True)
class PersonalNorm:
    """The norm of one athlete, as the score uses it."""

    protocol: str
    mean_rmssd: float | None
    std_rmssd: float | None
    mean_ln_rmssd: float | None
    mean_hr: float | None
    window: int
    measurement_count: int
    first_date: date | None
    last_date: date | None

    @property
    def ready(self) -> bool:
        """Tell whether the window is full: the score is then personal."""
        return self.measurement_count >= self.window


def primary_protocol(repo: HRVRepository, user_id: str) -> str:
    """Return the primary protocol of the profile (``resting`` without one)."""
    profile = repo.load_user_profile(user_id) or {}
    protocol = profile.get("primary_protocol") or RESTING
    return protocol if protocol in (RESTING, ORTHOSTATIC) else RESTING


def _day(value: object) -> date:
    return date.fromisoformat(str(value)[:10])


def personal_norm(repo: HRVRepository, user_id: str) -> PersonalNorm:
    """Build the norm of ``user_id`` from their own measurements only."""
    protocol = primary_protocol(repo, user_id)
    if protocol == ORTHOSTATIC:
        history = [test.supine for test in repo.load_orthostatic(user_id)]
    else:
        history = list(repo.load_features(user_id))
    baseline = Baseline.from_features(history)
    used = baseline.recent
    return PersonalNorm(
        protocol=protocol,
        mean_rmssd=baseline.mean_rmssd(),
        std_rmssd=baseline.std_rmssd(),
        mean_ln_rmssd=baseline.mean_ln_rmssd(),
        mean_hr=baseline.mean_hr(),
        window=baseline.window,
        measurement_count=len(used),
        first_date=_day(used[0].date) if used else None,
        last_date=_day(used[-1].date) if used else None,
    )
