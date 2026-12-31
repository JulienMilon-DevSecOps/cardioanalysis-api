"""CSV export of the measurements, made to be opened in a spreadsheet.

One file per protocol: their columns differ. The values are those of the
detail (``measurement_views``), read from the same place. The format is the one
a French Excel opens on a double click: ``;`` between the cells, a decimal
comma, UTF-8 with a byte order mark.
"""

import csv
import io
from collections.abc import Iterable, Iterator
from datetime import date as Date  # noqa: N812 — same name as in the schemas

from app.routers.measurement_views import measurement_detail
from app.schemas.measurements import (
    HrvMetrics,
    MeasurementDetail,
    MeasurementProtocol,
    OrthostaticDetail,
)
from app.services.measurements import Measurement

Cell = str | float | Date | None

_DECIMALS = 4

# Column of each metric: the name of the API, and its unit
METRIC_COLUMNS = {
    "rmssd": "rmssd_ms",
    "ln_rmssd": "ln_rmssd",
    "sdnn": "sdnn_ms",
    "pnn50": "pnn50_pct",
    "mean_hr": "mean_hr_bpm",
    "vlf": "vlf_ms2",
    "lf": "lf_ms2",
    "hf": "hf_ms2",
    "lf_hf": "lf_hf",
    "hf_pct": "hf_share",  # 0–1: "pct" would mislead in a table
    "lf_nu": "lf_nu",
    "hf_nu": "hf_nu",
    "hf_hr": "hf_hr_ms2_per_bpm",
    "sd1": "sd1_ms",
    "sd2": "sd2_ms",
    "sd_ratio": "sd_ratio",
    "dfa_alpha1": "dfa_alpha1",
    "apen": "apen",
    "sampen": "sampen",
}

_COMMON = [
    "date",
    "score",
    "quality",
    "artifact_pct",
    "duration_sec",
    "spectral_method",
]

COLUMNS: dict[str, list[str]] = {
    "resting": [*_COMMON, *METRIC_COLUMNS.values()],
    "orthostatic": [
        *_COMMON,
        "standing_score",
        "hr_rise_bpm",
        "transition_duration_sec",
        "transition_peak_hr_bpm",
        "delta_rmssd_ms",
        "hf_response_pct",
        "hf_hr_pct_change",
        "lf_hr_pct_change",
        "lf_hf_ratio_change",
        *(
            f"{phase}_{column}"
            for phase in ("supine", "standing")
            for column in ("duration_sec", *METRIC_COLUMNS.values())
        ),
    ],
}


def cell(value: Cell) -> str:
    """Write a value; a text can never start a formula (OWASP, CSV injection)."""
    if value is None:
        return ""
    if isinstance(value, Date):
        return value.isoformat()
    if isinstance(value, str):
        return (
            f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value
        )
    text = f"{value:.{_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text.replace(".", ",")


def _metrics(metrics: HrvMetrics) -> Iterator[Cell]:
    return (getattr(metrics, name) for name in METRIC_COLUMNS)


def _row(detail: MeasurementDetail) -> list[Cell]:
    """Return the values of a measurement, in the order of ``COLUMNS``."""
    quality = detail.quality
    row: list[Cell] = [
        detail.date,
        detail.score,
        quality and quality.grade,
        quality and quality.artifact_pct,
        detail.duration_sec,
        detail.spectral_method,
    ]
    if not isinstance(detail, OrthostaticDetail):
        return [*row, *_metrics(detail.metrics)]
    changes = detail.changes
    row += [
        detail.standing_score,
        detail.hr_rise.bpm,
        detail.transition.duration_sec,
        detail.transition.peak_hr,
        changes.delta_rmssd,
        changes.hf_response_pct,
        changes.hf_hr_pct_change,
        changes.lf_hr_pct_change,
        changes.lf_hf_ratio_change,
    ]
    for phase in (detail.supine, detail.standing):
        row += [phase.duration_sec, *_metrics(phase.metrics)]
    return row


def measurements_csv(
    protocol: MeasurementProtocol, measurements: Iterable[Measurement]
) -> bytes:
    """Return the file: the titles, then one line per measurement."""
    text = io.StringIO(newline="")
    writer = csv.writer(text, delimiter=";")
    writer.writerow(COLUMNS[protocol])
    for stored in measurements:
        day = Date.fromisoformat(str(stored.date)[:10])
        row = _row(measurement_detail(protocol, day, stored))
        writer.writerow([cell(value) for value in row])
    return text.getvalue().encode("utf-8-sig")
