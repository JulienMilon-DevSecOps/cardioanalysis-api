"""Unit tests of the personal norm: GET /v1/me/baseline.

Measurements are written straight into the in-memory repository; the
expected values are computed with cardiolab's ``Baseline`` on the same data.
"""

import math
import uuid
from dataclasses import dataclass

import pytest
from cardiolab.analytics.baseline import Baseline
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.signals.quality import SignalQuality
from fastapi.testclient import TestClient

from app.routers import fitness
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_account, make_feature
from tests.tokens import auth_headers

_URL = "/v1/me/baseline"

_POOR = SignalQuality(
    grade="poor", artifact_pct=12.0, corrected=True, n_beats=300, effective_duration=300
)


def _features(day: int, rmssd: float, hr: float, *, poor: bool = False) -> HRVFeatures:
    """Build a resting measurement of January ``day``."""
    return HRVFeatures(
        date=f"2026-01-{day:02d}",
        rmssd=rmssd,
        ln_rmssd=math.log(rmssd),
        mean_hr=hr,
        quality=_POOR if poor else None,
    )


@dataclass
class _Test:
    """The part of an orthostatic test the norm reads."""

    date: str
    supine: HRVFeatures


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


def _add(hrv: FakeHRVRepository, user_id: str, *items: HRVFeatures) -> None:
    for item in items:
        hrv.features[(user_id, item.date)] = item


def _get(client: TestClient, user_id: str):
    return client.get(_URL, headers=auth_headers(user_id))


@pytest.mark.usefixtures("readiness")
class TestBaseline:
    """GET /v1/me/baseline."""

    def test_same_values_as_cardiolab(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The norm is cardiolab's Baseline over the same measurements."""
        items = [_features(d, 40.0 + d, 60.0 - d / 2) for d in range(1, 11)]
        _add(hrv, user_id, *items)
        expected = Baseline.from_features(items)

        body = _get(client, user_id).json()

        assert body["protocol"] == "resting"
        assert body["mean_rmssd"] == pytest.approx(expected.mean_rmssd())
        assert body["std_rmssd"] == pytest.approx(expected.std_rmssd())
        assert body["mean_ln_rmssd"] == pytest.approx(expected.mean_ln_rmssd())
        assert body["mean_hr"] == pytest.approx(expected.mean_hr())
        assert body["window"] == expected.window == 7

    def test_window_counts_measurements_not_days(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The last 7 measurements, even spread over weeks."""
        days = [1, 3, 8, 12, 15, 20, 24, 27, 30]
        _add(hrv, user_id, *(_features(d, 50.0, 55.0) for d in days))

        body = _get(client, user_id).json()

        assert body["measurement_count"] == 7
        assert (body["first_date"], body["last_date"]) == ("2026-01-08", "2026-01-30")
        assert body["ready"] is True

    def test_poor_measurements_are_left_out(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """A poor-quality measurement shifts neither the values nor the count."""
        _add(
            hrv,
            user_id,
            _features(1, 50.0, 55.0),
            _features(2, 200.0, 90.0, poor=True),
            _features(3, 60.0, 53.0),
        )

        body = _get(client, user_id).json()

        assert body["measurement_count"] == 2
        assert body["mean_rmssd"] == pytest.approx(55.0)
        assert body["last_date"] == "2026-01-03"

    @pytest.mark.parametrize(("count", "ready"), [(6, False), (7, True)])
    def test_ready_at_the_seventh_measurement(
        self,
        client: TestClient,
        user_id: str,
        hrv: FakeHRVRepository,
        count: int,
        ready: bool,
    ) -> None:
        """The score becomes personal when the window is full."""
        _add(hrv, user_id, *(_features(d, 50.0, 55.0) for d in range(1, count + 1)))

        body = _get(client, user_id).json()

        assert (body["measurement_count"], body["ready"]) == (count, ready)

    def test_without_measurement(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """200, nothing ready, null values: « pas encore de normale »."""
        body = _get(client, user_id).json()

        assert body == {
            "protocol": "resting",
            "mean_rmssd": None,
            "std_rmssd": None,
            "mean_ln_rmssd": None,
            "mean_hr": None,
            "window": 7,
            "measurement_count": 0,
            "first_date": None,
            "last_date": None,
            "ready": False,
        }

    def test_one_measurement_has_no_dispersion(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """std_rmssd needs two measurements."""
        _add(hrv, user_id, _features(1, 50.0, 55.0))

        body = _get(client, user_id).json()

        assert body["mean_rmssd"] == pytest.approx(50.0)
        assert body["std_rmssd"] is None

    def test_orthostatic_uses_the_lying_phase(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Primary protocol orthostatic: the norm of the lying phases only."""
        hrv.profiles[user_id] = {"user_id": user_id, "primary_protocol": "orthostatic"}
        _add(hrv, user_id, _features(1, 90.0, 45.0))  # resting: not used
        for day, rmssd in ((2, 40.0), (3, 60.0)):
            test_day = f"2026-01-0{day}"
            hrv.orthostatic[(user_id, test_day)] = _Test(
                test_day, _features(day, rmssd, 58.0)
            )

        body = _get(client, user_id).json()

        assert body["protocol"] == "orthostatic"
        assert body["mean_rmssd"] == pytest.approx(50.0)
        assert body["measurement_count"] == 2

    def test_only_own_measurements(
        self,
        client: TestClient,
        user_id: str,
        hrv: FakeHRVRepository,
        stores: tuple,
    ) -> None:
        """Another athlete's measurements never count."""
        accounts, consents, _ = stores
        other = str(uuid.uuid4())
        accounts.accounts[other] = make_account(other)
        consents.rows[other] = consents.rows[user_id]
        _add(hrv, other, *(_features(d, 100.0, 40.0) for d in range(1, 8)))
        _add(hrv, user_id, _features(1, 50.0, 55.0))

        mine = _get(client, user_id).json()
        theirs = _get(client, other).json()

        assert (mine["measurement_count"], mine["mean_rmssd"]) == (1, 50.0)
        assert (theirs["measurement_count"], theirs["mean_rmssd"]) == (7, 100.0)


def test_feature_off_is_refused(
    client: TestClient, user_id: str, hrv: FakeHRVRepository, stores: tuple
) -> None:
    """Without the readiness feature: 403 feature_disabled."""
    _, _, features = stores
    features.features["readiness"] = make_feature("readiness", FeatureState.OFF)

    response = _get(client, user_id)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "feature_disabled"


def test_requires_a_token(client: TestClient) -> None:
    """No token: 401."""
    assert client.get(_URL).status_code == 401
