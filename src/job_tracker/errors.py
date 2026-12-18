"""Domain errors. The MCP layer turns these into tool errors with a readable message."""

from pydantic import ValidationError


class TrackerError(Exception):
    """Base class for all expected, user-facing errors."""


class NotFoundError(TrackerError):
    """The requested application does not exist."""


class DuplicateApplicationError(TrackerError):
    """The same company and role, or the same posting URL, is already tracked."""


class NotAllowedError(TrackerError):
    """The request breaks a business rule."""


class InvalidTransitionError(NotAllowedError):
    """The requested status change is not allowed."""


class InvalidInputError(TrackerError):
    """An argument is out of range or empty."""


def format_validation_error(exc: ValidationError) -> str:
    """One line per problem, e.g. ``role: Field required``, joined with ``; ``."""
    parts = []
    for error in exc.errors():
        location = ".".join(map(str, error["loc"]))
        parts.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "; ".join(parts)
