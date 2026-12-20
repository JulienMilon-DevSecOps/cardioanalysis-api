"""File import endpoints (``/v1/imports``).

The site imports in two calls, with the file sent each time: the preview,
which records nothing, then the import. The rules are in
``app/services/imports.py`` (files) and ``app/services/measurements.py``
(measurements); this router maps their errors to HTTP.
"""

import math
from datetime import date as Date  # noqa: N812 — a form field is named "date"
from typing import Annotated

import psycopg2
from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from fastapi.encoders import jsonable_encoder

from app.dependencies import get_db, require_agreements, require_feature
from app.schemas.imports import ImportPreviewResponse, RecordingQuality
from app.schemas.measurements import (
    HeartRateRise,
    MeasurementProtocol,
    MeasurementSummary,
    OrthostaticSummary,
    PhaseSummary,
    RestingSummary,
    TransitionSummary,
)
from app.services.accounts import Account
from app.services.db import get_repository, user_lock
from app.services.imports import (
    RecordingRefusedError,
    preview_recording,
    read_recording,
)
from app.services.measurements import (
    HR_RISE_HIGH,
    HR_RISE_LOW,
    MeasurementExistsError,
    analyse_recording,
    hr_rise_level,
    is_future,
    record_measurement,
)
from app.uploads import LimitedUploadRoute, check_file_size

router = APIRouter(prefix="/imports", tags=["imports"], route_class=LimitedUploadRoute)

_FEATURE = "import.polar"


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": code, "message": message},
    )


def _finite(value: float | None) -> float | None:
    """Return ``None`` for a value that could not be computed (NaN)."""
    return value if value is not None and math.isfinite(value) else None


def _quality(quality) -> RecordingQuality | None:
    return quality and RecordingQuality(
        grade=quality.grade, artifact_pct=quality.artifact_pct
    )


def _phase(features) -> PhaseSummary:
    return PhaseSummary(
        duration_sec=_finite(features.duration),
        mean_hr=_finite(features.mean_hr),
        rmssd=_finite(features.rmssd),
        quality=_quality(features.quality),
    )


def _summary(protocol: MeasurementProtocol, day: Date, stored) -> MeasurementSummary:
    if protocol == "orthostatic":
        return _orthostatic_summary(day, stored)
    return RestingSummary(
        protocol=protocol,
        date=day,
        score=_finite(stored.score),
        rmssd=_finite(stored.rmssd),
        mean_hr=_finite(stored.mean_hr),
        duration_sec=_finite(stored.duration),
        quality=_quality(stored.quality),
    )


def _orthostatic_summary(day: Date, test) -> OrthostaticSummary:
    supine, standing = _phase(test.supine), _phase(test.standing)
    transition = TransitionSummary(
        duration_sec=_finite(test.transition_duration_sec),
        peak_hr=_finite(test.transition_peak_hr),
    )
    durations = [p.duration_sec for p in (supine, transition, standing)]
    rise = _finite(test.hr_response)
    return OrthostaticSummary(
        protocol="orthostatic",
        date=day,
        score=_finite(test.readiness_score),
        standing_score=_finite(test.score),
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
        quality=_quality(test.quality),
    )


# Not async: reading and analysing a file would block the other requests
@router.post("/preview")
def preview_import(
    file: UploadFile,
    _account: Annotated[Account, Depends(require_feature(_FEATURE))],
) -> ImportPreviewResponse:
    """Say what a recording file holds, without recording anything.

    Text (one RR interval per line) and CSV files with an RR column, as
    exported by Polar or Elite HRV. The format is recognised from the content.
    The file is erased as soon as it is read.

    Refusals: 413 ``file_too_large``; 422 ``unsupported_format``,
    ``unreadable_file``, ``no_rr_intervals`` or ``recording_too_long``.
    """
    check_file_size(file)
    try:
        preview = preview_recording(file.file)
    except RecordingRefusedError as exc:
        raise _refused(exc.code, str(exc)) from exc
    return ImportPreviewResponse(
        format=preview.format,
        suggested_type=preview.suggested_type,
        reason=preview.reason,
        date=preview.date,
        n_beats=preview.n_beats,
        duration_sec=preview.duration_sec,
        quality=_quality(preview.quality),
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature(_FEATURE))],
    responses={200: {"model": MeasurementSummary, "description": "Replaced"}},
)
def import_measurement(
    file: UploadFile,
    protocol: Annotated[MeasurementProtocol, Form()],
    day: Annotated[Date, Form(alias="date", ge=Date(2000, 1, 1))],
    account: Annotated[Account, Depends(require_agreements)],
    conn: Annotated[object, Depends(get_db)],
    response: Response,
    replace: Annotated[bool, Form()] = False,
) -> MeasurementSummary:
    """Analyse and record a measurement: 201, with its address.

    ``protocol`` is ``resting`` or ``orthostatic``: about 5 minutes lying, then
    5 minutes standing, in a single recording. The answer depends on it.

    One measurement per day and protocol: if the day has one, the answer is 409
    ``measurement_exists`` with its summary (``measurement``) and nothing is
    written. Send the request again with ``replace=true``, once the user has
    confirmed, to replace it: 200.

    The scores of the following days are recomputed. The RR intervals are
    stored with the results; the file and its name are not.

    Refusals: 403 ``consent_required``; 413 ``file_too_large``; 422
    ``future_date``, ``recording_too_short``, ``phases_not_detected``,
    ``unusable_signal`` and those of the preview.
    """
    check_file_size(file)
    if is_future(day):
        raise _refused("future_date", "The date is in the future")
    try:
        _, recording = read_recording(file.file)
        analysis = analyse_recording(protocol, recording)
    except RecordingRefusedError as exc:
        raise _refused(exc.code, str(exc)) from exc
    try:
        with user_lock(conn, account.user_id), get_repository() as repo:
            stored, replaced = record_measurement(
                repo,
                account.user_id,
                protocol,
                day,
                recording,
                analysis,
                replace=replace,
            )
    except MeasurementExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "measurement_exists",
                "message": str(exc),
                "measurement": jsonable_encoder(_summary(protocol, day, exc.existing)),
            },
        ) from exc
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    if replaced:
        response.status_code = status.HTTP_200_OK
    response.headers["Location"] = f"/v1/measurements/{protocol}/{day}"
    return _summary(protocol, day, stored)
