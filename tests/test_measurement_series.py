"""Unit tests of the chart series of a measurement (spec 05, IMP-42 to 48).

Measurements are imported with generated RR intervals; the repository is an
in-memory fake. Every chart must show the values of the detail.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_account
from tests.test_measurements import _DAY, _file, _send, _test_file
from tests.tokens import auth_headers

_RESTING = f"/v1/measurements/resting/{_DAY}"
_TEST = f"/v1/measurements/orthostatic/{_DAY}"


def _series(client: TestClient, user_id: str, path: str, **params):
    return client.get(f"{path}/series", params=params, headers=auth_headers(user_id))


def _detail(client: TestClient, user_id: str, path: str) -> dict:
    return client.get(path, headers=auth_headers(user_id)).json()


def _with_artefact(seed: int = 1) -> bytes:
    """Return a resting recording with one missed beat (twice as long)."""
    lines = _file(seed).split(b"\n")
    lines[100] = b"1800"
    return b"\n".join(lines)


class TestResting:
    """The four series of a resting measurement."""

    @pytest.mark.parametrize(("kind", "unit"), [("rr", "ms"), ("hr", "bpm")])
    def test_over_time(
        self, client: TestClient, user_id: str, kind: str, unit: str
    ) -> None:
        """Every beat, from the first to the last; no phases."""
        _send(client, user_id)
        detail = _detail(client, user_id, _RESTING)

        body = _series(client, user_id, _RESTING, kind=kind).json()

        assert body["kind"] == kind
        assert body["units"] == {"t": "s", "values": unit, "corrected_sec": "s"}
        assert len(body["t"]) == len(body["values"]) == 330
        assert body["t"] == sorted(body["t"])
        assert body["t"][-1] == pytest.approx(detail["duration_sec"], abs=1e-3)
        assert body["duration_sec"] == pytest.approx(detail["duration_sec"])
        assert body["phases"] is None
        assert body["corrected_sec"] == []
        if kind == "rr":  # cardiolab's mean heart rate: 60,000 / mean RR
            mean_rr = sum(body["values"]) / 330
            assert 60_000 / mean_rr == pytest.approx(
                detail["metrics"]["mean_hr"], rel=1e-4
            )
        else:
            assert 60 < min(body["values"]) <= max(body["values"]) < 75

    def test_heart_rate_is_the_rr_inverted(
        self, client: TestClient, user_id: str
    ) -> None:
        """Same beats, same times."""
        _send(client, user_id)

        rr = _series(client, user_id, _RESTING, kind="rr").json()
        hr = _series(client, user_id, _RESTING, kind="hr").json()

        assert rr["t"] == hr["t"]
        for interval, rate in zip(rr["values"], hr["values"], strict=True):
            assert rate == pytest.approx(60_000 / interval, abs=0.01)

    def test_corrected_beats_are_marked(self, client: TestClient, user_id: str) -> None:
        """The missed beat is corrected, not drawn as a peak, and marked."""
        _send(client, user_id, _with_artefact())

        body = _series(client, user_id, _RESTING, kind="rr").json()

        assert len(body["corrected_sec"]) >= 1
        assert max(body["values"]) < 1200
        first = body["corrected_sec"][0]
        assert body["t"][99] - 1 < first < body["t"][101] + 1

    def test_spectrum(self, client: TestClient, user_id: str) -> None:
        """Up to 0.4 Hz; the band powers of the detail."""
        _send(client, user_id)
        metrics = _detail(client, user_id, _RESTING)["metrics"]

        body = _series(client, user_id, _RESTING, kind="spectrum").json()

        assert (body["phase"], body["method"]) == (None, "lomb")
        assert body["units"]["psd"] == "ms²/Hz"
        assert len(body["freqs"]) == len(body["psd"]) > 100
        assert max(body["freqs"]) <= 0.4
        assert body["bands"] == {
            "vlf": [0.003, 0.04],
            "lf": [0.04, 0.15],
            "hf": [0.15, 0.4],
        }
        for band in ("vlf", "lf", "hf"):
            assert body["band_powers"][band] == pytest.approx(metrics[band])

    def test_poincare(self, client: TestClient, user_id: str) -> None:
        """Each interval against the next; SD1 and SD2 of the detail."""
        _send(client, user_id)
        metrics = _detail(client, user_id, _RESTING)["metrics"]
        rr = _series(client, user_id, _RESTING, kind="rr").json()["values"]

        body = _series(client, user_id, _RESTING, kind="poincare").json()

        assert body["phase"] is None
        assert body["rr_n"] == pytest.approx(rr[:-1], abs=0.01)
        assert body["rr_n1"] == pytest.approx(rr[1:], abs=0.01)
        assert body["sd1"] == pytest.approx(metrics["sd1"])
        assert body["sd2"] == pytest.approx(metrics["sd2"])
        assert body["sd_ratio"] == pytest.approx(metrics["sd_ratio"])
        assert body["units"]["rr_n"] == "ms"


class TestOrthostatic:
    """A test: phases on the time axis, spectrum and cloud of one phase."""

    def test_phase_limits(self, client: TestClient, user_id: str) -> None:
        """Lying, transition, standing follow each other up to the end."""
        _send(client, user_id, _test_file(), protocol="orthostatic")
        detail = _detail(client, user_id, _TEST)

        body = _series(client, user_id, _TEST, kind="hr").json()

        phases = body["phases"]
        assert phases["supine"]["start_sec"] == 0
        assert phases["supine"]["end_sec"] == phases["transition"]["start_sec"]
        assert phases["transition"]["end_sec"] == phases["standing"]["start_sec"]
        assert phases["standing"]["end_sec"] == pytest.approx(body["t"][-1], abs=1e-3)
        assert body["t"][-1] == pytest.approx(detail["duration_sec"], abs=1e-3)
        lying = phases["supine"]["end_sec"] - phases["supine"]["start_sec"]
        assert lying == pytest.approx(detail["supine"]["duration_sec"])

    @pytest.mark.parametrize(
        ("params", "phase"),
        [
            ({}, "supine"),
            ({"phase": "supine"}, "supine"),
            ({"phase": "standing"}, "standing"),
        ],
    )
    @pytest.mark.parametrize("kind", ["spectrum", "poincare"])
    def test_one_phase(
        self, client: TestClient, user_id: str, kind: str, params: dict, phase: str
    ) -> None:
        """Lying by default; the values of that phase in the detail."""
        _send(client, user_id, _test_file(), protocol="orthostatic")
        metrics = _detail(client, user_id, _TEST)[phase]["metrics"]

        body = _series(client, user_id, _TEST, kind=kind, **params).json()

        assert body["phase"] == phase
        if kind == "spectrum":
            assert body["band_powers"]["hf"] == pytest.approx(metrics["hf"])
            assert body["band_powers"]["lf"] == pytest.approx(metrics["lf"])
        else:
            assert body["sd1"] == pytest.approx(metrics["sd1"])

    def test_phases_no_longer_found(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Stored RR in which cardiolab finds no change of position."""
        _send(client, user_id, _test_file(), protocol="orthostatic")
        repo.raw[(user_id, _DAY, "orthostatic")]["rr"] = [900.0] * 300 + [
            880.0,
            920.0,
        ] * 150

        response = _series(client, user_id, _TEST, kind="rr")

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "phases_not_detected"


class TestRefusals:
    """Codes for the site."""

    @pytest.mark.parametrize(
        ("path", "params"),
        [
            (_RESTING, {"kind": "spectrum", "phase": "supine"}),
            (_RESTING, {"kind": "rr", "phase": "standing"}),
            (_TEST, {"kind": "rr", "phase": "supine"}),
            (_TEST, {"kind": "hr", "phase": "standing"}),
        ],
    )
    def test_phase_not_available(
        self, client: TestClient, user_id: str, path: str, params: dict
    ) -> None:
        """A phase only for the spectrum or the cloud of a test."""
        _send(client, user_id)
        _send(client, user_id, _test_file(), protocol="orthostatic")

        response = _series(client, user_id, path, **params)

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "phase_not_available"

    @pytest.mark.parametrize(
        "params", [{}, {"kind": "image"}, {"kind": "rr", "phase": "transition"}]
    )
    def test_invalid(self, client: TestClient, user_id: str, params: dict) -> None:
        """No kind, unknown kind or phase: standard validation."""
        _send(client, user_id)

        assert _series(client, user_id, _RESTING, **params).status_code == 422

    def test_not_found(self, client: TestClient, user_id: str) -> None:
        """No measurement that day."""
        response = _series(client, user_id, _RESTING, kind="rr")

        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "measurement_not_found"

    def test_other_user(self, client: TestClient, user_id: str, stores: tuple) -> None:
        """Another user's measurement is not found."""
        _send(client, user_id)
        other = str(uuid.uuid4())
        stores[0].accounts[other] = make_account(other)

        response = _series(client, other, _RESTING, kind="rr")

        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "measurement_not_found"

    def test_without_rr(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """An older import: the detail, but no chart."""
        _send(client, user_id)
        del repo.raw[(user_id, _DAY, "resting")]

        response = _series(client, user_id, _RESTING, kind="poincare")

        assert client.get(_RESTING, headers=auth_headers(user_id)).status_code == 200
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "raw_data_missing"

    def test_import_closed(
        self, client: TestClient, user_id: str, stores: tuple
    ) -> None:
        """No feature and no agreement needed, as for the detail."""
        _send(client, user_id)
        stores[2].set_state("import.polar", FeatureState.OFF, actor_id="a")
        stores[1].rows[user_id] = []

        assert _series(client, user_id, _RESTING, kind="hr").status_code == 200

    def test_nothing_is_stored(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """Computed on demand: the repository is the same afterwards."""
        _send(client, user_id, _test_file(), protocol="orthostatic")
        before = repr((repo.features, repo.orthostatic, repo.raw))

        for kind in ("rr", "hr", "spectrum", "poincare"):
            assert _series(client, user_id, _TEST, kind=kind).status_code == 200

        assert repr((repo.features, repo.orthostatic, repo.raw)) == before
