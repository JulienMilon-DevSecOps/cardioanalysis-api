"""Schemas of the recorded measurements."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.imports import RecordingQuality

# Protocols the API records
MeasurementProtocol = Literal["resting", "orthostatic"]


class _Summary(BaseModel):
    """Values every measurement has."""

    date: Date
    score: float | None = Field(
        description="Readiness, 0–100, compared with the previous days of the same "
        "protocol; 50 until there are 6"
    )
    duration_sec: float | None
    quality: RecordingQuality | None = Field(
        description="`null` for measurements older than the quality index"
    )


class RestingSummary(_Summary):
    """Main values of a measurement at rest."""

    protocol: Literal["resting"]
    rmssd: float | None = Field(description="ms")
    mean_hr: float | None = Field(description="bpm")


class HeartRateRise(BaseModel):
    """Rise of the heart rate on standing, with its references.

    A reference is not a diagnosis: the front explains it.
    """

    bpm: float | None = Field(description="Mean standing minus mean lying")
    level: Literal["low", "usual", "high"] | None = Field(
        description="`low` under `low_below`, `high` over `high_above`"
    )
    low_below: float = Field(description="bpm")
    high_above: float = Field(description="bpm")


class PhaseSummary(BaseModel):
    """Lying or standing phase of an orthostatic test."""

    duration_sec: float | None
    mean_hr: float | None = Field(description="bpm")
    rmssd: float | None = Field(description="ms")
    quality: RecordingQuality | None


class TransitionSummary(BaseModel):
    """Change of position: too short for a heart rate variability."""

    duration_sec: float | None
    peak_hr: float | None = Field(description="bpm")


class OrthostaticSummary(_Summary):
    """Main values of an orthostatic test; `score` is the one of the lying phase."""

    protocol: Literal["orthostatic"]
    standing_score: float | None = Field(
        description="Response to standing, 0–100; depends on no other day"
    )
    hr_rise: HeartRateRise
    supine: PhaseSummary
    transition: TransitionSummary
    standing: PhaseSummary


MeasurementSummary = Annotated[
    RestingSummary | OrthostaticSummary, Field(discriminator="protocol")
]
