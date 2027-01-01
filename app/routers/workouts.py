"""Workouts (``/v1/workouts``): entry, list, detail, change and deletion.

Feature ``training.sessions``. The user comes from the token only; the rules
are in ``app/services/workouts.py``, this router maps their errors to HTTP.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date as Date  # noqa: N812 — a query field is named "date"
from typing import Annotated
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.encoders import jsonable_encoder

from app.dependencies import get_db, require_agreements, require_feature
from app.schemas.workouts import (
    LoadPreviewRequest,
    Sport,
    WorkoutCreateRequest,
    WorkoutList,
    WorkoutLoad,
    WorkoutResponse,
    WorkoutUpdateRequest,
)
from app.services.accounts import Account
from app.services.db import get_repository, user_lock
from app.services.measurements import is_future
from app.services.workouts import (
    Load,
    ProfileRequiredError,
    Workout,
    WorkoutExistsError,
    create_workout,
    delete_workout,
    describe_workouts,
    list_workouts,
    load_workout,
    preview_load,
    update_workout,
)

router = APIRouter(prefix="/workouts", tags=["workouts"])

_sessions = require_feature("training.sessions")
_Athlete = Annotated[Account, Depends(_sessions)]
# A workout is health data: writing one needs the required agreements
_writes = [Depends(_sessions), Depends(require_agreements)]

_NOT_FOUND = HTTPException(
    status_code=status.HTTP_404_NOT_FOUND,
    detail={"code": "workout_not_found", "message": "No such workout"},
)


@contextmanager
def _http_errors() -> Iterator[None]:
    """Map the errors shared by the routes."""
    try:
        yield
    except ProfileRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "profile_required",
                "message": "The load method must be chosen first, in the profile",
            },
        ) from exc
    except psycopg2.OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc


def _check_day(day: Date | None) -> None:
    if day is not None and is_future(day):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "future_date", "message": "The date is in the future"},
        )


def _columns(fields: dict) -> dict:
    """Name the fields of a request like the columns of cardiolab."""
    return {("sport_type" if k == "sport" else k): v for k, v in fields.items()}


def _load(load: Load) -> dict:
    return {"load": load.load, "load_method": load.method, "missing": load.missing}


def _response(workout: Workout) -> WorkoutResponse:
    row = workout.row
    return WorkoutResponse(
        id=row["activity_id"],
        date=str(row["date"])[:10],
        sport=row["sport_type"],
        **{
            name: row[name]
            for name in (
                "duration_min",
                "hr_mean",
                "rpe",
                "notes",
                "source",
                "start_time",
                "created_at",
            )
        },
        **_load(workout.load),
    )


@router.post("/load-preview")
def preview_workout_load(body: LoadPreviewRequest, account: _Athlete) -> WorkoutLoad:
    """Compute the load a workout would have. Nothing is recorded.

    Refusals: 409 ``profile_required``; 422 ``future_date``.
    """
    _check_day(body.date)
    with _http_errors(), get_repository() as repo:
        return WorkoutLoad(
            **_load(preview_load(repo, account.user_id, body.model_dump()))
        )


@router.post("", status_code=status.HTTP_201_CREATED, dependencies=_writes)
def create_my_workout(
    body: WorkoutCreateRequest,
    response: Response,
    account: _Athlete,
    conn: Annotated[object, Depends(get_db)],
    *,
    allow_duplicate: bool = False,
) -> WorkoutResponse:
    """Record a workout: 201, with its address and its load.

    Without the data the load method needs, the load is ``null`` and
    ``missing`` says what to add. With the ``hrv`` method, importing the
    measurement of the day is enough: the load is then computed.

    Same date, sport and duration as a recorded workout: 409
    ``workout_exists`` with it (``workout``), nothing is written. Send the
    request again with ``allow_duplicate=true`` once the user has confirmed.

    Refusals: 403 ``consent_required``; 409 ``profile_required``; 422
    ``future_date``.
    """
    _check_day(body.date)
    try:
        with (
            _http_errors(),
            user_lock(conn, account.user_id),
            get_repository() as repo,
        ):
            created = create_workout(
                repo,
                account.user_id,
                _columns(body.model_dump()),
                allow_duplicate=allow_duplicate,
            )
    except WorkoutExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "workout_exists",
                "message": str(exc),
                "workout": jsonable_encoder(_response(exc.existing)),
            },
        ) from exc
    found = _response(created)
    response.headers["Location"] = f"/v1/workouts/{found.id}"
    return found


@router.get("")
def list_my_workouts(
    account: _Athlete,
    sport: Annotated[Sport | None, Query()] = None,
    first: Annotated[Date | None, Query(alias="from")] = None,
    last: Annotated[Date | None, Query(alias="to")] = None,
    pending: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WorkoutList:
    """List the user's workouts, the most recent first.

    ``sport``, ``from`` and ``to`` (included) filter them; ``pending=true``
    keeps those without a load, ``false`` the others. ``total`` counts all
    those found, ``items`` holds the requested page.

    Refusals: 422 ``invalid_period`` when ``from`` is after ``to``.
    """
    if first and last and first > last:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_period", "message": "from is after to"},
        )
    with _http_errors(), get_repository() as repo:
        found = list_workouts(
            repo, account.user_id, sport=sport, first=first, last=last, pending=pending
        )
        page = describe_workouts(repo, account.user_id, found[offset : offset + limit])
    return WorkoutList(
        items=[_response(workout) for workout in page],
        total=len(found),
        limit=limit,
        offset=offset,
    )


@router.get("/{workout_id}")
def get_my_workout(workout_id: UUID, account: _Athlete) -> WorkoutResponse:
    """Return a workout.

    Refusals: 404 ``workout_not_found``, also for another user's.
    """
    with _http_errors(), get_repository() as repo:
        found = load_workout(repo, account.user_id, str(workout_id))
    if found is None:
        raise _NOT_FOUND
    return _response(found)


@router.patch("/{workout_id}", dependencies=_writes)
def update_my_workout(
    workout_id: UUID,
    body: WorkoutUpdateRequest,
    account: _Athlete,
    conn: Annotated[object, Depends(get_db)],
) -> WorkoutResponse:
    """Change the fields sent, and compute the load again.

    ``null`` clears ``hr_mean``, ``rpe`` or ``notes``.

    Refusals: 403 ``consent_required``; 404 ``workout_not_found``, also for
    another user's; 409 ``profile_required``; 422 ``future_date``.
    """
    _check_day(body.date)
    changes = _columns(body.model_dump(exclude_unset=True))
    with _http_errors(), user_lock(conn, account.user_id), get_repository() as repo:
        updated = update_workout(repo, account.user_id, str(workout_id), changes)
    if updated is None:
        raise _NOT_FOUND
    return _response(updated)


@router.delete("/{workout_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_workout(
    workout_id: UUID,
    account: _Athlete,
    conn: Annotated[object, Depends(get_db)],
) -> Response:
    """Delete a workout: 204. It cannot be undone.

    Refusals: 404 ``workout_not_found``, also for another user's or when
    already deleted.
    """
    with _http_errors(), user_lock(conn, account.user_id), get_repository() as repo:
        deleted = delete_workout(repo, account.user_id, str(workout_id))
    if not deleted:
        raise _NOT_FOUND
    return Response(status_code=status.HTTP_204_NO_CONTENT)
