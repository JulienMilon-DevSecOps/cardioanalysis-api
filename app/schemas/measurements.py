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


class HrvMetrics(BaseModel):
    """Values cardiolab computes on a recording, artefacts corrected."""

    rmssd: float | None = Field(description="ms")
    ln_rmssd: float | None = Field(description="ln(ms)")
    sdnn: float | None = Field(description="ms")
    pnn50: float | None = Field(description="%")
    mean_hr: float | None = Field(description="bpm")
    vlf: float | None = Field(description="Very low frequencies, ms²")
    lf: float | None = Field(description="Low frequencies, ms²")
    hf: float | None = Field(description="High frequencies, ms²")
    lf_hf: float | None = Field(description="Ratio, no unit")
    hf_pct: float | None = Field(description="Share of HF in the total power, 0–1")
    lf_nu: float | None = Field(description="Normalised units, 0–1")
    hf_nu: float | None = Field(description="Normalised units, 0–1")
    hf_hr: float | None = Field(description="HF divided by the heart rate, ms²/bpm")
    sd1: float | None = Field(description="Poincaré plot, ms")
    sd2: float | None = Field(description="Poincaré plot, ms")
    sd_ratio: float | None = Field(description="SD1 / SD2, no unit")
    dfa_alpha1: float | None = Field(description="Fractal exponent, no unit")
    apen: float | None = Field(description="Approximate entropy, no unit")
    sampen: float | None = Field(description="Sample entropy, no unit")


class RestingDetail(RestingSummary):
    """Measurement at rest with every computed value."""

    spectral_method: str | None = Field(description="`lomb`, `welch` or `ar`")
    metrics: HrvMetrics


class PhaseDetail(PhaseSummary):
    """Lying or standing phase with every computed value."""

    metrics: HrvMetrics


class OrthostaticChanges(BaseModel):
    """Changes from lying to standing."""

    delta_rmssd: float | None = Field(description="Lying minus standing, ms")
    hf_response_pct: float | None = Field(
        description="HF power, standing against lying, %; negative when it drops"
    )
    hf_hr_pct_change: float | None = Field(
        description="HF / heart rate, %; positive when it drops"
    )
    lf_hr_pct_change: float | None = Field(
        description="LF / heart rate, %; positive when it rises"
    )
    lf_hf_ratio_change: float | None = Field(
        description="LF/HF standing divided by LF/HF lying, no unit"
    )


class OrthostaticDetail(OrthostaticSummary):
    """Orthostatic test with every computed value."""

    spectral_method: str | None = Field(description="`lomb`, `welch` or `ar`")
    supine: PhaseDetail
    standing: PhaseDetail
    changes: OrthostaticChanges


MeasurementDetail = Annotated[
    RestingDetail | OrthostaticDetail, Field(discriminator="protocol")
]


class MeasurementList(BaseModel):
    """One page of measurements, the most recent first."""

    items: list[MeasurementSummary]
    total: int = Field(description="Measurements found with these filters")
    limit: int
    offset: int
