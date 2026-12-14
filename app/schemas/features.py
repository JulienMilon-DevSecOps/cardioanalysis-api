"""Feature endpoints request and response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

FeatureStateValue = Literal["off", "admin", "beta", "all"]


class ActiveFeature(BaseModel):
    """A feature the user can use; ``beta``: show a beta badge."""

    key: str
    beta: bool


class MyFeaturesResponse(BaseModel):
    """Response of ``GET /v1/me/features``: the menu of the user, by key."""

    features: list[ActiveFeature]


class FeatureOverrideRecord(BaseModel):
    """Exception for one account."""

    user_id: str
    enabled: bool


class AdminFeatureRecord(BaseModel):
    """One feature, as administrators see it."""

    key: str
    label: str
    state: FeatureStateValue
    requires: str | None = None
    locked: bool
    updated_at: datetime
    overrides: list[FeatureOverrideRecord]


class AdminFeatureList(BaseModel):
    """Response of ``GET /v1/admin/features``."""

    items: list[AdminFeatureRecord]


class FeatureStateRequest(BaseModel):
    """Body of ``PUT /v1/admin/features/{key}``."""

    state: FeatureStateValue


class FeatureOverrideRequest(BaseModel):
    """Body of ``PUT /v1/admin/features/{key}/overrides/{user_id}``."""

    enabled: bool
