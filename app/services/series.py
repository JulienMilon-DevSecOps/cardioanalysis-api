"""Chart series of a measurement, computed on demand from its RR intervals.

Nothing more is stored (spec 05, IMP-42). The series are those the analysis
sees: artefacts corrected, then impossible values removed, as cardiolab's
``resting_hrv`` and ``orthostatic_hrv`` do with ``auto_clean``. The values of
the detail are therefore found again in them: band powers of the spectrum,
SD1 and SD2 of the Poincaré cloud (IMP-44); a test checks it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
from cardiolab.database.repository import HRVRepository
from cardiolab.features.frequency_domain import PowerSpectrum, power_spectrum
from cardiolab.features.nonlinear import PoincarePoints, poincare_points
from cardiolab.protocols.orthostatic import OrthostaticPhases, detect_phases
from cardiolab.signals.rr import RRSeries

from app.services.imports import RecordingRefusedError
from app.services.measurements import (
    ORTHOSTATIC,
    _analysis_slot,
    load_measurement,
)

TIME_KINDS = ("rr", "hr")
SPECTRUM_MAX_HZ = 0.4  # end of the HF band
DEFAULT_PHASE = "supine"


class RawDataMissingError(Exception):
    """The measurement has no stored RR intervals: no chart (IMP-48)."""


class PhaseNotAvailableError(ValueError):
    """A phase is only asked for the spectrum or cloud of a test (IMP-47)."""


@dataclass(frozen=True)
class AnalysedRR:
    """RR intervals as the analysis sees them.

    Attributes:
        rr: Artefacts corrected, impossible values removed.
        corrected_sec: Times (s from the start) of the corrected beats.
        phases: Lying, transition and standing phases of a test, else ``None``.

    """

    rr: RRSeries
    corrected_sec: list[float]
    phases: OrthostaticPhases | None


@dataclass(frozen=True)
class MeasurementSeries:
    """What a chart needs; only the part of ``kind`` is computed."""

    kind: str
    phase: str | None
    method: str
    analysed: AnalysedRR
    spectrum: PowerSpectrum | None = None
    poincare: PoincarePoints | None = None


def analyse_rr(raw: RRSeries, protocol: str, method: str) -> AnalysedRR:
    """Clean the stored intervals as cardiolab's analysis does.

    Raises:
        RecordingRefusedError: ``phases_not_detected``, for a test whose
            phases the current version of cardiolab no longer finds.

    """
    # Corrections keep the total duration: the flagged times stay valid
    raw_times = np.cumsum(raw.intervals) / 1000.0
    cleaned, report = raw.correct_artifacts()
    flagged = sorted({i for idx in report.indices.values() for i in idx})
    cleaned = cleaned.remove_outliers()
    phases = None
    if protocol == ORTHOSTATIC:
        try:
            phases = detect_phases(cleaned, method=method)
        except ValueError as exc:
            raise RecordingRefusedError("phases_not_detected") from exc
    return AnalysedRR(cleaned, [float(raw_times[i]) for i in flagged], phases)


def measurement_series(
    repo: HRVRepository,
    user_id: str,
    protocol: str,
    day: date,
    kind: str,
    phase: str | None = None,
) -> MeasurementSeries | None:
    """Compute one chart series of a measurement; ``None`` if there is none.

    ``phase`` (``supine`` by default, or ``standing``) chooses the part of an
    orthostatic test the spectrum and the Poincaré cloud are drawn from.

    Raises:
        PhaseNotAvailableError: ``phase`` given for a resting measurement, or
            for a series over time.
        RawDataMissingError: The measurement has no stored RR intervals.
        RecordingRefusedError: ``phases_not_detected`` (see :func:`analyse_rr`).

    """
    if phase is not None and (protocol != ORTHOSTATIC or kind in TIME_KINDS):
        raise PhaseNotAvailableError(phase)
    stored = load_measurement(repo, user_id, protocol, day)
    if stored is None:
        return None
    raw = repo.load_raw_session(user_id, day.isoformat(), protocol)
    if raw is None or len(raw.intervals) == 0:
        raise RawDataMissingError
    main = stored.supine if protocol == ORTHOSTATIC else stored
    method = main.method or "lomb"
    if protocol == ORTHOSTATIC and kind not in TIME_KINDS:
        phase = phase or DEFAULT_PHASE
    with _analysis_slot:
        analysed = analyse_rr(raw, protocol, method)
        if kind in TIME_KINDS:
            return MeasurementSeries(kind, None, method, analysed)
        part = getattr(analysed.phases, phase).rr if phase else analysed.rr
        if kind == "spectrum":
            return MeasurementSeries(
                kind, phase, method, analysed, spectrum=power_spectrum(part, method)
            )
        return MeasurementSeries(
            kind, phase, method, analysed, poincare=poincare_points(part)
        )
