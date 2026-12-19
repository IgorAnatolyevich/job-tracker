"""Checks for free-text arguments, shared by the services."""

from ..domain.errors import InvalidInputError
from ..domain.models import MAX_NOTE_LENGTH


def clean_note(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise InvalidInputError("note text must not be empty")
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise InvalidInputError(f"note is longer than {MAX_NOTE_LENGTH} characters")
    return cleaned


def clean_text(value: str | None, name: str, limit: int) -> str | None:
    """Strip an optional free-text field; blank means none."""
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise InvalidInputError(f"{name} is longer than {limit} characters")
    return cleaned
