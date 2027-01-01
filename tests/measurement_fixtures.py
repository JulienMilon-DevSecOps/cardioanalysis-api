"""Fixtures of the measurement tests: an approved user and in-memory stores.

Registered for the whole suite in ``conftest.py``.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest

from app.dependencies import get_accounts, get_consents, get_db, get_features
from app.main import app
from app.routers import imports, measurements, workouts
from app.services.consents import REQUIRED_CONSENTS, ConsentRecord, ConsentSource
from app.services.features import FeatureState
from tests.fakes import (
    FakeAccountRepository,
    FakeConsentRepository,
    FakeFeatureRepository,
    FakeHRVRepository,
    make_account,
    make_feature,
)


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeHRVRepository:
    """Install an in-memory repository; an import needs the user's lock."""
    fake = FakeHRVRepository()
    locked: list[str] = []
    fake.locks = 0  # writes taken under the lock, for the deletion tests

    @contextmanager
    def lock(_conn, user_id: str) -> Iterator[None]:
        locked.append(user_id)
        fake.locks += 1
        yield
        locked.remove(user_id)

    def open_locked() -> FakeHRVRepository:
        assert locked
        return fake

    for router in (imports, measurements, workouts):
        monkeypatch.setattr(router, "user_lock", lock)
    monkeypatch.setattr(imports, "get_repository", open_locked)
    monkeypatch.setattr(measurements, "get_repository", lambda: fake)
    monkeypatch.setattr(workouts, "get_repository", lambda: fake)
    return fake


@pytest.fixture
def stores() -> Iterator[tuple]:
    """Install empty accounts and consents, and the features open to everyone."""
    accounts, consents = FakeAccountRepository(), FakeConsentRepository()
    features = FakeFeatureRepository(
        make_feature("import.polar", FeatureState.ALL),
        make_feature("import.garmin_fit", FeatureState.ALL),
        make_feature("training.sessions", FeatureState.ALL),
    )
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
