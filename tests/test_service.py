from datetime import date

import pytest

from job_tracker.errors import DuplicateApplicationError, InvalidTransitionError, NotFoundError
from job_tracker.models import NewApplication, PostingStatus, Status
from job_tracker.service import TrackerService

from .conftest import FakeClock


def add(service: TrackerService, company: str = "Acme", role: str = "Java Dev", **extra):
    return service.add_application(NewApplication(company=company, role=role, **extra))


def applied(service: TrackerService, company: str, role: str = "Java Dev"):
    return add(service, company, role, applied_on=date(2026, 12, 10))


# -- adding ------------------------------------------------------------------------------


def test_duplicate_company_and_role_is_refused_regardless_of_case(service: TrackerService) -> None:
    add(service, "Acme", "Java Dev")
    with pytest.raises(DuplicateApplicationError, match="already tracked"):
        add(service, " acme ", "JAVA  dev")


def test_same_company_with_another_role_is_fine(service: TrackerService) -> None:
    add(service, "Initech", "Senior Java Developer")
    add(service, "Initech", "Senior Backend Developer")
    assert len(service.search(company="initech")) == 2


def test_duplicate_can_be_forced(service: TrackerService) -> None:
    add(service)
    again = service.add_application(
        NewApplication(company="Acme", role="Java Dev"), allow_duplicate=True
    )
    assert again.id == 2


# -- status changes ----------------------------------------------------------------------


def test_status_change_records_history_and_optional_note(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.SCREENING, note="HR call on Monday")
    _, notes, history = service.details(app.id)
    assert [n.text for n in notes] == ["HR call on Monday"]
    assert [h.to_status for h in history] == [Status.APPLIED, Status.SCREENING]


def test_leaving_the_wishlist_sets_the_application_date_to_today(service: TrackerService) -> None:
    app = add(service)
    assert app.applied_on is None
    updated = service.change_status(app.id, Status.APPLIED)
    assert updated.applied_on == date(2026, 12, 18)


def test_an_existing_application_date_is_not_overwritten(service: TrackerService) -> None:
    app = applied(service, "Acme")
    updated = service.change_status(app.id, Status.INTERVIEW)
    assert updated.applied_on == date(2026, 12, 10)


def test_same_status_is_refused(service: TrackerService) -> None:
    app = applied(service, "Acme")
    with pytest.raises(InvalidTransitionError, match="already applied"):
        service.change_status(app.id, Status.APPLIED)


@pytest.mark.parametrize("final", [Status.REJECTED, Status.WITHDRAWN])
def test_finished_applications_cannot_change(service: TrackerService, final: Status) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, final)
    with pytest.raises(InvalidTransitionError, match="finished"):
        service.change_status(app.id, Status.INTERVIEW)


def test_ghosted_applications_can_come_back(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.GHOSTED)
    assert service.change_status(app.id, Status.INTERVIEW).status is Status.INTERVIEW


def test_cannot_go_back_to_the_wishlist(service: TrackerService) -> None:
    app = applied(service, "Acme")
    with pytest.raises(InvalidTransitionError, match="wishlist"):
        service.change_status(app.id, Status.WISHLIST)


def test_finishing_an_application_clears_its_follow_up(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.set_follow_up(app.id, date(2026, 12, 20))
    assert service.change_status(app.id, Status.REJECTED).follow_up_on is None


def test_unknown_application_raises(service: TrackerService) -> None:
    with pytest.raises(NotFoundError):
        service.change_status(42, Status.APPLIED)


# -- follow-ups and stale applications ---------------------------------------------------


def test_follow_ups_due_today_and_within_a_window(service: TrackerService) -> None:
    today = applied(service, "Today")
    soon = applied(service, "Soon")
    later = applied(service, "Later")
    service.set_follow_up(today.id, date(2026, 12, 18))
    service.set_follow_up(soon.id, date(2026, 12, 20))
    service.set_follow_up(later.id, date(2026, 12, 30))

    assert [a.company for a in service.follow_ups_due()] == ["Today"]
    assert [a.company for a in service.follow_ups_due(within_days=3)] == ["Today", "Soon"]


def test_overdue_follow_ups_are_included_and_finished_ones_are_not(service: TrackerService) -> None:
    overdue = applied(service, "Overdue")
    done = applied(service, "Done")
    service.set_follow_up(overdue.id, date(2026, 12, 1))
    service.set_follow_up(done.id, date(2026, 12, 1))
    service.change_status(done.id, Status.WITHDRAWN)
    assert [a.company for a in service.follow_ups_due()] == ["Overdue"]


def test_a_follow_up_can_be_cleared(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.set_follow_up(app.id, date(2026, 12, 18))
    service.set_follow_up(app.id, None)
    assert service.follow_ups_due() == []


def test_stale_applications_wait_for_the_threshold(
    service: TrackerService, clock: FakeClock
) -> None:
    applied(service, "Acme")
    assert service.stale_applications(days=14) == []
    clock.advance(days=13)
    assert service.stale_applications(days=14) == []
    clock.advance(days=1)
    assert [a.company for a in service.stale_applications(days=14)] == ["Acme"]


def test_a_status_change_resets_staleness_and_interviews_are_never_stale(
    service: TrackerService, clock: FakeClock
) -> None:
    screening = applied(service, "Screening")
    interview = applied(service, "Interview")
    clock.advance(days=20)
    service.change_status(screening.id, Status.SCREENING)  # fresh change today
    service.change_status(interview.id, Status.INTERVIEW)
    assert service.stale_applications(days=14) == []


# -- posting status ----------------------------------------------------------------------


def test_posting_status_stamps_the_current_date(service: TrackerService, clock: FakeClock) -> None:
    app = applied(service, "Acme")
    clock.advance(days=3)
    updated = service.set_posting_status(app.id, PostingStatus.CLOSED)
    assert updated.posting_status is PostingStatus.CLOSED
    assert updated.last_checked == date(2026, 12, 21)
    assert service.search(posting_status=PostingStatus.CLOSED) == [updated]


# -- funnel ------------------------------------------------------------------------------


def test_funnel_stats_for_an_empty_tracker(service: TrackerService) -> None:
    stats = service.funnel_stats()
    assert (stats.applied, stats.responded, stats.response_rate) == (0, 0, 0.0)


def test_funnel_stats_count_replies_even_after_the_status_moved_on(service: TrackerService) -> None:
    ids = [applied(service, f"C{i}").id for i in range(10)]
    for app_id in ids[:3]:
        service.change_status(app_id, Status.REJECTED)
    service.change_status(ids[3], Status.SCREENING)
    service.change_status(ids[4], Status.GHOSTED)  # no reply: does not count
    service.change_status(ids[5], Status.INTERVIEW)
    service.change_status(ids[5], Status.GHOSTED)  # replied once, then went quiet
    add(service, "Wish", "Dream job")  # wishlist entries are not applications

    stats = service.funnel_stats()
    assert stats.applied == 10
    assert stats.responded == 5
    assert stats.response_rate == 0.5
    assert stats.by_status == {
        "applied": 4,
        "rejected": 3,
        "screening": 1,
        "ghosted": 2,
        "wishlist": 1,
    }
