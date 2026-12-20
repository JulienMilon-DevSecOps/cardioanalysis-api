"""Unit tests of the import of a measurement: route and rules.

The RR intervals are generated here: no real recording. Accounts, consents,
features and cardiolab's repository live in in-memory fakes. The scores are
compared with cardiolab's own reprocessing in
``test_health_data_integration.py``.
"""

import random
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import psycopg2
import pytest
from cardiolab.protocols.resting import HRVFeatures
from fastapi.testclient import TestClient

from app.dependencies import get_accounts, get_consents, get_db, get_features
from app.main import app
from app.routers import imports as router
from app.services import measurements as service
from app.services.consents import (
    REQUIRED_CONSENTS,
    ConsentRecord,
    ConsentSource,
    ConsentType,
)
from app.services.features import FeatureState
from tests.fakes import (
    FakeAccountRepository,
    FakeConsentRepository,
    FakeFeatureRepository,
    FakeHRVRepository,
    make_account,
    make_feature,
)
from tests.tokens import auth_headers

_URL = "/v1/imports"
_DAY = "2026-01-15"


def _file(seed: int = 1, n: int = 330, low: int = 850, high: int = 950) -> bytes:
    rng = random.Random(seed)  # noqa: S311 — not cryptographic
    return "\n".join(str(rng.randint(low, high)) for _ in range(n)).encode()


def _test_file(
    lying: int = 330, standing: int = 420, rise: int = 200, seed: int = 1
) -> bytes:
    """Lying at 900 ms (about 67 bpm), then standing ``rise`` ms shorter."""
    up = 900 - rise
    return b"\n".join(
        [
            _file(seed, lying, 850, 950),
            _file(seed + 1, standing, up - 10, up + 10),
        ]
    )


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeHRVRepository:
    """Install an in-memory repository; writing needs the user's lock."""
    fake = FakeHRVRepository()
    locked: list[str] = []

    @contextmanager
    def lock(_conn, user_id: str) -> Iterator[None]:
        locked.append(user_id)
        yield
        locked.remove(user_id)

    def open_repository() -> FakeHRVRepository:
        assert locked
        return fake

    monkeypatch.setattr(router, "user_lock", lock)
    monkeypatch.setattr(router, "get_repository", open_repository)
    return fake


@pytest.fixture
def stores() -> Iterator[tuple]:
    """Install empty accounts and consents, and the feature open to everyone."""
    accounts, consents = FakeAccountRepository(), FakeConsentRepository()
    features = FakeFeatureRepository(make_feature("import.polar", FeatureState.ALL))
    overrides = {
        get_accounts: lambda: accounts,
        get_consents: lambda: consents,
        get_features: lambda: features,
        get_db: lambda: None,
    }
    app.dependency_overrides.update(overrides)
    yield accounts, consents, features
    for dependency in overrides:
        app.dependency_overrides.pop(dependency, None)


@pytest.fixture
def user_id(stores: tuple, repo: FakeHRVRepository) -> str:
    """Return an approved user who gave the required agreements."""
    accounts, consents, _ = stores
    uid = str(uuid.uuid4())
    accounts.accounts[uid] = make_account(uid)
    consents.rows[uid] = [
        ConsentRecord(
            consent_type, "2026-12", True, ConsentSource.SIGNUP, datetime.now(UTC)
        )
        for consent_type in REQUIRED_CONSENTS
    ]
    return uid


def _send(client: TestClient, user_id: str, content: bytes | None = None, **form):
    return client.post(
        _URL,
        files={"file": ("jane-doe.txt", content or _file())},
        data={"protocol": "resting", "date": _DAY} | form,
        headers=auth_headers(user_id),
    )


class TestImport:
    """POST /v1/imports."""

    def test_created(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """201, the address of the measurement, results and RR stored."""
        response = _send(client, user_id)

        assert response.status_code == 201
        assert response.headers["location"] == f"/v1/measurements/resting/{_DAY}"
        body = response.json()
        assert body["protocol"] == "resting"
        assert body["date"] == _DAY
        assert body["score"] == 50
        assert 60 < body["mean_hr"] < 70
        assert body["quality"] == {"grade": "good", "artifact_pct": 0.0}
        assert repo.features[(user_id, _DAY)].rmssd == body["rmssd"]
        raw = repo.raw[(user_id, _DAY, "resting")]
        assert raw["rr"] == [float(line) for line in _file().split()]
        assert "jane" not in str(raw) + response.text

    def test_existing_is_kept_until_confirmed(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """409 with the recorded one, then 200 once confirmed."""
        first = _send(client, user_id).json()
        raw = repo.raw[(user_id, _DAY, "resting")]

        refused = _send(client, user_id, _file(seed=2))

        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "measurement_exists"
        assert refused.json()["detail"]["measurement"] == first
        assert repo.raw[(user_id, _DAY, "resting")] is raw

        replaced = _send(client, user_id, _file(seed=2), replace="true")

        assert replaced.status_code == 200
        assert replaced.json()["rmssd"] != first["rmssd"]
        assert len(repo.features) == len(repo.raw) == 1

    def test_replace_without_existing_is_a_creation(
        self, client: TestClient, user_id: str
    ) -> None:
        """The confirmation is harmless when there is nothing to replace."""
        assert _send(client, user_id, replace="true").status_code == 201

    def test_user_id_in_the_form_is_ignored(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """The user comes from the token only."""
        response = client.post(
            _URL,
            files={"file": _file()},
            data={"protocol": "resting", "date": _DAY, "user_id": str(uuid.uuid4())},
            headers=auth_headers(user_id),
        )

        assert response.status_code == 201
        assert list(repo.features) == [(user_id, _DAY)]

    def test_old_measurement_without_quality(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Values that were never computed are null, not an error."""
        repo.save_features(HRVFeatures(date=_DAY, rmssd=float("nan")), user_id)

        existing = _send(client, user_id).json()["detail"]["measurement"]

        assert existing["quality"] is None
        assert existing["rmssd"] is None


class TestOrthostatic:
    """POST /v1/imports with ``protocol=orthostatic``."""

    def test_created(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """201: two scores, the rise and the phases; nothing medical."""
        response = _send(client, user_id, _test_file(), protocol="orthostatic")

        assert response.status_code == 201
        assert response.headers["location"] == f"/v1/measurements/orthostatic/{_DAY}"
        body = response.json()
        assert body["protocol"] == "orthostatic"
        assert body["score"] == 50
        assert 65 < body["standing_score"] <= 100
        rise = body["hr_rise"]
        assert rise.pop("bpm") == pytest.approx(19, abs=2)
        assert rise == {"level": "usual", "low_below": 5, "high_above": 30}
        assert body["supine"]["mean_hr"] < body["standing"]["mean_hr"]
        assert body["supine"]["rmssd"] > body["standing"]["rmssd"]
        assert body["supine"]["quality"]["grade"] == "good"
        phases = [body[p]["duration_sec"] for p in ("supine", "transition", "standing")]
        assert min(phases[0], phases[2]) >= 240
        assert body["duration_sec"] == pytest.approx(sum(phases))
        assert "interpretation" not in response.text
        assert list(repo.orthostatic) == [(user_id, _DAY)]
        assert len(repo.raw[(user_id, _DAY, "orthostatic")]["rr"]) == 750
        assert repo.features == {}

    def test_same_day_as_a_resting_measurement(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Two measurements; only the same protocol asks for a confirmation."""
        resting = _send(client, user_id).json()
        first = _send(client, user_id, _test_file(), protocol="orthostatic")
        assert first.status_code == 201

        again = _test_file(seed=5)
        refused = _send(client, user_id, again, protocol="orthostatic")
        assert refused.status_code == 409
        assert refused.json()["detail"]["measurement"] == first.json()

        replaced = _send(client, user_id, again, protocol="orthostatic", replace="true")
        assert replaced.status_code == 200
        assert replaced.json()["supine"] != first.json()["supine"]
        assert len(repo.raw) == 2
        assert repo.features[(user_id, _DAY)].rmssd == resting["rmssd"]

    def test_old_test_with_missing_values(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Values that were never computed are null, not an error."""
        _send(client, user_id, _test_file(), protocol="orthostatic")
        old = repo.orthostatic[(user_id, _DAY)]
        old.readiness_score = old.quality = old.supine.quality = None
        old.hr_response = float("nan")

        response = _send(client, user_id, _test_file(), protocol="orthostatic")

        existing = response.json()["detail"]["measurement"]
        assert existing["score"] is existing["quality"] is None
        assert existing["supine"]["quality"] is None
        assert existing["hr_rise"]["bpm"] is existing["hr_rise"]["level"] is None

    @pytest.mark.parametrize(
        ("rise", "level"),
        [(4.9, "low"), (5, "usual"), (30, "usual"), (30.1, "high")],
    )
    def test_rise_level(self, rise: float, level: str) -> None:
        """The limits belong to the usual range."""
        assert service.hr_rise_level(rise) == level


class TestRefusals:
    """Nothing is written."""

    @pytest.fixture(autouse=True)
    def _nothing_written(self, repo: FakeHRVRepository) -> Iterator[None]:
        yield
        assert repo.features == repo.orthostatic == repo.raw == {}

    @pytest.mark.parametrize(
        ("content", "code"),
        [
            (_file(n=60), "recording_too_short"),
            (b"800\n60000\n" * 40, "recording_too_short"),
            (_file(n=service.MAX_BEATS + 1), "recording_too_long"),
            (b"800\n" * 300, "unusable_signal"),
            (b"100\n" * 900, "unusable_signal"),
            (b"a,b\n1,2\n", "unsupported_format"),
        ],
        ids=["short", "short-once-cleaned", "long", "flat", "impossible", "format"],
    )
    def test_file(
        self, client: TestClient, user_id: str, content: bytes, code: str
    ) -> None:
        """422 and a code, never 500."""
        response = _send(client, user_id, content)

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code

    @pytest.mark.parametrize(
        ("content", "code"),
        [
            (_file(n=700), "phases_not_detected"),
            (_test_file(standing=200), "phases_not_detected"),
            (_test_file(lying=200), "phases_not_detected"),
            (_file(n=10), "phases_not_detected"),
            (b"100\n" * 900, "phases_not_detected"),
            (_file(n=330) + b"\n700" * 450, "unusable_signal"),
            (_test_file(lying=service.MAX_BEATS), "recording_too_long"),
        ],
        ids=["resting", "standing", "lying", "tiny", "impossible", "flat", "long"],
    )
    def test_orthostatic_file(
        self, client: TestClient, user_id: str, content: bytes, code: str
    ) -> None:
        """No change of position, a phase too short, or an unusable signal."""
        response = _send(client, user_id, content, protocol="orthostatic")

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code

    def test_future_date(self, client: TestClient, user_id: str) -> None:
        """Two days ahead is in the future everywhere."""
        day = (datetime.now(UTC) + timedelta(days=2)).date()

        response = _send(client, user_id, date=day.isoformat())

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "future_date"

    @pytest.mark.parametrize(
        "form",
        [
            {"date": "15/01/2026"},
            {"date": ""},
            {"date": "0206-01-15"},
            {"protocol": "coherence"},
            {"replace": "maybe"},
        ],
    )
    def test_form(self, client: TestClient, user_id: str, form: dict) -> None:
        """Standard validation errors."""
        assert _send(client, user_id, **form).status_code == 422

    @pytest.mark.parametrize("missing", sorted(REQUIRED_CONSENTS))
    def test_consent_required(
        self, client: TestClient, user_id: str, stores: tuple, missing: ConsentType
    ) -> None:
        """Without one of the agreements → 403, with the one to ask for."""
        rows = stores[1].rows
        rows[user_id] = [r for r in rows[user_id] if r.consent_type != missing]

        response = _send(client, user_id)

        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "consent_required"
        assert response.json()["detail"]["consent_type"] == missing

    def test_feature_off(self, client: TestClient, user_id: str, stores: tuple) -> None:
        """Feature switched off → 403."""
        stores[2].set_state("import.polar", FeatureState.OFF, actor_id="a")

        response = _send(client, user_id)

        assert response.json()["detail"]["code"] == "feature_disabled"

    def test_without_token(self, client: TestClient) -> None:
        """No token → 401."""
        response = client.post(
            _URL,
            files={"file": _file()},
            data={"protocol": "resting", "date": _DAY},
        )

        assert response.status_code == 401

    def test_database_down(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No connection → 503."""

        def refuse():
            raise psycopg2.OperationalError("connection refused")

        monkeypatch.setattr(router, "get_repository", refuse)

        assert _send(client, user_id).status_code == 503


def test_analysis_writes_no_health_data_to_the_logs() -> None:
    """Cardiolab's warnings quote values of the recording: a new process stays silent.

    In its own process, because pytest replaces the warning filters.
    """
    script = (
        "from types import SimpleNamespace as N\n"
        "from app.services.measurements import analyse_recording\n"
        "from cardiolab.signals.rr import RRSeries\n"
        "values = [1900, 2000] * 160 + [1400, 1390] * 220\n"
        "rr = RRSeries(values)\n"
        "analyse_recording('orthostatic', N(rr=rr, n_beats=len(values)))\n"
    )

    done = subprocess.run(  # noqa: S603 — fixed command
        [sys.executable, "-W", "default", "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )

    assert done.stdout + done.stderr == ""


def test_today_depends_on_the_time_zone() -> None:
    """At noon UTC it is already tomorrow in the Pacific, never in two days."""
    now = datetime(2026, 1, 15, 12, tzinfo=UTC)

    assert not service.is_future(date(2026, 1, 16), now)
    assert service.is_future(date(2026, 1, 17), now)


class TestRescore:
    """Rules of the recomputation that need no database."""

    @pytest.fixture
    def filled(self) -> FakeHRVRepository:
        """Two days; the RR intervals of the second one are unknown."""
        repo = FakeHRVRepository()
        for day in ("2026-01-01", "2026-01-02"):
            repo.save_features(HRVFeatures(date=day, rmssd=40, mean_hr=60), "u")
        repo.raw[("u", "2026-01-01", "resting")] = {"date": "2026-01-01"}
        return repo

    def test_measurement_without_rr_keeps_its_score(
        self, filled: FakeHRVRepository
    ) -> None:
        """As in cardiolab's reprocessing."""
        service.rescore(filled, "u", "resting", since=date(2026, 1, 1))

        assert [f.score for f in filled.load_features("u")] == [50.0, 0.0]

    @pytest.mark.parametrize(
        ("profile", "updated"),
        [
            (None, False),
            ({"load_method": "rpe", "primary_protocol": "resting"}, False),
            ({"load_method": "hrv", "primary_protocol": "orthostatic"}, False),
            ({"load_method": "hrv", "primary_protocol": "resting"}, True),
        ],
    )
    def test_training_loads(
        self, filled: FakeHRVRepository, profile: dict | None, updated: bool
    ) -> None:
        """Only the loads built from this score change, and only these days."""
        if profile:
            filled.profiles["u"] = profile
        filled.sessions["u"] = [
            {"activity_id": d, "date": d, "duration_min": 60, "trimp": 1.0}
            for d in ("2025-12-31", "2026-01-01")
        ]

        service.rescore(filled, "u", "resting", since=date(2026, 1, 1))

        before, same_day = (s["trimp"] for s in filled.sessions["u"])
        assert before == 1.0
        assert (same_day != 1.0) is updated

    def test_orthostatic_readiness_and_loads(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Compared with the tests only; loads follow the main measurement."""
        repo.profiles[user_id] = {
            "load_method": "hrv",
            "primary_protocol": "orthostatic",
        }
        repo.sessions[user_id] = [
            {"activity_id": "a", "date": _DAY, "duration_min": 60, "trimp": 1.0}
        ]
        for day in range(1, 15):
            _send(client, user_id, _file(seed=day), date=f"2026-01-{day:02d}")
        assert repo.sessions[user_id][0]["trimp"] == 1.0

        body = _send(client, user_id, _test_file(), protocol="orthostatic").json()

        assert body["score"] == 50  # no previous test
        assert repo.sessions[user_id][0]["trimp"] != 1.0

    def test_test_without_rr_keeps_its_readiness(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """As in cardiolab's reprocessing."""
        _send(client, user_id, _test_file(), protocol="orthostatic")
        repo.raw.clear()
        repo.orthostatic[(user_id, _DAY)].readiness_score = 12.0

        _send(client, user_id, _test_file(), protocol="orthostatic", date="2026-01-01")

        assert repo.orthostatic[(user_id, _DAY)].readiness_score == 12.0
