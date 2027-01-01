"""Unit tests of the training load (ENT-20 to 28), checked against cardiolab."""

import math
import random
from datetime import UTC, date, datetime, timedelta

import psycopg2
import pytest
from cardiolab.analytics.training_load import (
    FORM_ZONES,
    TrainingLoad,
    form_zone,
    load_totals,
    weekly_load,
)
from fastapi.testclient import TestClient

from app.routers import training_load
from app.services.features import FeatureState
from app.services.profile import ProfileValues
from tests.fakes import FakeHRVRepository
from tests.tokens import auth_headers

_URL = "/v1/training-load"
_START = date(2025, 10, 1)  # a Wednesday
_ROUTES = [
    f"{_URL}?from=2025-10-01&to=2025-10-31",
    f"{_URL}/summary?date=2025-10-31",
    f"{_URL}/weekly?from=2025-10-01&to=2025-10-31",
]
_NOTHING = {"load": 0.0, "duration_min": 0.0, "sessions": 0, "pending": 0}


@pytest.fixture(autouse=True)
def _store(
    monkeypatch: pytest.MonkeyPatch, repo: FakeHRVRepository, user_id: str
) -> None:
    monkeypatch.setattr(training_load, "get_repository", lambda: repo)
    values = ProfileValues(load_method="rpe")
    repo.profiles[user_id] = {**vars(values), "hr_max_source": "provided"}


def _day(offset: int) -> str:
    return str(_START + timedelta(days=offset))


def _add(repo, user_id, offset, load=50.0, sport="running", minutes=60.0) -> None:
    repo.save_training_session(
        user_id, _day(offset), sport_type=sport, duration_min=minutes, trimp=load
    )


def _season(repo: FakeHRVRepository, user_id: str, days: int = 120) -> list[dict]:
    """Irregular workouts: rest days, two a day, pending, without a sport."""
    rng = random.Random(5)  # noqa: S311 — not cryptographic
    _add(repo, user_id, 0)
    for offset in range(1, days):
        for _ in range(rng.choice([0, 0, 1, 1, 2])):
            _add(
                repo,
                user_id,
                offset,
                load=rng.choice([None, *[rng.uniform(20, 180)] * 6]),
                sport=rng.choice(["running", "cycling", "yoga", None]),
                minutes=rng.choice([None, 30.0, 61.5]),
            )
    return repo.load_training_sessions(user_id)


def _get(client: TestClient, user_id: str, path: str) -> dict:
    response = client.get(f"{_URL}{path}", headers=auth_headers(user_id))
    assert response.status_code == 200, response.text
    return response.json()


def _expected(series: TrainingLoad, i: int) -> dict:
    form = float(series.form[i])
    return {
        "date": series.dates[i],
        "load": series.trimp[i],
        "atl": series.atl[i],
        "ctl": series.ctl[i],
        "tsb": series.tsb[i],
        "form_pct": None if math.isnan(form) else form,
        "zone": form_zone(form),
    }


class TestDaily:
    """GET /v1/training-load."""

    @pytest.mark.parametrize(("first", "last"), [(0, 119), (70, 90), (100, 150)])
    def test_same_as_cardiolab(self, client, user_id, repo, first, last) -> None:
        """The whole history counts, even for a period that starts late."""
        series = TrainingLoad.from_sessions(_season(repo, user_id), until=_day(last))

        body = _get(client, user_id, f"?from={_day(first)}&to={_day(last)}")

        assert body["load_method"] == "rpe"
        assert body["items"] == [_expected(series, i) for i in range(first, last + 1)]

    def test_rest_days_and_start(self, client, user_id, repo) -> None:
        """Nothing before the first workout; then every day, fatigue going down."""
        _add(repo, user_id, 0, load=40.0)
        _add(repo, user_id, 0, load=30.0)
        _add(repo, user_id, 1, load=None)

        items = _get(client, user_id, f"?from={_day(-5)}&to={_day(3)}")["items"]

        assert [item["date"] for item in items] == [_day(i) for i in range(4)]
        assert [item["load"] for item in items] == [70, 0, 0, 0]
        atl = [item["atl"] for item in items]
        assert atl == sorted(atl, reverse=True)
        assert atl[-1] > 0

    def test_form_from_the_43rd_day(self, client, user_id, repo) -> None:
        """42 days without freshness in %, nor zone."""
        for offset in range(45):
            _add(repo, user_id, offset)

        items = _get(client, user_id, f"?from={_day(0)}&to={_day(44)}")["items"]

        known = [item["form_pct"] is not None for item in items]
        assert known == [False] * 42 + [True] * 3
        assert [item["zone"] is not None for item in items] == known

    def test_zones(self, client, user_id) -> None:
        """Five bounds of cardiolab, the last one open."""
        body = _get(client, user_id, f"?from={_day(0)}&to={_day(0)}")

        assert body["items"] == []
        assert [(z["min"], z["code"]) for z in body["zones"]] == [
            *FORM_ZONES,
            (None, "overload"),
        ]
        for zone in body["zones"][:-1]:
            assert form_zone(zone["min"] + 0.01) == zone["code"]
            assert form_zone(zone["min"]) != zone["code"]

    def test_later_workout_left_out(self, client, user_id, repo) -> None:
        """A workout after ``to`` neither adds days nor changes them."""
        _add(repo, user_id, 0)
        before = _get(client, user_id, f"?from={_day(0)}&to={_day(5)}")
        _add(repo, user_id, 9)

        assert _get(client, user_id, f"?from={_day(0)}&to={_day(5)}") == before


class TestSummary:
    """GET /v1/training-load/summary."""

    @pytest.mark.parametrize("offset", [20, 60, 119, 130])
    def test_same_as_cardiolab(self, client, user_id, repo, offset) -> None:
        """Last point of the curve, trend and totals."""
        sessions = _season(repo, user_id)
        series = TrainingLoad.from_sessions(sessions, until=_day(offset))
        series = series.between(end=_day(offset))

        assert _get(client, user_id, f"/summary?date={_day(offset)}") == {
            "date": _day(offset),
            "load_method": "rpe",
            "state": _expected(series, -1),
            "ctl_trend": series.summary()["ctl_trend"],
            "history_days": offset + 1,
            "min_history_days": 42,
            "last_7_days": load_totals(sessions, _day(offset)).to_dict(),
        }

    def test_trend_from_the_8th_day(self, client, user_id, repo) -> None:
        """Not « stable » while there is nothing to compare with."""
        _add(repo, user_id, 0)
        _add(repo, user_id, 7)

        trends = [
            _get(client, user_id, f"/summary?date={_day(i)}")["ctl_trend"]
            for i in (6, 7)
        ]

        assert trends == [None, "increasing"]

    def test_last_7_days(self, client, user_id, repo) -> None:
        """The day and the 6 before; a pending workout counts, without load."""
        for offset in (0, 1, 7):
            _add(repo, user_id, offset, load=10.0 if offset else 999.0)
        _add(repo, user_id, 5, load=None, minutes=30.0)

        body = _get(client, user_id, f"/summary?date={_day(7)}")

        assert body["last_7_days"] == {
            "load": 20.0,
            "duration_min": 150.0,
            "sessions": 3,
            "pending": 1,
        }

    def test_without_workout(self, client, user_id, repo) -> None:
        """No workout up to that day: nothing to show, not an error."""
        _add(repo, user_id, 3)
        repo.profiles.clear()

        assert _get(client, user_id, f"/summary?date={_day(2)}") == {
            "date": _day(2),
            "load_method": None,
            "state": None,
            "ctl_trend": None,
            "history_days": 0,
            "min_history_days": 42,
            "last_7_days": _NOTHING,
        }

    def test_today_by_default(self, client, user_id) -> None:
        """Today, in UTC."""
        before = datetime.now(UTC).date()
        found = date.fromisoformat(_get(client, user_id, "/summary")["date"])

        assert before <= found <= datetime.now(UTC).date()


class TestWeekly:
    """GET /v1/training-load/weekly."""

    def test_same_as_cardiolab(self, client, user_id, repo) -> None:
        """Every week, over the new year."""
        sessions = _season(repo, user_id)

        body = _get(client, user_id, f"/weekly?from={_day(0)}&to={_day(130)}")

        assert body == {
            "load_method": "rpe",
            "items": [w.to_dict() for w in weekly_load(sessions, _day(0), _day(130))],
        }
        assert "2025-12-29" in [w["week_start"] for w in body["items"]]

    def test_whole_weeks(self, client, user_id, repo) -> None:
        """Monday to Sunday, whatever the days asked; an empty week is there."""
        _add(repo, user_id, -2, load=10.0)  # Monday
        _add(repo, user_id, 4, load=None, sport=None)  # Sunday

        items = _get(client, user_id, f"/weekly?from={_day(0)}&to={_day(5)}")["items"]

        assert [(w["week_start"], w["week_end"]) for w in items] == [
            ("2025-09-29", "2025-10-05"),
            ("2025-10-06", "2025-10-12"),
        ]
        assert items[0]["total"]["sessions"] == 2
        assert items[0]["by_sport"]["running"]["load"] == 10
        assert items[0]["by_sport"]["other"]["pending"] == 1
        assert (items[1]["total"], items[1]["by_sport"]) == (_NOTHING, {})


class TestAccess:
    """Refusals shared by the routes."""

    @pytest.mark.parametrize("url", _ROUTES)
    def test_closed_or_unavailable(
        self, client, user_id, stores, monkeypatch, url
    ) -> None:
        """401, 403 without the feature, 503 without the database."""
        headers = auth_headers(user_id)
        assert client.get(url).status_code == 401

        def down() -> None:
            raise psycopg2.OperationalError

        monkeypatch.setattr(training_load, "get_repository", down)
        assert client.get(url, headers=headers).status_code == 503

        stores[2].set_state("training.sessions", FeatureState.OFF, actor_id="a")
        refused = client.get(url, headers=headers)
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "feature_disabled"

    @pytest.mark.parametrize("url", _ROUTES)
    def test_own_workouts_only(self, client, user_id, repo, url) -> None:
        """The workouts of someone else change nothing."""
        headers = auth_headers(user_id)
        before = client.get(url, headers=headers).json()
        _season(repo, "someone-else")

        assert client.get(url, headers=headers).json() == before

    @pytest.mark.parametrize("url", _ROUTES)
    def test_reading_needs_no_agreement(self, client, user_id, stores, url) -> None:
        """Like the list of the workouts."""
        stores[1].rows[user_id] = []

        assert client.get(url, headers=auth_headers(user_id)).status_code == 200

    @pytest.mark.parametrize("path", ["", "/weekly"])
    @pytest.mark.parametrize(
        ("query", "code"),
        [
            ("from=2025-10-02&to=2025-10-01", "invalid_period"),
            ("from=2024-01-01&to=2025-01-01", "period_too_long"),
            ("from=2099-01-01&to=2099-01-02", "future_date"),
        ],
    )
    def test_periods(self, client, user_id, path, query, code) -> None:
        """Bounded, and never in the future."""
        response = client.get(f"{_URL}{path}?{query}", headers=auth_headers(user_id))

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code

    @pytest.mark.parametrize("path", ["", "/weekly"])
    def test_longest_period(self, client, user_id, path) -> None:
        """366 days are accepted; both ends are required; not before 2000."""
        _get(client, user_id, f"{path}?from=2024-01-01&to=2024-12-31")
        for query in (
            "from=2025-01-01",
            "to=2025-01-01",
            "from=0001-01-01&to=0001-01-02",
        ):
            response = client.get(
                f"{_URL}{path}?{query}", headers=auth_headers(user_id)
            )
            assert response.status_code == 422

    def test_future_day(self, client, user_id) -> None:
        """No projection."""
        response = client.get(
            f"{_URL}/summary?date=2099-01-01", headers=auth_headers(user_id)
        )

        assert response.json()["detail"]["code"] == "future_date"
