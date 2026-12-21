"""Unit tests of the text typed by a person (``app/schemas/text.py``, S4)."""

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.text import has_hidden_characters, plain_text

_NAME = TypeAdapter(plain_text(10))


@pytest.mark.parametrize(
    "char",
    [
        "\x00",  # NUL (Cc)
        "\n",  # line break (Cc)
        "\x1b",  # escape (Cc)
        "\u202e",  # right-to-left override (Cf)
        "\u2066",  # left-to-right isolate (Cf)
        "\u200b",  # zero-width space (Cf)
        "\ufeff",  # byte order mark (Cf)
        "\u00ad",  # soft hyphen (Cf)
        "\ud800",  # lone surrogate (Cs)
        "\ue000",  # private use (Co)
        "\u0378",  # unassigned (Cn)
        "\u2028",  # line separator (Zl)
        "\u2029",  # paragraph separator (Zp)
    ],
)
def test_hidden_characters_refused(char: str) -> None:
    """Each category refused, inside the text."""
    assert has_hidden_characters(f"a{char}b")
    # Pydantic refuses a lone surrogate itself, with its own message
    message = "unicode" if char == "\ud800" else "control or invisible"
    with pytest.raises(ValidationError, match=message):
        _NAME.validate_python(f"a{char}b")


@pytest.mark.parametrize(
    "value", ["Élise", "O'Brien", "李雷", "Jo 👩\u200d💻", "<b>x</b>", "a-b_c.d"]
)
def test_ordinary_text_kept(value: str) -> None:
    """Accents, scripts, emojis with their joiner, punctuation."""
    assert not has_hidden_characters(value)
    assert _NAME.validate_python(value) == value


def test_trimmed_and_limited() -> None:
    """Spaces around are removed; empty and too long are refused."""
    assert _NAME.validate_python("  Alice  ") == "Alice"
    for value in ("", "   ", "x" * 11):
        with pytest.raises(ValidationError):
            _NAME.validate_python(value)
