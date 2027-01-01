"""Unit tests of the recorded measurements: list, detail and deletion.

Measurements are created through the import route, with generated RR
intervals; repositories are in-memory fakes (see ``test_measurements.py``).
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.dependencies import get_audit_log
from app.routers import imports, measurements, workouts
from app.services.accounts import AccountStatus
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository, make_account
from tests.test_measurements import _file, _send, _test_file
from tests.tokens import auth_headers

_URL = "/v1/measurements"


def _fill(client: TestClient, user_id: str) -> None:
    """Rest on the 1st to the 4th of January, tests on the 2nd and the 3rd."""
    for day in (1, 2, 3, 4):
        _send(client, user_id, _file(seed=day), date=f"2026-01-0{day}")
    for day in (2, 3):
        _send(
            client,
            user_id,
            _test_file(seed=day),
            protocol="orthostatic",
            date=f"2026-01-0{day}",
        )


def _get(client: TestClient, user_id: str, path: str = "", **params):
    return client.get(_URL + path, params=params, headers=auth_headers(user_id))


def _delete(client: TestClient, user_id: str, path: str):
    return client.delete(_URL + path, headers=auth_headers(user_id))


class TestList:
    """GET /v1/measurements."""

    def test_most_recent_first(self, client: TestClient, user_id: str) -> None:
        """Both protocols; on the same day, the resting one first."""
        _fill(client, user_id)
        imported = _send(client, user_id, date="2026-01-05").json()

        body = _get(client, user_id).json()

        order = [(m["date"][-1], m["protocol"][0]) for m in body["items"]]
        assert order == [
            ("5", "r"),
            ("4", "r"),
            ("3", "r"),
            ("3", "o"),
            ("2", "r"),
            ("2", "o"),
            ("1", "r"),
        ]
        assert body["items"][0] == imported
        assert (body["total"], body["limit"], body["offset"]) == (7, 30, 0)

    @pytest.mark.parametrize(
        ("params", "dates"),
        [
            ({"protocol": "orthostatic"}, ["03", "02"]),
            ({"from": "2026-01-03"}, ["04", "03", "03"]),
            ({"to": "2026-01-01"}, ["01"]),
            ({"from": "2026-01-02", "to": "2026-01-02"}, ["02", "02"]),
            ({"from": "2027-01-01"}, []),
        ],
    )
    def test_filters(
        self, client: TestClient, user_id: str, params: dict, dates: list
    ) -> None:
        """Type and period, both days included; total counts what is found."""
        _fill(client, user_id)

        body = _get(client, user_id, **params).json()

        assert [m["date"][-2:] for m in body["items"]] == dates
        assert body["total"] == len(dates)

    def test_pages(self, client: TestClient, user_id: str) -> None:
        """Limit and offset cut the list; total stays the same."""
        _fill(client, user_id)

        body = _get(client, user_id, limit=2, offset=3).json()

        assert [(m["date"][-1], m["protocol"][0]) for m in body["items"]] == [
            ("2", "r"),
            ("2", "o"),
        ]
        assert body["total"] == 6
        assert _get(client, user_id, offset=10).json()["items"] == []

    @pytest.mark.parametrize(
        "params",
        [
            {"limit": 0},
            {"limit": 101},
            {"offset": -1},
            {"protocol": "coherence"},
            {"from": "10/01/2026"},
        ],
    )
    def test_invalid(self, client: TestClient, user_id: str, params: dict) -> None:
        """Standard validation errors."""
        assert _get(client, user_id, **params).status_code == 422

    def test_period_upside_down(self, client: TestClient, user_id: str) -> None:
        """From after to: a code for the site."""
        response = _get(client, user_id, **{"from": "2026-02-01", "to": "2026-01-01"})

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "invalid_period"

    def test_only_mine(self, client: TestClient, user_id: str, stores: tuple) -> None:
        """Another user's measurements never appear."""
        _fill(client, user_id)
        other = str(uuid.uuid4())
        stores[0].accounts[other] = make_account(other)

        assert _get(client, other).json() == {
            "items": [],
            "total": 0,
            "limit": 30,
            "offset": 0,
        }


class TestDetail:
    """GET /v1/measurements/{protocol}/{day}."""

    def test_resting(self, client: TestClient, user_id: str) -> None:
        """The summary of the import, every metric and the spectral method."""
        imported = _send(client, user_id).json()

        body = _get(client, user_id, f"/resting/{imported['date']}").json()

        metrics = body.pop("metrics")
        assert body.pop("spectral_method") == "lomb"
        assert body == imported
        assert len(metrics) == 19
        assert metrics["rmssd"] == imported["rmssd"]
        assert metrics["hf"] > 0

    def test_orthostatic(self, client: TestClient, user_id: str) -> None:
        """Metrics of both phases and the changes; no interpretation."""
        imported = _send(client, user_id, _test_file(), protocol="orthostatic")
        day = imported.json()["date"]

        response = _get(client, user_id, f"/orthostatic/{day}")

        body = response.json()
        supine, standing = body["supine"], body["standing"]
        assert supine.pop("metrics")["rmssd"] == supine["rmssd"]
        assert len(standing.pop("metrics")) == 19
        changes = body.pop("changes")
        assert changes["hf_response_pct"] < 0
        assert changes["delta_rmssd"] > 0
        assert body.pop("spectral_method") == "lomb"
        assert body == imported.json()
        assert "interpretation" not in response.text

    @pytest.mark.parametrize("path", ["/resting/2026-01-16", "/orthostatic/2026-01-15"])
    def test_not_found(self, client: TestClient, user_id: str, path: str) -> None:
        """Absent day, or the other protocol on that day."""
        _send(client, user_id)

        response = _get(client, user_id, path)

        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "measurement_not_found"

    def test_other_user_is_not_found(
        self, client: TestClient, user_id: str, stores: tuple
    ) -> None:
        """Exactly as an absent measurement."""
        day = _send(client, user_id).json()["date"]
        other = str(uuid.uuid4())
        stores[0].accounts[other] = make_account(other)

        assert (
            _get(client, other, f"/resting/{day}").json()
            == _get(client, user_id, "/resting/2000-01-01").json()
        )

    @pytest.mark.parametrize("path", ["/coherence/2026-01-15", "/resting/15-01-2026"])
    def test_invalid(self, client: TestClient, user_id: str, path: str) -> None:
        """Unknown protocol or date format."""
        assert _get(client, user_id, path).status_code == 422


class TestDelete:
    """DELETE /v1/measurements/{protocol}/{day}."""

    def test_deleted_with_its_rr(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository
    ) -> None:
        """204, then 404; the test of the same day stays."""
        _fill(client, user_id)
        locks = repo.locks

        response = _delete(client, user_id, "/resting/2026-01-03")

        assert response.status_code == 204
        assert repo.locks == locks + 1
        assert response.content == b""
        assert (user_id, "2026-01-03") not in repo.features
        assert (user_id, "2026-01-03", "resting") not in repo.raw
        assert (user_id, "2026-01-03", "orthostatic") in repo.raw
        assert (user_id, "2026-01-03") in repo.orthostatic
        again = _delete(client, user_id, "/resting/2026-01-03")
        assert again.status_code == 404
        assert again.json()["detail"]["code"] == "measurement_not_found"

    @pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
    def test_next_scores_and_load(
        self, client: TestClient, user_id: str, repo: FakeHRVRepository, protocol: str
    ) -> None:
        """Later readiness recomputed; the load of that day cleared."""
        repo.profiles[user_id] = {"load_method": "hrv", "primary_protocol": protocol}
        repo.sessions[user_id] = [
            {"activity_id": d, "date": d, "duration_min": 60, "trimp": None}
            for d in ("2026-01-05", "2026-01-12")
        ]
        file = _test_file if protocol == "orthostatic" else _file
        for day in range(1, 13):
            _send(
                client,
                user_id,
                file(seed=day),
                protocol=protocol,
                date=f"2026-01-{day:02d}",
            )
        before = _get(client, user_id, protocol=protocol).json()["items"]
        loads = [s["trimp"] for s in repo.sessions[user_id]]
        assert None not in loads

        assert _delete(client, user_id, f"/{protocol}/2026-01-05").status_code == 204

        after = _get(client, user_id, protocol=protocol).json()["items"]
        assert len(after) == 11
        assert after[-4:] == before[-4:]  # the 1st to the 4th
        assert after[0]["score"] != before[0]["score"]
        assert [s["trimp"] for s in repo.sessions[user_id]][0] is None
        assert repo.sessions[user_id][1]["trimp"] != loads[1]

    def test_other_user_cannot(
        self, client: TestClient, user_id: str, stores: tuple, repo: FakeHRVRepository
    ) -> None:
        """404, and the measurement stays."""
        day = _send(client, user_id).json()["date"]
        other = str(uuid.uuid4())
        stores[0].accounts[other] = make_account(other)

        assert _delete(client, other, f"/resting/{day}").status_code == 404
        assert (user_id, day) in repo.features


class TestAccess:
    """Approved accounts; no feature and no agreement needed."""

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", ""),
            ("GET", "/resting/2026-01-15"),
            ("DELETE", "/resting/2026-01-15"),
        ],
    )
    def test_import_closed_and_agreement_missing(
        self, client: TestClient, user_id: str, stores: tuple, method: str, path: str
    ) -> None:
        """One's data stays reachable when the import is switched off."""
        _send(client, user_id)
        stores[2].set_state("import.polar", FeatureState.OFF, actor_id="a")
        stores[1].rows[user_id] = []

        response = client.request(method, _URL + path, headers=auth_headers(user_id))

        assert response.status_code in (200, 204)

    @pytest.mark.parametrize(
        "account_status", [AccountStatus.PENDING, AccountStatus.SUSPENDED]
    )
    def test_not_approved(
        self, client: TestClient, user_id: str, stores: tuple, account_status
    ) -> None:
        """403 with the status of the account."""
        stores[0].accounts[user_id] = make_account(user_id, status=account_status)

        response = _get(client, user_id)

        assert response.status_code == 403
        assert response.json()["detail"]["code"] == f"account_{account_status}"

    def test_without_token(self, client: TestClient) -> None:
        """No token → 401."""
        assert client.get(_URL).status_code == 401


def _calls(dependant) -> Iterator:
    """Every dependency of a route, nested ones included."""
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


@pytest.mark.parametrize("module", [imports, measurements, workouts])
def test_own_data_is_not_in_the_admin_journal(module) -> None:
    """An athlete's imports and deletions would form their measurement history."""
    routes = [route for route in module.router.routes if hasattr(route, "dependant")]

    assert routes
    for route in routes:
        assert get_audit_log not in set(_calls(route.dependant)), route.path
