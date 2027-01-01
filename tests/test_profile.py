"""Unit tests of the sports profile: rules, route and consent check.

Accounts, consents and cardiolab's repository live in in-memory fakes
(``tests/fakes.py``). User ids are random test UUIDs.
"""

import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import get_args

import psycopg2
import pytest
from cardiolab.analytics.hr_max import HR_MAX_SOURCES
from cardiolab.analytics.training_load import LOAD_METHODS, session_load
from cardiolab.protocols.resting import HRVFeatures
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.dependencies import get_accounts, get_consents, get_db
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
    affects_loads,
    hr_max_source,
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


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"load_method": "rpe"}, True),
        ({"primary_protocol": "orthostatic"}, True),
        ({"hr_max": 190}, True),
        ({"hr_rest": 50}, True),
        ({"sex": "male"}, True),
        ({"birth_year": 1990, "height_cm": 180.0, "weight_kg": 75.0}, False),
    ],
)
def test_what_the_loads_depend_on(change: dict, *, expected: bool) -> None:
    """Age, height and weight never change a load."""
    assert affects_loads(ProfileValues(), ProfileValues(**change)) is expected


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
def repo(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeHRVRepository]:
    """Share one in-memory cardiolab repository between both routes."""
    fake = FakeHRVRepository()
    locked: list[str] = []

    @contextmanager
    def lock(_conn, user_id: str) -> Iterator[None]:
        locked.append(user_id)
        yield
        locked.remove(user_id)

    def open_locked() -> FakeHRVRepository:
        assert locked, "the profile is written under the user's lock"
        return fake

    app.dependency_overrides[get_db] = lambda: None
    monkeypatch.setattr(profile_router, "user_lock", lock)
    monkeypatch.setattr(auth_router, "get_repository", lambda: fake)
    monkeypatch.setattr(profile_router, "get_repository", open_locked)
    yield fake
    app.dependency_overrides.pop(get_db, None)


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

    def test_database_down(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No connection → 503."""

        def refuse():
            raise psycopg2.OperationalError("connection refused")

        monkeypatch.setattr(profile_router, "get_repository", refuse)

        response = client.put(_URL, json=_BODY, headers=auth_headers(user_id))

        assert response.status_code == 503


def _banister(**changes: object) -> float:
    """Load of an hour at 140 bpm with the profile of ``_BODY``."""
    values = {"hr_max": 188, "hr_rest": 52, "sex": "female", **changes}
    return session_load("banister", 60, hr_mean=140, **values)


class TestRecalculation:
    """Profile and training loads change together, after a confirmation."""

    @pytest.fixture(autouse=True)
    def _history(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Three workouts: complete, without effort, without anything."""
        self.client, self.user_id, self.repo = client, user_id, repo
        assert self._put().status_code == 200
        for day, hr_mean, rpe in ((1, 140, 6), (2, 140, None), (3, None, None)):
            repo.save_training_session(
                user_id,
                f"2026-01-0{day}",
                duration_min=60.0,
                hr_mean=hr_mean,
                rpe=rpe,
                trimp=_banister() if hr_mean else None,
            )
        repo.save_training_session("other", "2026-01-01", trimp=77.0)

    def _put(self, *, confirmed: bool | None = None, **changes: object):
        params = {} if confirmed is None else {"recalculate": confirmed}
        return self.client.put(
            _URL,
            params=params,
            json=_BODY | changes,
            headers=auth_headers(self.user_id),
        )

    def _loads(self) -> list[float | None]:
        return [row["trimp"] for row in self.repo.sessions[self.user_id]]

    @pytest.mark.parametrize(
        ("change", "expected"),
        [
            ({"load_method": "rpe"}, [360, None, None]),
            ({"load_method": "hrv"}, [None, None, None]),
            ({"hr_max": 195}, [_banister(hr_max=195)] * 2 + [None]),
            ({"hr_rest": 45}, [_banister(hr_rest=45)] * 2 + [None]),
            ({"hr_max": None}, [None, None, None]),
            ({"sex": "male"}, [_banister(sex="male")] * 2 + [None]),
        ],
    )
    def test_existing_loads_need_a_confirmation(
        self, change: dict, expected: list
    ) -> None:
        """409 with the numbers and nothing written, then everything at once."""
        before, loads = dict(self.repo.profiles[self.user_id]), self._loads()

        for confirmed in (None, False):
            refused = self._put(confirmed=confirmed, **change)
            detail = refused.json()["detail"]
            assert refused.status_code == 409
            assert detail["code"] == "recalculation_required"
            cleared = 2 - sum(load is not None for load in expected)
            assert detail["workouts"] == {
                "total": 3,
                "changed": 2 - cleared,
                "cleared": cleared,
            }
            assert self.repo.profiles[self.user_id] == before
            assert self._loads() == loads

        response = self._put(confirmed=True, **change)

        assert response.status_code == 200
        assert response.json().items() >= change.items()
        assert self._loads() == expected
        assert self.repo.sessions["other"][0]["trimp"] == 77.0

    @pytest.mark.parametrize(
        "change",
        [
            {"weight_kg": 60.0, "height_cm": 171.0, "birth_year": 1991},
            # Without effect on the loads of this method
            {"primary_protocol": "orthostatic"},
        ],
    )
    def test_free_changes(self, change: dict) -> None:
        """No confirmation when no existing load changes."""
        loads = self._loads()

        assert self._put(**change).status_code == 200

        assert self._loads() == loads

    def test_pending_loads_are_completed_without_asking(self) -> None:
        """Adding the missing HRmax computes the loads that waited for it."""
        self._put(confirmed=True, hr_max=None)
        assert self._loads() == [None, None, None]

        assert self._put().status_code == 200

        assert self._loads() == [_banister(), _banister(), None]

    def test_going_back_gives_the_same_loads(self) -> None:
        """A workout keeps its own data: nothing is lost by a change."""
        before = self._loads()

        for method in ("rpe", "hrv", "banister"):
            assert self._put(confirmed=True, load_method=method).status_code == 200

        assert self._loads() == before

    def test_readiness_of_the_main_protocol(self) -> None:
        """``hrv``: the stored scores are read, and not changed."""
        day = "2026-01-01"
        self.repo.features[(self.user_id, day)] = HRVFeatures(date=day, score=30.0)

        self._put(confirmed=True, load_method="hrv")

        assert self._loads() == [session_load("hrv", 60, readiness=30), None, None]
        assert self.repo.features[(self.user_id, day)].score == 30.0
        refused = self._put(load_method="hrv", primary_protocol="orthostatic")
        assert refused.json()["detail"]["workouts"]["cleared"] == 1

    def test_first_profile_with_old_workouts(self) -> None:
        """Loads computed before any profile are protected too."""
        self.repo.profiles.clear()

        refused = self._put(load_method="rpe")

        assert refused.status_code == 409
        assert self.repo.profiles == {}
        assert self._put().status_code == 200  # the same method: no change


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
