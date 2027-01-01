"""Request and response models of the workouts."""

from datetime import date as Date  # noqa: N812 — a field is named "date"
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from app.schemas.fitness import ReadinessZone
from app.schemas.profile import LoadMethod
from app.schemas.text import check_plain
from app.schemas.training_load import FormZone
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


class LoadExplanation(BaseModel):
    """Where a load comes from; values are not rounded."""

    method: LoadMethod
    load: float | None = Field(description="Load given by `inputs`")
    matches_load: bool = Field(
        description="`false`: the recorded load was computed with other values"
    )
    inputs: dict[MissingData, float] = Field(description="Values used, by code")
    missing: list[MissingData] = Field(description="Values still needed")
    load_factor: float | None = Field(
        description="`hrv`: weight of a minute, 1 - readiness / 100"
    )
    hr_reserve_share: float | None = Field(
        description="`banister`: share of the heart rate reserve, 0 to 1"
    )
    sex_coefficient: float | None = Field(description="`banister`: exponent")
    sex_assumed: bool | None = Field(
        description="`banister`: no sex in the profile, the male coefficient is used"
    )


class TrainingState(BaseModel):
    """State of the day of a workout."""

    atl: float = Field(description="Fatigue")
    ctl: float = Field(description="Fitness")
    tsb: float = Field(description="Freshness: `ctl` - `atl`")
    form_pct: float | None = Field(
        description="Freshness in % of `ctl`; `null` during the first 42 days"
    )
    zone: FormZone | None = Field(description="Zone of `form_pct`")


class WorkoutEffect(BaseModel):
    """The same day without and with the workout; its other workouts count."""

    before: TrainingState
    after: TrainingState


class WorkoutReadiness(BaseModel):
    """Morning score of a day."""

    date: Date
    score: float | None = Field(description="0 to 100, not rounded")
    zone: ReadinessZone | None
    personal: bool = Field(
        description="Enough measurements before; otherwise 50 by default"
    )


class ReadinessAround(BaseModel):
    """Morning scores around a workout; ``null`` without a measurement."""

    day: WorkoutReadiness | None
    next_day: WorkoutReadiness | None = Field(
        description="The very next day, not the next measurement"
    )


class WorkoutDetailResponse(WorkoutResponse):
    """A workout, where its load comes from and what it changes."""

    load_explanation: LoadExplanation | None = Field(
        description="`null` without a profile, or if an old value is impossible"
    )
    effect: WorkoutEffect | None = Field(description="`null` while pending")
    readiness: ReadinessAround | None = Field(
        description="`null` if the feature `readiness` is off"
    )


class WorkoutList(BaseModel):
    """One page of workouts, the most recent first."""

    items: list[WorkoutResponse]
    total: int
    limit: int
    offset: int
