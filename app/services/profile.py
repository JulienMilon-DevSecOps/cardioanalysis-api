"""Sports profile of a user, stored in cardiolab's ``user_profiles`` table.

Rules added to cardiolab's storage:

* the estimated HRmax is never stored: it follows the age, and cannot be
  mistaken for a measured value;
* the load method, the main measurement, the heart rates and the sex apply to
  every training session: changing one computes all the loads again, in the
  same transaction, after a confirmation if existing loads change.

The functions take an open ``HRVRepository``; leaving its ``with`` block
commits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from cardiolab.analytics.hr_max import round_bpm
from cardiolab.database import recompute_training_loads
from cardiolab.database.repository import HRVRepository
from cardiolab.protocols.vo2max import tanaka_hr_max

PROVIDED = "provided"
TANAKA = "tanaka"


# What ``session_load`` reads in the profile
_LOAD_FIELDS = ("load_method", "primary_protocol", "hr_max", "hr_rest", "sex")


@dataclass(frozen=True)
class LoadsEffect:
    """What a new profile does to the existing loads, in number of workouts."""

    total: int  # every workout, with or without a load
    changed: int
    cleared: int  # the new method lacks a value: pending


class RecalculationRequiredError(Exception):
    """Existing training loads would change: the user must confirm."""

    def __init__(self, effect: LoadsEffect) -> None:
        """Keep the effect of the change, to show it."""
        super().__init__("Existing training loads would change")
        self.effect = effect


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


def affects_loads(current: ProfileValues, new: ProfileValues) -> bool:
    """Tell whether a training load may depend on what changes."""
    return any(getattr(current, name) != getattr(new, name) for name in _LOAD_FIELDS)


def _stored_loads(repo: HRVRepository, user_id: str) -> dict[str, float | None]:
    return {
        row["activity_id"]: row["trimp"] for row in repo.load_training_sessions(user_id)
    }


def _effect(
    before: dict[str, float | None], after: dict[str, float | None]
) -> LoadsEffect:
    """Count what happens to the loads that existed."""
    known = [(load, after[key]) for key, load in before.items() if load is not None]
    return LoadsEffect(
        total=len(before),
        changed=sum(new is not None and new != old for old, new in known),
        cleared=sum(new is None for _, new in known),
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


def save_profile(
    repo: HRVRepository, user_id: str, new: ProfileValues, *, recalculate: bool = False
) -> Profile:
    """Create or replace the profile, update the training loads and return it.

    The loads are computed again when something they depend on changes, so that
    the whole history uses the same method and values. Loads that were pending
    may be completed without asking; replacing or clearing an existing one
    needs ``recalculate``. Call it under ``user_lock``.

    Raises:
        RecalculationRequiredError: An existing load would change or be
            cleared, without ``recalculate``. **The caller must let it leave
            the repository's** ``with`` **block**, which rolls everything back.

    """
    current = load_profile(repo, user_id)
    saved = Profile(new, stored_hr_max_source=hr_max_source(current, new.hr_max))
    repo.save_user_profile(
        user_id, **vars(new), hr_max_source=saved.stored_hr_max_source
    )
    if current is not None and not affects_loads(current.values, new):
        return saved
    before = _stored_loads(repo, user_id)
    if before:
        recompute_training_loads(repo, user_id)
        effect = _effect(before, _stored_loads(repo, user_id))
        if not recalculate and (effect.changed or effect.cleared):
            raise RecalculationRequiredError(effect)
    return saved
