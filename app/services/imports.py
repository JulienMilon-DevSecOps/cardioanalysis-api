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
import warnings
from dataclasses import dataclass
from datetime import date
from typing import BinaryIO

from cardiolab.sensors_tools import (
    NoRRIntervalsError,
    Recording,
    UnknownFormatError,
    inspect_recording,
)
from cardiolab.signals.quality import SignalQuality, signal_quality
from cardiolab.signals.rr import PhysiologicalWarning

# These warnings quote values of the recording (duration, artefacts…): Python
# would write health data to the logs.
warnings.filterwarnings("ignore", category=PhysiologicalWarning)

# Formats of cardiolab the API imports (Polar, Elite HRV, CSV with an RR column)
SUPPORTED_FORMATS = frozenset({"rr_text", "rr_csv"})

# The analysis time grows with the number of beats (about 0.2 ms each), not
# with the size of the file: one beat per line, 10,000 beats is 2.5 h at rest.
MAX_LINES = 10_000
# Same limit for files with several values per line
MAX_NUMBERS = 10 * MAX_LINES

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
}


class RecordingRefusedError(ValueError):
    """The file cannot be used; ``code`` tells the front why."""

    def __init__(self, code: str) -> None:
        """Keep the code; the message never quotes the file."""
        super().__init__(_MESSAGES[code])
        self.code = code


@dataclass(frozen=True)
class RecordingPreview:
    """What a file holds, before anything is recorded.

    Attributes:
        format: ``rr_text`` or ``rr_csv``.
        suggested_type: ``resting``, ``orthostatic``, ``workout`` or
            ``unknown``; the user confirms it.
        reason: Why this type is suggested (cardiolab's sentence, in English).
        date: Day of the recording, ``None`` when the file does not say it.
        n_beats: Number of RR intervals in the file.
        duration_sec: Duration of the recording.
        quality: Quality once the artefacts are corrected, as the import does.

    """

    format: str
    suggested_type: str
    reason: str
    date: date | None
    n_beats: int
    duration_sec: float
    quality: SignalQuality


def preview_recording(file: BinaryIO) -> RecordingPreview:
    """Read a file and describe the recording it holds.

    Raises:
        RecordingRefusedError: ``unsupported_format``, ``unreadable_file``,
            ``no_rr_intervals`` or ``recording_too_long``.

    """
    fmt, recording = read_recording(file)
    return RecordingPreview(
        format=fmt,
        suggested_type=recording.suggested_type,
        reason=recording.reason,
        date=recording.date,
        n_beats=recording.n_beats,
        duration_sec=recording.duration_sec,
        quality=_corrected_quality(recording),
    )


def read_recording(file: BinaryIO) -> tuple[str, Recording]:
    """Return the format and the recording of a file, which is then erased.

    Raises:
        RecordingRefusedError: See :func:`preview_recording`.

    """
    _check_length(file)
    file.seek(0)
    with tempfile.NamedTemporaryFile(prefix="recording-") as tmp:
        shutil.copyfileobj(file, tmp)
        tmp.flush()
        try:
            info = inspect_recording(tmp.name)
        except (UnknownFormatError, ImportError) as exc:
            # ImportError: FIT file, whose reader is an option of cardiolab
            raise RecordingRefusedError("unsupported_format") from exc
        except NoRRIntervalsError as exc:
            raise RecordingRefusedError("no_rr_intervals") from exc
        except ValueError as exc:
            # UnreadableFileError, or values no computation can use
            raise RecordingRefusedError("unreadable_file") from exc
    if info.format not in SUPPORTED_FORMATS:
        raise RecordingRefusedError("unsupported_format")
    recording = info.recordings[0]
    if not math.isfinite(recording.duration_sec):
        raise RecordingRefusedError("unreadable_file")
    return info.format, recording


def _check_length(file: BinaryIO) -> None:
    """Refuse a text too long to be analysed, before cardiolab reads it."""
    data = file.read()
    if b"\x00" in data[:_BINARY_SAMPLE_BYTES]:
        return  # binary: refused, or recognised, from its first bytes
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if (
        len(text.splitlines()) > MAX_LINES
        or sum(1 for _ in re.finditer(r"\d+", text)) > MAX_NUMBERS
    ):
        raise RecordingRefusedError("recording_too_long")


def _corrected_quality(recording: Recording) -> SignalQuality:
    """Grade the recording as the import will see it, artefacts corrected.

    cardiolab grades the raw signal of a file: a single artefact makes it
    ``poor``, although the analysis corrects it.
    """
    if recording.quality.artifact_pct == 0:
        return recording.quality
    corrected, _ = recording.rr.correct_artifacts()
    return signal_quality(corrected)
