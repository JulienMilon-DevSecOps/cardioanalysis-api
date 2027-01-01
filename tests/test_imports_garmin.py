"""Unit tests of the import of Garmin FIT files (spec 05, IMP-49 to 55).

The FIT files are built by ``tests/fit_files.py`` with invented beats and read
by the real ``fitdecode``: no real recording.
"""

import random

import pytest
from cardiolab.sensors_tools import RecordingTooLongError
from cardiolab.sensors_tools import inspect as cardiolab_inspect
from fastapi.testclient import TestClient

from app.services import imports
from app.services.features import FeatureState
from tests.fakes import FakeHRVRepository
from tests.fit_files import fit_file
from tests.test_measurements import _DAY
from tests.tokens import auth_headers


def _beats(seed: int, n: int, low: int, high: int) -> list[float]:
    rng = random.Random(seed)  # noqa: S311 — not cryptographic
    return [float(rng.randint(low, high)) for _ in range(n)]


_RESTING = _beats(1, 330, 850, 950)
_TEST = _RESTING + _beats(2, 420, 690, 710)


def _preview(client: TestClient, user_id: str, content: bytes):
    return client.post(
        "/v1/imports/preview",
        files={"file": ("activity.fit", content)},
        headers=auth_headers(user_id),
    )


def _import(client: TestClient, user_id: str, content: bytes, protocol="resting"):
    return client.post(
        "/v1/imports",
        files={"file": ("activity.fit", content)},
        data={"protocol": protocol, "date": _DAY},
        headers=auth_headers(user_id),
    )


def _code(response) -> str:
    return response.json()["detail"]["code"]


class TestPreview:
    """What a FIT file holds."""

    def test_resting(self, client: TestClient, user_id: str) -> None:
        """Format, type, date of the start (UTC) and quality."""
        response = _preview(client, user_id, fit_file(_RESTING))

        assert response.status_code == 200
        body = response.json()
        assert body["format"] == "garmin_fit"
        assert body["suggested_type"] == "resting"
        assert body["date"] == "2026-01-15"
        assert body["n_beats"] == 330
        assert body["quality"]["grade"] == "good"

    def test_orthostatic(self, client: TestClient, user_id: str) -> None:
        """Lying then standing in one activity."""
        body = _preview(client, user_id, fit_file(_TEST)).json()

        assert body["suggested_type"] == "orthostatic"

    @pytest.mark.parametrize(
        ("beats", "sport", "code"),
        [
            (_RESTING, "running", "running"),
            ([], "cycling", "cycling"),
            ([], "rock_climbing", "other"),  # unknown to cardiolab
        ],
    )
    def test_workout_is_described(
        self, client: TestClient, user_id: str, beats: list, sport: str, code: str
    ) -> None:
        """A sport makes a workout, with or without RR intervals."""
        content = fit_file(beats, sport=sport, hr=142, duration=3690)

        body = _preview(client, user_id, content).json()

        assert body["suggested_type"] == "workout"
        assert body["date"] == "2026-01-15"
        assert (body["n_beats"], body["quality"]) == (0, None)
        assert body["duration_sec"] == 3690
        assert body["workout"] == {
            "start_time": "2026-01-15T06:30:00Z",
            "sport": code,
            "duration_min": 61.5,
            "hr_mean": 142,
        }

    @pytest.mark.parametrize(
        ("values", "duration", "hr_mean"),
        [
            ({"hr": 0}, 10, None),
            ({"hr": 29}, 10, None),
            ({"hr": 251}, 10, None),
            ({"duration": 0}, None, 60),
            ({"duration": 90_000, "step": 9000}, None, 60),
        ],
    )
    def test_impossible_values_are_left_out(
        self, client: TestClient, user_id: str, values: dict, duration, hr_mean
    ) -> None:
        """The user enters what the file does not say."""
        content = fit_file([], sport="running", **values)

        workout = _preview(client, user_id, content).json()["workout"]

        assert (workout["duration_min"], workout["hr_mean"]) == (duration, hr_mean)

    def test_activity_without_a_precise_sport(
        self, client: TestClient, user_id: str
    ) -> None:
        """« Training » (breathing, other): judged on its beats."""
        body = _preview(client, user_id, fit_file(_RESTING, sport="training")).json()

        assert body["suggested_type"] == "resting"
        assert body["workout"] is None

    @pytest.mark.parametrize("records", [True, False])
    def test_without_rr(self, client: TestClient, user_id: str, records: bool) -> None:
        """Not a workout, no beat intervals: the watch setting is missing."""
        response = _preview(client, user_id, fit_file([], records=records))

        assert response.status_code == 422
        assert _code(response) == "no_rr_intervals"


class TestFeatures:
    """``import.garmin_fit`` for FIT files, ``import.polar`` for the others."""

    @pytest.mark.parametrize(
        ("closed", "fit_status", "text_status"),
        [("import.garmin_fit", 403, 200), ("import.polar", 200, 403)],
    )
    def test_one_feature_per_format(
        self,
        client: TestClient,
        user_id: str,
        stores: tuple,
        closed: str,
        fit_status: int,
        text_status: int,
    ) -> None:
        """Closing one leaves the other open."""
        stores[2].set_state(closed, FeatureState.OFF, actor_id="a")
        text = "\n".join(str(round(v)) for v in _RESTING).encode()

        fit = _preview(client, user_id, fit_file(_RESTING))
        other = _preview(client, user_id, text)

        assert (fit.status_code, other.status_code) == (fit_status, text_status)
        refused = fit if fit_status == 403 else other
        assert _code(refused) == "feature_disabled"

    def test_import_closed(
        self, client: TestClient, user_id: str, stores: tuple, repo: FakeHRVRepository
    ) -> None:
        """The import too; nothing is written."""
        stores[2].set_state("import.garmin_fit", FeatureState.OFF, actor_id="a")

        response = _import(client, user_id, fit_file(_RESTING))

        assert response.status_code == 403
        assert repo.raw == {}

    def test_checked_before_reading(
        self, client: TestClient, user_id: str, stores: tuple, monkeypatch
    ) -> None:
        """A closed format is refused from its first bytes."""
        stores[2].set_state("import.garmin_fit", FeatureState.OFF, actor_id="a")

        def never(*_args: object) -> None:
            raise AssertionError("the file was read")

        monkeypatch.setattr(imports, "inspect_recording", never)

        assert _preview(client, user_id, fit_file(_RESTING)).status_code == 403


class TestImport:
    """Measurements recorded from a FIT file."""

    @pytest.mark.parametrize(
        ("beats", "protocol"), [(_RESTING, "resting"), (_TEST, "orthostatic")]
    )
    def test_recorded(
        self,
        client: TestClient,
        user_id: str,
        repo: FakeHRVRepository,
        beats: list,
        protocol: str,
    ) -> None:
        """201; the RR intervals stored are those of the file."""
        response = _import(client, user_id, fit_file(beats), protocol)

        assert response.status_code == 201
        assert response.json()["protocol"] == protocol
        assert repo.raw[(user_id, _DAY, protocol)]["rr"] == beats

    @pytest.mark.parametrize(
        ("beats", "sport"), [(_RESTING, "running"), ([], "cycling")]
    )
    @pytest.mark.parametrize("protocol", ["resting", "orthostatic"])
    def test_workout_refused(
        self,
        client: TestClient,
        user_id: str,
        repo: FakeHRVRepository,
        beats: list,
        sport: str,
        protocol: str,
    ) -> None:
        """Whatever the protocol chosen; nothing is written."""
        response = _import(client, user_id, fit_file(beats, sport=sport), protocol)

        assert response.status_code == 422
        assert _code(response) == "workout_not_supported"
        assert repo.raw == {}


class TestDamagedFiles:
    """A code, never a server error (IMP-54)."""

    @pytest.mark.parametrize(
        "content",
        [
            fit_file(_RESTING)[:300],
            fit_file(_RESTING)[:-2] + b"\x00\x00",
            fit_file(_RESTING)[:14] + b"\xff" * 200,
            fit_file(_RESTING)[:14],
        ],
        ids=["truncated", "wrong-crc", "garbage", "header-only"],
    )
    def test_unreadable(self, client: TestClient, user_id: str, content: bytes) -> None:
        """Truncated, corrupted or empty after the header."""
        response = _preview(client, user_id, content)

        assert response.status_code == 422
        assert _code(response) in {"unreadable_file", "no_rr_intervals"}

    def test_random_damage(self, client: TestClient, user_id: str) -> None:
        """200 files with bytes changed at random: 200 or 422 only."""
        rng = random.Random(7)  # noqa: S311 — not cryptographic
        good = bytearray(fit_file(_RESTING, sport="training"))
        statuses = set()
        for _ in range(200):
            damaged = bytearray(good)
            for _ in range(rng.randint(1, 8)):
                damaged[rng.randrange(14, len(damaged))] = rng.randrange(256)
            statuses.add(_preview(client, user_id, bytes(damaged)).status_code)

        assert statuses <= {200, 422}

    def test_too_large(self, client: TestClient, user_id: str) -> None:
        """Over 1 MB: refused before the FIT reader runs."""
        content = fit_file(_RESTING) + b"\x00" * imports.FIT_MAX_BYTES

        response = _preview(client, user_id, content)

        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "file_too_large"
        assert response.json()["detail"]["max_size_mb"] == 1


class TestFitReader:
    """One FIT file read at a time, with a bounded wait (S2)."""

    def test_one_fit_file_at_a_time(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FIT files are read under their own lock; the other files are not."""
        taken: list[float] = []

        class Slot:
            def acquire(self, timeout: float) -> bool:
                taken.append(timeout)
                return True

            def release(self) -> None:
                return None

        monkeypatch.setattr(imports, "_fit_slot", Slot())
        text = "\n".join(str(round(v)) for v in _RESTING).encode()

        _preview(client, user_id, text)
        assert taken == []
        _preview(client, user_id, fit_file(_RESTING))
        # Once as a workout, once as a measurement
        assert taken == [imports.FIT_WAIT_SEC] * 2

    @pytest.mark.parametrize("call", [_preview, _import])
    def test_busy(
        self,
        client: TestClient,
        user_id: str,
        repo: FakeHRVRepository,
        monkeypatch: pytest.MonkeyPatch,
        call,
    ) -> None:
        """Reader busy past the wait: 503 ``import_busy``, text files still read."""
        monkeypatch.setattr(imports, "FIT_WAIT_SEC", 0.01)
        text = "\n".join(str(round(v)) for v in _RESTING).encode()
        assert imports._fit_slot.acquire(timeout=1)
        try:
            response = call(client, user_id, fit_file(_RESTING))
            other = _preview(client, user_id, text)
        finally:
            imports._fit_slot.release()

        assert response.status_code == 503
        assert _code(response) == "import_busy"
        assert response.headers["Retry-After"] == "0.01"
        assert repo.raw == {}
        assert other.status_code == 200

    def test_released_after_an_error(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file the reader fails on leaves the reader free."""

        def broken(*_args: object) -> None:
            raise RuntimeError("reader failure")

        monkeypatch.setattr(imports, "inspect_recording", broken)

        assert _preview(client, user_id, fit_file(_RESTING)).status_code == 422
        assert imports._fit_slot.acquire(timeout=0)
        imports._fit_slot.release()


class TestTooManyBeats:
    """At most ``MAX_FILE_BEATS``, whatever the size of the file (S2)."""

    _LONG = _beats(3, imports.MAX_FILE_BEATS + 1, 850, 950)

    @pytest.mark.parametrize("call", [_preview, _import])
    def test_refused_before_the_quality(
        self,
        client: TestClient,
        user_id: str,
        repo: FakeHRVRepository,
        monkeypatch: pytest.MonkeyPatch,
        call,
    ) -> None:
        """422 ``recording_too_long``; the quality is never computed."""

        def never(*_args: object) -> None:
            raise AssertionError("the quality was computed")

        monkeypatch.setattr(imports, "_corrected_quality", never)

        response = call(client, user_id, fit_file(self._LONG))

        assert response.status_code == 422
        assert _code(response) == "recording_too_long"
        assert repo.raw == {}

    def test_refused_before_any_analysis(
        self,
        client: TestClient,
        user_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The file is refused once read: no type is suggested."""

        def never(*_args: object) -> None:
            raise AssertionError("the type was suggested")

        monkeypatch.setattr(cardiolab_inspect, "suggest_type", never)

        response = _preview(client, user_id, fit_file(self._LONG))

        assert response.status_code == 422
        assert _code(response) == "recording_too_long"

    def test_limit_given_to_cardiolab(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``MAX_FILE_BEATS`` reaches cardiolab; its refusal keeps the API's code."""
        seen: dict[str, object] = {}

        def too_long(path: str, max_beats: int | None = None) -> None:
            seen["max_beats"] = max_beats
            raise RecordingTooLongError("too many beats")

        monkeypatch.setattr(imports, "inspect_recording", too_long)

        with pytest.raises(imports.RecordingRefusedError) as caught:
            imports._inspect("unused", fit=True)

        assert seen["max_beats"] == imports.MAX_FILE_BEATS
        assert caught.value.code == "recording_too_long"

    def test_long_workout(
        self, client: TestClient, user_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The beats of a workout are not used: no limit, no analysis."""

        def never(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("the beats were analysed")

        monkeypatch.setattr(imports, "inspect_recording", never)

        response = _preview(client, user_id, fit_file(self._LONG, sport="running"))

        assert response.status_code == 200
        assert response.json()["suggested_type"] == "workout"

    def test_limit_included(self, client: TestClient, user_id: str) -> None:
        """Exactly ``MAX_FILE_BEATS`` beats: described."""
        content = fit_file(self._LONG[:-1])

        response = _preview(client, user_id, content)

        assert response.status_code == 200
        assert response.json()["n_beats"] == imports.MAX_FILE_BEATS
