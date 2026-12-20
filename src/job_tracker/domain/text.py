"""Free text: the key that makes names comparable, and the checks of notes and short fields."""

from .errors import InvalidInputError
from .limits import MAX_NOTE_LENGTH


def norm_key(text: str) -> str:
    """Key used for duplicate detection and search.

    Ignores case and runs of whitespace, and treats Russian 'ё' as 'е'.
    """
    return " ".join(text.casefold().replace("ё", "е").split())


def clean_text(value: str | None, name: str, limit: int) -> str | None:
    """Strip an optional free-text field; blank means none."""
    cleaned = (value or "").strip()
    if len(cleaned) > limit:
        raise InvalidInputError(f"{name} is longer than {limit} characters")
    return cleaned or None


def clean_note(text: str | None) -> str | None:
    """An optional note, such as the reason for a status change."""
    return clean_text(text, "note", MAX_NOTE_LENGTH)


def required_note(text: str) -> str:
    """A note that must say something, such as one added on its own."""
    cleaned = clean_note(text)
    if cleaned is None:
        raise InvalidInputError("note text must not be empty")
    return cleaned
