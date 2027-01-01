"""Response models of the training load routes."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from typing import Literal

from pydantic import BaseModel, Field

FormZone = Literal[
    "fresh_detraining", "optimal", "neutral", "accumulated_fatigue", "overload"
]
LoadMethod = Literal["hrv", "banister", "rpe"]

_METHOD = Field(description="Load method of the profile: it gives the unit")


class LoadDay(BaseModel):
    """Load and state of one day; values are not rounded."""

    date: Date
    load: float = Field(description="Sum of the loads of the day, 0 on a rest day")
    atl: float = Field(description="Fatigue: acute load, over about 7 days")
    ctl: float = Field(description="Fitness: chronic load, over about 42 days")
    tsb: float = Field(description="Freshness: `ctl` - `atl`")
    form_pct: float | None = Field(
        description="Freshness in % of `ctl`; `null` during the first 42 days of "
        "the history, or without any load"
    )
    zone: FormZone | None = Field(description="Zone of `form_pct`")


class FormZoneBound(BaseModel):
    """A zone of ``form_pct``: above ``min``, up to the zone above."""

    code: FormZone
    min: float | None = Field(
        description="The zone is strictly above this value, in %; `null` for the lowest"
    )


class LoadHistory(BaseModel):
    """Training load over a period, one point per day."""

    load_method: LoadMethod | None = _METHOD
    zones: list[FormZoneBound] = Field(description="From the freshest to the lowest")
    items: list[LoadDay] = Field(
        description="Oldest first, rest days included, from the first workout on"
    )


class Totals(BaseModel):
    """Totals of a group of workouts."""

    load: float = Field(description="Sum of the loads, pending workouts left out")
    duration_min: float = Field(description="Total duration, pending ones included")
    sessions: int = Field(description="Number of workouts, pending ones included")
    pending: int = Field(description="Workouts without a load yet")


class LoadSummary(BaseModel):
    """State of a day and totals of the 7 days it ends."""

    date: Date
    load_method: LoadMethod | None = _METHOD
    state: LoadDay | None = Field(description="`null` before the first workout")
    ctl_trend: Literal["increasing", "stable", "decreasing"] | None = Field(
        description="Change of `ctl` over 7 days; `null` under 8 days of history"
    )
    history_days: int = Field(description="Days since the first workout, both included")
    min_history_days: int = Field(
        description="`form_pct` is given once `history_days` is above this number"
    )
    last_7_days: Totals = Field(description="`date` and the 6 days before")


class LoadWeek(BaseModel):
    """Totals of a week, Monday to Sunday."""

    week_start: Date
    week_end: Date
    total: Totals
    by_sport: dict[str, Totals] = Field(
        description="By sport code, those practised that week only; `other` also "
        "holds the workouts without a sport"
    )


class WeeklyLoads(BaseModel):
    """Training load per week."""

    load_method: LoadMethod | None = _METHOD
    items: list[LoadWeek] = Field(description="Oldest first, empty weeks included")
