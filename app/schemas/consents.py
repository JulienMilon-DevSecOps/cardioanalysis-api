"""Consent endpoints request and response schemas."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

ConsentTypeValue = Literal["age_18", "terms", "health_data", "contact", "newsletter"]

Version = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)
]


class ConsentStateResponse(BaseModel):
    """Current state of one consent type.

    ``granted`` is ``null`` if the user never answered. ``up_to_date`` is false
    when the answer is about an older version of the document (or missing).
    """

    type: ConsentTypeValue
    required: bool
    granted: bool | None
    version: str | None
    recorded_at: datetime | None
    current_version: str
    up_to_date: bool


class ConsentHistoryItem(BaseModel):
    """One recorded change, as stored (never modified afterwards)."""

    type: ConsentTypeValue
    granted: bool
    version: str
    source: Literal["signup", "profile", "reconsent"]
    recorded_at: datetime


class ConsentsResponse(BaseModel):
    """Response of ``GET`` and ``POST /v1/me/consents``.

    ``current`` lists every consent type; ``history`` is newest first.
    """

    current: list[ConsentStateResponse]
    history: list[ConsentHistoryItem]


class ConsentRequest(BaseModel):
    """Body of ``POST /v1/me/consents``: agree to or withdraw one document.

    ``version`` is the version of the text shown to the user: it must be the
    version in force.
    """

    type: ConsentTypeValue
    granted: bool
    version: Version
