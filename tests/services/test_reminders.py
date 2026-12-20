"""Automatic follow-ups, quiet applications, ghosting, the daily summary and the board.

The clock starts on Friday 18 December 2026 (see conftest)."""

from datetime import date, datetime

import pytest

from job_tracker.domain import reminders
from job_tracker.domain.errors import (
    InvalidInputError,
)
from job_tracker.domain.models import NewApplication
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker
from job_tracker.storage import Storage

from ..conftest import UTC_PLUS_2, FakeClock


def add(tracker: Tracker, company: str = "Acme", **fields: object):
    return tracker.applications.add(NewApplication(company=company, role="Dev", **fields))


def applied(tracker: Tracker, company: str):
    return add(tracker, company, applied_on=date(2026, 12, 10))


def _quiet_names(tracker: Tracker) -> list[str]:
    return [q.application.company for q in tracker.reminders.ghost_candidates(quiet_days=14)]


def test_follow_ups_due_today_and_within_a_window(tracker: Tracker) -> None:
    today = applied(tracker, "Today")
    soon = applied(tracker, "Soon")
    later = applied(tracker, "Later")
    tracker.applications.set_follow_up(today.id, date(2026, 12, 18))
    tracker.applications.set_follow_up(soon.id, date(2026, 12, 20))
    tracker.applications.set_follow_up(later.id, date(2026, 12, 30))

    assert [a.company for a in tracker.reminders.follow_ups_due()] == ["Today"]
    assert [a.company for a in tracker.reminders.follow_ups_due(within_days=3)] == ["Today", "Soon"]


def test_overdue_follow_ups_are_included_and_finished_ones_are_not(tracker: Tracker) -> None:
    overdue = applied(tracker, "Overdue")
    done = applied(tracker, "Done")
    tracker.applications.set_follow_up(overdue.id, date(2026, 12, 1))
    tracker.applications.set_follow_up(done.id, date(2026, 12, 1))
    tracker.applications.change_status(done.id, Status.WITHDRAWN)
    assert [a.company for a in tracker.reminders.follow_ups_due()] == ["Overdue"]


def test_follow_ups_due_is_not_truncated(tracker: Tracker) -> None:
    for i in range(600):
        app = add(tracker, f"C{i}")
        tracker.applications.set_follow_up(app.id, date(2026, 12, 1))
    assert len(tracker.reminders.follow_ups_due()) == 600


def test_a_follow_up_can_be_cleared(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.set_follow_up(app.id, date(2026, 12, 18))
    tracker.applications.set_follow_up(app.id, None)
    assert tracker.reminders.follow_ups_due() == []


def test_quiet_applications_wait_for_the_threshold(tracker: Tracker, clock: FakeClock) -> None:
    add(tracker, "Acme", applied_on=date(2026, 12, 18))
    assert _quiet_names(tracker) == []
    clock.advance(days=13)
    assert _quiet_names(tracker) == []
    clock.advance(days=1)
    assert _quiet_names(tracker) == ["Acme"]


def test_a_status_change_resets_quiet_time_and_offers_are_never_ghosting(
    tracker: Tracker, clock: FakeClock
) -> None:
    screening = applied(tracker, "Screening")
    offer = applied(tracker, "Offer")
    tracker.applications.change_status(offer.id, Status.OFFER)
    clock.advance(days=20)
    tracker.applications.change_status(screening.id, Status.SCREENING)  # fresh change today
    assert _quiet_names(tracker) == []


def test_sending_plans_a_follow_up_a_week_after_the_application_date(
    tracker: Tracker,
) -> None:
    assert add(tracker, applied_on=date(2026, 12, 15)).follow_up_on == date(2026, 12, 22)


def test_an_old_application_gets_an_overdue_follow_up(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 1))
    assert app.follow_up_on == date(2026, 12, 8)
    assert [a.id for a in tracker.reminders.follow_ups_due()] == [app.id]


def test_an_explicit_follow_up_wins(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 15), follow_up_on=date(2026, 12, 30))
    assert app.follow_up_on == date(2026, 12, 30)


@pytest.mark.parametrize("status", [Status.WISHLIST, Status.REJECTED, Status.GHOSTED])
def test_nothing_to_follow_up_for_these(tracker: Tracker, status: Status) -> None:
    assert add(tracker, status=status).follow_up_on is None


def test_a_conversation_entered_at_creation_is_followed_up_from_today(
    tracker: Tracker,
) -> None:
    app = add(tracker, applied_on=date(2026, 12, 1), status=Status.SCREENING)
    assert app.follow_up_on == date(2026, 12, 25)


def test_leaving_the_wishlist_plans_a_follow_up(tracker: Tracker) -> None:
    app = add(tracker)
    assert tracker.applications.change_status(app.id, Status.APPLIED).follow_up_on == date(
        2026, 12, 25
    )


def test_moving_forward_moves_the_follow_up(tracker: Tracker, clock: FakeClock) -> None:
    app = add(tracker, applied_on=date(2026, 12, 15))
    clock.advance(days=2)
    updated = tracker.applications.change_status(app.id, Status.INTERVIEW)
    assert updated.follow_up_on == date(2026, 12, 27)


@pytest.mark.parametrize("by_hand", [date(2027, 1, 15), date(2026, 12, 19)])
def test_a_follow_up_set_by_hand_is_never_moved(tracker: Tracker, by_hand: date) -> None:
    # Later or earlier than the automatic date: "call them tomorrow" must survive too.
    app = add(tracker, applied_on=date(2026, 12, 15))
    tracker.applications.set_follow_up(app.id, by_hand)
    moved = tracker.applications.change_status(app.id, Status.SCREENING)
    assert (moved.follow_up_on, moved.follow_up_auto) == (by_hand, False)
    assert tracker.applications.change_status(app.id, Status.INTERVIEW).follow_up_on == by_hand


def test_a_follow_up_given_when_adding_counts_as_set_by_hand(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 15), follow_up_on=date(2026, 12, 19))
    assert not app.follow_up_auto
    assert tracker.applications.change_status(app.id, Status.SCREENING).follow_up_on == date(
        2026, 12, 19
    )


def test_automatic_dates_are_marked(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 15))
    assert app.follow_up_auto
    assert tracker.applications.set_follow_up(app.id, None).follow_up_auto is False


def test_clearing_by_hand_lets_the_next_change_plan_again(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 15))
    tracker.applications.set_follow_up(app.id, None)
    assert tracker.applications.change_status(app.id, Status.SCREENING).follow_up_on == date(
        2026, 12, 25
    )


@pytest.mark.parametrize("status", [Status.GHOSTED, Status.REJECTED, Status.WITHDRAWN])
def test_ghosting_or_finishing_clears_the_follow_up(tracker: Tracker, status: Status) -> None:
    app = add(tracker, applied_on=date(2026, 12, 15))
    assert tracker.applications.change_status(app.id, status).follow_up_on is None


def test_a_ghosted_application_can_still_get_a_nudge(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 1))
    tracker.applications.change_status(app.id, Status.GHOSTED)
    assert tracker.applications.set_follow_up(app.id, date(2026, 12, 21)).follow_up_on == date(
        2026, 12, 21
    )


@pytest.mark.parametrize("days", [None, 0])
def test_automatic_follow_ups_can_be_turned_off(
    storage: Storage, clock: FakeClock, days: int | None
) -> None:
    tracker = Tracker.create(storage, clock, follow_up_days=days)
    app = add(tracker, applied_on=date(2026, 12, 15))
    assert app.follow_up_on is None
    assert tracker.applications.change_status(app.id, Status.SCREENING).follow_up_on is None


def test_the_follow_up_delay_is_configurable(storage: Storage, clock: FakeClock) -> None:
    tracker = Tracker.create(storage, clock, follow_up_days=3)
    assert add(tracker, applied_on=date(2026, 12, 15)).follow_up_on == date(2026, 12, 18)


def test_quiet_time_counts_from_the_application_date_not_the_import(
    tracker: Tracker,
) -> None:
    """Added today, sent on the 1st: it has been quiet for 17 days."""
    app = add(tracker, applied_on=date(2026, 12, 1))
    [quiet] = tracker.reminders.ghost_candidates(quiet_days=14)
    assert (quiet.application.id, quiet.last_activity, quiet.quiet_days) == (
        app.id,
        date(2026, 12, 1),
        17,
    )


def test_a_status_change_is_news(tracker: Tracker, clock: FakeClock) -> None:
    app = add(tracker, applied_on=date(2026, 12, 1))
    tracker.applications.change_status(app.id, Status.SCREENING)
    assert tracker.reminders.ghost_candidates(quiet_days=14) == []
    clock.advance(days=14)
    assert [q.quiet_days for q in tracker.reminders.ghost_candidates(quiet_days=14)] == [14]


def test_a_recorded_reply_date_is_news(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 1), status=Status.SCREENING)
    tracker.imports.set_reply_date(app.id, datetime(2026, 12, 10, 9, 0, tzinfo=UTC_PLUS_2))
    [quiet] = tracker.reminders.ghost_candidates(quiet_days=1)
    assert quiet.last_activity == date(2026, 12, 10)


def test_candidates_are_quietest_first_and_skip_offers_and_finished(
    tracker: Tracker,
) -> None:
    add(tracker, "Older", applied_on=date(2026, 11, 20))
    add(tracker, "Newer", applied_on=date(2026, 12, 1))
    add(tracker, "Fresh", applied_on=date(2026, 12, 17))
    add(tracker, "Offer", applied_on=date(2026, 11, 1), status=Status.OFFER)
    add(tracker, "Rejected", applied_on=date(2026, 11, 1), status=Status.REJECTED)
    names = [q.application.company for q in tracker.reminders.ghost_candidates(quiet_days=14)]
    assert names == ["Older", "Newer"]


def test_mark_ghosted_marks_only_current_candidates(tracker: Tracker) -> None:
    quiet = add(tracker, "Quiet", applied_on=date(2026, 12, 1))
    fresh = add(tracker, "Fresh", applied_on=date(2026, 12, 17))
    replied = add(tracker, "Replied", applied_on=date(2026, 12, 1))
    tracker.applications.change_status(
        replied.id, Status.SCREENING
    )  # news arrived after the preview

    result = tracker.reminders.mark_ghosted(
        [quiet.id, fresh.id, replied.id, quiet.id], quiet_days=14
    )

    assert [a.id for a in result.marked] == [quiet.id]
    assert [s.id for s in result.skipped] == [fresh.id, replied.id]
    details = tracker.applications.details(quiet.id)
    app, notes = details.application, details.notes
    assert app.status is Status.GHOSTED
    assert app.follow_up_on is None
    assert notes[0].text == "Marked ghosted: no news for 17 days"


def test_mark_ghosted_needs_explicit_ids(tracker: Tracker) -> None:
    with pytest.raises(InvalidInputError, match="ids"):
        tracker.reminders.mark_ghosted([])


def test_a_ghosted_application_can_come_back(tracker: Tracker) -> None:
    app = add(tracker, applied_on=date(2026, 12, 1))
    tracker.reminders.mark_ghosted([app.id])
    assert tracker.applications.change_status(app.id, Status.INTERVIEW).status is Status.INTERVIEW


def test_daily_summary(tracker: Tracker, clock: FakeClock) -> None:
    clock.now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC_PLUS_2)
    interview = add(tracker, "Interview", applied_on=date(2026, 12, 1))
    tracker.applications.change_status(interview.id, Status.INTERVIEW)  # news on the 10th
    clock.now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)
    old = add(tracker, "Old", applied_on=date(2026, 11, 20))  # quiet 28 days
    due = add(tracker, "Due", applied_on=date(2026, 12, 11))  # follow-up on the 18th
    add(tracker, "Fresh", applied_on=date(2026, 12, 17))
    add(tracker, "Wish")

    summary = tracker.reminders.daily_summary(quiet_days=14)

    assert summary.today == date(2026, 12, 18)
    # by date: Old on 27 Nov, Interview on the 17th (a week after the interview), Due on the 18th
    assert [a.id for a in summary.follow_ups_due] == [old.id, interview.id, due.id]
    assert [(q.application.id, q.quiet_days) for q in summary.active] == [(interview.id, 8)]
    assert [q.application.id for q in summary.going_quiet] == [old.id]
    assert summary.waiting_for_reply == 3


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.reminders.daily_summary(quiet_days=0),
        lambda s: s.reminders.ghost_candidates(quiet_days=0),
    ],
)
def test_quiet_thresholds_must_be_positive(tracker: Tracker, call) -> None:
    with pytest.raises(InvalidInputError):
        call(tracker)


def test_board_follows_the_follow_up_setting(storage: Storage, clock: FakeClock) -> None:
    tracker = Tracker.create(storage, clock, follow_up_days=3)
    add(tracker, "Acme", applied_on=date(2026, 12, 14))  # 4 days quiet
    board = tracker.reminders.board()
    assert (board.quiet_after, board.stale_after) == (3, 14)
    assert board.items[0].attention is reminders.Attention.QUIET
    assert board.columns == [
        Status.WISHLIST,
        Status.APPLIED,
        Status.SCREENING,
        Status.INTERVIEW,
        Status.OFFER,
    ]
    assert board.closed == [Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN]


def test_board_items_carry_their_moves(tracker: Tracker) -> None:
    app = add(tracker, "Acme", applied_on=date(2026, 12, 1))
    item = tracker.reminders.board().items[0]
    assert item.moves == [
        Status.SCREENING,
        Status.INTERVIEW,
        Status.OFFER,
        Status.REJECTED,
        Status.GHOSTED,
        Status.WITHDRAWN,
    ]
    assert tracker.applications.details(app.id).moves == item.moves
    tracker.applications.change_status(app.id, Status.REJECTED)
    assert tracker.reminders.board().items[0].moves == []


def test_a_meeting_under_way_still_counts_as_booked(tracker: Tracker, clock: FakeClock) -> None:
    from job_tracker.domain.models import InterviewKind

    app = add(tracker, "Acme", applied_on=date(2026, 11, 1))
    tracker.interviews.schedule(
        app.id, datetime(2026, 12, 18, 13, 0), InterviewKind.TECHNICAL, duration_minutes=90
    )
    clock.advance(hours=1, minutes=30)  # 13:30, half way through
    item = tracker.reminders.board().items[0]
    assert item.next_interview is not None
    assert (item.waiting, item.attention) == (False, reminders.Attention.NONE)
    clock.advance(hours=1)  # 14:30, it is over
    item = tracker.reminders.board().items[0]
    assert item.next_interview is None
    assert item.waiting is True


def test_a_closed_application_shows_no_meeting(tracker: Tracker) -> None:
    from job_tracker.domain.models import InterviewKind

    app = add(tracker, "Acme", applied_on=date(2026, 12, 10))
    tracker.interviews.schedule(app.id, datetime(2026, 12, 21, 10, 0), InterviewKind.HR)
    tracker.applications.change_status(app.id, Status.REJECTED)
    item = tracker.reminders.board().items[0]
    assert item.next_interview is None and item.waiting is False
