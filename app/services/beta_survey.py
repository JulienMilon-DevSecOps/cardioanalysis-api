"""Optional beta survey (``beta_survey_responses`` table), one answer set per user.

The survey has no health question and lives apart from the account (GDPR
art. 5, data minimisation); it feeds the beta statistics, always aggregated.
Every question is optional: an empty answer set is valid.

Each survey version has its own Pydantic model in :data:`SURVEYS`. The version
shown to the users is the ``survey_version`` setting: answers are only
accepted for that version, and checked against its model (:func:`check_answers`).
Stored answers use stable codes (``"running"``, ``"under_2"``…): the front
owns the wording, the statistics count the codes.

To publish new questions: add a model and its version to :data:`SURVEYS`,
then change the setting. Answers to older versions stay as they were
(``up_to_date`` is false) until the user answers again.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from psycopg2 import sql
from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.config import DB_SCHEMA
from app.services.accounts import ACCOUNTS_TABLE, AccountNotFoundError

SURVEY_TABLE = "beta_survey_responses"
VERSION_SETTING = "survey_version"

_COLUMNS = ("survey_version", "answers", "submitted_at", "updated_at")

# Short free text ("Other" source, HRV app): trimmed, 1 to 50 characters
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]


def _unique(values: list[str] | None, field: str) -> None:
    if values is not None and len(set(values)) != len(values):
        raise ValueError(f"{field}: each choice can be given once")


class SurveyAnswers202612(BaseModel):
    """Answers of the ``2026-12`` survey (sign-up step 3, Figma prompt 16 ter).

    1. ``source``: how the user heard of cardioanalysis (one choice);
       ``source_other`` only with ``"other"``.
    2. ``sports``: sports practised (several choices).
    3. ``weekly_hours``: training hours per week.
    4. ``practice``: leisure, amateur competition or elite.
    5. ``sensors``: sensors owned (several choices; ``"none"`` alone).
    6. ``hrv_tracking``: whether the user already measures HRV; ``hrv_app``
       only with ``"sometimes"`` or ``"every_morning"``.
    7. ``goals``: what the user expects most (two choices at most).

    Unknown fields and values are refused.
    """

    model_config = ConfigDict(extra="forbid")

    source: (
        Literal[
            "linkedin",
            "strava",
            "club_or_coach",
            "word_of_mouth",
            "other_social_network",
            "other",
        ]
        | None
    ) = None
    source_other: ShortText | None = None
    sports: (
        list[
            Literal[
                "running",
                "trail",
                "cycling",
                "swimming",
                "triathlon",
                "strength",
                "team_sports",
                "cross_country_skiing",
                "other",
            ]
        ]
        | None
    ) = None
    weekly_hours: Literal["under_2", "2_to_5", "5_to_10", "over_10"] | None = None
    practice: Literal["leisure", "amateur_competition", "elite"] | None = None
    sensors: (
        list[Literal["chest_strap", "sports_watch", "ring_or_band", "none"]] | None
    ) = None
    hrv_tracking: Literal["never", "sometimes", "every_morning"] | None = None
    hrv_app: ShortText | None = None
    goals: (
        list[
            Literal[
                "recovery",
                "training_load",
                "progress",
                "overtraining",
                "body_awareness",
                "curiosity",
            ]
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _consistent(self) -> SurveyAnswers202612:
        """Check the rules between answers."""
        _unique(self.sports, "sports")
        _unique(self.sensors, "sensors")
        _unique(self.goals, "goals")
        if self.goals is not None and len(self.goals) > 2:
            raise ValueError("goals: two choices at most")
        if (
            self.sensors is not None
            and "none" in self.sensors
            and len(self.sensors) > 1
        ):
            raise ValueError("sensors: 'none' cannot be combined with a sensor")
        if self.source_other is not None and self.source != "other":
            raise ValueError("source_other: only with source 'other'")
        if self.hrv_app is not None and self.hrv_tracking not in (
            "sometimes",
            "every_morning",
        ):
            raise ValueError("hrv_app: only if HRV is already measured")
        return self


# Every survey version the API can check, by version
SURVEYS: dict[str, type[BaseModel]] = {"2026-12": SurveyAnswers202612}


class SurveyUnavailableError(Exception):
    """The ``survey_version`` setting is missing or names an unknown version."""


class SurveyVersionMismatchError(Exception):
    """The version sent is not the survey version in force."""

    def __init__(self, current_version: str) -> None:
        """Keep the version in force for the error response."""
        super().__init__(f"survey version in force is {current_version}")
        self.current_version = current_version


@dataclass(frozen=True)
class SurveyResponse:
    """The user's answers, as stored."""

    version: str
    answers: dict
    submitted_at: datetime
    updated_at: datetime | None


def parse_version(value: object) -> str:
    """Check the ``survey_version`` setting and return it.

    Raises:
        SurveyUnavailableError: missing, not a string, or a version without a
            model in :data:`SURVEYS`.

    """
    if not isinstance(value, str) or value not in SURVEYS:
        raise SurveyUnavailableError(VERSION_SETTING)
    return value


def check_answers(version: str, current_version: str, answers: dict) -> dict:
    """Check answers for the version in force and return them as stored.

    Unanswered questions (``null``, empty list) are left out of the result.

    Raises:
        SurveyVersionMismatchError: ``version`` is not ``current_version``.
        pydantic.ValidationError: the answers do not match the version's model.

    """
    if version != current_version:
        raise SurveyVersionMismatchError(current_version)
    checked = SURVEYS[current_version].model_validate(answers)
    return {
        key: value
        for key, value in checked.model_dump(mode="json", exclude_none=True).items()
        if value != []
    }


class BetaSurveyRepository:
    """SQL access to ``beta_survey_responses`` over an open psycopg2 connection.

    The caller owns the connection.
    """

    def __init__(
        self,
        conn,
        *,
        schema: str = DB_SCHEMA,
        table: str = SURVEY_TABLE,
        accounts_table: str = ACCOUNTS_TABLE,
    ) -> None:
        """Bind the repository to a connection and to the tables to use."""
        self._conn = conn
        self._table = sql.SQL("{}.{}").format(
            sql.Identifier(schema), sql.Identifier(table)
        )
        self._accounts = sql.SQL("{}.{}").format(
            sql.Identifier(schema), sql.Identifier(accounts_table)
        )
        self._columns = sql.SQL(", ").join(map(sql.Identifier, _COLUMNS))

    def get(self, user_id: str) -> SurveyResponse | None:
        """Return the user's answers, or ``None`` if they never answered."""
        with self._conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT {} FROM {} WHERE user_id = %s").format(
                    self._columns, self._table
                ),
                (user_id,),
            )
            row = cur.fetchone()
        self._conn.commit()
        return _to_response(row) if row else None

    def save(self, user_id: str, version: str, answers: dict) -> SurveyResponse:
        """Create or replace the user's answers (checked by :func:`check_answers`).

        A replacement keeps ``submitted_at`` and sets ``updated_at``.

        Raises:
            AccountNotFoundError: the user has no account.

        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE user_id = %s FOR SHARE").format(
                        self._accounts
                    ),
                    (user_id,),
                )
                if cur.fetchone() is None:
                    raise AccountNotFoundError(user_id)
                cur.execute(
                    sql.SQL(
                        "INSERT INTO {} (user_id, survey_version, answers)"
                        " VALUES (%s, %s, %s)"
                        " ON CONFLICT (user_id) DO UPDATE"
                        " SET survey_version = EXCLUDED.survey_version,"
                        " answers = EXCLUDED.answers, updated_at = now()"
                        " RETURNING {}"
                    ).format(self._table, self._columns),
                    (user_id, version, Json(answers)),
                )
                row = cur.fetchone()
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return _to_response(row)

    def delete(self, user_id: str) -> bool:
        """Delete the user's answers; tell whether there were any."""
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    sql.SQL("DELETE FROM {} WHERE user_id = %s").format(self._table),
                    (user_id,),
                )
                deleted = cur.rowcount > 0
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return deleted


def _to_response(row: tuple) -> SurveyResponse:
    values = dict(zip(_COLUMNS, row, strict=True))
    return SurveyResponse(
        version=values["survey_version"],
        answers=values["answers"],
        submitted_at=values["submitted_at"],
        updated_at=values["updated_at"],
    )
