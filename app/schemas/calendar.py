"""Response models of the calendar."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.fitness import ReadinessZone
from app.schemas.measurements import MeasurementProtocol


class CalendarWorkout(BaseModel):
    """A workout of the day."""

    id: UUID
    sport: str | None
    duration_min: float | None
    load: float | None = Field(description="`null` while pending")


class CalendarDay(BaseModel):
    """What was recorded on a day."""

    date: Date
    measurements: list[MeasurementProtocol] = Field(
        description="Protocols measured that day, whatever the signal quality"
    )
    score: float | None = Field(
        description="Readiness of the primary protocol; `null` without it, or if "
        "the feature `readiness` is off"
    )
    zone: ReadinessZone | None = Field(description="Zone of `score`")
    workouts: list[CalendarWorkout] | None = Field(
        description="In order; `null` if the feature `training.sessions` is off"
    )


class Regularity(BaseModel):
    """Measured mornings of the period, from the very first measurement on."""

    measured_days: int
    counted_days: int = Field(
        description="Days of the period since the first measurement ever"
    )
    measured_pct: float | None = Field(
        description="0 to 100, not rounded; `null` without any measurement"
    )


class CalendarResponse(BaseModel):
    """Calendar over a period, one item per day, empty days included."""

    regularity: Regularity
    days: list[CalendarDay] = Field(description="Oldest first")
