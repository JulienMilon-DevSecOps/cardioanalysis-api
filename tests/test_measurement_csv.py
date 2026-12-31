"""Unit tests of the CSV export: GET /v1/measurements/export.csv.

Measurements are created through the import route, with generated RR intervals.
The file is read back as a French spreadsheet does, and compared with the detail.
"""

import csv
import io
import math
import uuid
from datetime import date

import psycopg2
import pytest
from cardiolab.protocols.resting import HRVFeatures
from fastapi.testclient import TestClient

from app.routers import measurements
from app.routers.measurement_csv import COLUMNS, METRIC_COLUMNS, cell
from app.schemas.measurements import HrvMetrics
from app.services.accounts import AccountStatus
from tests.fakes import FakeHRVRepository, make_account
from tests.test_measurement_routes import _fill
from tests.tokens import auth_headers

_URL = "/v1/measurements/export.csv"


def _export(client: TestClient, user_id: str, protocol: str = "resting", **params):
    return client.get(
        _URL, params={"protocol": protocol} | params, headers=auth_headers(user_id)
    )


def _rows(response) -> list[dict[str, str]]:
    assert response.status_code == 200
    text = response.content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline=""), delimiter=";"))


def _detail(client: TestClient, user_id: str, protocol: str, day: str) -> dict:
    return client.get(
        f"/v1/measurements/{protocol}/{day}", headers=auth_headers(user_id)
    ).json()


def _same(written: str, value: float | None) -> bool:
    """Compare a cell with a value of the detail, at 4 decimals."""
    if value is None:
        return written == ""
    assert "." not in written
    return math.isclose(float(written.replace(",", ".")), value, abs_tol=5.1e-5)


class TestFile:
    """The file, as a spreadsheet reads it."""

    def test_headers(self, client: TestClient, user_id: str) -> None:
        """A download, whose name does not identify anyone."""
        response = _export(client, user_id)

        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.headers["content-disposition"] == (
            'attachment; filename="cardioanalysis-resting.csv"'
        )
        assert response.headers["cache-control"] == "no-store"

    def test_resting_values_are_those_of_the_detail(
        self, client: TestClient, user_id: str
    ) -> None:
        """Every value, one line per measurement, oldest first."""
        _fill(client, user_id)

        rows = _rows(_export(client, user_id))

        assert [r["date"] for r in rows] == [f"2026-01-0{d}" for d in range(1, 5)]
        for row in rows:
            assert list(row) == COLUMNS["resting"]
            detail = _detail(client, user_id, "resting", row["date"])
            assert row["quality"] == detail["quality"]["grade"]
            assert row["spectral_method"] == detail["spectral_method"]
            assert _same(row["artifact_pct"], detail["quality"]["artifact_pct"])
            assert _same(row["score"], detail["score"])
            assert _same(row["duration_sec"], detail["duration_sec"])
            for name, column in METRIC_COLUMNS.items():
                assert _same(row[column], detail["metrics"][name]), column

    def test_orthostatic_values_are_those_of_the_detail(
        self, client: TestClient, user_id: str
    ) -> None:
        """Both phases, the transition and the changes."""
        _fill(client, user_id)

        response = _export(client, user_id, "orthostatic")
        rows = _rows(response)

        assert (
            "cardioanalysis-orthostatic.csv" in response.headers["content-disposition"]
        )
        assert [r["date"] for r in rows] == ["2026-01-02", "2026-01-03"]
        for row in rows:
            assert list(row) == COLUMNS["orthostatic"]
            detail = _detail(client, user_id, "orthostatic", row["date"])
            changes = detail["changes"]
            expected = {
                "score": detail["score"],
                "standing_score": detail["standing_score"],
                "hr_rise_bpm": detail["hr_rise"]["bpm"],
                "transition_duration_sec": detail["transition"]["duration_sec"],
                "transition_peak_hr_bpm": detail["transition"]["peak_hr"],
                "delta_rmssd_ms": changes.pop("delta_rmssd"),
            } | changes
            for phase in ("supine", "standing"):
                expected[f"{phase}_duration_sec"] = detail[phase]["duration_sec"]
                for name, column in METRIC_COLUMNS.items():
                    expected[f"{phase}_{column}"] = detail[phase]["metrics"][name]
            for column, value in expected.items():
                assert _same(row[column], value), column
            assert float(row["hf_response_pct"].replace(",", ".")) < 0  # a number

    def test_missing_values_are_empty(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """An old measurement: no quality, values never computed."""
        repo.save_features(HRVFeatures(date="2026-01-01", rmssd=math.nan), user_id)

        (row,) = _rows(_export(client, user_id))

        assert (row["rmssd_ms"], row["quality"], row["artifact_pct"]) == ("", "", "")

    @pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
    def test_without_measurement(
        self, client: TestClient, user_id: str, protocol: str
    ) -> None:
        """The titles only; the mark tells Excel the encoding."""
        content = _export(client, user_id, protocol).content
        titles = ";".join(COLUMNS[protocol]) + "\r\n"
        assert content == b"\xef\xbb\xbf" + titles.encode()


def test_every_metric_of_the_detail_has_a_column() -> None:
    """A metric added to the API must be added to the file."""
    assert list(METRIC_COLUMNS) == list(HrvMetrics.model_fields)


@pytest.mark.parametrize("columns", COLUMNS.values(), ids=COLUMNS)
def test_titles_are_unique(columns: list[str]) -> None:
    """No column hides another."""
    assert len(set(columns)) == len(columns)


@pytest.mark.parametrize(
    ("value", "written"),
    [
        (None, ""),
        (date(2026, 12, 31), "2026-12-31"),
        (62.0, "62"),
        (100.0, "100"),
        (0.35, "0,35"),
        (-97.31239, "-97,3124"),
        (-0.00001, "0"),
        (12345.678, "12345,678"),
        ("lomb", "lomb"),
        ("=1+1", "'=1+1"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\t=1", "'\t=1"),
        ("\r=1", "'\r=1"),
    ],
)
def test_cell(value: object, written: str) -> None:
    """French numbers; a text never starts a formula, a negative number stays one."""
    assert cell(value) == written


class TestAccess:
    """Who gets which lines."""

    @pytest.mark.parametrize(
        ("params", "days"),
        [
            ({"from": "2026-01-03"}, ["03", "04"]),
            ({"to": "2026-01-02"}, ["01", "02"]),
            ({"from": "2026-01-02", "to": "2026-01-03"}, ["02", "03"]),
            ({"from": "2027-01-01"}, []),
        ],
    )
    def test_period(
        self, client: TestClient, user_id: str, params: dict, days: list[str]
    ) -> None:
        """Both days included."""
        _fill(client, user_id)
        rows = _rows(_export(client, user_id, **params))
        assert [r["date"][-2:] for r in rows] == days

    def test_period_upside_down(self, client: TestClient, user_id: str) -> None:
        """422 invalid_period."""
        response = _export(
            client, user_id, **{"from": "2026-02-01", "to": "2026-01-01"}
        )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "invalid_period"

    @pytest.mark.parametrize("params", [{}, {"protocol": "coherence"}])
    def test_protocol_is_required(
        self, client: TestClient, user_id: str, params: dict
    ) -> None:
        """One file per protocol."""
        response = client.get(_URL, params=params, headers=auth_headers(user_id))
        assert response.status_code == 422

    def test_only_mine(self, client: TestClient, user_id: str, stores: tuple) -> None:
        """No line of another user."""
        _fill(client, user_id)
        other = str(uuid.uuid4())
        stores[0].accounts[other] = make_account(other)
        assert _rows(_export(client, other)) == []

    def test_pending_account_is_refused(
        self, client: TestClient, user_id: str, stores: tuple
    ) -> None:
        """403."""
        stores[0].accounts[user_id] = make_account(
            user_id, status=AccountStatus.PENDING
        )
        assert _export(client, user_id).status_code == 403

    def test_requires_a_token(self, client: TestClient) -> None:
        """401."""
        assert client.get(_URL, params={"protocol": "resting"}).status_code == 401

    def test_database_down(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """503."""

        def down():
            raise psycopg2.OperationalError

        monkeypatch.setattr(measurements, "get_repository", down)
        assert _export(client, user_id).status_code == 503
