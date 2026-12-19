"""Sports profile of a user, stored in cardiolab's ``user_profiles`` table.

Rules added to cardiolab's storage:

* the estimated HRmax is never stored: it follows the age, and cannot be
  mistaken for a measured value;
* the main measurement and the load method apply to every training session:
  they change freely while there is none, then only with a recalculation.

The functions take an open ``HRVRepository``; leaving its ``with`` block
commits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from cardiolab.analytics.hr_max import round_bpm
from cardiolab.database.repository import HRVRepository
from cardiolab.protocols.vo2max import tanaka_hr_max

PROVIDED = "provided"
TANAKA = "tanaka"


class RecalculationRequiredError(Exception):
    """The change would make the stored training loads inconsistent."""


@dataclass(frozen=True)
class ProfileValues:
    """What the user enters. The defaults are those cardiolab uses without a profile."""

    primary_protocol: str = "resting"
    load_method: str = "hrv"
    sex: str | None = None
    birth_year: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    hr_max: int | None = None
    hr_rest: int | None = None


@dataclass(frozen=True)
class Profile:
    """Stored values, with the source of the stored HRmax."""

    values: ProfileValues
    stored_hr_max_source: str | None = None

    def hr_max_used(self, today: date) -> tuple[int | None, str | None]:
        """Return the HRmax to use and its source.

        The stored one, else Tanaka's estimate from the birth year, else nothing.
        """
        if self.values.hr_max is not None:
            return self.values.hr_max, self.stored_hr_max_source
        if self.values.birth_year is None:
            return None, None
        age = today.year - self.values.birth_year
        return round_bpm(tanaka_hr_max(age)), TANAKA


def load_profile(repo: HRVRepository, user_id: str) -> Profile | None:
    """Read the profile, or ``None`` if the user has none."""
    row = repo.load_user_profile(user_id)
    if row is None:
        return None
    return Profile(
        ProfileValues(**{name: row[name] for name in ProfileValues.__annotations__}),
        stored_hr_max_source=row["hr_max_source"],
    )


def needs_recalculation(current: ProfileValues, new: ProfileValues) -> bool:
    """Tell whether stored training loads would no longer match the profile."""
    return (current.primary_protocol, current.load_method) != (
        new.primary_protocol,
        new.load_method,
    )


def hr_max_source(current: Profile | None, new_hr_max: int | None) -> str | None:
    """Return the source to store with ``new_hr_max``.

    Sending back the stored value keeps its source (field test, session…);
    another value was entered by the user.
    """
    if new_hr_max is None:
        return None
    if current is not None and current.values.hr_max == new_hr_max:
        return current.stored_hr_max_source or PROVIDED
    return PROVIDED


def save_profile(repo: HRVRepository, user_id: str, new: ProfileValues) -> Profile:
    """Create or replace the profile and return it.

    Raises:
        RecalculationRequiredError: The main measurement or the load method
            changes while the user has training sessions; nothing is written.

    """
    current = load_profile(repo, user_id)
    before = current.values if current else ProfileValues()
    if needs_recalculation(before, new) and repo.load_training_sessions(user_id):
        raise RecalculationRequiredError
    saved = Profile(new, stored_hr_max_source=hr_max_source(current, new.hr_max))
    repo.save_user_profile(
        user_id, **vars(new), hr_max_source=saved.stored_hr_max_source
    )
    return saved
