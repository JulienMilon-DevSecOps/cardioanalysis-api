"""Unit tests of the beta survey: rules (``app/services/beta_survey.py``) and routes.

Accounts, answers and settings live in in-memory fakes (``tests/fakes.py``).
User ids are random test UUIDs.
"""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.dependencies import get_accounts, get_beta_surveys, get_settings
from app.main import app
from app.services.accounts import AccountStatus
from app.services.beta_survey import (
    SURVEYS,
    SurveyUnavailableError,
    SurveyVersionMismatchError,
    check_answers,
    parse_version,
)
from tests.fakes import (
    FakeAccountRepository,
    FakeBetaSurveyRepository,
    FakeSettingsRepository,
    make_account,
)
from tests.tokens import auth_headers

_VERSION = "2026-12"
_URL = "/v1/me/beta-survey"
_FULL = {
    "source": "other",
    "source_other": "Forum",
    "sports": ["trail", "cycling"],
    "weekly_hours": "5_to_10",
    "practice": "amateur_competition",
    "sensors": ["sports_watch"],
    "hrv_tracking": "every_morning",
    "hrv_app": "HRV4Training",
    "goals": ["recovery", "progress"],
}


# ── Rules ─────────────────────────────────────────────────────────────────────


class TestParseVersion:
    """The survey_version setting must name a known survey version."""

    def test_known_version(self) -> None:
        """A version with a model is returned."""
        assert _VERSION in SURVEYS
        assert parse_version(_VERSION) == _VERSION

    @pytest.mark.parametrize(
        "value", [None, "", "2020-01", 3], ids=["missing", "empty", "unknown", "int"]
    )
    def test_unusable_setting(self, value: object) -> None:
        """A missing, unknown or malformed version is refused."""
        with pytest.raises(SurveyUnavailableError):
            parse_version(value)


class TestCheckAnswers:
    """Answers are checked against the model of the version in force."""

    def test_full_answers(self) -> None:
        """Every question answered: stored as sent."""
        assert check_answers(_VERSION, _VERSION, _FULL) == _FULL

    def test_every_question_is_optional(self) -> None:
        """An empty answer set is valid."""
        assert check_answers(_VERSION, _VERSION, {}) == {}

    def test_unanswered_questions_are_left_out(self) -> None:
        """Null and empty lists are not stored."""
        answers = {"source": "linkedin", "sports": [], "practice": None}

        assert check_answers(_VERSION, _VERSION, answers) == {"source": "linkedin"}

    def test_free_text_is_trimmed(self) -> None:
        """Short free texts lose their surrounding spaces."""
        answers = {"source": "other", "source_other": "  Forum  "}

        assert check_answers(_VERSION, _VERSION, answers)["source_other"] == "Forum"

    def test_other_version_is_refused(self) -> None:
        """Only the version in force can be answered."""
        with pytest.raises(SurveyVersionMismatchError) as exc:
            check_answers("2026-11", _VERSION, {})

        assert exc.value.current_version == _VERSION

    @pytest.mark.parametrize(
        "answers",
        [
            {"age": 42},
            {"resting_hr": 50},
            {"source": "tiktok"},
            {"sports": "running"},
            {"sports": ["running", "running"]},
            {"weekly_hours": "20"},
            {"sensors": ["none", "chest_strap"]},
            {"goals": ["recovery", "progress", "curiosity"]},
            {"goals": ["recovery", "recovery"]},
            {"source": "linkedin", "source_other": "Forum"},
            {"source_other": "Forum"},
            {"hrv_tracking": "never", "hrv_app": "Elite HRV"},
            {"hrv_app": "Elite HRV"},
            {"source": "other", "source_other": "x" * 51},
            {"source": "other", "source_other": "   "},
            {"source": "other", "source_other": "For\x00um"},
            {"source": "other", "source_other": "For\u202eum"},
        ],
        ids=[
            "unknown-question",
            "health-question",
            "unknown-choice",
            "list-expected",
            "duplicate-sport",
            "unknown-hours",
            "none-with-sensor",
            "three-goals",
            "duplicate-goal",
            "source-other-without-other",
            "source-other-alone",
            "hrv-app-without-tracking",
            "hrv-app-alone",
            "text-too-long",
            "blank-text",
            "text-with-nul",
            "text-with-direction-mark",
        ],
    )
    def test_invalid_answers(self, answers: dict) -> None:
        """Answers not matching the questions are refused."""
        with pytest.raises(ValidationError):
            check_answers(_VERSION, _VERSION, answers)


# ── Routes ────────────────────────────────────────────────────────────────────


@pytest.fixture
def accounts():
    """Install an empty fake account store."""
    fake = FakeAccountRepository()
    app.dependency_overrides[get_accounts] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def surveys(accounts: FakeAccountRepository):
    """Install an empty fake survey store, checking that the account exists."""
    fake = FakeBetaSurveyRepository(accounts)
    app.dependency_overrides[get_beta_surveys] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_beta_surveys, None)


@pytest.fixture
def settings():
    """Install the settings with the survey in version 2026-12."""
    fake = FakeSettingsRepository(survey_version=_VERSION)
    app.dependency_overrides[get_settings] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_settings, None)


def _user(
    accounts: FakeAccountRepository,
    account_status: AccountStatus = AccountStatus.PENDING,
) -> str:
    user_id = str(uuid.uuid4())
    accounts.accounts[user_id] = make_account(user_id, status=account_status)
    return user_id


def _put(client: TestClient, user_id: str, answers: dict, version: str = _VERSION):
    return client.put(
        _URL,
        headers=auth_headers(user_id),
        json={"version": version, "answers": answers},
    )


_RESPONDENTS = [AccountStatus.PENDING, AccountStatus.APPROVED]
_REFUSED = [AccountStatus.REJECTED, AccountStatus.SUSPENDED]


@pytest.mark.usefixtures("settings")
class TestReadBetaSurvey:
    """GET /v1/me/beta-survey."""

    @pytest.mark.parametrize("account_status", _RESPONDENTS)
    def test_never_answered(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
        account_status: AccountStatus,
    ) -> None:
        """The version to answer is given; no response yet."""
        user_id = _user(accounts, account_status)

        response = client.get(_URL, headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"current_version": _VERSION, "response": None}

    def test_answers_of_an_older_version(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """Answers to another version are returned, not up to date."""
        user_id = _user(accounts)
        surveys.save(user_id, "2026-11", {"source": "linkedin"})

        body = client.get(_URL, headers=auth_headers(user_id)).json()

        assert body["response"]["version"] == "2026-11"
        assert body["response"]["answers"] == {"source": "linkedin"}
        assert body["response"]["up_to_date"] is False

    @pytest.mark.parametrize("account_status", _REFUSED)
    def test_rejected_and_suspended_are_refused(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
        account_status: AccountStatus,
    ) -> None:
        """Only pending and approved accounts use the survey."""
        user_id = _user(accounts, account_status)

        response = client.get(_URL, headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == f"account_{account_status}"

    @pytest.mark.usefixtures("surveys")
    def test_setting_missing(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        settings: FakeSettingsRepository,
    ) -> None:
        """Without a usable survey_version setting: 503 survey_unavailable."""
        settings.values.clear()
        user_id = _user(accounts)

        response = client.get(_URL, headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"]["code"] == "survey_unavailable"


@pytest.mark.usefixtures("settings")
class TestSaveBetaSurvey:
    """PUT /v1/me/beta-survey."""

    @pytest.mark.parametrize("account_status", _RESPONDENTS)
    def test_answers_are_saved(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
        account_status: AccountStatus,
    ) -> None:
        """Pending and approved accounts can answer; the answers are returned."""
        user_id = _user(accounts, account_status)

        response = _put(client, user_id, _FULL)

        assert response.status_code == status.HTTP_200_OK
        record = response.json()["response"]
        assert record["answers"] == _FULL
        assert record["version"] == _VERSION
        assert record["up_to_date"] is True
        assert record["updated_at"] is None
        assert surveys.get(user_id).answers == _FULL

    def test_second_put_replaces(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """A second PUT replaces the answers, keeping the first submission date."""
        user_id = _user(accounts)
        first = _put(client, user_id, _FULL).json()["response"]

        second = _put(client, user_id, {"practice": "leisure"}).json()["response"]

        assert second["answers"] == {"practice": "leisure"}
        assert second["submitted_at"] == first["submitted_at"]
        assert second["updated_at"] is not None
        assert list(surveys.responses) == [user_id]

    def test_invalid_answers(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """Answers not matching the version: standard 422, nothing stored."""
        user_id = _user(accounts)

        response = _put(client, user_id, {"source": "tiktok", "age": 42})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        locations = {tuple(error["loc"]) for error in response.json()["detail"]}
        assert ("body", "answers", "source") in locations
        assert ("body", "answers", "age") in locations
        assert "tiktok" not in response.text  # input not echoed back
        assert surveys.get(user_id) is None

    def test_rule_between_answers(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """A rule between answers (three goals) is a 422 on the answers."""
        user_id = _user(accounts)

        response = _put(client, user_id, {"goals": ["recovery", "progress", "tests"]})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert surveys.get(user_id) is None

    def test_other_version(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """Answers to a version not in force: 422 survey_version_mismatch."""
        user_id = _user(accounts)

        response = _put(client, user_id, {}, version="2026-11")

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"]["code"] == "survey_version_mismatch"
        assert surveys.get(user_id) is None

    @pytest.mark.parametrize("account_status", _REFUSED)
    def test_rejected_and_suspended_are_refused(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
        account_status: AccountStatus,
    ) -> None:
        """Rejected and suspended accounts cannot answer."""
        user_id = _user(accounts, account_status)

        response = _put(client, user_id, _FULL)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert surveys.get(user_id) is None

    def test_account_deleted_during_the_request(
        self, client: TestClient, accounts: FakeAccountRepository
    ) -> None:
        """No account any more when saving: 403 account_missing."""
        user_id = _user(accounts)
        app.dependency_overrides[get_beta_surveys] = lambda: FakeBetaSurveyRepository(
            FakeAccountRepository()
        )
        try:
            response = _put(client, user_id, {})
        finally:
            app.dependency_overrides.pop(get_beta_surveys, None)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_missing"


class TestDeleteBetaSurvey:
    """DELETE /v1/me/beta-survey."""

    def test_delete_is_idempotent(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """The answers are deleted; a second call also answers 204."""
        user_id = _user(accounts)
        surveys.save(user_id, _VERSION, {"source": "strava"})

        for _ in range(2):
            response = client.delete(_URL, headers=auth_headers(user_id))
            assert response.status_code == status.HTTP_204_NO_CONTENT
        assert surveys.get(user_id) is None

    def test_rejected_is_refused(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        surveys: FakeBetaSurveyRepository,
    ) -> None:
        """A rejected account cannot delete answers (account deletion erases them)."""
        user_id = _user(accounts, AccountStatus.REJECTED)
        surveys.save(user_id, _VERSION, {})

        response = client.delete(_URL, headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert surveys.get(user_id) is not None
