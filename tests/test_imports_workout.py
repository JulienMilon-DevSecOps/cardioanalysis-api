"""Unit tests of the import of a workout: POST /v1/imports/workout (IMP-61 to 67)."""

import glob
import random
import tempfile
from datetime import UTC, datetime, timedelta

import pytest
from cardiolab.analytics.training_load import session_load
from fastapi.testclient import TestClient

from app.services import imports
from app.services.features import FeatureState
from app.services.profile import ProfileValues
from tests.fakes import FakeHRVRepository
from tests.fit_files import START, fit_file
from tests.tokens import auth_headers

_URL = "/v1/imports/workout"
_DAY = "2026-01-15"
_RUN = fit_file([], sport="running", hr=142, duration=3690)


@pytest.fixture(autouse=True)
def _profile(repo: FakeHRVRepository, user_id: str) -> None:
    values = ProfileValues(load_method="banister", hr_max=188, hr_rest=52)
    repo.profiles[user_id] = {**vars(values), "hr_max_source": "provided"}


def _import(client: TestClient, user_id: str, content: bytes = _RUN, **fields):
    return client.post(
        _URL,
        files={"file": ("jane-run.fit", content)},
        data={"date": _DAY} | fields,
        headers=auth_headers(user_id),
    )


def _code(response) -> str:
    return response.json()["detail"]["code"]


class TestRecorded:
    """What is written."""

    def test_values_of_the_file(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """201, address and load; the peak is stored, the file name is not."""
        response = _import(client, user_id)

        assert response.status_code == 201
        body = response.json()
        assert response.headers["location"] == f"/v1/workouts/{body['id']}"
        assert body.pop("created_at")
        load = session_load("banister", 61.5, hr_mean=142, hr_max=188, hr_rest=52)
        assert body == {
            "id": body["id"],
            "date": _DAY,
            "sport": "running",
            "duration_min": 61.5,
            "hr_mean": 142,
            "rpe": None,
            "notes": None,
            "source": "file",
            "start_time": "2026-01-15T06:30:00Z",
            "load": load,
            "load_method": "banister",
            "missing": [],
        }
        (row,) = repo.sessions[user_id]
        assert (row["start_time"], row["hr_peak"]) == (START, 142)
        assert "jane" not in str(row) + response.text
        assert repo.raw == {}
        assert repo.locks == 1

    def test_corrected_values(self, client: TestClient, user_id: str) -> None:
        """The user's values replace those of the file; the day is theirs."""
        fields = {
            "date": "2026-01-14",
            "sport": "trail",
            "duration_min": 55,
            "hr_mean": 138.5,
            "rpe": 0,
            "notes": "Côte\nvent",
        }

        body = _import(client, user_id, **fields).json()

        assert {name: body[name] for name in fields} == fields
        assert body["load"] == session_load(
            "banister", 55, hr_mean=138.5, hr_max=188, hr_rest=52
        )

    def test_without_the_pauses(self, client: TestClient, user_id: str) -> None:
        """One hour out, 45 minutes of it on the watch's timer."""
        content = fit_file([], sport="running", duration=3600, timer=2700)

        assert _import(client, user_id, content).json()["duration_min"] == 45

    def test_without_heart_rate(self, client: TestClient, user_id: str) -> None:
        """Recorded, pending."""
        body = _import(client, user_id, fit_file([], sport="cycling", hr=0)).json()

        assert (body["hr_mean"], body["load"]) == (None, None)
        assert body["missing"] == ["hr_mean"]

    @pytest.mark.parametrize("sport", [None, "training", "rock_climbing"])
    def test_activity_without_a_known_sport(
        self, client: TestClient, user_id: str, sport: str | None
    ) -> None:
        """« Other », which the user may correct."""
        content = fit_file([], sport=sport)

        assert _import(client, user_id, content).json()["sport"] == "other"

    def test_long_workout(self, client: TestClient, user_id: str) -> None:
        """More beats than a measurement may have: recorded."""
        rng = random.Random(1)  # noqa: S311 — not cryptographic
        beats = [float(rng.randint(380, 420)) for _ in range(imports.MAX_LINES + 1)]

        response = _import(client, user_id, fit_file(beats, sport="running"))

        assert response.status_code == 201


class TestDuplicates:
    """Same file, or same workout entered by hand."""

    def test_same_file(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Final, even moved to another day or confirmed; free once deleted."""
        first = _import(client, user_id).json()
        headers = auth_headers(user_id)
        first = client.patch(
            f"/v1/workouts/{first['id']}", json={"date": "2026-01-14"}, headers=headers
        ).json()

        for fields in ({}, {"allow_duplicate": "true"}):
            refused = _import(client, user_id, **fields)
            assert refused.status_code == 409
            assert _code(refused) == "workout_already_imported"
            assert refused.json()["detail"]["workout"] == first
        assert len(repo.sessions[user_id]) == 1

        client.delete(f"/v1/workouts/{first['id']}", headers=headers)
        assert _import(client, user_id).status_code == 201

    def test_entered_by_hand(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Same day and sport, whatever the duration: to be confirmed."""
        typed = client.post(
            "/v1/workouts",
            json={"date": _DAY, "sport": "running", "duration_min": 60},
            headers=auth_headers(user_id),
        ).json()

        refused = _import(client, user_id)

        assert refused.status_code == 409
        assert _code(refused) == "workout_exists"
        assert refused.json()["detail"]["workout"] == typed
        assert _import(client, user_id, allow_duplicate="true").status_code == 201
        assert len(repo.sessions[user_id]) == 2

    @pytest.mark.parametrize(
        "other",
        [
            {"fields": {"date": "2026-01-14"}},
            {"fields": {"sport": "trail"}},
            {"start": START + timedelta(hours=8)},
        ],
    )
    def test_another_workout(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository, other: dict
    ) -> None:
        """Another day or sport than the typed one, or a second file that day."""
        if "start" in other:
            assert _import(client, user_id).status_code == 201
        else:
            repo.save_training_session(user_id, _DAY, sport_type="running")
        content = fit_file(
            [], sport="running", start=other.get("start", START), duration=1800
        )

        response = _import(client, user_id, content, **other.get("fields", {}))

        assert response.status_code == 201


class TestRefusals:
    """Nothing is written."""

    @pytest.mark.parametrize(
        ("content", "fields", "status", "code"),
        [
            (b"800\n" * 330, {}, 422, "unsupported_format"),
            (_RUN[:300], {}, 422, "unreadable_file"),
            (fit_file([800.0] * 330, records=False), {}, 422, "unreadable_file"),
            (_RUN + b"\0" * imports.FIT_MAX_BYTES, {}, 413, "file_too_large"),
            (fit_file([], duration=0), {}, 422, "recording_too_short"),
            (fit_file([], duration=90_000, step=9000), {}, 422, "recording_too_long"),
            (_RUN, {"date": "2099-01-01"}, 422, "future_date"),
        ],
    )
    def test_codes(self, client, user_id, repo, content, fields, status, code) -> None:
        """The same codes as the other imports."""
        response = _import(client, user_id, content, **fields)

        assert (response.status_code, _code(response)) == (status, code)
        assert not repo.sessions

    def test_duration_sent_instead(self, client: TestClient, user_id: str) -> None:
        """A file without a usable duration is accepted with the user's one."""
        content = fit_file([], sport="running", duration=0)

        response = _import(client, user_id, content, duration_min=45)

        assert response.json()["duration_min"] == 45

    @pytest.mark.parametrize(
        "fields",
        [
            {"date": "1999-12-31"},
            {"date": ""},
            {"sport": "runing"},
            {"duration_min": 0},
            {"duration_min": 1441},
            {"hr_mean": 29},
            {"rpe": 11},
            {"notes": "a\u202eb"},
        ],
    )
    def test_invalid_field(self, client, user_id, repo, fields: dict) -> None:
        """Same limits as a workout entered by hand."""
        response = _import(client, user_id, **fields)

        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", next(iter(fields))]
        assert not repo.sessions

    def test_without_profile(self, client, user_id, repo) -> None:
        """The load method must have been chosen."""
        repo.profiles.clear()

        response = _import(client, user_id)

        assert (response.status_code, _code(response)) == (409, "profile_required")

    @pytest.mark.parametrize("closed", ["import.garmin_fit", "training.sessions"])
    def test_closed_feature(self, client, user_id, stores, repo, closed) -> None:
        """Both features are needed."""
        stores[2].set_state(closed, FeatureState.OFF, actor_id="a")

        response = _import(client, user_id)

        assert (response.status_code, _code(response)) == (403, "feature_disabled")
        assert not repo.sessions

    def test_agreement_missing(self, client, user_id, stores, repo) -> None:
        """A workout is health data."""
        stores[1].rows[user_id] = []

        assert _code(_import(client, user_id)) == "consent_required"
        assert not repo.sessions

    def test_without_token(self, client: TestClient) -> None:
        """No token → 401."""
        assert client.post(_URL).status_code == 401

    def test_random_damage(self, client, user_id) -> None:
        """Bytes changed at random: recorded or refused, never a server error."""
        rng = random.Random(3)  # noqa: S311 — not cryptographic
        statuses = set()
        for _ in range(100):
            damaged = bytearray(_RUN)
            for _ in range(rng.randint(1, 8)):
                damaged[rng.randrange(14, len(damaged))] = rng.randrange(256)
            statuses.add(_import(client, user_id, bytes(damaged)).status_code)

        assert statuses <= {201, 409, 422}


@pytest.mark.parametrize("content", [_RUN, _RUN[:300]])
def test_file_erased_and_reader_released(client, user_id, content) -> None:
    """After a success as after an error."""
    _import(client, user_id, content)

    assert glob.glob(f"{tempfile.gettempdir()}/recording-*") == []
    assert imports._fit_slot.acquire(timeout=0)
    imports._fit_slot.release()


def test_reader_busy(client, user_id, repo, monkeypatch) -> None:
    """503 with the time to wait; nothing is written."""
    monkeypatch.setattr(imports, "FIT_WAIT_SEC", 0.01)
    assert imports._fit_slot.acquire(timeout=1)
    try:
        response = _import(client, user_id)
    finally:
        imports._fit_slot.release()

    assert (response.status_code, _code(response)) == (503, "import_busy")
    assert not repo.sessions


def test_today(client: TestClient, user_id: str) -> None:
    """A workout of the day is not in the future."""
    now = datetime.now(UTC).replace(microsecond=0)

    response = _import(
        client, user_id, fit_file([], sport="running", start=now), date=str(now.date())
    )

    assert response.status_code == 201
