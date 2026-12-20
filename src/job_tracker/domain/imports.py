"""Rules for a search imported under way: when a reply date may be filled in afterwards."""

from datetime import date, datetime

from .errors import InvalidInputError, NotAllowedError
from .models import Application, StatusChange
from .statuses import RESPONDED_STATUSES


def check_reply_date(
    app: Application, history: list[StatusChange], replied_at: datetime, now: datetime
) -> date:
    """Refuse a reply date that does not fit the application; return its application date.

    Only an application added already answered lacks the date of the reply, and the reply
    came after it was sent, before now and before the next recorded change.
    """
    first = history[0]
    imported_reply = first.from_status is None and first.to_status in RESPONDED_STATUSES
    if not imported_reply or app.applied_on is None:
        raise NotAllowedError(
            f"application {app.id} did not start out answered, so its history already "
            "shows when replies came"
        )
    if replied_at > now:
        raise InvalidInputError("replied_at is in the future")
    if replied_at.astimezone(now.tzinfo).date() < app.applied_on:
        raise InvalidInputError(
            f"replied_at is before the application date {app.applied_on.isoformat()}"
        )
    if len(history) > 1 and replied_at > history[1].changed_at:
        raise InvalidInputError(
            "replied_at is after the next recorded status change "
            f"({history[1].changed_at.isoformat()})"
        )
    return app.applied_on
