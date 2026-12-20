"""What all services share: every time leaves them in the user's timezone."""

from datetime import date, datetime

from job_tracker.domain.models import NewApplication
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker

from ..conftest import UTC_PLUS_2


def add(tracker: Tracker, company: str = "Acme", role: str = "Java Dev", **extra):
    return tracker.applications.add(NewApplication(company=company, role=role, **extra))


def applied(tracker: Tracker, company: str, role: str = "Java Dev"):
    return add(tracker, company, role, applied_on=date(2026, 12, 10))


def test_every_public_service_method_returns_local_times(tracker: Tracker) -> None:
    services = [tracker.applications, tracker.interviews, tracker.reminders, tracker.reports]
    missed = [
        f"{type(service).__name__}.{name}"
        for service in services
        for name, member in vars(type(service)).items()
        if callable(member)
        and not name.startswith("_")
        and not getattr(member, "__localized__", False)
    ]
    assert missed == []


def test_all_times_in_a_reply_are_in_the_users_timezone(tracker: Tracker) -> None:
    from job_tracker.domain.models import InterviewKind

    app = applied(tracker, "Acme")
    tracker.applications.add_note(app.id, "called them")
    tracker.applications.change_status(app.id, Status.SCREENING)
    tracker.interviews.schedule(app.id, datetime(2026, 12, 21, 10, 0), InterviewKind.HR)
    details = tracker.applications.details(app.id)
    stamps = [
        details.application.created_at,
        details.application.updated_at,
        *(n.created_at for n in details.notes),
        *(h.changed_at for h in details.history),
        *(i.scheduled_at for i in details.interviews),
    ]
    assert {s.utcoffset() for s in stamps} == {UTC_PLUS_2.utcoffset(None)}
