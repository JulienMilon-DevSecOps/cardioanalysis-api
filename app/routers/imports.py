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

from app.dependencies import get_db, require_consent, require_feature
from app.schemas.imports import ImportPreviewResponse, RecordingQuality
from app.schemas.measurements import MeasurementProtocol, MeasurementSummary
from app.services.accounts import Account
from app.services.consents import ConsentType
from app.services.db import get_repository, user_lock
from app.services.imports import (
    RecordingRefusedError,
    preview_recording,
    read_recording,
)
from app.services.measurements import (
    MeasurementExistsError,
    analyse_resting,
    is_future,
    record_resting,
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


def _summary(protocol: MeasurementProtocol, day: Date, features) -> MeasurementSummary:
    quality = features.quality
    return MeasurementSummary(
        protocol=protocol,
        date=day,
        score=_finite(features.score),
        rmssd=_finite(features.rmssd),
        mean_hr=_finite(features.mean_hr),
        duration_sec=_finite(features.duration),
        quality=quality
        and RecordingQuality(grade=quality.grade, artifact_pct=quality.artifact_pct),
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
        quality=RecordingQuality(
            grade=preview.quality.grade, artifact_pct=preview.quality.artifact_pct
        ),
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
    account: Annotated[Account, Depends(require_consent(ConsentType.HEALTH_DATA))],
    conn: Annotated[object, Depends(get_db)],
    response: Response,
    replace: Annotated[bool, Form()] = False,
) -> MeasurementSummary:
    """Analyse and record a resting measurement: 201, with its address.

    One measurement per day: if the day has one, the answer is 409
    ``measurement_exists`` with its summary (``measurement``) and nothing is
    written. Send the request again with ``replace=true``, once the user has
    confirmed, to replace it: 200.

    The scores of the following days are recomputed. The RR intervals are
    stored with the results; the file and its name are not.

    Refusals: 403 ``consent_required``; 413 ``file_too_large``; 422
    ``future_date``, ``recording_too_short``, ``unusable_signal`` and those of
    the preview.
    """
    check_file_size(file)
    if is_future(day):
        raise _refused("future_date", "The date is in the future")
    try:
        _, recording = read_recording(file.file)
        features = analyse_resting(recording)
    except RecordingRefusedError as exc:
        raise _refused(exc.code, str(exc)) from exc
    try:
        with user_lock(conn, account.user_id), get_repository() as repo:
            stored, replaced = record_resting(
                repo, account.user_id, day, recording, features, replace=replace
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
