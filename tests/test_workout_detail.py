"""Unit tests of the detail of a workout: explanation, effect, scores (ENT-29 to 33)."""

import uuid
from datetime import date, timedelta

import pytest
from cardiolab.analytics.training_load import explain_session_load, session_effect
from cardiolab.protocols.resting import HRVFeatures
from fastapi.testclient import TestClient

from app.routers import training_load
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_feature
from tests.test_workouts import _get, _post, _set_profile
from tests.tokens import auth_headers

_DAY = date(2026, 1, 5)
_NEXT = _DAY + timedelta(days=1)


@pytest.fixture(autouse=True)
def _ready(repo: FakeHRVRepository, user_id: str, stores: tuple) -> None:
    _set_profile(repo, user_id, "rpe")
    stores[2].features["readiness"] = make_feature("readiness", FeatureState.ALL)


def _detail(client: TestClient, user_id: str, workout_id: str) -> dict:
    response = _get(client, user_id, f"/{workout_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _score(repo, user_id, day: date, score: float) -> None:
    repo.features[(user_id, str(day))] = HRVFeatures(
        date=str(day), rmssd=50.0, ln_rmssd=3.9, mean_hr=55.0, score=score
    )


class TestExplanation:
    """Where the load comes from."""

    @pytest.mark.parametrize(
        ("method", "profile", "fields", "inputs"),
        [
            ("rpe", {}, {"rpe": 4}, {"rpe": 4}),
            ("hrv", {}, {}, {"readiness": 40.0}),
            (
                "banister",
                {"hr_max": 185, "hr_rest": 56, "sex": "female"},
                {"hr_mean": 125},
                {"hr_mean": 125, "hr_max": 185, "hr_rest": 56, "sex": "female"},
            ),
            (
                "banister",
                {"hr_max": 185, "hr_rest": 56},
                {"hr_mean": 125},
                {"hr_mean": 125, "hr_max": 185, "hr_rest": 56, "sex": None},
            ),
        ],
    )
    def test_same_as_cardiolab(
        self, client, user_id, repo, method, profile, fields, inputs
    ) -> None:
        """Every method; the explanation gives the recorded load."""
        _set_profile(repo, user_id, method, **profile)
        _score(repo, user_id, _DAY, 40.0)
        created = _post(client, user_id, **fields).json()

        found = _detail(client, user_id, created["id"])["load_explanation"]

        expected = explain_session_load(method, 60, **inputs).to_dict()
        assert found == expected | {"matches_load": True}
        assert found["load"] == created["load"]

    def test_pending(self, client, user_id) -> None:
        """What is there, what is missing; no effect."""
        created = _post(client, user_id).json()

        body = _detail(client, user_id, created["id"])

        found = body["load_explanation"]
        assert (found["load"], found["matches_load"]) == (None, True)
        assert (found["inputs"], found["missing"]) == ({"duration_min": 60}, ["rpe"])
        assert body["effect"] is None
        assert {name: body[name] for name in created} == created

    @pytest.mark.parametrize("trimp", [200.0, None])
    def test_other_recorded_load(self, client, user_id, repo, trimp) -> None:
        """Recorded with other values: said, and the recorded load is given."""
        workout_id = repo.save_training_session(
            user_id, str(_DAY), duration_min=60, rpe=5, trimp=trimp
        )

        body = _detail(client, user_id, workout_id)

        assert body["load"] == trimp
        assert body["load_explanation"]["load"] == 300
        assert body["load_explanation"]["matches_load"] is False

    @pytest.mark.parametrize("trimp", [200.0, None])
    def test_impossible_old_value(self, client, user_id, repo, trimp) -> None:
        """No explanation rather than an error."""
        _set_profile(repo, user_id, "banister", hr_max=185, hr_rest=56)
        workout_id = repo.save_training_session(
            user_id, str(_DAY), duration_min=60, hr_mean=-5.0, rpe=50, trimp=trimp
        )
        explanations = []
        for method in ("banister", "rpe"):
            repo.profiles[user_id]["load_method"] = method
            explanations.append(
                _detail(client, user_id, workout_id)["load_explanation"]
            )

        assert None in explanations

    def test_without_profile(self, client, user_id, repo) -> None:
        """The effect does not need one."""
        workout_id = repo.save_training_session(user_id, str(_DAY), trimp=100.0)
        repo.profiles.clear()

        body = _detail(client, user_id, workout_id)

        assert body["load_explanation"] is None
        assert body["effect"]["after"]["atl"] > body["effect"]["before"]["atl"]


class TestEffect:
    """The same day without and with the workout."""

    def test_difference_of_the_curves(self, client, user_id, repo, monkeypatch) -> None:
        """As /v1/training-load with and without its load; two that day."""
        monkeypatch.setattr(training_load, "get_repository", lambda: repo)
        for offset in range(0, 60, 2):
            day = str(_DAY - timedelta(days=offset))
            repo.save_training_session(user_id, day, duration_min=60, trimp=80.0)
        repo.save_training_session(user_id, str(_NEXT), trimp=500.0)
        workout_id = repo.save_training_session(user_id, str(_DAY), trimp=150.0)

        def state() -> dict:
            url = f"/v1/training-load?from={_DAY}&to={_DAY}"
            headers = auth_headers(user_id)
            (point,) = client.get(url, headers=headers).json()["items"]
            return {k: v for k, v in point.items() if k not in ("date", "load")}

        effect = _detail(client, user_id, workout_id)["effect"]

        assert effect["after"] == state()
        assert effect["after"]["zone"] is not None
        row = next(s for s in repo.sessions[user_id] if s["activity_id"] == workout_id)
        row["trimp"] = 0.0
        assert effect["before"] == pytest.approx(state())

    def test_first_42_days(self, client, user_id, repo) -> None:
        """Fatigue and fitness, no freshness in %."""
        workout_id = repo.save_training_session(user_id, str(_DAY), trimp=100.0)

        effect = _detail(client, user_id, workout_id)["effect"]

        expected = session_effect(repo.sessions[user_id], workout_id).to_dict()
        assert effect == {"before": expected["before"], "after": expected["after"]}
        assert effect["after"]["form_pct"] is effect["after"]["zone"] is None


class TestReadiness:
    """Scores of the morning and of the next one."""

    def test_scores(self, client, user_id, repo) -> None:
        """Stored scores; a later measurement is not the next day."""
        created = _post(client, user_id, rpe=5).json()
        nothing = {"day": None, "next_day": None}
        _score(repo, user_id, _DAY + timedelta(days=2), 90.0)
        assert _detail(client, user_id, created["id"])["readiness"] == nothing

        _score(repo, user_id, _DAY, 66.0)
        _score(repo, user_id, _NEXT, 20.0)

        assert _detail(client, user_id, created["id"])["readiness"] == {
            "day": {
                "date": str(_DAY),
                "score": 66.0,
                "zone": "excellent_recovery",
                "personal": False,
            },
            "next_day": {
                "date": str(_NEXT),
                "score": 20.0,
                "zone": "high_fatigue",
                "personal": False,
            },
        }

    def test_feature_off(self, client, user_id, repo, stores) -> None:
        """Hidden; the rest of the detail is there."""
        _score(repo, user_id, _DAY, 66.0)
        created = _post(client, user_id, rpe=5).json()
        stores[2].set_state("readiness", FeatureState.OFF, actor_id="a")

        body = _detail(client, user_id, created["id"])

        assert body["readiness"] is None
        assert body["load_explanation"]["load"] == 300


def test_not_found(client, user_id, repo) -> None:
    """Unknown, or of someone else: the same answer."""
    theirs = repo.save_training_session(str(uuid.uuid4()), str(_DAY), trimp=1.0)

    answers = [_get(client, user_id, f"/{i}") for i in (theirs, uuid.uuid4())]

    assert [a.status_code for a in answers] == [404, 404]
    assert answers[0].json() == answers[1].json()
