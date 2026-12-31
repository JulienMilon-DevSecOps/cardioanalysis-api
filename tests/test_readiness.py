"""Unit tests of the readiness scores: GET /v1/readiness/today and /v1/readiness."""

import math
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import psycopg2
import pytest
from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.scoring import (
    READINESS_ZONES,
    readiness_components,
    readiness_zone,
)
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.signals.quality import SignalQuality
from fastapi.testclient import TestClient

from app.routers import fitness
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_account, make_feature
from tests.tokens import auth_headers

_TODAY = "/v1/readiness/today"
_HISTORY = "/v1/readiness"
_START = date(2025, 1, 1)
_PARTS = ("ln_rmssd", "resting_hr", "trend", "dfa_alpha1")


@dataclass
class _Test:
    """The part of an orthostatic test the readiness reads."""

    date: str
    supine: HRVFeatures
    readiness_score: float | None
    quality: SignalQuality | None
    score: float = 20.0  # the standing score: never returned here


def _quality(grade: str) -> SignalQuality:
    return SignalQuality(
        grade=grade,
        artifact_pct=1.0,
        corrected=True,
        n_beats=300,
        effective_duration=300,
    )


def _series(offsets, *, poor: tuple[int, ...] = ()) -> list[HRVFeatures]:
    """One scored measurement per offset (days since the start), as imported."""
    rng = random.Random(7)  # noqa: S311 — not cryptographic
    items: list[HRVFeatures] = []
    for offset in offsets:
        rmssd = rng.uniform(35, 65)
        item = HRVFeatures(
            date=str(_START + timedelta(days=offset)),
            rmssd=rmssd,
            ln_rmssd=math.log(rmssd),
            mean_hr=rng.uniform(48, 60),
            dfa_alpha1=rng.uniform(0.8, 1.2),
            quality=_quality("poor" if offset in poor else "good"),
        )
        item.score = readiness_components(item, Baseline.from_features(items)).score
        items.append(item)
    return items


def _rising_after_a_break() -> list[HRVFeatures]:
    """One morning, 100 days off, then 13 mornings with a rising RMSSD."""
    items = _series([0, *range(100, 113)])
    for i, item in enumerate(items):
        item.rmssd = 40.0 + 2 * i
        item.ln_rmssd = math.log(item.rmssd)
    return items


@pytest.fixture
def hrv(monkeypatch: pytest.MonkeyPatch) -> FakeHRVRepository:
    """In-memory health data, read by the fitness router."""
    fake = FakeHRVRepository()
    monkeypatch.setattr(fitness, "get_repository", lambda: fake)
    return fake


@pytest.fixture
def readiness(stores: tuple) -> None:
    """Open the « Forme du jour » feature to everyone."""
    _, _, features = stores
    features.features["readiness"] = make_feature("readiness", FeatureState.ALL)


def _add(hrv: FakeHRVRepository, user_id: str, items: list[HRVFeatures]) -> None:
    for item in items:
        hrv.features[(user_id, item.date)] = item


def _today(client: TestClient, user_id: str, day: date | str):
    return client.get(_TODAY, params={"date": str(day)}, headers=auth_headers(user_id))


def _history(client: TestClient, user_id: str, first, last, **params):
    return client.get(
        _HISTORY,
        params={"from": str(first), "to": str(last), **params},
        headers=auth_headers(user_id),
    )


@pytest.mark.usefixtures("readiness")
class TestToday:
    """GET /v1/readiness/today."""

    def test_stored_score_and_its_components(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The stored score, its zone, and components that add up to it."""
        items = _series(range(30))
        _add(hrv, user_id, items)

        body = _today(client, user_id, items[-1].date).json()

        assert (body["date"], body["protocol"]) == (items[-1].date, "resting")
        assert body["score"] == items[-1].score
        assert body["zone"] == readiness_zone(items[-1].score)
        assert body["quality"] == {"grade": "good", "artifact_pct": 1.0}
        assert body["personal"] is True
        assert body["last"] is None
        assert sum(body["weights"].values()) == pytest.approx(1.0)
        total = sum(body["components"][p] * body["weights"][p] for p in _PARTS)
        assert total == pytest.approx(body["score"])

    def test_score_is_read_not_recomputed(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Whatever is stored is returned."""
        items = _series(range(10))
        items[-1].score = 12.5
        _add(hrv, user_id, items)

        body = _today(client, user_id, items[-1].date).json()

        assert (body["score"], body["zone"]) == (12.5, "high_fatigue")

    @pytest.mark.parametrize(
        ("score", "zone"),
        [
            (65.0, "excellent_recovery"),
            (64.9, "good_recovery"),
            (55.0, "good_recovery"),
            (45.0, "normal"),
            (35.0, "light_fatigue"),
            (34.9, "high_fatigue"),
            (math.nan, None),
            (None, None),
        ],
    )
    def test_zone(
        self,
        client: TestClient,
        user_id: str,
        hrv: FakeHRVRepository,
        score: float | None,
        zone: str | None,
    ) -> None:
        """The zone of the exact score; none without a score."""
        items = _series([0])
        items[0].score = score
        _add(hrv, user_id, items)

        assert _today(client, user_id, _START).json()["zone"] == zone

    @pytest.mark.parametrize(("count", "personal"), [(6, False), (7, True)])
    def test_personal_from_the_seventh_measurement(
        self,
        client: TestClient,
        user_id: str,
        hrv: FakeHRVRepository,
        count: int,
        personal: bool,
    ) -> None:
        """The 6th score is a neutral 50, the 7th compares with the norm."""
        items = _series(range(0, 3 * count, 3))
        _add(hrv, user_id, items)

        body = _today(client, user_id, items[-1].date).json()

        assert body["personal"] is personal
        assert (body["score"] != 50.0) is personal

    def test_day_without_measurement(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """200, no score, and the last measurement before: never a later one."""
        items = _series([*range(8), 12])
        _add(hrv, user_id, items)

        body = _today(client, user_id, _START + timedelta(days=9)).json()

        assert body["date"] == "2025-01-10"
        for field in ("score", "zone", "quality", "components"):
            assert body[field] is None
        assert body["personal"] is True
        assert body["last"] == {
            "date": items[7].date,
            "score": items[7].score,
            "zone": readiness_zone(items[7].score),
            "quality": {"grade": "good", "artifact_pct": 1.0},
            "personal": True,
        }

    def test_without_any_measurement(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """200, nothing at all."""
        body = _today(client, user_id, _START).json()
        assert (body["score"], body["last"], body["personal"]) == (None, None, False)

    def test_day_defaults_to_today(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Without ``date``: today in UTC."""
        before = datetime.now(UTC).date()
        body = client.get(_TODAY, headers=auth_headers(user_id)).json()
        after = datetime.now(UTC).date()
        assert before <= date.fromisoformat(body["date"]) <= after

    def test_future_day_is_refused(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """422 future_date."""
        response = _today(client, user_id, datetime.now(UTC).date() + timedelta(days=2))
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "future_date"


@pytest.mark.usefixtures("readiness")
class TestHistory:
    """GET /v1/readiness."""

    def test_measured_days_of_the_period(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Both ends included, oldest first, days without measurement absent."""
        items = _series([0, 1, 2, 4, 5, 6], poor=(4,))
        _add(hrv, user_id, items[::-1])

        first, last = _START + timedelta(days=1), _START + timedelta(days=5)
        body = _history(client, user_id, first, last).json()

        assert [p["date"] for p in body["items"]] == [i.date for i in items[1:5]]
        assert [p["score"] for p in body["items"]] == [i.score for i in items[1:5]]
        grades = [p["quality"]["grade"] for p in body["items"]]
        assert grades == ["good", "good", "poor", "good"]
        assert {p["components"] for p in body["items"]} == {None}

    def test_zones_for_the_chart(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The five zones of cardiolab, down to 0; an empty period is not an error."""
        response = _history(client, user_id, _START, _START)
        assert response.status_code == 200
        body = response.json()
        assert body["items"] == []
        assert [(z["min"], z["code"]) for z in body["zones"]] == [
            *READINESS_ZONES,
            (0.0, "high_fatigue"),
        ]

    @pytest.mark.parametrize(
        ("offsets", "poor"),
        [
            (range(120), ()),
            (range(0, 200, 3), (0, 3)),
            # Back after a long break: the trend is active again at once
            ([*range(5), *range(100, 125)], ()),
            ([*range(5), *range(100, 125)], (0, 1, 2, 3)),
            # The only old measurement is poor: a true beginning for the trend
            ([0, *range(100, 125)], (0,)),
        ],
    )
    def test_components_are_those_of_the_full_history(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository, offsets, poor
    ) -> None:
        """Reading only recent days changes nothing, after a break either."""
        items = _series(offsets, poor=poor)
        _add(hrv, user_id, items)
        full = Baseline.from_features(items)

        found = _history(
            client, user_id, _START, _START + timedelta(days=365), components=True
        ).json()["items"]

        assert len(found) == len(items)
        for point, item in zip(found, items, strict=True):
            expected = readiness_components(item, full).to_dict()
            assert point["score"] == expected.pop("score")
            assert point["components"] == expected

    def test_trend_right_after_a_long_break(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """13 days after a return, the trend counts from the very first morning.

        With the recent days alone it would look like a beginning: neutral, 50.
        """
        items = _rising_after_a_break()
        _add(hrv, user_id, items)
        expected = readiness_components(items[-1], Baseline.from_features(items))
        recent = readiness_components(items[-1], Baseline.from_features(items[1:]))
        assert (expected.trend > 50.0, recent.trend) == (True, 50.0)

        today = _today(client, user_id, items[-1].date).json()
        day = items[-1].date
        (point,) = _history(client, user_id, day, day, components=True).json()["items"]

        assert today["components"]["trend"] == expected.trend
        assert point["components"]["trend"] == expected.trend

    def test_orthostatic_uses_the_lying_phase(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Primary protocol orthostatic: readiness_score, not the standing one."""
        hrv.profiles[user_id] = {"user_id": user_id, "primary_protocol": "orthostatic"}
        _add(hrv, user_id, _series([1]))  # resting: not used
        # The whole of the oldest test is poor, not its lying phase: it counts
        items = _rising_after_a_break()
        for item in items:
            hrv.orthostatic[(user_id, item.date)] = _Test(
                item.date, item, item.score, _quality("poor")
            )

        body = _history(
            client, user_id, _START, _START + timedelta(days=200), components=True
        ).json()

        assert body["protocol"] == "orthostatic"
        assert [p["score"] for p in body["items"]] == [i.score for i in items]
        assert {p["quality"]["grade"] for p in body["items"]} == {"poor"}
        full = Baseline.from_features(items)
        for point, item in zip(body["items"], items, strict=True):
            expected = readiness_components(item, full).to_dict()
            del expected["score"]
            assert point["components"] == expected

    def test_only_own_measurements(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository, stores: tuple
    ) -> None:
        """Another athlete's scores are never returned."""
        accounts, consents, _ = stores
        other = str(uuid.uuid4())
        accounts.accounts[other] = make_account(other)
        consents.rows[other] = consents.rows[user_id]
        _add(hrv, other, _series(range(8)))

        assert _history(client, user_id, _START, "2025-02-01").json()["items"] == []
        today = _today(client, user_id, _START).json()
        assert (today["score"], today["last"]) == (None, None)
        assert len(_history(client, other, _START, "2025-02-01").json()["items"]) == 8

    @pytest.mark.parametrize(
        ("days", "code"), [(-1, "invalid_period"), (366, "period_too_long")]
    )
    def test_refused_periods(
        self, client: TestClient, user_id: str, days: int, code: str
    ) -> None:
        """From after to; 367 days."""
        response = _history(client, user_id, _START, _START + timedelta(days=days))
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code

    def test_366_days_are_accepted(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The longest period."""
        response = _history(client, user_id, _START, _START + timedelta(days=365))
        assert response.status_code == 200

    @pytest.mark.parametrize("params", [{}, {"from": "2025-01-01"}])
    def test_period_is_required(
        self, client: TestClient, user_id: str, params: dict
    ) -> None:
        """No default period."""
        response = client.get(_HISTORY, params=params, headers=auth_headers(user_id))
        assert response.status_code == 422


@pytest.mark.parametrize("url", [_TODAY, f"{_HISTORY}?from=2025-01-01&to=2025-01-02"])
class TestAccess:
    """Both routes."""

    def test_feature_off_is_refused(
        self, client: TestClient, user_id: str, stores: tuple, url: str
    ) -> None:
        """403 feature_disabled."""
        _, _, features = stores
        features.features["readiness"] = make_feature("readiness", FeatureState.OFF)
        response = client.get(url, headers=auth_headers(user_id))
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "feature_disabled"

    def test_requires_a_token(self, client: TestClient, url: str) -> None:
        """401."""
        assert client.get(url).status_code == 401

    @pytest.mark.usefixtures("readiness")
    def test_database_down(
        self,
        client: TestClient,
        user_id: str,
        monkeypatch: pytest.MonkeyPatch,
        url: str,
    ) -> None:
        """503."""

        def down():
            raise psycopg2.OperationalError

        monkeypatch.setattr(fitness, "get_repository", down)
        assert client.get(url, headers=auth_headers(user_id)).status_code == 503
