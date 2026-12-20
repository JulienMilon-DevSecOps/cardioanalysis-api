"""Schemas of the recorded measurements."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.imports import RecordingQuality

# Protocols the API records
MeasurementProtocol = Literal["resting"]


class MeasurementSummary(BaseModel):
    """Main values of a recorded measurement."""

    protocol: MeasurementProtocol
    date: Date
    score: float | None = Field(
        description="0–100, compared with the previous days; 50 until there are 6"
    )
    rmssd: float | None = Field(description="ms")
    mean_hr: float | None = Field(description="bpm")
    duration_sec: float | None
    quality: RecordingQuality | None = Field(
        description="`null` for measurements older than the quality index"
    )
