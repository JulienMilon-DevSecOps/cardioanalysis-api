"""Build FIT activity files for the tests: invented beats, no real recording.

A minimal encoder of the FIT protocol (Garmin's binary activity format):
a file header, then definition and data messages, then a CRC. It writes the
messages cardiolab reads: ``file_id``, ``record`` (time and heart rate),
``hrv`` (beat intervals) and ``session`` (sport). The files are read by the
real FIT reader of cardiolab (``fitdecode``), as the user's would be.
"""

import struct
from datetime import UTC, datetime

_FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)
_CRC_TABLE = (
    0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
    0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
)  # fmt: skip

# Base types of the FIT profile
_ENUM, _UINT8, _UINT16, _UINT32 = 0x00, 0x02, 0x84, 0x86
_HRV_PER_MESSAGE = 5
_NO_INTERVAL = 0xFFFF

# Sports of the FIT profile (``sport`` enum)
SPORTS = {"generic": 0, "running": 1, "cycling": 2, "training": 10, "rock_climbing": 31}

START = datetime(2026, 1, 15, 6, 30, tzinfo=UTC)


def _crc(data: bytes, crc: int = 0) -> int:
    for byte in data:
        for nibble in (byte & 0xF, byte >> 4):
            low = _CRC_TABLE[crc & 0xF]
            crc = ((crc >> 4) & 0x0FFF) ^ low ^ _CRC_TABLE[nibble]
    return crc


def _definition(local: int, number: int, fields: list[tuple[int, int, int]]) -> bytes:
    header = struct.pack("<BBBHB", 0x40 | local, 0, 0, number, len(fields))
    return header + b"".join(struct.pack("<BBB", *field) for field in fields)


def _stamp(moment: datetime) -> int:
    return int((moment - _FIT_EPOCH).total_seconds())


def fit_file(
    rr_ms: list[float],
    *,
    sport: str | None = None,
    start: datetime = START,
    records: bool = True,
    hr: int = 60,
    duration: int | None = None,
    step: int = 10,
    timer: float | None = None,
) -> bytes:
    """Return a FIT activity holding ``rr_ms`` (ms) as beat intervals.

    Args:
        rr_ms: Beat intervals; empty for an activity recorded without them.
        sport: Key of :data:`SPORTS` for a ``session`` message, ``None`` for
            none.
        start: Start of the activity (UTC).
        records: Write the ``record`` messages of an activity.
        hr: Heart rate of every record; 0 for none.
        duration: Seconds; by default that of the beats, or 10 minutes.
        step: Seconds between two records.
        timer: Time of the watch's timer, in seconds; ``None`` for none.

    """
    body = _definition(0, 0, [(0, 1, _ENUM), (4, 4, _UINT32)])
    body += struct.pack("<BBI", 0, 4, _stamp(start))  # file_id: activity
    if duration is None:
        duration = sum(rr_ms) / 1000.0 if rr_ms else 600
    if records:
        body += _definition(1, 20, [(253, 4, _UINT32), (3, 1, _UINT8)])
        for second in range(0, int(duration) + 1, step):
            body += struct.pack("<BIB", 1, _stamp(start) + second, hr)
    if rr_ms:
        size = 2 * _HRV_PER_MESSAGE
        body += _definition(2, 78, [(0, size, _UINT16)])
        values = [round(v) for v in rr_ms]
        for i in range(0, len(values), _HRV_PER_MESSAGE):
            chunk = values[i : i + _HRV_PER_MESSAGE]
            chunk += [_NO_INTERVAL] * (_HRV_PER_MESSAGE - len(chunk))
            body += struct.pack(f"<B{_HRV_PER_MESSAGE}H", 2, *chunk)
    if sport is not None:
        fields = [(253, 4, _UINT32), (5, 1, _ENUM), (6, 1, _ENUM), (8, 4, _UINT32)]
        body += _definition(3, 18, fields)
        end = _stamp(start) + int(duration)
        active = 0xFFFFFFFF if timer is None else round(timer * 1000)
        body += struct.pack("<BIBBI", 3, end, SPORTS[sport], 0, active)
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", _crc(header))
    data = header + body
    return data + struct.pack("<H", _crc(data))
