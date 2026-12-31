"""Response models of the fitness (« Forme ») routes."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class BaselineResponse(BaseModel):
    """Personal norm: the reference the morning score is compared with.

    Values are those of cardiolab, not rounded; ``null`` without enough
    measurements (``std_rmssd`` needs at least 2).
    """

    protocol: Literal["resting", "orthostatic"] = Field(
        description="Primary protocol of the profile (lying phase for orthostatic)"
    )
    mean_rmssd: float | None = Field(description="Mean RMSSD, ms")
    std_rmssd: float | None = Field(description="Standard deviation of RMSSD, ms")
    mean_ln_rmssd: float | None = Field(description="Mean lnRMSSD")
    mean_hr: float | None = Field(description="Mean heart rate, bpm")
    window: int = Field(description="Number of measurements of the norm (cardiolab)")
    measurement_count: int = Field(
        description="Measurements used, poor-quality ones left out"
    )
    first_date: date | None = Field(description="Oldest measurement used")
    last_date: date | None = Field(description="Most recent measurement used")
    ready: bool = Field(
        description="Window full: the score compares with this norm from now on"
    )
