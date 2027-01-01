"""Unit tests of the import preview: files, refusals, size limit, access.

The files are generated here: no real recording. Accounts and features live
in in-memory fakes (``tests/fakes.py``).
"""

import io
import logging
import random
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import anyio
import pytest
from cardiolab.sensors_tools import RECORDING_FORMATS, RECORDING_TYPES
from cardiolab.signals.quality import GRADES
from cardiolab.signals.rr import RRSeries
from fastapi.testclient import TestClient

from app import uploads
from app.dependencies import get_accounts, get_features
from app.main import app
from app.schemas import imports as schemas
from app.services import imports as service
from app.services.accounts import AccountStatus
from app.services.features import FeatureState
from tests.fakes import (
    FakeAccountRepository,
    FakeFeatureRepository,
    make_account,
    make_feature,
)
from tests.tokens import auth_headers

_URL = "/v1/imports/preview"


def _beats(n: int, low: int = 850, high: int = 950) -> list[int]:
    rng = random.Random(1)  # noqa: S311 — not cryptographic
    return [rng.randint(low, high) for _ in range(n)]


def _text(beats: list[int]) -> bytes:
    return "\n".join(map(str, beats)).encode()


_RESTING = _text(_beats(330))  # 5 min at 67 bpm
_CSV = (
    "Phone timestamp;RR-interval [ms]\n"
    + "\n".join(f"2026-01-01T08:00:00.000;{b}" for b in _beats(330))
).encode()
_FIT = b"\x0e\x10\x00\x00\x00\x00\x00\x00.FIT" + b"\x00" * 50


@pytest.fixture
def accounts() -> Iterator[FakeAccountRepository]:
    """Install an empty account store."""
    fake = FakeAccountRepository()
    app.dependency_overrides[get_accounts] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_accounts, None)


@pytest.fixture
def features() -> Iterator[FakeFeatureRepository]:
    """Install the features of the route, open to everyone."""
    fake = FakeFeatureRepository(
        make_feature("import.polar", FeatureState.ALL),
        make_feature("import.garmin_fit", FeatureState.ALL),
    )
    app.dependency_overrides[get_features] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_features, None)


@pytest.fixture
def user_id(accounts: FakeAccountRepository, features: FakeFeatureRepository) -> str:
    """Return an approved user."""
    uid = str(uuid.uuid4())
    accounts.accounts[uid] = make_account(uid)
    return uid


@pytest.fixture(autouse=True)
def temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Watch the temporary files: every test must leave none behind."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    yield tmp_path
    assert list(tmp_path.iterdir()) == []


def _send(client: TestClient, user_id: str, content: bytes, name: str = "rr.txt"):
    return client.post(
        _URL, files={"file": (name, content)}, headers=auth_headers(user_id)
    )


class TestPreview:
    """Files the API reads."""

    def test_text_file(self, client: TestClient, user_id: str) -> None:
        """One RR interval per line; the unknown date stays null."""
        response = _send(client, user_id, _RESTING)

        assert response.status_code == 200
        body = response.json()
        assert "5.0 min" in body.pop("reason")
        assert body == {
            "format": "rr_text",
            "suggested_type": "resting",
            "date": None,
            "n_beats": 330,
            "duration_sec": round(sum(_beats(330)) / 1000, 1),
            "quality": {"grade": "good", "artifact_pct": 0.0},
            "workout": None,
        }

    def test_csv_file(self, client: TestClient, user_id: str) -> None:
        """RR column of a CSV, with other columns."""
        body = _send(client, user_id, _CSV, "polar.csv").json()

        assert body["format"] == "rr_csv"
        assert body["n_beats"] == 330
        assert body["suggested_type"] == "resting"

    def test_orthostatic(self, client: TestClient, user_id: str) -> None:
        """Lying then standing: the other type is suggested."""
        beats = _beats(330, 980, 1020) + _beats(450, 700, 740)

        body = _send(client, user_id, _text(beats)).json()

        assert body["suggested_type"] == "orthostatic"

    def test_extension_does_not_matter(self, client: TestClient, user_id: str) -> None:
        """Only the content counts."""
        assert _send(client, user_id, _RESTING, "x.pdf").json()["format"] == "rr_text"

    def test_quality_after_correction(self, client: TestClient, user_id: str) -> None:
        """One missed beat is corrected: the recording is not « poor »."""
        beats = _beats(330)
        beats[150] = 1800

        quality = _send(client, user_id, _text(beats)).json()["quality"]

        assert quality["grade"] == "good"
        assert 0 < quality["artifact_pct"] < 1


class TestRefusals:
    """Files the API cannot use: 422 and a code, never 500."""

    @pytest.mark.parametrize(
        ("content", "code"),
        [
            (b"<html>\n<p>Hello</p>\n</html>", "unsupported_format"),
            (b"a,b\n1,2\n", "unsupported_format"),
            (b"\x89PNG\r\n\x00\x00\x00", "unsupported_format"),
            (_FIT, "unreadable_file"),
            (b"date,rMSSD,HR\n2026-01-01,50,60\n", "unsupported_format"),
            (b"", "unreadable_file"),
            (b" \n\n", "unreadable_file"),
            (b"a,rr\n1," + b"9" * 200_000, "unreadable_file"),
            (b"1e308\n" * 10, "no_rr_intervals"),  # dropped by cardiolab (MAX_RR_MS)
            (b"0\n0\n", "no_rr_intervals"),
            (b"a,rr\n1,abc\n", "no_rr_intervals"),
        ],
        ids=[
            "text",
            "csv-without-rr",
            "binary",
            "truncated-fit",
            "hrv4training",
            "empty",
            "blank",
            "malformed-csv",
            "overflow",
            "zeros",
            "csv-without-value",
        ],
    )
    def test_refused(
        self, client: TestClient, user_id: str, content: bytes, code: str
    ) -> None:
        """Each problem has its code."""
        response = _send(client, user_id, content)

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code

    @pytest.mark.parametrize(
        "content",
        [
            b"800\n" * (service.MAX_LINES + 1),
            b"800\x0b" * (service.MAX_LINES + 1),
            b"date,rmssd,rr_intervals\n2026-01-01,50,"
            + b"800 " * (service.MAX_NUMBERS + 1),
        ],
        ids=["lines", "other-separator", "one-line"],
    )
    def test_too_long_is_not_analysed(
        self,
        client: TestClient,
        user_id: str,
        monkeypatch: pytest.MonkeyPatch,
        content: bytes,
    ) -> None:
        """A small file may hold hours of computation: refused before it."""
        monkeypatch.setattr(service, "inspect_recording", pytest.fail)

        response = _send(client, user_id, content)

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "recording_too_long"

    def test_absurd_value_dropped(self, client: TestClient, user_id: str) -> None:
        """A value no heart makes (damaged file) is dropped, the rest described."""
        beats = [str(b) for b in _beats(330)]
        beats[150] = "1800"  # an artefact, for the correction to run
        beats.insert(200, "1e43")

        response = _send(client, user_id, "\n".join(beats).encode())

        assert response.status_code == 200
        assert response.json()["n_beats"] == 330
        assert response.json()["quality"]["grade"] == "good"

    def test_correction_failure_refused(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A correction cardiolab cannot compute: ``unusable_signal``, never 500."""

        def broken(*_args: object, **_kwargs: object) -> None:
            raise ValueError("x must be strictly increasing")

        monkeypatch.setattr(RRSeries, "correct_artifacts", broken)
        beats = _beats(330)
        beats[150] = 1800

        response = _send(client, user_id, _text(beats))

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "unusable_signal"

    def test_without_file(self, client: TestClient, user_id: str) -> None:
        """Standard validation error."""
        response = client.post(_URL, headers=auth_headers(user_id))

        assert response.status_code == 422

    def test_name_is_neither_logged_nor_returned(
        self, client: TestClient, user_id: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A file name may hold a person's name."""
        with caplog.at_level(logging.DEBUG, logger="app"):
            response = _send(client, user_id, b"a,b\n1,2\n", "jane-doe.csv")

        assert "jane" not in response.text + caplog.text
        assert "recording-" not in response.text

    def test_temporary_file_erased_after_a_crash(
        self, temp_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unexpected error does not leave the file behind either."""

        def crash(path: str, max_beats: int | None = None):
            assert Path(path).read_bytes() == _RESTING
            assert Path(path).parent == temp_dir
            raise RuntimeError("bug")

        monkeypatch.setattr(service, "inspect_recording", crash)

        with pytest.raises(RuntimeError):
            service.preview_recording(io.BytesIO(_RESTING))
        assert list(temp_dir.iterdir()) == []


class TestSizeLimit:
    """413 over the limit, without reading the rest."""

    @pytest.fixture(autouse=True)
    def _small_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(uploads, "MAX_FILE_BYTES", len(_RESTING))
        monkeypatch.setattr(uploads, "FORM_OVERHEAD_BYTES", 1024)

    def test_exact_limit(self, client: TestClient, user_id: str) -> None:
        """The limit itself is accepted, one byte more is not."""
        assert _send(client, user_id, _RESTING).status_code == 200

        response = _send(client, user_id, _RESTING + b"\n")

        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "file_too_large"
        assert response.json()["detail"]["max_size_mb"] == 10

    def test_declared_length(self, client: TestClient, user_id: str) -> None:
        """Content-Length over the limit: refused at once."""
        response = _send(client, user_id, b"8" * 100_000)

        assert response.status_code == 413

    def test_reading_stops(self, user_id: str) -> None:
        """Without a declared length, the body is not read to the end."""
        read = 0
        sent: list[dict] = []

        # Called without TestClient, which joins the whole body beforehand
        async def receive() -> dict:
            nonlocal read
            read += 1
            start = (
                b'--x\r\nContent-Disposition: form-data; name="file"; '
                b'filename="a"\r\n\r\n'
            )
            body = start if read == 1 else b"800\n" * 250
            return {"type": "http.request", "body": body, "more_body": read < 100}

        async def send(message: dict) -> None:
            sent.append(message)

        headers = auth_headers(user_id) | {
            "Content-Type": "multipart/form-data; boundary=x"
        }
        scope = {
            "type": "http",
            "method": "POST",
            "path": _URL,
            "query_string": b"",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }

        anyio.run(app, scope, receive, send)

        assert sent[0]["status"] == 413
        assert read < 10


class TestAccess:
    """Approved accounts with the feature."""

    def test_without_token(self, client: TestClient) -> None:
        """No token → 401."""
        assert client.post(_URL, files={"file": b"800"}).status_code == 401

    def test_feature_off(
        self, client: TestClient, user_id: str, features: FakeFeatureRepository
    ) -> None:
        """Feature switched off → 403."""
        features.set_state("import.polar", FeatureState.OFF, actor_id="a")

        response = _send(client, user_id, _RESTING)

        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "feature_disabled"

    def test_pending_account(
        self, client: TestClient, user_id: str, accounts: FakeAccountRepository
    ) -> None:
        """Not approved yet → 403."""
        accounts.accounts[user_id] = make_account(user_id, status=AccountStatus.PENDING)

        response = _send(client, user_id, _RESTING)

        assert response.json()["detail"]["code"] == "account_pending"


def test_schema_values_are_those_of_cardiolab() -> None:
    """A value changed in cardiolab must change in the API too."""
    assert set(get_args(schemas.RecordingFormat)) == service.SUPPORTED_FORMATS
    assert service.SUPPORTED_FORMATS.issubset(RECORDING_FORMATS)
    assert set(get_args(schemas.RecordingType)) == set(RECORDING_TYPES)
    assert set(get_args(schemas.QualityGrade)) == set(GRADES)
