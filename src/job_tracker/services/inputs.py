"""Checking and describing input, shared by the services and the interfaces."""

from pydantic import ValidationError

from ..domain.errors import InvalidInputError
from ..domain.models import MAX_NOTE_LENGTH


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


def format_validation_error(exc: ValidationError) -> str:
    """One line per problem, e.g. ``role: Field required``, joined with ``; ``."""
    parts = []
    for error in exc.errors():
        location = ".".join(map(str, error["loc"]))
        parts.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "; ".join(parts)
