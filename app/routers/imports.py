"""File import endpoints (``/v1/imports``).

The site imports in two calls, with the file sent each time: the preview,
which records nothing, then the import. The rules are in
``app/services/imports.py`` (files) and ``app/services/measurements.py``
(measurements); this router maps their errors to HTTP.
"""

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

from app.dependencies import (
    check_feature,
    get_db,
    get_features,
    require_agreements,
    require_status,
)
from app.routers.measurement_views import quality, summary
from app.schemas.imports import ImportPreviewResponse
from app.schemas.measurements import MeasurementProtocol, MeasurementSummary
from app.services.accounts import Account, AccountStatus
from app.services.db import get_repository, user_lock
from app.services.features import FeatureRepository
from app.services.imports import (
    FileTooLargeError,
    ImportBusyError,
    RecordingRefusedError,
    import_feature,
    preview_recording,
    read_recording,
)
from app.services.measurements import (
    MeasurementExistsError,
    analyse_recording,
    is_future,
    record_measurement,
)
from app.uploads import LimitedUploadRoute, check_file_size, file_too_large

router = APIRouter(prefix="/imports", tags=["imports"], route_class=LimitedUploadRoute)


def require_import_feature(
    file: UploadFile,
    account: Annotated[Account, Depends(require_status(AccountStatus.APPROVED))],
    features: Annotated[FeatureRepository, Depends(get_features)],
) -> Account:
    """Let through the accounts for which the feature of this file is open.

    ``import.polar`` for text and CSV files, ``import.garmin_fit`` for FIT
    files: the format is told from the first bytes, before anything is read.

    Raises:
        HTTPException: 403 ``account_<status>`` or ``feature_disabled``.

    """
    head = file.file.read(12)
    file.file.seek(0)
    check_feature(features, account, import_feature(head))
    return account


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": code, "message": message},
    )


def _too_large(exc: FileTooLargeError) -> HTTPException:
    return file_too_large(exc.max_size_mb)


def _busy(exc: ImportBusyError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"code": "import_busy", "message": str(exc)},
        headers={"Retry-After": str(exc.retry_after)},
    )


# Not async: reading and analysing a file would block the other requests
@router.post("/preview")
def preview_import(
    file: UploadFile,
    _account: Annotated[Account, Depends(require_import_feature)],
) -> ImportPreviewResponse:
    """Say what a recording file holds, without recording anything.

    Text (one RR interval per line) and CSV files with an RR column, as
    exported by Polar, Elite HRV or Garmin, and FIT activities (1 MB at most).
    The format is recognised from the content. The file is erased as soon as
    it is read. A FIT workout is described (``suggested_type`` ``workout``),
    even without RR intervals; the import refuses it.

    Refusals: 403 ``feature_disabled`` (``import.polar``, or
    ``import.garmin_fit`` for a FIT file); 413 ``file_too_large``; 422
    ``unsupported_format``, ``unreadable_file``, ``no_rr_intervals``,
    ``recording_too_long`` (over 10,000 beats) or ``unusable_signal``; 503 ``import_busy`` (another
    FIT file is being read: ``Retry-After``).
    """
    check_file_size(file)
    try:
        preview = preview_recording(file.file)
    except RecordingRefusedError as exc:
        raise _refused(exc.code, str(exc)) from exc
    except FileTooLargeError as exc:
        raise _too_large(exc) from exc
    except ImportBusyError as exc:
        raise _busy(exc) from exc
    return ImportPreviewResponse(
        format=preview.format,
        suggested_type=preview.suggested_type,
        reason=preview.reason,
        date=preview.date,
        n_beats=preview.n_beats,
        duration_sec=preview.duration_sec,
        quality=quality(preview.quality),
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_import_feature)],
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
    ``future_date``, ``workout_not_supported``, ``recording_too_short``,
    ``phases_not_detected``, ``unusable_signal`` and those of the preview.
    """
    check_file_size(file)
    if is_future(day):
        raise _refused("future_date", "The date is in the future")
    try:
        _, recording = read_recording(file.file)
        analysis = analyse_recording(protocol, recording)
    except RecordingRefusedError as exc:
        raise _refused(exc.code, str(exc)) from exc
    except FileTooLargeError as exc:
        raise _too_large(exc) from exc
    except ImportBusyError as exc:
        raise _busy(exc) from exc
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
                "measurement": jsonable_encoder(summary(protocol, day, exc.existing)),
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
    return summary(protocol, day, stored)
