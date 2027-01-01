"""Calendar of a user: measured mornings and workouts, day by day.

Nothing is computed here but the share of measured mornings, a plain count
that starts with the very first measurement.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from cardiolab.analytics.scoring import readiness_zone
from cardiolab.database.repository import HRVRepository

from app.services.fitness import primary_protocol
from app.services.measurements import list_measurements
from app.services.workouts import list_workouts


@dataclass(frozen=True)
class CalendarDay:
    """What was recorded on a day; rows of cardiolab for the workouts."""

    day: date
    measurements: list[str]
    score: float | None
    workouts: list[dict]

    @property
    def zone(self) -> str | None:
        """Code of the zone of the exact score."""
        return readiness_zone(self.score)


@dataclass(frozen=True)
class Regularity:
    """Measured mornings, out of those since the first measurement."""

    measured_days: int
    counted_days: int

    @property
    def measured_pct(self) -> float | None:
        """Share in %, ``None`` while there is no measurement."""
        if not self.counted_days:
            return None
        return 100.0 * self.measured_days / self.counted_days


def _measured(repo: HRVRepository, user_id: str, last: date) -> dict[date, list[str]]:
    """Return the protocols measured on each day up to ``last``."""
    found: dict[date, list[str]] = {}
    for protocol, item in list_measurements(repo, user_id, last=last):
        found.setdefault(date.fromisoformat(str(item.date)[:10]), []).append(protocol)
    return found


def load_calendar(
    repo: HRVRepository, user_id: str, first: date, last: date
) -> tuple[list[CalendarDay], Regularity]:
    """Return every day from ``first`` to ``last``, and the regularity."""
    measured = _measured(repo, user_id, last)
    scores = repo.load_readiness_scores(user_id, primary_protocol(repo, user_id))
    workouts: dict[str, list[dict]] = {}
    for row in reversed(list_workouts(repo, user_id, first=first, last=last)):
        workouts.setdefault(str(row["date"])[:10], []).append(row)

    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    found = [
        CalendarDay(
            day=day,
            measurements=measured.get(day, []),
            score=scores.get(day.isoformat()),
            workouts=workouts.get(day.isoformat(), []),
        )
        for day in days
    ]
    counted = [day for day in days if measured and day >= min(measured)]
    return found, Regularity(sum(day in measured for day in counted), len(counted))
