"""Answers and errors shared by the workout routes and the import of a workout."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date as Date  # noqa: N812 — a field is named "date"
from datetime import timedelta

import psycopg2
from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder

from app.routers.measurement_views import finite
from app.schemas.workouts import (
    LoadExplanation,
    ReadinessAround,
    WorkoutDetailResponse,
    WorkoutEffect,
    WorkoutReadiness,
    WorkoutResponse,
)
from app.services.fitness import DayReadiness
from app.services.measurements import is_future
from app.services.workouts import (
    Load,
    ProfileRequiredError,
    Workout,
    WorkoutDetail,
    WorkoutExistsError,
    WorkoutImportedError,
)


@contextmanager
def workout_errors() -> Iterator[None]:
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


def check_day(day: Date | None) -> None:
    """Refuse a day to come: 422 ``future_date``."""
    if day is not None and is_future(day):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "future_date", "message": "The date is in the future"},
        )


def load_fields(load: Load) -> dict:
    """Fields of :class:`WorkoutLoad`."""
    return {"load": load.load, "load_method": load.method, "missing": load.missing}


def workout_response(workout: Workout) -> WorkoutResponse:
    """Build the answer for a recorded workout."""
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
        **load_fields(workout.load),
    )


def _readiness(found: DayReadiness) -> WorkoutReadiness:
    return WorkoutReadiness(
        date=found.day,
        score=finite(found.score),
        zone=found.zone,
        personal=found.personal,
    )


def workout_detail(
    found: WorkoutDetail, scores: list[DayReadiness] | None
) -> WorkoutDetailResponse:
    """Build the detail; ``scores``: day and next day, ``None`` if not to show."""
    answer = workout_response(found.workout)
    explanation, effect, around = None, None, None
    if found.explanation:
        explanation = LoadExplanation(
            **found.explanation.to_dict(), matches_load=found.matches_load
        )
    if found.effect:
        states = found.effect.to_dict()
        effect = WorkoutEffect(before=states["before"], after=states["after"])
    if scores is not None:
        by_day = {item.day: _readiness(item) for item in scores}
        around = ReadinessAround(
            day=by_day.get(answer.date),
            next_day=by_day.get(answer.date + timedelta(days=1)),
        )
    return WorkoutDetailResponse(
        **answer.model_dump(),
        load_explanation=explanation,
        effect=effect,
        readiness=around,
    )


def workout_conflict(
    code: str, exc: WorkoutExistsError | WorkoutImportedError
) -> HTTPException:
    """Build the 409 that shows the recorded workout (``workout``)."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": code,
            "message": str(exc),
            "workout": jsonable_encoder(workout_response(exc.existing)),
        },
    )
