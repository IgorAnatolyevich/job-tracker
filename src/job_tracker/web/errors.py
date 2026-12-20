"""Errors as HTTP statuses."""

from http import HTTPStatus

from ..domain.errors import InvalidInputError, NotAllowedError, NotFoundError, TrackerError

_STATUS_OF: tuple[tuple[type[TrackerError], HTTPStatus], ...] = (
    (NotFoundError, HTTPStatus.NOT_FOUND),
    (NotAllowedError, HTTPStatus.CONFLICT),
    (InvalidInputError, HTTPStatus.BAD_REQUEST),
)


class HttpError(Exception):
    """A request refused with this status and reason."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def status_of(exc: TrackerError) -> HTTPStatus:
    """The HTTP status for a domain error."""
    return next(
        (code for kind, code in _STATUS_OF if isinstance(exc, kind)), HTTPStatus.BAD_REQUEST
    )
