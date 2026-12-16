"""Beta survey endpoints request and response schemas.

The answers themselves are checked against the model of the survey version
in force (``app/services/beta_survey.py``), not here: the request only
carries them as an object.
"""

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, StringConstraints

Version = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)
]


class BetaSurveyRecord(BaseModel):
    """The user's answers, as stored.

    ``answers`` only holds the answered questions, with their codes.
    ``up_to_date`` is false when they answer an older survey version.
    """

    version: str
    answers: dict[str, Any]
    submitted_at: datetime
    updated_at: datetime | None
    up_to_date: bool


class BetaSurveyResponse(BaseModel):
    """Response of ``GET`` and ``PUT /v1/me/beta-survey``.

    ``current_version`` is the version to send with ``PUT``; ``response`` is
    ``null`` if the user never answered (or deleted their answers).
    """

    current_version: str
    response: BetaSurveyRecord | None


class BetaSurveyRequest(BaseModel):
    """Body of ``PUT /v1/me/beta-survey``: create or replace the answers.

    ``version`` is the survey version shown to the user: it must be the
    version in force. Every question is optional: ``{}`` is valid.
    """

    version: Version
    answers: dict[str, Any]
