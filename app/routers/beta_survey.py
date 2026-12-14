"""Beta survey endpoints: the user's optional answers, pending and approved accounts.

* ``GET /v1/me/beta-survey`` — version in force and the user's answers.
* ``PUT /v1/me/beta-survey`` — create or replace the answers.
* ``DELETE /v1/me/beta-survey`` — delete them (safe to repeat).

Not gated by a feature: it is part of the sign-up. The rules are in
``app/services/beta_survey.py``; this router maps their errors to HTTP: 422
(answers not matching the version, standard validation format), 422
``survey_version_mismatch``, 503 ``survey_unavailable``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.dependencies import (
    forbidden,
    get_beta_surveys,
    get_settings,
    require_status,
)
from app.schemas.beta_survey import (
    BetaSurveyRecord,
    BetaSurveyRequest,
    BetaSurveyResponse,
)
from app.services.accounts import Account, AccountNotFoundError, AccountStatus
from app.services.beta_survey import (
    VERSION_SETTING,
    BetaSurveyRepository,
    SurveyResponse,
    SurveyUnavailableError,
    SurveyVersionMismatchError,
    check_answers,
    parse_version,
)
from app.services.settings import SettingsRepository

router = APIRouter(prefix="/me/beta-survey", tags=["beta survey"])

Respondent = Annotated[
    Account, Depends(require_status(AccountStatus.PENDING, AccountStatus.APPROVED))
]
Surveys = Annotated[BetaSurveyRepository, Depends(get_beta_surveys)]
Settings = Annotated[SettingsRepository, Depends(get_settings)]


def _current_version(settings: SettingsRepository) -> str:
    try:
        return parse_version(settings.get(VERSION_SETTING))
    except SurveyUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "survey_unavailable",
                "message": "The beta survey is not available right now",
            },
        ) from exc


def _response(
    current_version: str, stored: SurveyResponse | None
) -> BetaSurveyResponse:
    return BetaSurveyResponse(
        current_version=current_version,
        response=BetaSurveyRecord(
            version=stored.version,
            answers=stored.answers,
            submitted_at=stored.submitted_at,
            updated_at=stored.updated_at,
            up_to_date=stored.version == current_version,
        )
        if stored
        else None,
    )


@router.get("")
def read_beta_survey(
    account: Respondent, surveys: Surveys, settings: Settings
) -> BetaSurveyResponse:
    """Return the survey version in force and the user's answers (or ``null``)."""
    return _response(_current_version(settings), surveys.get(account.user_id))


@router.put("")
def save_beta_survey(
    body: BetaSurveyRequest, account: Respondent, surveys: Surveys, settings: Settings
) -> BetaSurveyResponse:
    """Create or replace the user's answers, for the survey version in force.

    Every question is optional; unanswered questions are not stored. Answers
    that do not match the version's questions are refused (422).
    """
    current_version = _current_version(settings)
    try:
        answers = check_answers(body.version, current_version, body.answers)
    except SurveyVersionMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "survey_version_mismatch",
                "message": f"The version in force is {exc.current_version}",
            },
        ) from exc
    except ValidationError as exc:
        # Same format as FastAPI's own body validation; no input echoed back
        raise RequestValidationError(
            [
                {**error, "loc": ("body", "answers", *error["loc"])}
                for error in exc.errors(
                    include_url=False, include_context=False, include_input=False
                )
            ]
        ) from exc
    try:
        stored = surveys.save(account.user_id, current_version, answers)
    except AccountNotFoundError as exc:  # deleted during the request
        raise forbidden("account_missing", "No account exists for this user") from exc
    return _response(current_version, stored)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_beta_survey(account: Respondent, surveys: Surveys) -> Response:
    """Delete the user's answers. Safe to repeat."""
    surveys.delete(account.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
