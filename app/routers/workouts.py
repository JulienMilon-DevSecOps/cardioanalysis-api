"""Workouts (``/v1/workouts``): entry, list, detail, change and deletion.

Feature ``training.sessions``. The user comes from the token only; the rules
are in ``app/services/workouts.py``, this router maps their errors to HTTP.
"""

from datetime import date as Date  # noqa: N812 — a query field is named "date"
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.dependencies import (
    get_db,
    get_features,
    has_feature,
    require_agreements,
    require_feature,
)
from app.routers.workout_views import (
    check_day,
    load_fields,
    workout_conflict,
    workout_detail,
    workout_errors,
    workout_response,
)
from app.schemas.workouts import (
    LoadPreviewRequest,
    Sport,
    WorkoutCreateRequest,
    WorkoutDetailResponse,
    WorkoutList,
    WorkoutLoad,
    WorkoutResponse,
    WorkoutUpdateRequest,
)
from app.services.accounts import Account
from app.services.db import get_repository, user_lock
from app.services.features import FeatureRepository
from app.services.fitness import readiness_history
from app.services.workouts import (
    WorkoutExistsError,
    create_workout,
    delete_workout,
    describe_workouts,
    detail_workout,
    list_workouts,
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


def _columns(fields: dict) -> dict:
    """Name the fields of a request like the columns of cardiolab."""
    return {("sport_type" if k == "sport" else k): v for k, v in fields.items()}


@router.post("/load-preview")
def preview_workout_load(body: LoadPreviewRequest, account: _Athlete) -> WorkoutLoad:
    """Compute the load a workout would have. Nothing is recorded.

    Refusals: 409 ``profile_required``; 422 ``future_date``.
    """
    check_day(body.date)
    with workout_errors(), get_repository() as repo:
        return WorkoutLoad(
            **load_fields(preview_load(repo, account.user_id, body.model_dump()))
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
    check_day(body.date)
    try:
        with (
            workout_errors(),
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
        raise workout_conflict("workout_exists", exc) from exc
    found = workout_response(created)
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
    with workout_errors(), get_repository() as repo:
        found = list_workouts(
            repo, account.user_id, sport=sport, first=first, last=last, pending=pending
        )
        page = describe_workouts(repo, account.user_id, found[offset : offset + limit])
    return WorkoutList(
        items=[workout_response(workout) for workout in page],
        total=len(found),
        limit=limit,
        offset=offset,
    )


@router.get("/{workout_id}")
def get_my_workout(
    workout_id: UUID,
    account: _Athlete,
    features: Annotated[FeatureRepository, Depends(get_features)],
) -> WorkoutDetailResponse:
    """Return a workout, where its load comes from and what it changes.

    ``effect`` compares its day without and with it. ``readiness`` holds the
    scores of that morning and of the next one, with the feature
    ``readiness`` only.

    Refusals: 404 ``workout_not_found``, also for another user's.
    """
    scores = has_feature(features, account, "readiness")
    around = None
    with workout_errors(), get_repository() as repo:
        found = detail_workout(repo, account.user_id, str(workout_id))
        if found is None:
            raise _NOT_FOUND
        if scores:
            day = Date.fromisoformat(str(found.workout.row["date"])[:10])
            _, around = readiness_history(
                repo,
                account.user_id,
                day,
                day + timedelta(days=1),
                components=False,
            )
    return workout_detail(found, around)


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
    check_day(body.date)
    changes = _columns(body.model_dump(exclude_unset=True))
    with workout_errors(), user_lock(conn, account.user_id), get_repository() as repo:
        updated = update_workout(repo, account.user_id, str(workout_id), changes)
    if updated is None:
        raise _NOT_FOUND
    return workout_response(updated)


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
    with workout_errors(), user_lock(conn, account.user_id), get_repository() as repo:
        deleted = delete_workout(repo, account.user_id, str(workout_id))
    if not deleted:
        raise _NOT_FOUND
    return Response(status_code=status.HTTP_204_NO_CONTENT)
