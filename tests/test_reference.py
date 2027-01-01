"""Unit tests of the reference lists: GET /v1/reference/sports."""

import re

import pytest
from cardiolab.sports import FAMILIES, SPORTS
from fastapi.testclient import TestClient

from app.services.accounts import AccountStatus
from tests.fakes import make_account
from tests.tokens import auth_headers

_URL = "/v1/reference/sports"


def _read(client: TestClient, user_id: str) -> dict:
    response = client.get(_URL, headers=auth_headers(user_id))
    assert response.status_code == 200
    return response.json()


class TestSports:
    """The list, for an approved account without any open feature."""

    def test_same_as_cardiolab(self, client: TestClient, user_id: str) -> None:
        """Same sports, same order, same labels, families and colours."""
        assert _read(client, user_id)["sports"] == [
            {
                "code": sport.code,
                "label_fr": sport.label_fr,
                "label_en": sport.label_en,
                "family": sport.family,
                "color": sport.color,
            }
            for sport in SPORTS.values()
        ]

    def test_families(self, client: TestClient, user_id: str) -> None:
        """Each language in its own field: cardiolab gives English first."""
        families = _read(client, user_id)["families"]

        assert [family["code"] for family in families] == list(FAMILIES)
        assert families[1] == {
            "code": "strength",
            "label_fr": "Force et fitness",
            "label_en": "Strength & fitness",
        }

    def test_usable_by_the_site(self, client: TestClient, user_id: str) -> None:
        """Known families, unique codes, valid colours, ``other`` last."""
        body = _read(client, user_id)
        codes = [sport["code"] for sport in body["sports"]]
        families = {family["code"] for family in body["families"]}

        assert len(set(codes)) == len(codes)
        assert codes[-1] == "other"
        assert {sport["family"] for sport in body["sports"]} == families
        assert all(
            re.fullmatch(r"#[0-9a-f]{6}", sport["color"]) for sport in body["sports"]
        )


class TestAccess:
    """Who may read the list."""

    def test_without_token(self, client: TestClient) -> None:
        """No token → 401."""
        assert client.get(_URL).status_code == 401

    @pytest.mark.parametrize(
        "account_status",
        [AccountStatus.PENDING, AccountStatus.REJECTED, AccountStatus.SUSPENDED],
    )
    def test_not_approved(
        self, client: TestClient, user_id: str, stores: tuple, account_status
    ) -> None:
        """403 with the status of the account."""
        stores[0].accounts[user_id] = make_account(user_id, status=account_status)

        response = client.get(_URL, headers=auth_headers(user_id))

        assert response.status_code == 403
        assert response.json()["detail"]["code"] == f"account_{account_status}"
