"""Unit tests of the consents: rules (``app/services/consents.py``) and routes.

Accounts, consents and settings live in in-memory fakes (``tests/fakes.py``).
User ids are random test UUIDs.
"""

import uuid
from datetime import UTC, datetime

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies import get_accounts, get_consents, get_settings
from app.main import app
from app.services.accounts import AccountNotFoundError, AccountStatus
from app.services.consents import (
    REQUIRED_CONSENTS,
    ConsentRecord,
    ConsentSource,
    ConsentType,
    ConsentVersionMismatchError,
    ConsentVersionsUnavailableError,
    RequiredConsentWithdrawalError,
    current_states,
    decide,
    parse_versions,
)
from tests.fakes import (
    FakeAccountRepository,
    FakeConsentRepository,
    FakeSettingsRepository,
    make_account,
)
from tests.tokens import auth_headers

_VERSION = "2026-12"
_VERSIONS = {str(t): _VERSION for t in ConsentType}
_URL = "/v1/me/consents"


def _record(
    consent_type: ConsentType,
    *,
    granted: bool = True,
    version: str = _VERSION,
    source: ConsentSource = ConsentSource.PROFILE,
    day: int = 1,
) -> ConsentRecord:
    return ConsentRecord(
        consent_type, version, granted, source, datetime(2026, 12, day, tzinfo=UTC)
    )


# ── Rules ─────────────────────────────────────────────────────────────────────


class TestParseVersions:
    """The consent_versions setting must give a version for every type."""

    def test_complete_setting(self) -> None:
        """Every type gets its version."""
        assert parse_versions(_VERSIONS) == dict.fromkeys(ConsentType, _VERSION)

    @pytest.mark.parametrize(
        "value",
        [
            None,
            ["2026-12"],
            {k: v for k, v in _VERSIONS.items() if k != "newsletter"},
            {**_VERSIONS, "terms": ""},
            {**_VERSIONS, "terms": 3},
        ],
        ids=["missing", "not-an-object", "type-missing", "empty", "not-a-string"],
    )
    def test_unusable_setting(self, value: object) -> None:
        """A missing or incomplete setting is refused."""
        with pytest.raises(ConsentVersionsUnavailableError):
            parse_versions(value)


class TestCurrentStates:
    """Current state = latest row of each type."""

    def test_no_answer(self) -> None:
        """Every type is listed, unanswered and not up to date."""
        states = current_states([], dict.fromkeys(ConsentType, _VERSION))

        assert [s.consent_type for s in states] == list(ConsentType)
        assert all(s.granted is None and not s.up_to_date for s in states)
        assert {s.consent_type for s in states if s.required} == REQUIRED_CONSENTS

    def test_latest_row_wins(self) -> None:
        """History is newest first: the first row of a type is its state."""
        history = [
            _record(ConsentType.NEWSLETTER, granted=False, day=3),
            _record(ConsentType.NEWSLETTER, granted=True, day=2),
        ]

        state = current_states(history, dict.fromkeys(ConsentType, _VERSION))[-1]

        assert state.consent_type is ConsentType.NEWSLETTER
        assert state.granted is False
        assert state.up_to_date is True

    def test_older_version_is_not_up_to_date(self) -> None:
        """An answer about an older document is not up to date."""
        history = [_record(ConsentType.TERMS, version="2026-11")]

        versions = dict.fromkeys(ConsentType, _VERSION)
        state = next(
            s
            for s in current_states(history, versions)
            if s.consent_type is ConsentType.TERMS
        )

        assert state.granted is True
        assert state.up_to_date is False


class TestDecide:
    """What a change writes, or why it is refused."""

    def test_first_agreement(self) -> None:
        """A first answer comes from the profile."""
        source = decide(
            ConsentType.TERMS,
            granted=True,
            version=_VERSION,
            current_version=_VERSION,
            last=None,
        )
        assert source is ConsentSource.PROFILE

    def test_same_state_writes_nothing(self) -> None:
        """Repeating the current state adds no row."""
        source = decide(
            ConsentType.NEWSLETTER,
            granted=True,
            version=_VERSION,
            current_version=_VERSION,
            last=_record(ConsentType.NEWSLETTER),
        )
        assert source is None

    def test_agreeing_to_a_new_version_is_a_reconsent(self) -> None:
        """Agreeing again after the document changed is a reconsent."""
        source = decide(
            ConsentType.TERMS,
            granted=True,
            version=_VERSION,
            current_version=_VERSION,
            last=_record(ConsentType.TERMS, version="2026-11"),
        )
        assert source is ConsentSource.RECONSENT

    def test_optional_withdrawal(self) -> None:
        """The contact and newsletter agreements can be withdrawn."""
        source = decide(
            ConsentType.CONTACT,
            granted=False,
            version=_VERSION,
            current_version=_VERSION,
            last=_record(ConsentType.CONTACT),
        )
        assert source is ConsentSource.PROFILE

    @pytest.mark.parametrize("consent_type", sorted(REQUIRED_CONSENTS))
    def test_required_withdrawal_is_refused(self, consent_type: ConsentType) -> None:
        """age_18, terms and health_data cannot be withdrawn."""
        with pytest.raises(RequiredConsentWithdrawalError):
            decide(
                consent_type,
                granted=False,
                version=_VERSION,
                current_version=_VERSION,
                last=_record(consent_type),
            )

    def test_other_version_is_refused(self) -> None:
        """Only the version in force can be agreed to."""
        with pytest.raises(ConsentVersionMismatchError) as info:
            decide(
                ConsentType.TERMS,
                granted=True,
                version="2026-11",
                current_version=_VERSION,
                last=None,
            )
        assert info.value.current_version == _VERSION


# ── Routes ────────────────────────────────────────────────────────────────────


@pytest.fixture
def accounts():
    """Install an empty fake account store."""
    fake = FakeAccountRepository()
    app.dependency_overrides[get_accounts] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def consents():
    """Install an empty fake consent store."""
    fake = FakeConsentRepository()
    app.dependency_overrides[get_consents] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_consents, None)


@pytest.fixture
def settings():
    """Install the settings with every document in version 2026-12."""
    fake = FakeSettingsRepository(consent_versions=dict(_VERSIONS))
    app.dependency_overrides[get_settings] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_settings, None)


def _user(accounts: FakeAccountRepository, account_status: AccountStatus) -> str:
    user_id = str(uuid.uuid4())
    accounts.accounts[user_id] = make_account(user_id, status=account_status)
    return user_id


def _post(client: TestClient, user_id: str, consent_type: str, *, granted=True):
    return client.post(
        _URL,
        headers=auth_headers(user_id),
        json={"type": consent_type, "granted": granted, "version": _VERSION},
    )


def _current(body: dict, consent_type: str) -> dict:
    return next(c for c in body["current"] if c["type"] == consent_type)


@pytest.mark.usefixtures("settings")
class TestReadConsents:
    """GET /v1/me/consents."""

    @pytest.mark.parametrize("account_status", list(AccountStatus))
    def test_every_status_can_read(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        account_status: AccountStatus,
    ) -> None:
        """Rejected and suspended accounts can still read their agreements."""
        user_id = _user(accounts, account_status)

        response = client.get(_URL, headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_200_OK

    def test_never_answered(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
    ) -> None:
        """Every type is listed with granted null; the history is empty."""
        user_id = _user(accounts, AccountStatus.APPROVED)

        body = client.get(_URL, headers=auth_headers(user_id)).json()

        assert [c["type"] for c in body["current"]] == [str(t) for t in ConsentType]
        assert body["history"] == []
        health = _current(body, "health_data")
        assert health == {
            "type": "health_data",
            "required": True,
            "granted": None,
            "version": None,
            "recorded_at": None,
            "current_version": _VERSION,
            "up_to_date": False,
        }
        assert _current(body, "newsletter")["required"] is False

    def test_without_account(
        self, client: TestClient, accounts: FakeAccountRepository
    ) -> None:
        """No account → 403 account_missing (through get_account)."""
        response = client.get(_URL, headers=auth_headers(str(uuid.uuid4())))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_missing"

    def test_setting_missing(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        settings: FakeSettingsRepository,
    ) -> None:
        """Versions not configured → 503, not 500."""
        settings.values.clear()
        user_id = _user(accounts, AccountStatus.APPROVED)

        response = client.get(_URL, headers=auth_headers(user_id))

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"]["code"] == "consent_versions_unavailable"


@pytest.mark.usefixtures("settings")
class TestChangeConsent:
    """POST /v1/me/consents."""

    @pytest.mark.parametrize(
        "account_status", [AccountStatus.PENDING, AccountStatus.APPROVED]
    )
    def test_agreement_is_recorded(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        account_status: AccountStatus,
    ) -> None:
        """A change adds a row and the new state is returned."""
        user_id = _user(accounts, account_status)

        response = _post(client, user_id, "health_data")

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        state = _current(body, "health_data")
        assert state["granted"] is True
        assert state["up_to_date"] is True
        assert [(h["type"], h["source"]) for h in body["history"]] == [
            ("health_data", "profile")
        ]

    @pytest.mark.parametrize(
        "account_status", [AccountStatus.REJECTED, AccountStatus.SUSPENDED]
    )
    def test_rejected_and_suspended_cannot_change(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        account_status: AccountStatus,
    ) -> None:
        """Read only for rejected and suspended accounts."""
        user_id = _user(accounts, account_status)

        response = _post(client, user_id, "newsletter")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == f"account_{account_status}"
        assert consents.history(user_id) == []

    def test_each_change_adds_a_row_and_repeats_add_none(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
    ) -> None:
        """Agree, repeat, withdraw: two rows, newest first."""
        user_id = _user(accounts, AccountStatus.APPROVED)

        _post(client, user_id, "newsletter")
        _post(client, user_id, "newsletter")
        body = _post(client, user_id, "newsletter", granted=False).json()

        assert [h["granted"] for h in body["history"]] == [False, True]
        assert _current(body, "newsletter")["granted"] is False

    @pytest.mark.parametrize("consent_type", ["age_18", "terms", "health_data"])
    def test_required_withdrawal_points_to_account_deletion(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        consent_type: str,
    ) -> None:
        """Withdrawing a required agreement → 409, nothing written."""
        user_id = _user(accounts, AccountStatus.APPROVED)
        _post(client, user_id, consent_type)

        response = _post(client, user_id, consent_type, granted=False)

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "use_account_deletion"
        assert len(consents.history(user_id)) == 1

    def test_other_version_is_refused(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
    ) -> None:
        """A version that is not in force → 422 consent_version_mismatch."""
        user_id = _user(accounts, AccountStatus.APPROVED)

        response = client.post(
            _URL,
            headers=auth_headers(user_id),
            json={"type": "terms", "granted": True, "version": "2026-11"},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        detail = response.json()["detail"]
        assert detail["code"] == "consent_version_mismatch"
        assert _VERSION in detail["message"]
        assert consents.history(user_id) == []

    def test_new_document_version_gives_a_reconsent(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        settings: FakeSettingsRepository,
    ) -> None:
        """After the terms change, the old answer is out of date until agreed."""
        user_id = _user(accounts, AccountStatus.APPROVED)
        _post(client, user_id, "terms")
        settings.values["consent_versions"] = {**_VERSIONS, "terms": "2027-03"}

        before = client.get(_URL, headers=auth_headers(user_id)).json()
        response = client.post(
            _URL,
            headers=auth_headers(user_id),
            json={"type": "terms", "granted": True, "version": "2027-03"},
        )

        assert _current(before, "terms")["up_to_date"] is False
        body = response.json()
        assert _current(body, "terms")["up_to_date"] is True
        assert [h["source"] for h in body["history"]] == ["reconsent", "profile"]

    @pytest.mark.parametrize(
        "payload",
        [
            {"type": "marketing", "granted": True, "version": _VERSION},
            {"type": "terms", "granted": True},
            {"type": "terms", "granted": True, "version": ""},
            {"type": "terms", "granted": True, "version": "x" * 21},
        ],
        ids=["unknown-type", "no-version", "empty-version", "long-version"],
    )
    def test_invalid_body(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        payload: dict,
    ) -> None:
        """Malformed requests are refused by validation."""
        user_id = _user(accounts, AccountStatus.APPROVED)

        response = client.post(_URL, headers=auth_headers(user_id), json=payload)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert consents.history(user_id) == []

    def test_account_deleted_during_the_request(
        self,
        client: TestClient,
        accounts: FakeAccountRepository,
        consents: FakeConsentRepository,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The account vanished before the write → 403 account_missing."""
        user_id = _user(accounts, AccountStatus.APPROVED)

        def gone(*args: object, **kwargs: object) -> bool:
            raise AccountNotFoundError(user_id)

        monkeypatch.setattr(consents, "record", gone)

        response = _post(client, user_id, "newsletter")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"]["code"] == "account_missing"

    def test_without_token(self, client: TestClient) -> None:
        """No token → 401."""
        response = client.post(
            _URL, json={"type": "terms", "granted": True, "version": _VERSION}
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
