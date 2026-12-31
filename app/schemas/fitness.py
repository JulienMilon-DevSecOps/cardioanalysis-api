"""Response models of the fitness (« Forme ») routes."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.imports import RecordingQuality

ReadinessZone = Literal[
    "excellent_recovery", "good_recovery", "normal", "light_fatigue", "high_fatigue"
]


class BaselineResponse(BaseModel):
    """Personal norm: the reference the morning score is compared with.

    Values are those of cardiolab, not rounded; ``null`` without enough
    measurements (``std_rmssd`` needs at least 2).
    """

    date: Date = Field(description="Day compared with the norm, itself left out")
    protocol: Literal["resting", "orthostatic"] = Field(
        description="Primary protocol of the profile (lying phase for orthostatic)"
    )
    mean_rmssd: float | None = Field(description="Mean RMSSD, ms")
    std_rmssd: float | None = Field(description="Standard deviation of RMSSD, ms")
    mean_ln_rmssd: float | None = Field(description="Mean lnRMSSD")
    mean_hr: float | None = Field(description="Mean heart rate, bpm")
    window_days: int = Field(description="Days before `date` the norm covers")
    min_measurements: int = Field(description="Measurements needed to be ready")
    measurement_count: int = Field(
        description="Measurements used, poor-quality ones left out"
    )
    first_date: Date | None = Field(description="Oldest measurement used")
    last_date: Date | None = Field(description="Most recent measurement used")
    ready: bool = Field(
        description="Enough measurements: the score of `date` compares with this norm"
    )


class ReadinessParts(BaseModel):
    """One number per component of the readiness score."""

    ln_rmssd: float = Field(description="lnRMSSD of the day")
    resting_hr: float = Field(description="Resting heart rate")
    trend: float = Field(description="Trend of the week")
    dfa_alpha1: float = Field(description="DFA α1")


class ReadinessPoint(BaseModel):
    """Readiness score of a measured day, as stored by the import."""

    date: Date
    score: float | None = Field(description="0 to 100, 50 = usual state; not rounded")
    zone: ReadinessZone | None = Field(description="Zone of the exact score")
    quality: RecordingQuality | None = Field(
        description="Signal quality; `null` for older measurements"
    )
    personal: bool = Field(
        description="Enough measurements before this day to compare with; "
        "otherwise the score is 50 by default"
    )


class ReadinessHistoryPoint(ReadinessPoint):
    """A point of the history, with its components when asked."""

    components: ReadinessParts | None = Field(
        description="Scores from 0 to 100, 50 = usual state or not enough "
        "history; `null` without `components=true`"
    )


class ReadinessToday(ReadinessPoint):
    """Readiness of a day; ``score`` is ``null`` without a measurement."""

    protocol: Literal["resting", "orthostatic"] = Field(
        description="Primary protocol of the profile (lying phase for orthostatic)"
    )
    components: ReadinessParts | None = Field(
        description="Scores from 0 to 100; `null` without a measurement"
    )
    weights: ReadinessParts = Field(description="Weight of each component, sum 1")
    last: ReadinessPoint | None = Field(
        description="Most recent measurement before, when the day has none"
    )


class ReadinessZoneBound(BaseModel):
    """A zone of the score: from ``min`` up to the zone above."""

    code: ReadinessZone
    min: float = Field(description="Lowest score of the zone, included")


class ReadinessHistory(BaseModel):
    """Readiness scores over a period, one point per measured day."""

    protocol: Literal["resting", "orthostatic"] = Field(
        description="Primary protocol of the profile (lying phase for orthostatic)"
    )
    zones: list[ReadinessZoneBound] = Field(description="From the best to the lowest")
    weights: ReadinessParts = Field(description="Weight of each component, sum 1")
    items: list[ReadinessHistoryPoint] = Field(description="Oldest first")
