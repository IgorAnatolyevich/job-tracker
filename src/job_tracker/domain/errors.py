"""Domain errors: expected failures with a readable message and the facts behind it.

The messages describe the rule that was broken, not how to call any particular interface;
an interface (the MCP server) adds its own hints.
"""

from typing import TYPE_CHECKING

from pydantic import ValidationError

if TYPE_CHECKING:
    from .statuses import Status


class TrackerError(Exception):
    """Base class for all expected, user-facing errors."""


class NotFoundError(TrackerError):
    """The requested application or interview does not exist."""


class DuplicateApplicationError(TrackerError):
    """The same company and role, or the same posting URL, is already tracked."""

    def __init__(self, message: str, *, existing_id: int) -> None:
        super().__init__(message)
        self.existing_id = existing_id


class NotAllowedError(TrackerError):
    """The request breaks a business rule."""


class InvalidTransitionError(NotAllowedError):
    """The requested status change is not allowed."""

    def __init__(
        self,
        message: str,
        *,
        current: "Status",
        target: "Status",
        allowed: "frozenset[Status]",
    ) -> None:
        super().__init__(message)
        self.current = current
        self.target = target
        self.allowed = allowed


class InvalidInputError(TrackerError):
    """An argument is out of range or empty."""


def format_validation_error(exc: ValidationError) -> str:
    """One line per problem, e.g. ``role: Field required``, joined with ``; ``."""
    parts = []
    for error in exc.errors():
        location = ".".join(map(str, error["loc"]))
        parts.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "; ".join(parts)
