"""Schemas of the file import routes."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

RecordingFormat = Literal["rr_text", "rr_csv", "garmin_fit"]
RecordingType = Literal["resting", "orthostatic", "workout", "unknown"]
QualityGrade = Literal["good", "acceptable", "poor"]


class RecordingQuality(BaseModel):
    """Quality of the signal, artefacts corrected as the import does."""

    grade: QualityGrade
    artifact_pct: float = Field(description="Share of corrected beats, in %")


class WorkoutPreview(BaseModel):
    """What the file of a workout holds, to be checked by the user."""

    start_time: datetime = Field(
        description="UTC: the site turns it into the user's own day"
    )
    sport: str = Field(description="Code of the sports reference")
    duration_min: float | None = Field(
        description="Time of the watch's timer, without the pauses; `null` if impossible"
    )
    hr_mean: float | None = Field(description="`null` if absent or impossible")


class ImportPreviewResponse(BaseModel):
    """What the file holds; nothing is recorded."""

    format: RecordingFormat
    suggested_type: RecordingType = Field(
        description="To be confirmed by the user; `unknown` when nothing matches"
    )
    reason: str = Field(description="Why this type is suggested, in English")
    date: Date | None = Field(
        description="Day of the recording, `null` when the file does not say it"
    )
    n_beats: int = Field(description="0 for a workout: its beats are not used")
    duration_sec: float
    quality: RecordingQuality | None = Field(description="`null` for a workout")
    workout: WorkoutPreview | None = Field(description="Only for a workout")
