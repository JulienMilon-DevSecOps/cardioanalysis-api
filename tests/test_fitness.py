"""Unit tests of the personal norm: GET /v1/me/baseline.

Measurements are written straight into the in-memory repository; the
norm is checked against cardiolab, score included: it must be its reference.
"""

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest
from cardiolab.analytics.baseline import Baseline
from cardiolab.analytics.monitoring import ln_rmssd_day_score, resting_hr_score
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
    readiness_score: float | None = None
    quality: SignalQuality | None = None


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


def _get(client: TestClient, user_id: str, day: str = "2026-01-29"):
    return client.get(_URL, params={"date": day}, headers=auth_headers(user_id))


@pytest.mark.usefixtures("readiness")
class TestBaseline:
    """GET /v1/me/baseline."""

    def test_same_values_as_cardiolab(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """The norm is cardiolab's Baseline over the same measurements."""
        items = [_features(d, 40.0 + d, 60.0 - d / 2) for d in range(1, 11)]
        _add(hrv, user_id, *items)
        expected = Baseline(history=items, window=28)

        body = _get(client, user_id).json()

        assert (body["date"], body["protocol"]) == ("2026-01-29", "resting")
        assert body["mean_rmssd"] == pytest.approx(expected.mean_rmssd())
        assert body["std_rmssd"] == pytest.approx(expected.std_rmssd())
        assert body["mean_ln_rmssd"] == pytest.approx(expected.mean_ln_rmssd())
        assert body["mean_hr"] == pytest.approx(expected.mean_hr())
        assert body["measurement_count"] == 10
        assert (body["window_days"], body["min_measurements"]) == (28, 6)

    @pytest.mark.parametrize("count", [5, 6, 20, 30])
    def test_norm_is_the_reference_of_the_score(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository, count: int
    ) -> None:
        """A morning equal to the norm scores 50; another one, only once ready.

        The level changes over the month: the average of another period would
        not score 50.
        """
        items = [_features(d, 40.0 + d, 65.0 - d / 2) for d in range(1, 31)][-count:]
        _add(hrv, user_id, *items)

        body = _get(client, user_id, day="2026-01-31").json()

        history = Baseline.from_features(items)
        usual = _features(31, math.exp(body["mean_ln_rmssd"]), body["mean_hr"])
        higher = _features(31, 120.0, 40.0)
        assert ln_rmssd_day_score(usual, history) == pytest.approx(50.0)
        assert resting_hr_score(usual, history) == pytest.approx(50.0)
        assert (ln_rmssd_day_score(higher, history) > 50.0) is body["ready"]

    def test_covers_the_28_days_before(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """From the 28th day before to the eve: neither older nor the day itself."""
        days = (2, 3, 30, 31)
        _add(hrv, user_id, *(_features(d, 50.0, 55.0) for d in days))

        body = _get(client, user_id, day="2026-01-31").json()

        assert body["measurement_count"] == 2
        assert (body["first_date"], body["last_date"]) == ("2026-01-03", "2026-01-30")

    def test_empties_after_a_long_break(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """Measurements over 28 days old no longer count, for the score either."""
        _add(hrv, user_id, *(_features(d, 50.0, 55.0) for d in range(1, 11)))

        body = _get(client, user_id, day="2026-03-01").json()

        assert (body["measurement_count"], body["ready"]) == (0, False)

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

    @pytest.mark.parametrize(("count", "ready"), [(5, False), (6, True)])
    def test_ready_before_the_seventh_measurement(
        self,
        client: TestClient,
        user_id: str,
        hrv: FakeHRVRepository,
        count: int,
        ready: bool,
    ) -> None:
        """6 measurements before the day: the 7th gets a personal score."""
        _add(hrv, user_id, *(_features(d, 50.0, 55.0) for d in range(1, count + 1)))

        body = _get(client, user_id).json()

        assert (body["measurement_count"], body["ready"]) == (count, ready)

    def test_without_measurement(
        self, client: TestClient, user_id: str, hrv: FakeHRVRepository
    ) -> None:
        """200, nothing ready, null values: « pas encore de normale »."""
        body = _get(client, user_id).json()

        assert body == {
            "date": "2026-01-29",
            "protocol": "resting",
            "mean_rmssd": None,
            "std_rmssd": None,
            "mean_ln_rmssd": None,
            "mean_hr": None,
            "window_days": 28,
            "min_measurements": 6,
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
        _add(hrv, other, *(_features(d, 100.0, 40.0) for d in range(4, 11)))
        _add(hrv, user_id, _features(5, 50.0, 55.0))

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


@pytest.mark.usefixtures("readiness")
def test_day_defaults_to_today(
    client: TestClient, user_id: str, hrv: FakeHRVRepository
) -> None:
    """Without ``date``: today in UTC."""
    before = datetime.now(UTC).date()
    body = client.get(_URL, headers=auth_headers(user_id)).json()
    after = datetime.now(UTC).date()
    assert before <= date.fromisoformat(body["date"]) <= after


@pytest.mark.usefixtures("readiness")
def test_future_day_is_refused(
    client: TestClient, user_id: str, hrv: FakeHRVRepository
) -> None:
    """422 future_date, as for the import."""
    day = datetime.now(UTC).date() + timedelta(days=2)
    response = _get(client, user_id, day=day.isoformat())
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "future_date"
