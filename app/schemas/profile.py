"""Sports profile request and response schemas."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, Field, model_validator

PrimaryProtocol = Literal["resting", "orthostatic"]
LoadMethod = Literal["hrv", "banister", "rpe"]
HrMaxSource = Literal["provided", "tanaka", "field_test", "observed"]

_MIN_AGE, _MAX_AGE = 18, 100


def _plausible_birth_year(value: int) -> int:
    """Check the age reached this year; the service is for adults (``age_18``)."""
    year = date.today().year
    if not year - _MAX_AGE <= value <= year - _MIN_AGE:
        raise ValueError(f"must be between {year - _MAX_AGE} and {year - _MIN_AGE}")
    return value


class ProfileRequest(BaseModel):
    """Body of ``PUT /v1/me/profile``: the whole profile.

    Every field is required, so that a forgotten one never erases a stored
    value; physical data may be ``null`` (not given).
    """

    primary_protocol: PrimaryProtocol
    load_method: LoadMethod
    sex: Literal["male", "female"] | None
    birth_year: Annotated[int, AfterValidator(_plausible_birth_year)] | None
    height_cm: Annotated[float, Field(ge=100, le=250)] | None
    weight_kg: Annotated[float, Field(ge=25, le=300)] | None
    hr_max: Annotated[int, Field(ge=100, le=230)] | None
    hr_rest: Annotated[int, Field(ge=25, le=120)] | None

    @model_validator(mode="after")
    def _rest_below_max(self) -> Self:
        if (
            self.hr_max is not None
            and self.hr_rest is not None
            and self.hr_rest >= self.hr_max
        ):
            raise ValueError("hr_rest must be lower than hr_max")
        return self


class UserProfileResponse(BaseModel):
    """Sports profile, from cardiolab's ``user_profiles`` table.

    ``hr_max`` is the stored value. ``hr_max_used`` is the one to display and
    compute with: ``hr_max``, or an estimate from the age when it is ``null``.
    ``hr_max_source`` tells where ``hr_max_used`` comes from: ``tanaka`` for
    the estimate, ``null`` if unknown.
    """

    primary_protocol: str
    load_method: str
    sex: str | None
    birth_year: int | None
    height_cm: float | None
    weight_kg: float | None
    hr_max: int | None
    hr_rest: int | None
    hr_max_used: int | None
    hr_max_source: HrMaxSource | None
