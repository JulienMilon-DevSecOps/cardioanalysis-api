"""Training load of a user: fatigue, fitness, freshness and totals.

Everything is computed by cardiolab when it is read, from the stored loads of
the workouts. The **whole** history is always loaded, then cropped: fatigue and
fitness build up from the first workout.
"""

from dataclasses import dataclass
from datetime import date

from cardiolab.analytics.training_load import (
    FORM_ZONES,
    MIN_HISTORY_DAYS,
    LoadTotals,
    TrainingLoad,
    WeeklyLoad,
    load_totals,
    weekly_load,
)
from cardiolab.database.repository import HRVRepository

from app.services.profile import load_profile

__all__ = [
    "MIN_HISTORY_DAYS",
    "ZONES",
    "DayLoad",
    "LoadState",
    "LoadTotals",
    "WeeklyLoad",
    "daily_loads",
    "load_state",
    "weekly_loads",
]

# Zones of the freshness, from the freshest, with the value each one is above
ZONES: list[tuple[str, float | None]] = [
    *((code, bound) for bound, code in FORM_ZONES),
    ("overload", None),
]

# cardiolab compares the fitness with 7 days before, and answers « stable »
# when there is no such day
_TREND_DAYS = 8


@dataclass(frozen=True)
class DayLoad:
    """Load and state of one day; ``form_pct`` may be ``nan``."""

    day: str
    load: float
    atl: float
    ctl: float
    tsb: float
    form_pct: float
    zone: str | None


@dataclass(frozen=True)
class LoadState:
    """State of a day, ``None`` before the first workout, and recent totals."""

    method: str | None
    state: DayLoad | None
    ctl_trend: str | None
    history_days: int
    last_7_days: LoadTotals


def _method(repo: HRVRepository, user_id: str) -> str | None:
    profile = load_profile(repo, user_id)
    return profile.values.load_method if profile else None


def _days(series: TrainingLoad) -> list[DayLoad]:
    return [
        DayLoad(day, *map(float, values), zone)
        for day, *values, zone in zip(
            series.dates,
            series.trimp,
            series.atl,
            series.ctl,
            series.tsb,
            series.form,
            series.zones,
            strict=True,
        )
    ]


def daily_loads(
    repo: HRVRepository, user_id: str, first: date, last: date
) -> tuple[str | None, list[DayLoad]]:
    """Return the load method and one item per day, rest days included.

    Nothing before the first workout; up to ``last``, even without a recent
    workout, as the fatigue goes down with rest.
    """
    series = TrainingLoad.from_sessions(
        repo.load_training_sessions(user_id), until=last
    )
    found = series.between(first.isoformat(), last.isoformat())
    return _method(repo, user_id), _days(found)


def load_state(repo: HRVRepository, user_id: str, day: date) -> LoadState:
    """Return the state of ``day`` and the totals of the 7 days it ends."""
    sessions = repo.load_training_sessions(user_id)
    series = TrainingLoad.from_sessions(sessions, until=day)
    series = series.between(end=day.isoformat())
    history = len(series.dates)
    return LoadState(
        method=_method(repo, user_id),
        state=_days(series.between(start=day.isoformat()))[0] if history else None,
        ctl_trend=series.summary()["ctl_trend"] if history >= _TREND_DAYS else None,
        history_days=history,
        last_7_days=load_totals(sessions, day),
    )


def weekly_loads(
    repo: HRVRepository, user_id: str, first: date, last: date
) -> tuple[str | None, list[WeeklyLoad]]:
    """Return the load method and the whole weeks from ``first`` to ``last``."""
    weeks = weekly_load(repo.load_training_sessions(user_id), first, last)
    return _method(repo, user_id), weeks
