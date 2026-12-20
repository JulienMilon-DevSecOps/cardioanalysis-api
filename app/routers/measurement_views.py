"""Measurements as the API returns them, from what cardiolab stores.

Shared by the import (``/v1/imports``) and the measurement routes. Values
that could not be computed (NaN), or that older measurements lack, are
``null``. Never a medical interpretation: cardiolab's ``interpretation`` is
not returned (spec 05, IMP-31).
"""

import math
from datetime import date as Date  # noqa: N812 — a field is named "date"

import numpy as np
from cardiolab.protocols.resting import HRVFeatures

from app.schemas.imports import RecordingQuality
from app.schemas.measurements import (
    HeartRateRise,
    HrvMetrics,
    MeasurementDetail,
    MeasurementProtocol,
    MeasurementSeries,
    MeasurementSummary,
    OrthostaticChanges,
    OrthostaticDetail,
    OrthostaticSummary,
    PhaseLimits,
    PhaseSummary,
    PoincareSeries,
    RestingDetail,
    RestingSummary,
    SpectrumSeries,
    TimeRange,
    TimeSeries,
    TransitionSummary,
)
from app.services.measurements import HR_RISE_HIGH, HR_RISE_LOW, hr_rise_level
from app.services.series import SPECTRUM_MAX_HZ
from app.services.series import MeasurementSeries as Series


def finite(value: float | None) -> float | None:
    """Return ``None`` for a value that could not be computed (NaN)."""
    return value if value is not None and math.isfinite(value) else None


def quality(value) -> RecordingQuality | None:
    """Return the quality index, ``None`` for measurements older than it."""
    return value and RecordingQuality(
        grade=value.grade, artifact_pct=value.artifact_pct
    )


def _phase(features) -> PhaseSummary:
    return PhaseSummary(
        duration_sec=finite(features.duration),
        mean_hr=finite(features.mean_hr),
        rmssd=finite(features.rmssd),
        quality=quality(features.quality),
    )


def summary(protocol: MeasurementProtocol, day: Date, stored) -> MeasurementSummary:
    """Return the summary given by the import, the list and the detail."""
    if protocol == "orthostatic":
        return _orthostatic_summary(day, stored)
    return RestingSummary(
        protocol=protocol,
        date=day,
        score=finite(stored.score),
        rmssd=finite(stored.rmssd),
        mean_hr=finite(stored.mean_hr),
        duration_sec=finite(stored.duration),
        quality=quality(stored.quality),
    )


def _orthostatic_summary(day: Date, test) -> OrthostaticSummary:
    supine, standing = _phase(test.supine), _phase(test.standing)
    transition = TransitionSummary(
        duration_sec=finite(test.transition_duration_sec),
        peak_hr=finite(test.transition_peak_hr),
    )
    durations = [p.duration_sec for p in (supine, transition, standing)]
    rise = finite(test.hr_response)
    return OrthostaticSummary(
        protocol="orthostatic",
        date=day,
        score=finite(test.readiness_score),
        standing_score=finite(test.score),
        hr_rise=HeartRateRise(
            bpm=rise,
            level=None if rise is None else hr_rise_level(rise),
            low_below=HR_RISE_LOW,
            high_above=HR_RISE_HIGH,
        ),
        supine=supine,
        transition=transition,
        standing=standing,
        duration_sec=None if None in durations else sum(durations),
        quality=quality(test.quality),
    )


def _metrics(features: HRVFeatures) -> HrvMetrics:
    return HrvMetrics(
        **{name: finite(getattr(features, name)) for name in HrvMetrics.model_fields}
    )


def measurement_detail(
    protocol: MeasurementProtocol, day: Date, stored
) -> MeasurementDetail:
    """Return the summary with every computed value."""
    base = summary(protocol, day, stored).model_dump()
    if protocol == "orthostatic":
        return OrthostaticDetail(
            **base
            | {
                "supine": base["supine"] | {"metrics": _metrics(stored.supine)},
                "standing": base["standing"] | {"metrics": _metrics(stored.standing)},
            },
            spectral_method=stored.supine.method,
            changes=OrthostaticChanges(
                delta_rmssd=finite(stored.delta_rmssd),
                hf_response_pct=finite(stored.hf_response_pct),
                hf_hr_pct_change=finite(stored.hf_hr_pct_change),
                lf_hr_pct_change=finite(stored.lf_hr_pct_change),
                lf_hf_ratio_change=finite(stored.lf_hf_ratio_change),
            ),
        )
    return RestingDetail(
        **base, spectral_method=stored.method, metrics=_metrics(stored)
    )


_TIME_UNITS = {"rr": "ms", "hr": "bpm"}


def _range(segment) -> TimeRange:
    return TimeRange(start_sec=segment.start_sec, end_sec=segment.end_sec)


def series_response(series: Series) -> MeasurementSeries:
    """Points of a chart, with their exact values and their units."""
    if series.spectrum is not None:
        data = series.spectrum.to_dict(fmax=SPECTRUM_MAX_HZ)
        return SpectrumSeries(
            kind="spectrum",
            phase=series.phase,
            method=data["method"],
            units={"freqs": "Hz", "psd": "ms²/Hz", "bands": "Hz", "band_powers": "ms²"},
            freqs=data["freqs"],
            psd=data["psd"],
            bands={band.lower(): tuple(lim) for band, lim in data["bands"].items()},
            band_powers={band.lower(): p for band, p in data["band_powers"].items()},
        )
    if series.poincare is not None:
        cloud = series.poincare
        return PoincareSeries(
            kind="poincare",
            phase=series.phase,
            units=dict.fromkeys(("rr_n", "rr_n1", "sd1", "sd2", "center"), "ms"),
            rr_n=[float(v) for v in cloud.rr_n],
            rr_n1=[float(v) for v in cloud.rr_n1],
            sd1=finite(cloud.sd1),
            sd2=finite(cloud.sd2),
            sd_ratio=finite(cloud.ratio),
            center=cloud.center,
        )
    analysed = series.analysed
    intervals = np.asarray(analysed.rr.intervals, dtype=float)
    values = intervals if series.kind == "rr" else 60_000.0 / intervals
    phases = analysed.phases
    return TimeSeries(
        kind=series.kind,
        units={"t": "s", "values": _TIME_UNITS[series.kind], "corrected_sec": "s"},
        t=[round(float(t), 3) for t in np.cumsum(intervals) / 1000.0],
        values=[round(float(v), 2) for v in values],
        corrected_sec=[round(t, 3) for t in analysed.corrected_sec],
        duration_sec=float(intervals.sum() / 1000.0),
        phases=phases
        and PhaseLimits(
            supine=_range(phases.supine),
            transition=_range(phases.transition),
            standing=_range(phases.standing),
        ),
    )
