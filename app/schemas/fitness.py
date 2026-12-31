"""Response models of the fitness (« Forme ») routes."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from typing import Literal

from pydantic import BaseModel, Field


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
