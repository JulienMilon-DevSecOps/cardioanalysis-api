"""Unit tests of the stability: GET /v1/monitoring, checked against cardiolab."""

import math
import random
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg2
import pytest
from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.monitoring import STATES, MonitoringPoint, monitoring_series
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.signals.quality import SignalQuality
from fastapi.testclient import TestClient

from app.routers import fitness
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_account, make_feature
from tests.tokens import auth_headers

_URL = "/v1/monitoring"
_START = date(2025, 1, 1)


def _quality(grade: str) -> SignalQuality:
    return SignalQuality(
        grade=grade,
        artifact_pct=1.0,
        corrected=True,
        n_beats=300,
        effective_duration=300,
    )


def _series(offsets, *, poor: tuple[int, ...] = ()) -> list[HRVFeatures]:
    """One measurement per offset (days since the start), in slow waves."""
    rng = random.Random(3)  # noqa: S311 — not cryptographic
    items = []
    for offset in offsets:
        rmssd = 50 + 12 * math.sin(offset / 8) + rng.uniform(-9, 9)
        items.append(
            HRVFeatures(
                date=str(_START + timedelta(days=offset)),
                rmssd=rmssd,
                ln_rmssd=math.log(rmssd),
                mean_hr=55.0,
                quality=_quality("poor" if offset in poor else "good"),
            )
        )
    return items


def _json(point: MonitoringPoint) -> dict:
    """Return what the API must give for a point of cardiolab."""

    def number(value: float | None) -> float | None:
        return None if value is None or math.isnan(value) else value

    band = point.band
    return {
        "date": point.date,
        "ln_rmssd": point.ln_rmssd,
        "mean_7d": number(point.mean_7d),
        "cv_7d": number(point.cv_7d),
        "count_7d": point.n_7d,
        "band": band and {"low": band.low, "mean": band.mean, "high": band.high},
        "cv_threshold": number(point.cv_threshold),
        "state": point.state,
    }


@dataclass
class _Test:
    """The part of an orthostatic test the stability reads."""

    date: str
    supine: HRVFeatures
    readiness_score: float | None = None
    quality: SignalQuality | None = None


@pytest.fixture
def hrv(monkeypatch: pytest.MonkeyPatch) -> FakeHRVRepository:
    """In-memory health data, read by the fitness router."""
    fake = FakeHRVRepository()
    monkeypatch.setattr(fitness, "get_repository", lambda: fake)
    return fake


@pytest.fixture
def opened(stores: tuple) -> None:
    """Open the « Forme : stabilité » feature to everyone."""
    _, _, features = stores
    key = "readiness.stability"
    features.features[key] = make_feature(key, FeatureState.ALL)


def _add(hrv: FakeHRVRepository, user_id: str, items: list[HRVFeatures]) -> None:
    for item in items:
        hrv.features[(user_id, item.date)] = item


def _get(client: TestClient, user_id: str, first: int, last: int):
    """Ask for a period given in days since the start."""
    params = {
        "from": str(_START + timedelta(days=first)),
        "to": str(_START + timedelta(days=last)),
    }
    return client.get(_URL, params=params, headers=auth_headers(user_id))


@pytest.mark.usefixtures("opened")
class TestMonitoring:
    """GET /v1/monitoring."""

    @pytest.mark.parametrize(
        ("offsets", "poor"),
        [
            (range(150), ()),
            ([d for d in range(150) if d % 3], (70, 71, 100)),
            ([*range(20), *range(90, 150)], ()),
        ],
        ids=["every day", "days missing", "long break"],
    )
    @pytest.mark.parametrize("first", [0, 95])
    def test_same_series_as_cardiolab(
        self,
        client: TestClient,
        user_id: str,
        hrv: FakeHRVRepository,
        offsets,
        poor: tuple[int, ...],
        first: int,
    ) -> None:
        """Every value, also for a period starting in the middle."""
        items = _series(offsets, poor=poor)
        _add(hrv, user_id, items)
        start = str(_START + timedelta(days=first))
        expected = [
            _json(p)
            for p in monitoring_series(Baseline.from_features(items))
            if p.date >= start
        ]

        body = _get(client, user_id, first, 149).json()

        assert body["protocol"] == "resting"
        assert (body["min_count_7d"], body["min_band_count"]) == (3, 6)
        assert body["items"] == expected
        assert len(expected) > 30

    def test_every_state_is_returned(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The four codes of cardiolab, and none while it cannot tell."""
        items = _series(range(360))
        _add(hrv, user_id, items)

        states = {p["state"] for p in _get(client, user_id, 0, 359).json()["items"]}

        assert states == {*STATES, None}

    def test_state_from_the_thirteenth_daily_measurement(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """6 days for the usual range, then a full week to compare with it."""
        _add(hrv, user_id, _series(range(13)))

        items = _get(client, user_id, 0, 12).json()["items"]

        assert [p["state"] is not None for p in items] == [False] * 12 + [True]
        assert [p["mean_7d"] is not None for p in items[:3]] == [False, False, True]
        assert [p["count_7d"] for p in items[:3]] == [1, 2, 3]

    def test_poor_measurements_have_no_point(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Left out, as in cardiolab."""
        _add(hrv, user_id, _series(range(4), poor=(2,)))

        items = _get(client, user_id, 0, 3).json()["items"]

        assert [p["date"][-2:] for p in items] == ["01", "02", "04"]

    def test_both_ends_are_included(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """From the first day to the last one asked for."""
        _add(hrv, user_id, _series(range(10)))

        items = _get(client, user_id, 2, 5).json()["items"]

        assert [p["date"][-2:] for p in items] == ["03", "04", "05", "06"]

    def test_period_without_measurement(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """200 and an empty list."""
        response = _get(client, user_id, 0, 30)
        assert response.status_code == 200
        assert response.json()["items"] == []

    def test_orthostatic_uses_the_lying_phase(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Primary protocol orthostatic: the lying phases only."""
        hrv.profiles[user_id] = {"user_id": user_id, "primary_protocol": "orthostatic"}
        _add(hrv, user_id, _series([25]))  # resting: not used
        phases = _series(range(20))
        for phase in phases:
            hrv.orthostatic[(user_id, phase.date)] = _Test(phase.date, phase)

        body = _get(client, user_id, 0, 30).json()

        assert body["protocol"] == "orthostatic"
        expected = monitoring_series(Baseline.from_features(phases))
        assert body["items"] == [_json(p) for p in expected]

    def test_only_own_measurements(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository, stores: tuple
    ) -> None:
        """Another athlete's measurements never count."""
        accounts, consents, _ = stores
        other = str(uuid.uuid4())
        accounts.accounts[other] = make_account(other)
        consents.rows[other] = consents.rows[user_id]
        _add(hrv, other, _series(range(20)))
        _add(hrv, user_id, _series([19]))

        (mine,) = _get(client, user_id, 0, 30).json()["items"]

        assert (mine["count_7d"], mine["band"]) == (1, None)
        assert len(_get(client, other, 0, 30).json()["items"]) == 20

    @pytest.mark.parametrize(
        ("last", "code"), [(-1, "invalid_period"), (366, "period_too_long")]
    )
    def test_refused_periods(
        self, client: TestClient, user_id: str, last: int, code: str
    ) -> None:
        """From after to; 367 days."""
        response = _get(client, user_id, 0, last)
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code

    def test_database_down(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """503."""

        def down():
            raise psycopg2.OperationalError

        monkeypatch.setattr(fitness, "get_repository", down)
        assert _get(client, user_id, 0, 1).status_code == 503


def test_has_its_own_feature(client: TestClient, user_id: str, stores: tuple) -> None:
    """« Forme du jour » open is not enough: 403 feature_disabled."""
    _, _, features = stores
    features.features["readiness"] = make_feature("readiness", FeatureState.ALL)
    key = "readiness.stability"
    features.features[key] = make_feature(key, FeatureState.OFF)

    response = _get(client, user_id, 0, 1)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "feature_disabled"


def test_requires_a_token(client: TestClient) -> None:
    """401."""
    assert client.get(_URL).status_code == 401
