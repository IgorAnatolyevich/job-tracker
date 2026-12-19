"""What a new application looks like once every default is decided.

Pure functions: the service passes in today and the settings, and stores the result.
"""

from datetime import date

from .models import ApplicationDraft, NewApplication, norm_key
from .reminders import initial_follow_up
from .statuses import UNSENT_STATUSES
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
