"""Reading of the recording files sent by the user.

cardiolab recognises the format from the content and reads the file; this
module feeds it and decides what the API accepts. Nothing is stored: the file
is copied to a temporary file (cardiolab needs a path), erased as soon as it
is read, even after an error. Its name is neither logged nor returned.
"""

import math
import re
import shutil
import tempfile
import threading
import warnings
from dataclasses import dataclass
from datetime import date
from typing import BinaryIO

from cardiolab.sensors_tools import (
    NoRRIntervalsError,
    Recording,
    RecordingTooLongError,
    UnknownFormatError,
    inspect_recording,
)
from cardiolab.signals.quality import SignalQuality, signal_quality
from cardiolab.signals.rr import PhysiologicalWarning

# These warnings quote values of the recording (duration, artefacts…): Python
# would write health data to the logs.
warnings.filterwarnings("ignore", category=PhysiologicalWarning)

# Formats of cardiolab the API imports: text and CSV with an RR column (Polar,
# Elite HRV, Garmin export), and FIT activities (Garmin, training apps)
FIT = "garmin_fit"
SUPPORTED_FORMATS = frozenset({"rr_text", "rr_csv", FIT})

# Feature that opens each kind of file (spec 05, IMP-01)
TEXT_FEATURE = "import.polar"
FIT_FEATURE = "import.garmin_fit"

# Reading a FIT file takes 4 to 6 s per MB (cardiolab 0.14.0, fitdecode): a
# measurement of 30 minutes is under 100 KB. One FIT file is read at a time.
FIT_MAX_MB = 1
FIT_MAX_BYTES = FIT_MAX_MB * 1024 * 1024
_fit_slot = threading.Lock()
# A request waits this long for the FIT reader, then the API answers busy: a
# waiting request holds a worker, so the wait must end.
FIT_WAIT_SEC = 10
_FIT_SIGNATURE = b".FIT"

# The analysis time grows with the number of beats (about 0.2 ms each), not
# with the size of the file: one beat per line, 10,000 beats is 2.5 h at rest.
MAX_LINES = 10_000
# Same limit for files with several values per line
MAX_NUMBERS = 10 * MAX_LINES
# Same limit in beats, for every format: a FIT file is binary, so its beats are
# only known once read. cardiolab checks it right after reading, before any
# analysis (type, phases), and the API before the quality.
MAX_FILE_BEATS = MAX_LINES

_BINARY_SAMPLE_BYTES = 4096

_MESSAGES = {
    "unsupported_format": "This file format is not supported",
    "unreadable_file": "The file is empty or damaged",
    "no_rr_intervals": "The file holds no RR intervals",
    "recording_too_short": "The recording is too short to be analysed",
    "unusable_signal": "The signal is not a usable heart rhythm",
    "phases_not_detected": (
        "No change of position found, or a lying or standing phase under 4 minutes"
    ),
    "recording_too_long": "The recording is too long to be a measurement",
    "workout_not_supported": "Workouts cannot be imported yet",
}


class RecordingRefusedError(ValueError):
    """The file cannot be used; ``code`` tells the front why."""

    def __init__(self, code: str) -> None:
        """Keep the code; the message never quotes the file."""
        super().__init__(_MESSAGES[code])
        self.code = code


class ImportBusyError(RuntimeError):
    """The FIT reader stayed busy for :data:`FIT_WAIT_SEC`; try again later."""

    def __init__(self) -> None:
        """Keep the wait to suggest, for the answer."""
        super().__init__("Another file is being read, try again in a moment")
        self.retry_after = FIT_WAIT_SEC


class FileTooLargeError(ValueError):
    """The file is larger than its format allows; ``max_size_mb`` says how much."""

    def __init__(self, max_size_mb: int) -> None:
        """Keep the limit, for the answer."""
        super().__init__("The file is too large")
        self.max_size_mb = max_size_mb


def is_fit(head: bytes) -> bool:
    """Tell a FIT file from its first 12 bytes."""
    return head[8:12] == _FIT_SIGNATURE


def import_feature(head: bytes) -> str:
    """Return the feature that opens a file, from its first 12 bytes."""
    return FIT_FEATURE if is_fit(head) else TEXT_FEATURE


@dataclass(frozen=True)
class RecordingPreview:
    """What a file holds, before anything is recorded.

    Attributes:
        format: ``rr_text``, ``rr_csv`` or ``garmin_fit``.
        suggested_type: ``resting``, ``orthostatic``, ``workout`` or
            ``unknown``; the user confirms it.
        reason: Why this type is suggested (cardiolab's sentence, in English).
        date: Day of the recording, ``None`` when the file does not say it.
        n_beats: Number of RR intervals in the file; 0 for a FIT workout
            recorded without them.
        duration_sec: Duration of the recording.
        quality: Quality once the artefacts are corrected, as the import does;
            ``None`` without RR intervals.

    """

    format: str
    suggested_type: str
    reason: str
    date: date | None
    n_beats: int
    duration_sec: float
    quality: SignalQuality | None


def preview_recording(file: BinaryIO) -> RecordingPreview:
    """Read a file and describe the recording it holds.

    A FIT workout (an activity with a sport) is described, even without RR
    intervals; the import refuses it.

    Raises:
        RecordingRefusedError: ``unsupported_format``, ``unreadable_file``,
            ``no_rr_intervals``, ``recording_too_long`` or ``unusable_signal``.
        FileTooLargeError: A FIT file over :data:`FIT_MAX_BYTES`.
        ImportBusyError: The FIT reader stayed busy for :data:`FIT_WAIT_SEC`.

    """
    fmt, recording = read_recording(file)
    return RecordingPreview(
        format=fmt,
        suggested_type=recording.suggested_type,
        reason=recording.reason,
        date=recording.date,
        n_beats=recording.n_beats,
        duration_sec=recording.duration_sec,
        quality=_corrected_quality(recording) if recording.rr is not None else None,
    )


def read_recording(file: BinaryIO) -> tuple[str, Recording]:
    """Return the format and the recording of a file, which is then erased.

    The recording has RR intervals, except a FIT workout recorded without
    them (``suggested_type`` ``workout``), and at most :data:`MAX_FILE_BEATS`.

    Raises:
        RecordingRefusedError: See :func:`preview_recording`.
        FileTooLargeError: See :func:`preview_recording`.
        ImportBusyError: See :func:`preview_recording`.

    """
    head = _check_length(file)
    file.seek(0)
    fit = is_fit(head)
    with tempfile.NamedTemporaryFile(prefix="recording-") as tmp:
        shutil.copyfileobj(file, tmp)
        tmp.flush()
        if fit:
            if not _fit_slot.acquire(timeout=FIT_WAIT_SEC):
                raise ImportBusyError
            try:
                info = _inspect(tmp.name, fit=True)
            finally:
                _fit_slot.release()
        else:
            info = _inspect(tmp.name, fit=False)
    if info.format not in SUPPORTED_FORMATS:
        raise RecordingRefusedError("unsupported_format")
    recording = info.recordings[0]
    if recording.rr is None and recording.suggested_type != "workout":
        # A FIT activity without beat intervals: the watch did not record them
        raise RecordingRefusedError("no_rr_intervals")
    if not math.isfinite(recording.duration_sec):
        raise RecordingRefusedError("unreadable_file")
    return info.format, recording


def _inspect(path: str, *, fit: bool):
    """Run cardiolab's reader; its errors become the API's codes."""
    try:
        return inspect_recording(path, max_beats=MAX_FILE_BEATS)
    except RecordingTooLongError as exc:
        raise RecordingRefusedError("recording_too_long") from exc
    except UnknownFormatError as exc:
        raise RecordingRefusedError("unsupported_format") from exc
    except NoRRIntervalsError as exc:
        raise RecordingRefusedError("no_rr_intervals") from exc
    except ValueError as exc:
        # UnreadableFileError, or values no computation can use
        raise RecordingRefusedError("unreadable_file") from exc
    except Exception as exc:
        if not fit:
            raise
        # The FIT reader is old: whatever a strange file makes it raise, the
        # answer is a refusal, never a server error (spec 05, IMP-54)
        raise RecordingRefusedError("unreadable_file") from exc


def _check_length(file: BinaryIO) -> bytes:
    """Refuse a file too long to be analysed, before cardiolab reads it.

    Returns:
        The first 12 bytes, which tell a FIT file.

    """
    data = file.read()
    if is_fit(data):
        if len(data) > FIT_MAX_BYTES:
            raise FileTooLargeError(FIT_MAX_MB)
        return data[:12]
    if b"\x00" in data[:_BINARY_SAMPLE_BYTES]:
        return data[:12]  # another binary file: refused from its first bytes
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if (
        len(text.splitlines()) > MAX_LINES
        or sum(1 for _ in re.finditer(r"\d+", text)) > MAX_NUMBERS
    ):
        raise RecordingRefusedError("recording_too_long")
    return data[:12]


def _corrected_quality(recording: Recording) -> SignalQuality:
    """Grade the recording as the import will see it, artefacts corrected.

    cardiolab grades the raw signal of a file: a single artefact makes it
    ``poor``, although the analysis corrects it.

    Raises:
        RecordingRefusedError: ``unusable_signal`` if no correction can be
            computed (values no heart makes), as the import answers.

    """
    if recording.quality.artifact_pct == 0:
        return recording.quality
    try:
        corrected, _ = recording.rr.correct_artifacts()
        return signal_quality(corrected)
    except ValueError as exc:
        raise RecordingRefusedError("unusable_signal") from exc
