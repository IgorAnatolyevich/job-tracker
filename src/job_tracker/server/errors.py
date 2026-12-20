"""Domain errors turned into tool errors the model can act on."""

import functools
from collections.abc import Callable

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from ..domain.errors import DuplicateApplicationError, InvalidTransitionError, TrackerError
from ..services import format_validation_error

# What to do about an error, in terms of this server's tools.
_HINTS: tuple[tuple[type[TrackerError], str], ...] = (
    (InvalidTransitionError, "If the last change was a mistake, undo it with undo_status_change."),
    (DuplicateApplicationError, "Pass allow_duplicate to add it anyway."),
)


def message(exc: TrackerError) -> str:
    """The error's text, plus the hint for its kind."""
    for kind, hint in _HINTS:
        if isinstance(exc, kind):
            return f"{exc}. {hint}"
    return str(exc)


def tool_errors[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Turn expected failures into ToolError so the model sees the real reason.

    The MCP SDK hides the text of any other exception from the client on purpose.
    """

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except TrackerError as exc:
            raise ToolError(message(exc)) from exc
        except ValidationError as exc:
            raise ToolError(format_validation_error(exc)) from exc

    return wrapper
