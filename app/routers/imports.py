"""File import endpoints (``/v1/imports``).

The site imports in two calls, with the file sent each time: the preview,
which records nothing, then the import. The rules are in
``app/services/imports.py``; this router maps their errors to HTTP.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status

from app.dependencies import require_feature
from app.schemas.imports import ImportPreviewResponse, RecordingQuality
from app.services.accounts import Account
from app.services.imports import RecordingRefusedError, preview_recording
from app.uploads import LimitedUploadRoute, check_file_size

router = APIRouter(prefix="/imports", tags=["imports"], route_class=LimitedUploadRoute)


# Not async: reading and analysing a file would block the other requests
@router.post("/preview")
def preview_import(
    file: UploadFile,
    _account: Annotated[Account, Depends(require_feature("import.polar"))],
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
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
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
