"""Automatic follow-ups, quiet applications, ghosting and the daily summary.

The clock starts on Friday 18 December 2026 (see conftest).
"""

from datetime import date, datetime

import pytest

from job_tracker import reminders
from job_tracker.errors import InvalidInputError
from job_tracker.models import Application, NewApplication, PostingStatus, StatusChange
from job_tracker.service import TrackerService
from job_tracker.statuses import Status
from job_tracker.storage import Storage

from .conftest import UTC_PLUS_2, FakeClock


def add(service: TrackerService, company: str = "Acme", **fields: object):
    return service.add_application(NewApplication(company=company, role="Dev", **fields))


# -- automatic follow-ups ----------------------------------------------------------------


def test_sending_plans_a_follow_up_a_week_after_the_application_date(
    service: TrackerService,
) -> None:
    assert add(service, applied_on=date(2026, 12, 15)).follow_up_on == date(2026, 12, 22)


def test_an_old_application_gets_an_overdue_follow_up(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 1))
    assert app.follow_up_on == date(2026, 12, 8)
    assert [a.id for a in service.follow_ups_due()] == [app.id]


def test_an_explicit_follow_up_wins(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 15), follow_up_on=date(2026, 12, 30))
    assert app.follow_up_on == date(2026, 12, 30)


@pytest.mark.parametrize("status", [Status.WISHLIST, Status.REJECTED, Status.GHOSTED])
def test_nothing_to_follow_up_for_these(service: TrackerService, status: Status) -> None:
    assert add(service, status=status).follow_up_on is None


def test_a_conversation_entered_at_creation_is_followed_up_from_today(
    service: TrackerService,
) -> None:
    app = add(service, applied_on=date(2026, 12, 1), status=Status.SCREENING)
    assert app.follow_up_on == date(2026, 12, 25)


def test_leaving_the_wishlist_plans_a_follow_up(service: TrackerService) -> None:
    app = add(service)
    assert service.change_status(app.id, Status.APPLIED).follow_up_on == date(2026, 12, 25)


def test_moving_forward_moves_the_follow_up(service: TrackerService, clock: FakeClock) -> None:
    app = add(service, applied_on=date(2026, 12, 15))
    clock.advance(days=2)
    updated = service.change_status(app.id, Status.INTERVIEW)
    assert updated.follow_up_on == date(2026, 12, 27)


@pytest.mark.parametrize("by_hand", [date(2027, 1, 15), date(2026, 12, 19)])
def test_a_follow_up_set_by_hand_is_never_moved(service: TrackerService, by_hand: date) -> None:
    # Later or earlier than the automatic date: "call them tomorrow" must survive too.
    app = add(service, applied_on=date(2026, 12, 15))
    service.set_follow_up(app.id, by_hand)
    moved = service.change_status(app.id, Status.SCREENING)
    assert (moved.follow_up_on, moved.follow_up_auto) == (by_hand, False)
    assert service.change_status(app.id, Status.INTERVIEW).follow_up_on == by_hand


def test_a_follow_up_given_when_adding_counts_as_set_by_hand(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 15), follow_up_on=date(2026, 12, 19))
    assert not app.follow_up_auto
    assert service.change_status(app.id, Status.SCREENING).follow_up_on == date(2026, 12, 19)


def test_automatic_dates_are_marked(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 15))
    assert app.follow_up_auto
    assert service.set_follow_up(app.id, None).follow_up_auto is False


def test_clearing_by_hand_lets_the_next_change_plan_again(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 15))
    service.set_follow_up(app.id, None)
    assert service.change_status(app.id, Status.SCREENING).follow_up_on == date(2026, 12, 25)


@pytest.mark.parametrize("status", [Status.GHOSTED, Status.REJECTED, Status.WITHDRAWN])
def test_ghosting_or_finishing_clears_the_follow_up(
    service: TrackerService, status: Status
) -> None:
    app = add(service, applied_on=date(2026, 12, 15))
    assert service.change_status(app.id, status).follow_up_on is None


def test_a_ghosted_application_can_still_get_a_nudge(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 1))
    service.change_status(app.id, Status.GHOSTED)
    assert service.set_follow_up(app.id, date(2026, 12, 21)).follow_up_on == date(2026, 12, 21)


@pytest.mark.parametrize("days", [None, 0])
def test_automatic_follow_ups_can_be_turned_off(
    storage: Storage, clock: FakeClock, days: int | None
) -> None:
    service = TrackerService(storage, clock, follow_up_days=days)
    app = add(service, applied_on=date(2026, 12, 15))
    assert app.follow_up_on is None
    assert service.change_status(app.id, Status.SCREENING).follow_up_on is None


def test_the_follow_up_delay_is_configurable(storage: Storage, clock: FakeClock) -> None:
    service = TrackerService(storage, clock, follow_up_days=3)
    assert add(service, applied_on=date(2026, 12, 15)).follow_up_on == date(2026, 12, 18)


# -- quiet applications ------------------------------------------------------------------


def test_quiet_time_counts_from_the_application_date_not_the_import(
    service: TrackerService,
) -> None:
    """Added today, sent on the 1st: it has been quiet for 17 days."""
    app = add(service, applied_on=date(2026, 12, 1))
    [quiet] = service.ghost_candidates(quiet_days=14)
    assert (quiet.application.id, quiet.last_activity, quiet.quiet_days) == (
        app.id,
        date(2026, 12, 1),
        17,
    )


def test_a_status_change_is_news(service: TrackerService, clock: FakeClock) -> None:
    app = add(service, applied_on=date(2026, 12, 1))
    service.change_status(app.id, Status.SCREENING)
    assert service.ghost_candidates(quiet_days=14) == []
    clock.advance(days=14)
    assert [q.quiet_days for q in service.ghost_candidates(quiet_days=14)] == [14]


def test_a_recorded_reply_date_is_news(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 1), status=Status.SCREENING)
    service.set_reply_date(app.id, datetime(2026, 12, 10, 9, 0, tzinfo=UTC_PLUS_2))
    [quiet] = service.ghost_candidates(quiet_days=1)
    assert quiet.last_activity == date(2026, 12, 10)


def test_candidates_are_quietest_first_and_skip_offers_and_finished(
    service: TrackerService,
) -> None:
    add(service, "Older", applied_on=date(2026, 11, 20))
    add(service, "Newer", applied_on=date(2026, 12, 1))
    add(service, "Fresh", applied_on=date(2026, 12, 17))
    add(service, "Offer", applied_on=date(2026, 11, 1), status=Status.OFFER)
    add(service, "Rejected", applied_on=date(2026, 11, 1), status=Status.REJECTED)
    names = [q.application.company for q in service.ghost_candidates(quiet_days=14)]
    assert names == ["Older", "Newer"]


# -- mark_ghosted ------------------------------------------------------------------------


def test_mark_ghosted_marks_only_current_candidates(service: TrackerService) -> None:
    quiet = add(service, "Quiet", applied_on=date(2026, 12, 1))
    fresh = add(service, "Fresh", applied_on=date(2026, 12, 17))
    replied = add(service, "Replied", applied_on=date(2026, 12, 1))
    service.change_status(replied.id, Status.SCREENING)  # news arrived after the preview

    result = service.mark_ghosted([quiet.id, fresh.id, replied.id, quiet.id], quiet_days=14)

    assert [a.id for a in result.marked] == [quiet.id]
    assert [s.id for s in result.skipped] == [fresh.id, replied.id]
    details = service.details(quiet.id)
    app, notes = details.application, details.notes
    assert app.status is Status.GHOSTED
    assert app.follow_up_on is None
    assert notes[0].text == "Marked ghosted: no news for 17 days"


def test_mark_ghosted_needs_explicit_ids(service: TrackerService) -> None:
    with pytest.raises(InvalidInputError, match="ids"):
        service.mark_ghosted([])


def test_a_ghosted_application_can_come_back(service: TrackerService) -> None:
    app = add(service, applied_on=date(2026, 12, 1))
    service.mark_ghosted([app.id])
    assert service.change_status(app.id, Status.INTERVIEW).status is Status.INTERVIEW


# -- daily summary -----------------------------------------------------------------------


def test_daily_summary(service: TrackerService, clock: FakeClock) -> None:
    clock.now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC_PLUS_2)
    interview = add(service, "Interview", applied_on=date(2026, 12, 1))
    service.change_status(interview.id, Status.INTERVIEW)  # news on the 10th
    clock.now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)
    old = add(service, "Old", applied_on=date(2026, 11, 20))  # quiet 28 days
    due = add(service, "Due", applied_on=date(2026, 12, 11))  # follow-up on the 18th
    add(service, "Fresh", applied_on=date(2026, 12, 17))
    add(service, "Wish")

    summary = service.daily_summary(quiet_days=14)

    assert summary.today == date(2026, 12, 18)
    # by date: Old on 27 Nov, Interview on the 17th (a week after the interview), Due on the 18th
    assert [a.id for a in summary.follow_ups_due] == [old.id, interview.id, due.id]
    assert [(q.application.id, q.quiet_days) for q in summary.active] == [(interview.id, 8)]
    assert [q.application.id for q in summary.going_quiet] == [old.id]
    assert summary.waiting_for_reply == 3


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.daily_summary(quiet_days=0),
        lambda s: s.ghost_candidates(quiet_days=0),
    ],
)
def test_quiet_thresholds_must_be_positive(service: TrackerService, call) -> None:
    with pytest.raises(InvalidInputError):
        call(service)


# -- the pure rules, without storage -----------------------------------------------------


def _app(status: Status, follow_up_on: date | None = None, *, auto: bool = False) -> Application:
    stamp = datetime(2026, 12, 1, 9, 0, tzinfo=UTC_PLUS_2)
    return Application(
        id=1,
        company="Acme",
        role="Dev",
        url=None,
        source=None,
        applied_on=date(2026, 12, 1),
        status=status,
        posting_status=PostingStatus.UNKNOWN,
        last_checked=None,
        follow_up_on=follow_up_on,
        follow_up_auto=auto,
        tags=[],
        created_at=stamp,
        updated_at=stamp,
    )


TODAY = date(2026, 12, 18)


@pytest.mark.parametrize(
    ("app", "expected"),
    [
        (_app(Status.SCREENING), (date(2026, 12, 25), True)),
        (_app(Status.SCREENING, date(2026, 12, 19), auto=True), (date(2026, 12, 25), True)),
        (_app(Status.SCREENING, date(2026, 12, 19)), (date(2026, 12, 19), False)),
        (_app(Status.GHOSTED, date(2026, 12, 19)), (None, False)),
        (_app(Status.REJECTED, date(2026, 12, 19), auto=True), (None, False)),
        (_app(Status.WISHLIST, date(2026, 12, 19), auto=True), (None, False)),
        (_app(Status.WISHLIST, date(2026, 12, 19)), (date(2026, 12, 19), False)),
    ],
)
def test_follow_up_after_change(app: Application, expected: tuple[date | None, bool]) -> None:
    assert reminders.follow_up_after_change(app, today=TODAY, days=7) == expected


def test_follow_up_after_change_when_turned_off() -> None:
    assert reminders.follow_up_after_change(_app(Status.APPLIED), today=TODAY, days=None) == (
        None,
        False,
    )


def test_quiet_applications_use_the_latest_real_change() -> None:
    app = _app(Status.SCREENING)
    history = [
        StatusChange(
            application_id=1,
            changed_at=datetime(2026, 12, 15, 9, 0, tzinfo=UTC_PLUS_2),
            from_status=None,
            to_status=Status.APPLIED,
        ),
        StatusChange(
            application_id=1,
            changed_at=datetime(2026, 12, 8, 9, 0, tzinfo=UTC_PLUS_2),
            from_status=Status.APPLIED,
            to_status=Status.SCREENING,
        ),
    ]
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)
    [quiet] = reminders.quiet_applications([app], history, now=now)
    assert (quiet.last_activity, quiet.quiet_days) == (date(2026, 12, 8), 10)
    assert reminders.quiet_applications([app], history, now=now, min_days=11) == []
