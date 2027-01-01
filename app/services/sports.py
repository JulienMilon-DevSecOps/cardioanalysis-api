"""Sports reference: the list of cardiolab, in display order."""

from cardiolab.sports import FAMILIES, Sport, list_sports


def sport_families() -> list[tuple[str, str, str]]:
    """Families in display order: ``(code, English label, French label)``."""
    return [
        (code, label_en, label_fr) for code, (label_en, label_fr) in FAMILIES.items()
    ]


def sports() -> list[Sport]:
    """Every sport a workout can have, ``other`` last."""
    return list_sports()


SPORT_CODES = frozenset(sport.code for sport in sports())
