"""Schemas of the file import routes."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from typing import Literal

from pydantic import BaseModel, Field

RecordingFormat = Literal["rr_text", "rr_csv", "garmin_fit"]
RecordingType = Literal["resting", "orthostatic", "workout", "unknown"]
QualityGrade = Literal["good", "acceptable", "poor"]


class RecordingQuality(BaseModel):
    """Quality of the signal, artefacts corrected as the import does."""

    grade: QualityGrade
    artifact_pct: float = Field(description="Share of corrected beats, in %")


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
    n_beats: int = Field(description="0 for a FIT workout recorded without RR")
    duration_sec: float
    quality: RecordingQuality | None = Field(description="`null` without RR intervals")
