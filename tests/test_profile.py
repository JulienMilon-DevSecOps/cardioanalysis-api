"""Unit tests of the sports profile: rules, route and consent check.

Accounts, consents and cardiolab's repository live in in-memory fakes
(``tests/fakes.py``). User ids are random test UUIDs.
"""

import json
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import get_args

import psycopg2
import pytest
from cardiolab.analytics.hr_max import HR_MAX_SOURCES
from cardiolab.analytics.training_load import LOAD_METHODS
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.dependencies import get_accounts, get_consents
from app.main import app
from app.routers import auth as auth_router
from app.routers import profile as profile_router
from app.schemas import profile as schemas
from app.services.accounts import AccountStatus
from app.services.consents import (
    REQUIRED_CONSENTS,
    ConsentRecord,
    ConsentSource,
    ConsentType,
    has_agreed,
    missing_agreement,
)
from app.services.profile import (
    Profile,
    ProfileValues,
    hr_max_source,
    needs_recalculation,
)
from tests.fakes import (
    FakeAccountRepository,
    FakeConsentRepository,
    FakeHRVRepository,
    make_account,
)
from tests.tokens import auth_headers

_URL = "/v1/me/profile"
_YEAR = date.today().year
_BODY = {
    "primary_protocol": "resting",
    "load_method": "banister",
    "sex": "female",
    "birth_year": 1990,
    "height_cm": 170.5,
    "weight_kg": 62.0,
    "hr_max": 188,
    "hr_rest": 52,
}


def _consent(
    *,
    granted: bool = True,
    version: str = "2026-12",
    consent_type: ConsentType = ConsentType.HEALTH_DATA,
) -> ConsentRecord:
    return ConsentRecord(
        consent_type, version, granted, ConsentSource.PROFILE, datetime.now(UTC)
    )


def _agreements(**changes) -> list[ConsentRecord]:
    """Return the three required agreements."""
    return [_consent(consent_type=t, **changes) for t in sorted(REQUIRED_CONSENTS)]


# ── Rules ─────────────────────────────────────────────────────────────────────


class TestHrMaxUsed:
    """Stored value first, estimate from the age otherwise."""

    _TODAY = date(2026, 12, 19)

    def test_stored_value(self) -> None:
        """The stored HRmax wins over the estimate, with its own source."""
        profile = Profile(ProfileValues(hr_max=190, birth_year=1990), "field_test")

        assert profile.hr_max_used(self._TODAY) == (190, "field_test")

    def test_estimate(self) -> None:
        """36 years old: 208 − 0.7 × 36 = 182.8."""
        profile = Profile(ProfileValues(birth_year=1990))

        assert profile.hr_max_used(self._TODAY) == (183, "tanaka")

    def test_unknown(self) -> None:
        """Without HRmax nor birth year there is nothing to use."""
        assert Profile(ProfileValues()).hr_max_used(self._TODAY) == (None, None)


class TestHrMaxSource:
    """Source stored with a new HRmax."""

    _CURRENT = Profile(ProfileValues(hr_max=190), "field_test")

    def test_same_value_keeps_its_source(self) -> None:
        """Saving the page again does not turn a test result into an entry."""
        assert hr_max_source(self._CURRENT, 190) == "field_test"

    def test_other_value_is_provided(self) -> None:
        """A new value was entered by the user."""
        assert hr_max_source(self._CURRENT, 185) == "provided"
        assert hr_max_source(None, 185) == "provided"

    def test_unknown_source_is_confirmed(self) -> None:
        """Profiles older than the sources: the user confirms the value."""
        assert hr_max_source(Profile(ProfileValues(hr_max=190)), 190) == "provided"

    def test_no_value(self) -> None:
        """No HRmax, no source."""
        assert hr_max_source(self._CURRENT, None) is None


def test_only_two_fields_need_a_recalculation() -> None:
    """Physical data change freely."""
    current = ProfileValues()

    assert needs_recalculation(current, ProfileValues(load_method="rpe"))
    assert needs_recalculation(current, ProfileValues(primary_protocol="orthostatic"))
    assert not needs_recalculation(current, ProfileValues(sex="male", hr_max=190))


def test_has_agreed_reads_the_latest_answer() -> None:
    """Newest first; another document or an old version do not matter."""
    health = ConsentType.HEALTH_DATA
    terms = _consent(consent_type=ConsentType.TERMS)

    assert has_agreed([terms, _consent(version="2025-01")], health)
    assert not has_agreed([_consent(granted=False), _consent()], health)
    assert not has_agreed([terms], health)


def test_missing_agreement() -> None:
    """First missing one in a fixed order; old versions and optional ones are ignored."""
    optional = _consent(consent_type=ConsentType.NEWSLETTER)
    age = _consent(consent_type=ConsentType.AGE_18)
    terms = _consent(consent_type=ConsentType.TERMS)

    assert missing_agreement([]) == ConsentType.AGE_18
    assert missing_agreement([optional, age]) == ConsentType.TERMS
    assert missing_agreement([age, terms]) == ConsentType.HEALTH_DATA
    assert missing_agreement(_agreements(version="2025-01")) is None


def test_schema_values_are_those_of_cardiolab() -> None:
    """A value added in cardiolab must be added to the API too."""
    assert set(get_args(schemas.LoadMethod)) == set(LOAD_METHODS)
    assert set(get_args(schemas.HrMaxSource)) == set(HR_MAX_SOURCES)


def test_nan_is_refused() -> None:
    """NaN passes Python's JSON parser; it is not a height."""
    with pytest.raises(ValidationError, match="height_cm"):
        schemas.ProfileRequest(**{**_BODY, "height_cm": float("nan")})


# ── Route ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeHRVRepository:
    """Share one in-memory cardiolab repository between both routes."""
    fake = FakeHRVRepository()
    monkeypatch.setattr(auth_router, "get_repository", lambda: fake)
    monkeypatch.setattr(profile_router, "get_repository", lambda: fake)
    return fake


@pytest.fixture
def consents() -> Iterator[FakeConsentRepository]:
    """Install an empty consent store."""
    fake = FakeConsentRepository()
    app.dependency_overrides[get_consents] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_consents, None)


@pytest.fixture
def accounts() -> Iterator[FakeAccountRepository]:
    """Install an empty account store."""
    fake = FakeAccountRepository()
    app.dependency_overrides[get_accounts] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def user_id(
    accounts: FakeAccountRepository,
    consents: FakeConsentRepository,
    repo: FakeHRVRepository,
) -> str:
    """Return an approved user who agreed to the use of health data."""
    uid = str(uuid.uuid4())
    accounts.accounts[uid] = make_account(uid)
    consents.rows[uid] = _agreements()
    return uid


class TestReplaceProfile:
    """PUT /v1/me/profile."""

    def test_saved_then_read_back(self, client: TestClient, user_id: str) -> None:
        """GET /v1/me returns exactly what was saved."""
        headers = auth_headers(user_id)

        response = client.put(_URL, json=_BODY, headers=headers)

        assert response.status_code == 200
        assert response.json() == {
            **_BODY,
            "hr_max_used": 188,
            "hr_max_source": "provided",
        }
        me = client.get("/v1/me", headers=headers).json()
        assert me["profile"] == response.json()

    def test_estimated_hr_max_is_marked_and_not_stored(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Without HRmax the estimate is returned, never saved."""
        body = client.put(
            _URL, json={**_BODY, "hr_max": None}, headers=auth_headers(user_id)
        ).json()

        assert body["hr_max"] is None
        assert 170 < body["hr_max_used"] < 190
        assert body["hr_max_source"] == "tanaka"
        assert repo.profiles[user_id]["hr_max"] is None
        assert repo.profiles[user_id]["hr_max_source"] is None

    def test_physical_data_may_all_be_null(
        self, client: TestClient, user_id: str
    ) -> None:
        """Only the two choices are mandatory."""
        body = dict.fromkeys(_BODY) | {
            "primary_protocol": "orthostatic",
            "load_method": "hrv",
        }

        response = client.put(_URL, json=body, headers=auth_headers(user_id))

        assert response.status_code == 200
        assert response.json()["hr_max_used"] is None

    @pytest.mark.parametrize("field", list(_BODY))
    def test_missing_field(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository, field: str
    ) -> None:
        """A forgotten field is refused instead of erasing the stored value."""
        body = {k: v for k, v in _BODY.items() if k != field}

        response = client.put(_URL, json=body, headers=auth_headers(user_id))

        assert response.status_code == 422
        assert repo.profiles == {}

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("primary_protocol", None),
            ("primary_protocol", "coherence"),
            ("load_method", None),
            ("load_method", "trimp"),
            ("sex", "M"),
            ("birth_year", _YEAR - 17),
            ("birth_year", _YEAR - 101),
            ("height_cm", 1.75),
            ("height_cm", 251),
            ("weight_kg", 24.9),
            ("weight_kg", 301),
            ("hr_max", 99),
            ("hr_max", 231),
            ("hr_max", 188.5),
            ("hr_rest", 24),
            ("hr_rest", 121),
        ],
    )
    def test_implausible_value(
        self, client: TestClient, user_id: str, field: str, value: object
    ) -> None:
        """Values out of range or unknown are refused."""
        response = client.put(
            _URL, json={**_BODY, field: value}, headers=auth_headers(user_id)
        )

        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"][:2] == ["body", field]
        assert "input" not in response.json()["detail"][0]

    @pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
    @pytest.mark.parametrize("field", ["height_cm", "weight_kg"])
    def test_non_finite_value(
        self,
        client: TestClient,
        user_id: str,
        caplog: pytest.LogCaptureFixture,
        field: str,
        value: str,
    ) -> None:
        """NaN and Infinity give a 422, and the body never reaches the log."""
        body = {**_BODY, field: "__value__"}
        raw = json.dumps(body).replace('"__value__"', value)

        with caplog.at_level(logging.DEBUG):
            response = client.put(
                _URL,
                content=raw,
                headers={**auth_headers(user_id), "Content-Type": "application/json"},
            )

        assert response.status_code == 422
        (error,) = response.json()["detail"]
        assert error["loc"] == ["body", field]
        assert "input" not in error
        assert "62.0" not in caplog.text
        assert "170.5" not in caplog.text

    def test_rest_not_below_max(self, client: TestClient, user_id: str) -> None:
        """The resting heart rate is lower than the maximum."""
        response = client.put(
            _URL,
            json={**_BODY, "hr_max": 110, "hr_rest": 110},
            headers=auth_headers(user_id),
        )

        assert response.status_code == 422

    @pytest.mark.parametrize("change", ["load_method", "primary_protocol"])
    def test_choice_locked_by_training_sessions(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository, change: str
    ) -> None:
        """With a session, the choices are locked; physical data are not."""
        headers = auth_headers(user_id)
        client.put(_URL, json=_BODY, headers=headers)
        repo.sessions[user_id] = [{"activity_id": "a"}]
        before = dict(repo.profiles[user_id])
        other = {"load_method": "rpe", "primary_protocol": "orthostatic"}[change]

        refused = client.put(
            _URL, json={**_BODY, change: other, "weight_kg": 60}, headers=headers
        )

        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "recalculation_required"
        assert repo.profiles[user_id] == before
        allowed = client.put(_URL, json={**_BODY, "weight_kg": 60}, headers=headers)
        assert allowed.status_code == 200

    def test_sessions_without_profile_use_the_defaults(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Sessions already computed with the default method lock it too."""
        repo.sessions[user_id] = [{"activity_id": "a"}]

        response = client.put(_URL, json=_BODY, headers=auth_headers(user_id))

        assert response.status_code == 409
        assert repo.profiles == {}

    def test_database_down(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No connection → 503."""

        def refuse():
            raise psycopg2.OperationalError("connection refused")

        monkeypatch.setattr(profile_router, "get_repository", refuse)

        response = client.put(_URL, json=_BODY, headers=auth_headers(user_id))

        assert response.status_code == 503


class TestAccess:
    """Who may write a profile."""

    def test_without_token(self, client: TestClient) -> None:
        """Authentication comes first."""
        assert client.put(_URL, json=_BODY).status_code == 401

    @pytest.mark.parametrize("missing", sorted(REQUIRED_CONSENTS))
    @pytest.mark.parametrize("withdrawn", [False, True], ids=["never", "withdrawn"])
    def test_consent_required(
        self,
        client: TestClient,
        user_id: str,
        consents: FakeConsentRepository,
        repo: FakeHRVRepository,
        missing: ConsentType,
        *,
        withdrawn: bool,
    ) -> None:
        """Without one of the agreements nothing is written; the answer says which one."""
        if withdrawn:
            refusal = _consent(consent_type=missing, granted=False)
            consents.rows[user_id] = [refusal, *_agreements()]
        else:
            consents.rows[user_id] = [
                r for r in _agreements() if r.consent_type != missing
            ]

        response = client.put(_URL, json=_BODY, headers=auth_headers(user_id))

        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "consent_required"
        assert response.json()["detail"]["consent_type"] == missing
        assert repo.profiles == {}

    def test_account_status_checked_first(
        self, client: TestClient, user_id: str, accounts: FakeAccountRepository
    ) -> None:
        """A pending account is told to wait, not to agree."""
        accounts.accounts[user_id] = make_account(user_id, status=AccountStatus.PENDING)

        response = client.put(_URL, json=_BODY, headers=auth_headers(user_id))

        assert response.json()["detail"]["code"] == "account_pending"
