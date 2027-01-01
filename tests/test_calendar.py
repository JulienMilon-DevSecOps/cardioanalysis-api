"""Unit tests of the calendar: GET /v1/calendar (ENT-34 to 38)."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import psycopg2
import pytest
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.signals.quality import SignalQuality
from fastapi.testclient import TestClient

from app.routers import calendar
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_feature
from tests.tokens import auth_headers

_URL = "/v1/calendar"
_START = date(2026, 1, 1)


@dataclass
class _Test:
    """The part of an orthostatic test the calendar reads."""

    date: str
    readiness_score: float


@pytest.fixture(autouse=True)
def _open(
    monkeypatch: pytest.MonkeyPatch, repo: FakeHRVRepository, stores: tuple
) -> None:
    monkeypatch.setattr(calendar, "get_repository", lambda: repo)
    stores[2].features["readiness"] = make_feature("readiness", FeatureState.ALL)


def _day(offset: int) -> str:
    return str(_START + timedelta(days=offset))


def _rest(repo, user_id: str, *offsets: int, score: float | None = 50.0, **fields):
    for offset in offsets:
        repo.features[(user_id, _day(offset))] = HRVFeatures(
            date=_day(offset), score=score, **fields
        )


def _ask(client: TestClient, user_id: str, first: int, last: int):
    return client.get(
        _URL,
        params={"from": _day(first), "to": _day(last)},
        headers=auth_headers(user_id),
    )


def _get(client: TestClient, user_id: str, first: int = 0, last: int = 6) -> dict:
    response = _ask(client, user_id, first, last)
    assert response.status_code == 200, response.text
    return response.json()


class TestDays:
    """What each day holds."""

    def test_nothing(self, client, user_id) -> None:
        """Every day is there; no share without a measurement."""
        body = _get(client, user_id, 0, 2)

        empty = {"measurements": [], "score": None, "zone": None, "workouts": []}
        assert body == {
            "regularity": {
                "measured_days": 0,
                "counted_days": 0,
                "measured_pct": None,
            },
            "days": [{"date": _day(i), **empty} for i in range(3)],
        }

    def test_score_of_the_main_measurement(self, client, user_id, repo) -> None:
        """Both types are shown, one score."""
        _rest(repo, user_id, 0, 1, score=75.0)
        for offset in (1, 2):
            repo.orthostatic[(user_id, _day(offset))] = _Test(_day(offset), 20.0)

        def found() -> list[tuple]:
            days = _get(client, user_id, 0, 2)["days"]
            return [(d["measurements"], d["score"], d["zone"]) for d in days]

        assert found() == [
            (["resting"], 75.0, "excellent_recovery"),
            (["resting", "orthostatic"], 75.0, "excellent_recovery"),
            (["orthostatic"], None, None),
        ]
        repo.profiles[user_id] = {"primary_protocol": "orthostatic"}
        assert [score for _, score, _ in found()] == [None, 20.0, 20.0]

    def test_poor_signal_counts(self, client, user_id, repo) -> None:
        """Measured all the same, even without a score."""
        poor = SignalQuality("poor", 40.0, True, 300, 300)
        _rest(repo, user_id, 0, score=None, quality=poor)

        body = _get(client, user_id, 0, 0)

        assert body["days"][0]["measurements"] == ["resting"]
        assert body["days"][0]["score"] is None
        assert body["regularity"]["measured_pct"] == 100

    def test_workouts(self, client, user_id, repo) -> None:
        """In the order of the day; pending and old ones are there."""
        ids = [
            repo.save_training_session(
                user_id,
                _day(1),
                sport_type=sport,
                duration_min=minutes,
                trimp=load,
                start_time=datetime(2026, 1, 2, hour, tzinfo=UTC),
            )
            for hour, sport, minutes, load in (
                (18, "cycling", 90.0, 200.0),
                (7, "running", 40.0, None),
            )
        ]
        old = repo.save_training_session(user_id, _day(2))
        repo.save_training_session(user_id, _day(3), trimp=1.0)

        days = _get(client, user_id, 0, 2)["days"]

        assert [d["workouts"] for d in days] == [
            [],
            [
                {"id": ids[1], "sport": "running", "duration_min": 40, "load": None},
                {"id": ids[0], "sport": "cycling", "duration_min": 90, "load": 200},
            ],
            [{"id": old, "sport": None, "duration_min": None, "load": None}],
        ]


class TestRegularity:
    """Share of the measured mornings."""

    @pytest.mark.parametrize(
        ("offsets", "expected"),
        [
            ([-30, 0, 2], (2, 7, 200 / 7)),  # before the period: every day counts
            ([-30], (0, 7, 0.0)),
            ([3, 4, 6], (3, 4, 75.0)),  # during: from the first one
            ([6], (1, 1, 100.0)),
            ([9], (0, 0, None)),  # after
        ],
    )
    def test_from_the_first_measurement(
        self, client, user_id, repo, offsets, expected
    ) -> None:
        """Nobody is judged on the days before they began."""
        _rest(repo, user_id, *offsets)

        found = _get(client, user_id)["regularity"]

        assert tuple(found.values()) == pytest.approx(expected)

    def test_one_day_two_types(self, client, user_id, repo) -> None:
        """A day counts once; the other type may be the first measurement."""
        _rest(repo, user_id, 5)
        for offset in (3, 5):
            repo.orthostatic[(user_id, _day(offset))] = _Test(_day(offset), 50.0)

        found = _get(client, user_id)["regularity"]

        assert tuple(found.values()) == (2, 4, 50.0)


class TestAccess:
    """Who sees what."""

    def test_closed_features(self, client, user_id, repo, stores) -> None:
        """Hidden parts are null, the rest stays."""
        _rest(repo, user_id, 0)
        repo.save_training_session(user_id, _day(0), trimp=10.0)
        features = stores[2]

        features.set_state("readiness", FeatureState.OFF, actor_id="a")
        (day,) = _get(client, user_id, 0, 0)["days"]
        assert (day["score"], day["zone"], len(day["workouts"])) == (None, None, 1)

        features.set_state("readiness", FeatureState.ALL, actor_id="a")
        features.set_state("training.sessions", FeatureState.OFF, actor_id="a")
        body = _get(client, user_id, 0, 0)
        assert (body["days"][0]["score"], body["days"][0]["workouts"]) == (50, None)
        assert body["regularity"]["measured_days"] == 1

    def test_own_data_without_agreement(self, client, user_id, repo, stores) -> None:
        """Reading needs no agreement; someone else's data is not there."""
        before = _get(client, user_id)
        _rest(repo, "someone-else", 0, 1)
        repo.save_training_session("someone-else", _day(0), trimp=10.0)
        stores[1].rows[user_id] = []

        assert _get(client, user_id) == before

    def test_refusals(self, client, user_id, monkeypatch) -> None:
        """401, periods, 503."""
        url = f"{_URL}?from=2026-01-01&to=2026-01-02"
        headers = auth_headers(user_id)
        assert client.get(url).status_code == 401
        for query, code in (
            ("from=2026-01-02&to=2026-01-01", "invalid_period"),
            ("from=2024-01-01&to=2025-01-01", "period_too_long"),
            ("from=2099-01-01&to=2099-01-02", "future_date"),
        ):
            response = client.get(f"{_URL}?{query}", headers=headers)
            assert response.status_code == 422
            assert response.json()["detail"]["code"] == code
        assert client.get(f"{_URL}?from=2026-01-01", headers=headers).status_code == 422

        def down() -> None:
            raise psycopg2.OperationalError

        monkeypatch.setattr(calendar, "get_repository", down)
        assert client.get(url, headers=headers).status_code == 503

    def test_longest_period(self, client, user_id) -> None:
        """A leap year."""
        url = f"{_URL}?from=2024-01-01&to=2024-12-31"

        body = client.get(url, headers=auth_headers(user_id)).json()

        assert len(body["days"]) == 366
