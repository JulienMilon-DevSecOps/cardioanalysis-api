"""Request and response models of the workouts."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from app.schemas.profile import LoadMethod
from app.schemas.text import check_plain
from app.services.sports import SPORT_CODES

MissingData = Literal[
    "duration_min", "readiness", "hr_mean", "hr_max", "hr_rest", "rpe"
]


def _known_sport(value: str) -> str:
    if value not in SPORT_CODES:
        raise ValueError("must be a code of GET /v1/reference/sports")
    return value


def _check_notes(value: str) -> str | None:
    """Keep the line breaks, refuse the other hidden characters; blank → ``None``."""
    lines = value.replace("\r\n", "\n").split("\n")
    return "\n".join(check_plain(line) for line in lines).strip() or None


Sport = Annotated[str, AfterValidator(_known_sport)]
WorkoutDay = Annotated[Date, Field(ge=Date(2000, 1, 1))]
Duration = Annotated[float, Field(gt=0, le=1440, description="Minutes")]
MeanHR = Annotated[float, Field(ge=30, le=250, description="Mean heart rate, bpm")]
Effort = Annotated[int, Field(ge=0, le=10, description="Perceived effort, CR-10")]
Notes = Annotated[str, StringConstraints(max_length=1000), AfterValidator(_check_notes)]


class LoadPreviewRequest(BaseModel):
    """Body of ``POST /v1/workouts/load-preview``: what a load depends on."""

    date: WorkoutDay
    duration_min: Duration
    hr_mean: MeanHR | None = None
    rpe: Effort | None = None


class WorkoutCreateRequest(LoadPreviewRequest):
    """Body of ``POST /v1/workouts``. The load is computed, never received."""

    sport: Sport
    notes: Notes | None = None


class WorkoutUpdateRequest(BaseModel):
    """Body of ``PATCH /v1/workouts/{id}``: only the fields to change.

    ``null`` clears ``hr_mean``, ``rpe`` or ``notes``; the others cannot be
    ``null``.
    """

    date: WorkoutDay = Field(default=None)
    sport: Sport = Field(default=None)
    duration_min: Duration = Field(default=None)
    hr_mean: MeanHR | None = None
    rpe: Effort | None = None
    notes: Notes | None = None


class WorkoutLoad(BaseModel):
    """Load of a workout, by the method of the profile."""

    load: float | None = Field(description="Not rounded; `null` while pending")
    load_method: LoadMethod | None = Field(description="`null` without a profile")
    missing: list[MissingData] = Field(
        description="What the method still needs, when the load is pending"
    )


class WorkoutResponse(WorkoutLoad):
    """A recorded workout. Old ones may lack a sport, a duration or the times."""

    id: UUID
    date: Date
    sport: str | None
    duration_min: float | None
    hr_mean: float | None
    rpe: int | None
    notes: str | None
    source: Literal["manual", "file"] | None = Field(
        description="Entered by hand or imported; `null` if unknown"
    )
    start_time: datetime | None = Field(description="UTC; only known from a file")
    created_at: datetime | None = Field(description="UTC")


class WorkoutList(BaseModel):
    """One page of workouts, the most recent first."""

    items: list[WorkoutResponse]
    total: int
    limit: int
    offset: int
