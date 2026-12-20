"""Checking and describing input, shared by the services and the interfaces."""

from pydantic import ValidationError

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


def format_validation_error(exc: ValidationError) -> str:
    """One line per problem, e.g. ``role: Field required``, joined with ``; ``."""
    parts = []
    for error in exc.errors():
        location = ".".join(map(str, error["loc"]))
        parts.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "; ".join(parts)
