"""Unit tests of the workouts: /v1/workouts, with in-memory repositories."""

import uuid
from datetime import UTC, date, datetime, timedelta

import psycopg2
import pytest
from cardiolab.analytics.training_load import session_load
from cardiolab.protocols.resting import HRVFeatures
from fastapi.testclient import TestClient

from app.routers import workouts
from app.services.accounts import AccountStatus
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_account, make_feature
from tests.test_measurements import _send
from tests.tokens import auth_headers

_URL = "/v1/workouts"
_PREVIEW = f"{_URL}/load-preview"
_DAY = "2026-01-05"
_RUN = {"date": _DAY, "sport": "running", "duration_min": 60}


@pytest.fixture(autouse=True)
def _profile(repo: FakeHRVRepository, user_id: str) -> None:
    _set_profile(repo, user_id, "rpe")


def _set_profile(repo, user_id: str, method: str, **values: object) -> None:
    repo.profiles[user_id] = {
        "user_id": user_id,
        "primary_protocol": "resting",
        "load_method": method,
        "sex": None,
        "birth_year": 1990,
        "height_cm": None,
        "weight_kg": None,
        "hr_max": None,
        "hr_rest": None,
        "hr_max_source": None,
        **values,
    }


def _post(client: TestClient, user_id: str, path: str = _URL, *, params=None, **fields):
    return client.post(
        path, params=params, json=_RUN | fields, headers=auth_headers(user_id)
    )


def _get(client: TestClient, user_id: str, path: str = "", **params):
    return client.get(_URL + path, params=params, headers=auth_headers(user_id))


def _patch(client: TestClient, user_id: str, workout_id: str, **fields):
    return client.patch(
        f"{_URL}/{workout_id}", json=fields, headers=auth_headers(user_id)
    )


def _recorded(client: TestClient, user_id: str, workout_id: str) -> dict:
    """Return the detail without what explains the workout."""
    body = _get(client, user_id, f"/{workout_id}").json()
    for name in ("load_explanation", "effect", "readiness"):
        del body[name]
    return body


class TestCreate:
    """POST /v1/workouts."""

    def test_created(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """201, the address of the workout, its load and its origin."""
        response = _post(
            client, user_id, rpe=6, hr_mean=142.5, notes="  Côte\r\n\r\nvent 👩‍💻 "
        )

        assert response.status_code == 201
        body = response.json()
        assert response.headers["location"] == f"{_URL}/{body['id']}"
        assert body.pop("created_at")
        assert body == {
            "id": body["id"],
            "date": _DAY,
            "sport": "running",
            "duration_min": 60,
            "hr_mean": 142.5,
            "rpe": 6,
            "notes": "Côte\n\nvent 👩‍💻",
            "source": "manual",
            "start_time": None,
            "load": 360,
            "load_method": "rpe",
            "missing": [],
        }
        assert repo.locks == 1
        assert repo.sessions[user_id][0]["trimp"] == 360

    def test_load_sent_is_ignored(self, client: TestClient, user_id: str) -> None:
        """The load is computed by the API, whatever the client sends."""
        body = _post(client, user_id, rpe=6, load=9999, trimp=9999).json()

        assert body["load"] == 360

    def test_same_workout_twice(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """409 with the recorded one, unless the user confirms."""
        first = _post(client, user_id, rpe=6).json()

        refused = _post(client, user_id, rpe=3)

        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "workout_exists"
        assert refused.json()["detail"]["workout"] == first
        assert len(repo.sessions[user_id]) == 1
        confirmed = _post(client, user_id, params={"allow_duplicate": "true"})
        assert confirmed.status_code == 201
        assert len(repo.sessions[user_id]) == 2

    @pytest.mark.parametrize(
        "other", [{"date": "2026-01-04"}, {"sport": "trail"}, {"duration_min": 61}]
    )
    def test_another_workout_is_not_a_duplicate(
        self, client: TestClient, user_id: str, other: dict
    ) -> None:
        """Another day, sport or duration: recorded."""
        _post(client, user_id)

        assert _post(client, user_id, **other).status_code == 201

    @pytest.mark.parametrize(
        "fields",
        [
            {"date": "1999-12-31"},
            {"date": None},
            {"sport": "Course à pied"},
            {"sport": "runing"},
            {"sport": None},
            {"duration_min": 0},
            {"duration_min": 1440.5},
            {"duration_min": None},
            {"hr_mean": 29},
            {"hr_mean": 251},
            {"rpe": -1},
            {"rpe": 11},
            {"rpe": 5.5},
            {"notes": "a" * 1001},
            {"notes": "a\u202eb"},
            {"notes": "a\x00b"},
        ],
    )
    def test_invalid_values(
        self, client: TestClient, user_id: str, repo, fields: dict
    ) -> None:
        """422, nothing written, the value sent never repeated."""
        response = _post(client, user_id, **fields)

        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", next(iter(fields))]
        assert "runing" not in response.text
        assert not repo.sessions

    @pytest.mark.parametrize(
        "fields",
        [
            {"date": "2000-01-01"},
            {"duration_min": 1440, "hr_mean": 250, "rpe": 10, "notes": "a" * 1000},
            {"duration_min": 0.5, "hr_mean": 30, "rpe": 0},
        ],
    )
    def test_limits_are_accepted(
        self, client: TestClient, user_id: str, fields: dict
    ) -> None:
        """The bounds themselves are valid; an effort of 0 is a value."""
        body = _post(client, user_id, **fields).json()

        assert {name: body[name] for name in fields} == fields
        assert body["missing"] == ([] if "rpe" in fields else ["rpe"])

    def test_blank_notes(self, client: TestClient, user_id: str) -> None:
        """Blank notes are no notes."""
        assert _post(client, user_id, notes=" \n ").json()["notes"] is None

    @pytest.mark.parametrize("path", [_URL, _PREVIEW])
    def test_future_date(self, client: TestClient, user_id: str, path: str) -> None:
        """Same tolerance as the import: no time zone is known."""
        today = datetime.now(UTC).date()

        refused = _post(client, user_id, path, date=str(today + timedelta(days=2)))

        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == "future_date"
        assert _post(client, user_id, path, date=str(today)).status_code < 300

    @pytest.mark.parametrize("path", [_URL, _PREVIEW])
    def test_without_profile(
        self, client: TestClient, user_id: str, repo, path: str
    ) -> None:
        """The load method must have been chosen."""
        repo.profiles.clear()

        response = _post(client, user_id, path)

        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "profile_required"
        assert not repo.sessions


class TestLoad:
    """The load, by the method of the profile only."""

    def test_banister(self, client: TestClient, user_id: str, repo) -> None:
        """Same value as cardiolab, with the heart rates of the profile."""
        _set_profile(repo, user_id, "banister", hr_max=185, hr_rest=50, sex="female")

        body = _post(client, user_id, hr_mean=140).json()

        assert body["load_method"] == "banister"
        assert body["load"] == session_load(
            "banister", 60, hr_mean=140, hr_max=185, hr_rest=50, sex="female"
        )

    def test_estimated_hr_max_is_not_used(
        self, client: TestClient, user_id: str, repo
    ) -> None:
        """The birth year is known, yet the HRmax counts as missing."""
        _set_profile(repo, user_id, "banister", hr_rest=50)

        body = _post(client, user_id, rpe=6).json()

        assert body["load"] is None
        assert body["missing"] == ["hr_mean", "hr_max"]

    def test_morning_readiness(self, client: TestClient, user_id: str, repo) -> None:
        """``hrv``: pending until the measurement of the day is imported."""
        _set_profile(repo, user_id, "hrv")
        created = _post(client, user_id, rpe=6, hr_mean=140).json()
        assert (created["load"], created["missing"]) == (None, ["readiness"])

        assert _send(client, user_id, date=_DAY).status_code == 201

        found = _get(client, user_id, f"/{created['id']}").json()
        assert found["load"] == session_load("hrv", 60, readiness=50)
        assert found["missing"] == []

    def test_measurement_already_there(
        self, client: TestClient, user_id: str, repo
    ) -> None:
        """Only the score of the same day and of the main protocol counts."""
        _set_profile(repo, user_id, "hrv")
        repo.features[(user_id, _DAY)] = HRVFeatures(date=_DAY, score=30.0)

        same_day = _post(client, user_id).json()
        other_day = _post(client, user_id, date="2026-01-06").json()
        repo.profiles[user_id]["primary_protocol"] = "orthostatic"
        other_protocol = _post(client, user_id, duration_min=30).json()

        assert same_day["load"] == session_load("hrv", 60, readiness=30)
        assert other_day["load"] is other_protocol["load"] is None

    def test_preview_is_the_recorded_load(
        self, client: TestClient, user_id: str, repo
    ) -> None:
        """Same answer as the creation, nothing written, no lock taken."""
        preview = _post(client, user_id, _PREVIEW, rpe=4)

        assert preview.status_code == 200
        assert preview.json() == {"load": 240, "load_method": "rpe", "missing": []}
        assert not repo.sessions
        assert repo.locks == 0
        assert _post(client, user_id, rpe=4).json()["load"] == 240
        pending = _post(client, user_id, _PREVIEW).json()
        assert pending == {"load": None, "load_method": "rpe", "missing": ["rpe"]}


class TestRead:
    """GET /v1/workouts and /v1/workouts/{id}."""

    def test_list(self, client: TestClient, user_id: str) -> None:
        """Most recent day first; on the same day, the last recorded first."""
        for day, sport in (("04", "trail"), ("06", "yoga"), ("06", "running")):
            _post(client, user_id, date=f"2026-01-{day}", sport=sport)

        body = _get(client, user_id).json()

        assert [(w["date"][-1], w["sport"]) for w in body["items"]] == [
            ("6", "running"),
            ("6", "yoga"),
            ("4", "trail"),
        ]
        assert (body["total"], body["limit"], body["offset"]) == (3, 30, 0)
        page = _get(client, user_id, limit=1, offset=1).json()
        assert [w["sport"] for w in page["items"]] == ["yoga"]
        assert page["total"] == 3

    def test_filters(self, client: TestClient, user_id: str) -> None:
        """Period included, sport, and with or without a load."""
        for day in range(1, 6):
            _post(
                client,
                user_id,
                date=f"2026-01-0{day}",
                sport="trail" if day == 3 else "running",
                rpe=5 if day % 2 else None,
            )

        def days(**params) -> list[int]:
            items = _get(client, user_id, **params).json()["items"]
            return [int(w["date"][-1]) for w in items]

        assert days(**{"from": "2026-01-02", "to": "2026-01-04"}) == [4, 3, 2]
        assert days(sport="trail") == [3]
        assert days(pending="true") == [4, 2]
        assert days(pending="false") == [5, 3, 1]
        assert days(sport="yoga") == []

    def test_refused_filters(self, client: TestClient, user_id: str) -> None:
        """422 for a reversed period, an unknown sport or too large a page."""
        reversed_period = _get(
            client, user_id, **{"from": "2026-01-02", "to": "2026-01-01"}
        )
        assert reversed_period.status_code == 422
        assert reversed_period.json()["detail"]["code"] == "invalid_period"
        assert _get(client, user_id, sport="runing").status_code == 422
        assert _get(client, user_id, limit=101).status_code == 422

    def test_missing_data_of_each_pending_one(
        self, client: TestClient, user_id: str, repo
    ) -> None:
        """Only pending workouts need something; the stored load is not changed."""
        _set_profile(repo, user_id, "hrv")
        repo.features[(user_id, _DAY)] = HRVFeatures(date=_DAY, score=30.0)
        _post(client, user_id)
        _post(client, user_id, date="2026-01-06")
        repo.features[(user_id, _DAY)].score = 90.0

        pending, computed = _get(client, user_id).json()["items"]

        assert (pending["load"], pending["missing"]) == (None, ["readiness"])
        assert computed["load"] == session_load("hrv", 60, readiness=30)

    def test_old_workout(self, client: TestClient, user_id: str, repo) -> None:
        """Recorded before the API, without most fields nor a profile: readable."""
        workout_id = repo.save_training_session(user_id, _DAY, created_at=None)
        assert _get(client, user_id, f"/{workout_id}").json()["missing"] == [
            "duration_min",
            "rpe",
        ]
        repo.profiles.clear()

        (item,) = _get(client, user_id).json()["items"]

        assert item["id"] == workout_id
        assert item["sport"] is item["duration_min"] is item["load_method"] is None
        assert item["missing"] == []


class TestUpdate:
    """PATCH /v1/workouts/{id}."""

    def test_only_the_fields_sent(self, client: TestClient, user_id: str, repo) -> None:
        """The others are kept and the load is computed again."""
        created = _post(client, user_id, rpe=6, notes="Plat", hr_mean=140).json()

        updated = _patch(client, user_id, created["id"], duration_min=90)

        assert updated.status_code == 200
        assert updated.json() == created | {"duration_min": 90, "load": 540}
        assert _recorded(client, user_id, created["id"]) == updated.json()
        assert repo.locks == 2

    def test_null_clears(self, client: TestClient, user_id: str) -> None:
        """Without the effort, the load is pending again."""
        created = _post(client, user_id, rpe=6, notes="Plat", hr_mean=140).json()

        body = _patch(
            client, user_id, created["id"], rpe=None, notes=None, hr_mean=None
        ).json()

        assert body["rpe"] is body["notes"] is body["hr_mean"] is body["load"] is None
        assert body["missing"] == ["rpe"]

    def test_date_changes_the_readiness(
        self, client: TestClient, user_id: str, repo
    ) -> None:
        """``hrv``: the load follows the score of the new day."""
        _set_profile(repo, user_id, "hrv")
        for day, score in (("05", 30.0), ("06", 80.0)):
            key = f"2026-01-{day}"
            repo.features[(user_id, key)] = HRVFeatures(date=key, score=score)
        created = _post(client, user_id).json()

        body = _patch(client, user_id, created["id"], date="2026-01-06").json()

        assert body["date"] == "2026-01-06"
        assert body["load"] == session_load("hrv", 60, readiness=80) != created["load"]

    @pytest.mark.parametrize(
        "fields",
        [{"date": None}, {"sport": None}, {"duration_min": None}, {"rpe": 11}],
    )
    def test_invalid(self, client: TestClient, user_id: str, fields: dict) -> None:
        """Required fields cannot be cleared; the limits are the same."""
        created = _post(client, user_id, rpe=6).json()

        assert _patch(client, user_id, created["id"], **fields).status_code == 422
        assert _recorded(client, user_id, created["id"]) == created

    def test_future_date(self, client: TestClient, user_id: str) -> None:
        """A workout cannot be moved to a day to come."""
        created = _post(client, user_id).json()
        later = str(date.today() + timedelta(days=3))

        response = _patch(client, user_id, created["id"], date=later)

        assert response.json()["detail"]["code"] == "future_date"

    def test_without_profile(self, client: TestClient, user_id: str, repo) -> None:
        """409, nothing changed: the load could not follow."""
        created = _post(client, user_id, rpe=6).json()
        repo.profiles.clear()

        response = _patch(client, user_id, created["id"], duration_min=90)

        assert response.json()["detail"]["code"] == "profile_required"
        assert repo.sessions[user_id][0]["duration_min"] == 60


def test_delete(client: TestClient, user_id: str, repo: FakeHRVRepository) -> None:
    """204, then the workout does not exist any more."""
    created = _post(client, user_id).json()
    kept = _post(client, user_id, sport="yoga").json()
    path = f"{_URL}/{created['id']}"

    assert client.delete(path, headers=auth_headers(user_id)).status_code == 204

    assert client.delete(path, headers=auth_headers(user_id)).status_code == 404
    assert _get(client, user_id).json()["items"] == [kept]


_ROUTES = [
    ("POST", "", True),
    ("POST", "/load-preview", False),
    ("GET", "", False),
    ("GET", "/{id}", False),
    ("PATCH", "/{id}", True),
    ("DELETE", "/{id}", False),
]


def _call(client: TestClient, user_id: str | None, method: str, path: str, wid: str):
    return client.request(
        method,
        _URL + path.format(id=wid),
        json=_RUN if method in ("POST", "PATCH") else None,
        headers=auth_headers(user_id) if user_id else {},
    )


@pytest.mark.parametrize(("method", "path", "writes"), _ROUTES)
class TestAccess:
    """Who may use each route."""

    def test_refused_accounts(
        self, client: TestClient, user_id: str, stores: tuple, method, path, writes
    ) -> None:
        """No token, closed feature, account not approved."""
        accounts, _, features = stores
        wid = str(uuid.uuid4())
        assert _call(client, None, method, path, wid).status_code == 401

        features.features["training.sessions"] = make_feature(
            "training.sessions", FeatureState.OFF
        )
        response = _call(client, user_id, method, path, wid)
        assert response.json()["detail"]["code"] == "feature_disabled"

        accounts.accounts[user_id] = make_account(
            user_id, status=AccountStatus.SUSPENDED
        )
        response = _call(client, user_id, method, path, wid)
        assert response.json()["detail"]["code"] == "account_suspended"

    def test_agreements(
        self, client: TestClient, user_id: str, stores: tuple, method, path, writes
    ) -> None:
        """Needed to write a workout, not to read or delete one's own."""
        wid = _post(client, user_id).json()["id"]
        stores[1].rows[user_id] = []

        response = _call(client, user_id, method, path, wid)

        if writes:
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "consent_required"
        else:
            assert response.status_code in (200, 204)

    def test_database_down(
        self, client: TestClient, user_id: str, monkeypatch, method, path, writes
    ) -> None:
        """503, without any detail of the error."""

        def refuse():
            raise psycopg2.OperationalError("secret-host")

        monkeypatch.setattr(workouts, "get_repository", refuse)

        response = _call(client, user_id, method, path, str(uuid.uuid4()))

        assert response.status_code == 503
        assert "secret-host" not in response.text


@pytest.mark.parametrize("method", ["GET", "PATCH", "DELETE"])
def test_workout_of_another_user(
    client: TestClient, user_id: str, stores: tuple, repo, method: str
) -> None:
    """Same 404 as an unknown one, and nothing changed."""
    other = str(uuid.uuid4())
    workout_id = repo.save_training_session(other, _DAY, duration_min=45.0)
    before = dict(repo.sessions[other][0])

    found = _call(client, user_id, method, "/{id}", workout_id)
    unknown = _call(client, user_id, method, "/{id}", str(uuid.uuid4()))

    assert found.status_code == unknown.status_code == 404
    assert found.json() == unknown.json()
    assert found.json()["detail"]["code"] == "workout_not_found"
    assert repo.sessions[other] == [before]
