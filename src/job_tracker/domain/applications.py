"""Rules of one application: its defaults when added, what a status change does to it,
when it may have a follow-up, and which change may be undone.

Pure functions: the service passes in today and the settings, and stores the result.
"""

from datetime import date

from .errors import NotAllowedError
from .models import Application, ApplicationDraft, NewApplication, StatusChange
from .reminders import initial_follow_up
from .statuses import TERMINAL_STATUSES, UNSENT_STATUSES, Status
from .text import norm_key
from .urls import detect_source


def draft_application(
    new: NewApplication, *, today: date, follow_up_days: int | None
) -> ApplicationDraft:
    """Fill in what the user did not say.

    An entry recorded past the wishlist without a date was sent no later than today. Without
    a follow-up date of its own, one is planned automatically (see ``initial_follow_up``).
    """
    status = new.resolved_status
    applied_on = new.applied_on
    if applied_on is None and status not in UNSENT_STATUSES:
        applied_on = today
    follow_up_on, auto = new.follow_up_on, False
    if follow_up_on is None:
        follow_up_on = initial_follow_up(status, applied_on, today=today, days=follow_up_days)
        auto = follow_up_on is not None
    return ApplicationDraft(
        company=new.company,
        role=new.role,
        company_key=norm_key(new.company),
        role_key=norm_key(new.role),
        url=new.url,
        source=detect_source(new.url) if new.url else None,
        applied_on=applied_on,
        status=status,
        follow_up_on=follow_up_on,
        follow_up_auto=auto,
        tags=new.tags,
    )


def sent_on_after_move(app: Application, target: Status, *, today: date) -> date | None:
    """The application date a move sets: today, when it is the move that sends it."""
    if app.applied_on is None and target not in UNSENT_STATUSES:
        return today
    return None


def check_follow_up_allowed(app: Application, on: date | None) -> None:
    """A finished application has nothing to follow up; clearing a date is always fine."""
    if on is not None and app.status in TERMINAL_STATUSES:
        raise NotAllowedError(
            f"application {app.id} is {app.status.value}; a finished application has nothing "
            "to follow up"
        )


def check_undo(app_id: int, last: StatusChange, expected: tuple[Status, Status] | None) -> None:
    """Refuse to undo the creation entry, or a change other than the one the caller saw."""
    if last.from_status is None:
        raise NotAllowedError(
            f"application {app_id} has no status change to undo; its status is the one it was "
            "added with"
        )
    if expected is not None and expected != (last.from_status, last.to_status):
        want, got = (
            f"{a.value} -> {b.value}" for a, b in (expected, (last.from_status, last.to_status))
        )
        raise NotAllowedError(
            f"the latest change of application {app_id} is now {got}, not {want}; "
            "nothing was undone"
        )


def undo_unsends(last: StatusChange) -> bool:
    """Undoing the move off the wishlist takes back the application date it set."""
    return last.from_status is Status.WISHLIST
