"""Text typed by a person: printable characters only.

A name or an answer is shown to administrators and copied into e-mails. A
control character (NUL, line break), an invisible one (zero-width space) or
a direction mark (``U+202E`` writes the rest backwards) could disguise it,
and PostgreSQL refuses NUL. They answer ``422`` instead.

Refused: Unicode categories ``Cc`` (control), ``Cf`` (format: direction
marks, zero-width characters), ``Cs`` (surrogates), ``Co`` (private use),
``Cn`` (unassigned), ``Zl`` and ``Zp`` (line and paragraph separators). The
zero-width joiner (``U+200D``) stays: emojis such as 👩‍💻 are built with it.
"""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

_REFUSED = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
_ALLOWED = frozenset({"\u200d"})


def has_hidden_characters(value: str) -> bool:
    """Whether ``value`` holds a character a reader cannot see as such."""
    return any(
        char not in _ALLOWED and unicodedata.category(char) in _REFUSED
        for char in value
    )


def check_plain(value: str) -> str:
    """Return ``value`` unchanged, or refuse it.

    Raises:
        ValueError: If it holds a control, invisible or direction character.

    """
    if has_hidden_characters(value):
        raise ValueError("must not contain control or invisible characters")
    return value


def plain_text(max_length: int) -> object:
    """Type of a text field: trimmed, 1 to ``max_length`` printable characters."""
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length),
        AfterValidator(check_plain),
    ]


PlainCheck = AfterValidator(check_plain)
"""Validator alone, for query and path parameters (``Annotated[str, Query(), PlainCheck]``)."""
