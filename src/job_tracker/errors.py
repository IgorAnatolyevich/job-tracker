"""Domain errors. The MCP layer turns these into tool errors with a readable message."""


class TrackerError(Exception):
    """Base class for all expected, user-facing errors."""


class NotFoundError(TrackerError):
    """The requested application does not exist."""


class DuplicateApplicationError(TrackerError):
    """An application for the same company and role is already tracked."""


class InvalidTransitionError(TrackerError):
    """The requested status change is not allowed."""
