import contextlib
import sqlite3
import threading
from datetime import UTC, date, datetime

import pytest

from job_tracker.domain.errors import (
    DuplicateApplicationError,
    InvalidInputError,
    InvalidTransitionError,
    NotAllowedError,
    NotFoundError,
)
from job_tracker.domain.models import NewApplication, PostingStatus
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker
from job_tracker.storage import Storage

from .conftest import UTC_PLUS_2, FakeClock


def add(tracker: Tracker, company: str = "Acme", role: str = "Java Dev", **extra):
    return tracker.applications.add(NewApplication(company=company, role=role, **extra))


def applied(tracker: Tracker, company: str, role: str = "Java Dev"):
    return add(tracker, company, role, applied_on=date(2026, 12, 10))


# -- adding ------------------------------------------------------------------------------


def test_duplicate_company_and_role_is_refused_regardless_of_case(tracker: Tracker) -> None:
    add(tracker, "Acme", "Java Dev")
    with pytest.raises(DuplicateApplicationError, match="already tracked"):
        add(tracker, " acme ", "JAVA  dev")


def test_same_company_with_another_role_is_fine(tracker: Tracker) -> None:
    add(tracker, "Initech", "Senior Java Developer")
    add(tracker, "Initech", "Senior Backend Developer")
    assert len(tracker.applications.search(company="initech")) == 2


def test_duplicate_can_be_forced(tracker: Tracker) -> None:
    add(tracker)
    again = tracker.applications.add(
        NewApplication(company="Acme", role="Java Dev"), allow_duplicate=True
    )
    assert again.id == 2


def test_same_posting_url_is_refused_even_under_another_name(tracker: Tracker) -> None:
    add(tracker, "Acme", "Java Dev", url="https://www.linkedin.com/jobs/view/1/?trk=feed")
    with pytest.raises(DuplicateApplicationError, match="this posting"):
        add(tracker, "ACME Inc", "Java Developer", url="https://linkedin.com/jobs/view/1")
    forced = tracker.applications.add(
        NewApplication(
            company="ACME Inc", role="Java Developer", url="https://linkedin.com/jobs/view/1"
        ),
        allow_duplicate=True,
    )
    assert forced.id == 2


def test_an_entry_past_the_wishlist_without_a_date_is_dated_today(
    tracker: Tracker,
) -> None:
    assert add(tracker, "A", status=Status.APPLIED).applied_on == date(2026, 12, 18)
    assert add(tracker, "B", status=Status.INTERVIEW).applied_on == date(2026, 12, 18)
    assert add(tracker, "C", status=Status.WITHDRAWN).applied_on is None
    assert add(tracker, "D").applied_on is None  # wishlist


# -- bulk import -------------------------------------------------------------------------


def test_bulk_import_skips_bad_items_and_duplicates_inside_the_batch(
    tracker: Tracker,
) -> None:
    result = tracker.applications.add_many(
        [
            {"company": "Acme", "role": "Dev"},
            {"company": "acme", "role": "DEV"},  # duplicate of the first item
            {"company": "Acme", "role": "Dev", "allow_duplicate": True},
            {"company": "No role"},
        ]
    )
    assert [a.id for a in result.created] == [1, 2]
    assert [s.index for s in result.skipped] == [1, 3]


@pytest.mark.parametrize(("value", "created"), [("false", 1), (False, 1), ("true", 2), (True, 2)])
def test_bulk_allow_duplicate_is_parsed_not_truthy(
    tracker: Tracker, value: object, created: int
) -> None:
    add(tracker, "Acme", "Dev")
    tracker.applications.add_many([{"company": "Acme", "role": "Dev", "allow_duplicate": value}])
    assert len(tracker.applications.search()) == created


def test_bulk_allow_duplicate_rejects_nonsense(tracker: Tracker) -> None:
    result = tracker.applications.add_many(
        [{"company": "Acme", "role": "Dev", "allow_duplicate": "maybe"}]
    )
    assert result.created == []
    assert "allow_duplicate" in result.skipped[0].reason


def test_bulk_import_stores_nothing_when_something_unexpected_fails(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_add = storage.add
    calls = 0

    def flaky_add(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return real_add(*args, **kwargs)

    monkeypatch.setattr(storage, "add", flaky_add)
    with pytest.raises(sqlite3.OperationalError):
        tracker.applications.add_many(
            [{"company": "A", "role": "R"}, {"company": "B", "role": "R"}]
        )
    assert tracker.applications.search() == []


# -- status changes ----------------------------------------------------------------------


def test_status_change_records_history_and_optional_note(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.SCREENING, note="HR call on Monday")
    details = tracker.applications.details(app.id)
    notes, history = details.notes, details.history
    assert [n.text for n in notes] == ["HR call on Monday"]
    assert [h.to_status for h in history] == [Status.APPLIED, Status.SCREENING]


def test_leaving_the_wishlist_sets_the_application_date_to_today(tracker: Tracker) -> None:
    app = add(tracker)
    assert app.applied_on is None
    updated = tracker.applications.change_status(app.id, Status.APPLIED)
    assert updated.applied_on == date(2026, 12, 18)


def test_an_existing_application_date_is_not_overwritten(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    updated = tracker.applications.change_status(app.id, Status.INTERVIEW)
    assert updated.applied_on == date(2026, 12, 10)


def test_same_status_is_refused(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    with pytest.raises(InvalidTransitionError, match="already applied"):
        tracker.applications.change_status(app.id, Status.APPLIED)


@pytest.mark.parametrize("final", [Status.REJECTED, Status.WITHDRAWN])
def test_finished_applications_cannot_change(tracker: Tracker, final: Status) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, final)
    with pytest.raises(InvalidTransitionError, match="finished"):
        tracker.applications.change_status(app.id, Status.INTERVIEW)


def test_ghosted_applications_can_come_back(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.GHOSTED)
    assert tracker.applications.change_status(app.id, Status.INTERVIEW).status is Status.INTERVIEW


@pytest.mark.parametrize(
    ("path", "backwards"),
    [
        ([Status.OFFER], Status.APPLIED),
        ([Status.OFFER], Status.INTERVIEW),
        ([Status.INTERVIEW], Status.SCREENING),
        ([Status.SCREENING], Status.APPLIED),
        ([Status.GHOSTED], Status.APPLIED),  # a late reply is screening or later
        ([Status.OFFER], Status.GHOSTED),  # an offer is answered, not ghosted
    ],
)
def test_status_never_moves_backwards(
    tracker: Tracker, path: list[Status], backwards: Status
) -> None:
    app = applied(tracker, "Acme")
    for step in path:
        tracker.applications.change_status(app.id, step)
    with pytest.raises(InvalidTransitionError, match="only moves forward"):
        tracker.applications.change_status(app.id, backwards)
    assert tracker.applications.get(app.id).status is path[-1]
    assert len(tracker.applications.details(app.id).history) == len(path) + 1  # nothing recorded


def test_every_stage_can_skip_ahead_and_end(tracker: Tracker) -> None:
    for end in (Status.REJECTED, Status.WITHDRAWN):
        app = applied(tracker, f"Skip {end}")
        tracker.applications.change_status(app.id, Status.OFFER)
        assert tracker.applications.change_status(app.id, end).status is end


def test_undo_takes_back_a_wrong_change(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.SCREENING)
    tracker.applications.change_status(app.id, Status.OFFER, note="meant interview")
    undo = tracker.applications.undo_status_change(app.id)
    restored, undone = undo.application, undo.undone
    assert (undone.from_status, undone.to_status) == (Status.SCREENING, Status.OFFER)
    assert restored.status is Status.SCREENING
    history = tracker.applications.details(app.id).history
    assert [h.to_status for h in history] == [Status.APPLIED, Status.SCREENING]
    assert [n.text for n in tracker.applications.details(app.id).notes] == [
        "meant interview"
    ]  # notes stay
    assert tracker.applications.change_status(app.id, Status.INTERVIEW).status is Status.INTERVIEW


def test_undo_refuses_when_the_latest_change_is_not_the_one_meant(tracker: Tracker) -> None:
    # The dashboard offers Undo for its own move; meanwhile the assistant moved it on.
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.SCREENING)
    tracker.applications.change_status(app.id, Status.INTERVIEW)
    with pytest.raises(NotAllowedError, match="screening -> interview, not applied -> screening"):
        tracker.applications.undo_status_change(app.id, expected=(Status.APPLIED, Status.SCREENING))
    assert tracker.applications.get(app.id).status is Status.INTERVIEW
    undone = tracker.applications.undo_status_change(
        app.id, expected=(Status.SCREENING, Status.INTERVIEW)
    )
    assert undone.application.status is Status.SCREENING


def test_undo_can_reopen_a_finished_application(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.REJECTED)
    restored = tracker.applications.undo_status_change(app.id).application
    assert restored.status is Status.APPLIED
    assert restored.follow_up_on is not None and restored.follow_up_auto


def test_undoing_the_send_puts_the_entry_back_on_the_wishlist(tracker: Tracker) -> None:
    app = add(tracker)
    tracker.applications.change_status(app.id, Status.APPLIED)
    restored = tracker.applications.undo_status_change(app.id).application
    assert (restored.status, restored.applied_on, restored.follow_up_on) == (
        Status.WISHLIST,
        None,
        None,
    )
    assert tracker.reports.analytics().total.applied == 0


def test_undo_stops_at_the_status_the_application_was_added_with(
    tracker: Tracker,
) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.SCREENING)
    tracker.applications.undo_status_change(app.id)
    with pytest.raises(NotAllowedError, match="no status change to undo"):
        tracker.applications.undo_status_change(app.id)
    with pytest.raises(NotFoundError):
        tracker.applications.undo_status_change(999)


def test_cannot_go_back_to_the_wishlist(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    with pytest.raises(InvalidTransitionError, match="wishlist"):
        tracker.applications.change_status(app.id, Status.WISHLIST)


def test_finishing_an_application_clears_its_follow_up(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.set_follow_up(app.id, date(2026, 12, 20))
    assert tracker.applications.change_status(app.id, Status.REJECTED).follow_up_on is None


def test_a_finished_application_cannot_get_a_follow_up(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.REJECTED)
    with pytest.raises(NotAllowedError, match="nothing to follow up"):
        tracker.applications.set_follow_up(app.id, date(2026, 12, 20))
    assert (
        tracker.applications.set_follow_up(app.id, None).follow_up_on is None
    )  # clearing is harmless


def test_withdrawing_a_wishlist_entry_does_not_count_as_applying(
    tracker: Tracker,
) -> None:
    app = add(tracker)
    assert tracker.applications.change_status(app.id, Status.WITHDRAWN).applied_on is None
    assert tracker.reports.analytics().total.applied == 0


@pytest.mark.parametrize("status", [Status.REJECTED, Status.GHOSTED])
def test_a_wishlist_entry_must_be_sent_before_it_can_be_rejected_or_ghosted(
    tracker: Tracker, status: Status
) -> None:
    app = add(tracker)
    with pytest.raises(InvalidTransitionError, match="mark it applied first"):
        tracker.applications.change_status(app.id, status)


def test_a_recruiter_reaching_out_moves_a_wishlist_entry_forward(tracker: Tracker) -> None:
    app = add(tracker)
    updated = tracker.applications.change_status(app.id, Status.SCREENING)
    assert updated.applied_on == date(2026, 12, 18)
    assert tracker.reports.analytics().total.responded == 1


def test_status_change_with_its_note_is_all_or_nothing(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = applied(tracker, "Acme")

    def broken_note(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(storage, "add_note", broken_note)
    with pytest.raises(sqlite3.OperationalError):
        tracker.applications.change_status(app.id, Status.SCREENING, note="HR call")
    assert tracker.applications.get(app.id).status is Status.APPLIED
    assert [h.to_status for h in storage.history(app.id)] == [Status.APPLIED]


def test_concurrent_status_changes_cannot_both_win(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two threads read 'applied' and both try to finish the application.

    The barrier makes the race happen every time if the read and the write are not atomic.
    """
    app = applied(tracker, "Acme")
    real_get = storage.get
    barrier = threading.Barrier(2, timeout=0.5)

    def slow_get(app_id: int):
        found = real_get(app_id)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return found

    monkeypatch.setattr(storage, "get", slow_get)
    errors: list[Exception] = []

    def change(status: Status) -> None:
        try:
            tracker.applications.change_status(app.id, status)
        except InvalidTransitionError as exc:
            errors.append(exc)

    threads = [threading.Thread(target=change, args=(s,)) for s in (Status.REJECTED, Status.OFFER)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    history = storage.history(app.id)
    assert len(errors) == 1
    assert len(history) == 2
    assert history[1].from_status is Status.APPLIED


def test_concurrent_adds_of_the_same_application_create_one(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_find = storage.find_by_keys
    barrier = threading.Barrier(2, timeout=0.5)

    def slow_find(company: str, role: str):
        found = real_find(company, role)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return found

    monkeypatch.setattr(storage, "find_by_keys", slow_find)

    def add_once() -> None:
        with contextlib.suppress(DuplicateApplicationError):
            add(tracker)

    threads = [threading.Thread(target=add_once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(tracker.applications.search()) == 1


# -- reply dates for imported applications -----------------------------------------------


def imported(tracker: Tracker, status: Status, company: str = "Acme"):
    return add(tracker, company, applied_on=date(2026, 12, 10), status=status)


def test_reply_date_splits_the_imported_entry(tracker: Tracker) -> None:
    app = imported(tracker, Status.REJECTED)
    history = tracker.applications.set_reply_date(
        app.id, datetime(2026, 12, 14, 8, 0, tzinfo=UTC_PLUS_2)
    )
    assert [(h.from_status, h.to_status) for h in history] == [
        (None, Status.APPLIED),
        (Status.APPLIED, Status.REJECTED),
    ]
    assert history[0].changed_at == datetime(2026, 12, 9, 22, 0, tzinfo=UTC)  # 10 Dec, local
    assert history[1].changed_at == datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
    stats = tracker.reports.analytics()
    assert stats.first_response_days.max_days == 4
    assert stats.days_in_stage["applied"].max_days == 4
    assert tracker.reports.analytics().total.responded == 1
    assert tracker.applications.get(app.id).status is Status.REJECTED


def test_reply_date_keeps_later_changes_in_order(tracker: Tracker, clock: FakeClock) -> None:
    clock.now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC_PLUS_2)
    app = imported(tracker, Status.SCREENING)
    clock.now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC_PLUS_2)
    tracker.applications.change_status(app.id, Status.INTERVIEW)
    clock.now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)

    with pytest.raises(InvalidInputError, match="after the next recorded status change"):
        tracker.applications.set_reply_date(app.id, datetime(2026, 12, 17, 9, 0, tzinfo=UTC_PLUS_2))
    history = tracker.applications.set_reply_date(
        app.id, datetime(2026, 12, 14, 9, 0, tzinfo=UTC_PLUS_2)
    )
    assert [h.to_status for h in history] == [Status.APPLIED, Status.SCREENING, Status.INTERVIEW]


@pytest.mark.parametrize(
    ("replied_at", "message"),
    [
        (datetime(2026, 12, 14, 9, 0), "timezone"),
        (datetime(2026, 12, 19, 9, 0, tzinfo=UTC_PLUS_2), "future"),
        (datetime(2026, 12, 9, 9, 0, tzinfo=UTC_PLUS_2), "before the application date"),
    ],
)
def test_impossible_reply_dates_are_refused(
    tracker: Tracker, replied_at: datetime, message: str
) -> None:
    app = imported(tracker, Status.REJECTED)
    with pytest.raises(InvalidInputError, match=message):
        tracker.applications.set_reply_date(app.id, replied_at)


def test_reply_date_only_for_applications_imported_already_answered(
    tracker: Tracker,
) -> None:
    reply = datetime(2026, 12, 14, 9, 0, tzinfo=UTC_PLUS_2)
    tracked = applied(tracker, "Tracked")
    tracker.applications.change_status(tracked.id, Status.REJECTED)  # history already has the date
    waiting = applied(tracker, "Waiting")  # no reply at all
    split = imported(tracker, Status.REJECTED, "Split")
    tracker.applications.set_reply_date(split.id, reply)  # second call: already split
    for app_id in (tracked.id, waiting.id, split.id):
        with pytest.raises(NotAllowedError, match="did not start out answered"):
            tracker.applications.set_reply_date(app_id, reply)


# -- notes and arguments -----------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   ", "x" * 5001])
def test_empty_or_huge_notes_are_refused(tracker: Tracker, text: str) -> None:
    app = add(tracker)
    with pytest.raises(InvalidInputError):
        tracker.applications.add_note(app.id, text)


def test_a_blank_note_with_a_status_change_is_ignored(tracker: Tracker) -> None:
    app = applied(tracker, "Acme")
    tracker.applications.change_status(app.id, Status.SCREENING, note="  ")
    notes = tracker.applications.details(app.id).notes
    assert notes == []


def test_notes_are_stripped(tracker: Tracker) -> None:
    app = add(tracker)
    assert tracker.applications.add_note(app.id, "  call back  ").text == "call back"


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda s: s.applications.search(limit=0), "limit"),
        (lambda s: s.applications.search(limit=501), "limit"),
        (lambda s: s.reminders.follow_ups_due(within_days=-1), "within_days"),
        (lambda s: s.reminders.ghost_candidates(quiet_days=0), "quiet_days"),
    ],
)
def test_out_of_range_arguments_are_refused_not_clamped(
    tracker: Tracker, call, message: str
) -> None:
    with pytest.raises(InvalidInputError, match=message):
        call(tracker)


def test_unknown_application_raises(tracker: Tracker) -> None:
    with pytest.raises(NotFoundError):
        tracker.applications.change_status(42, Status.APPLIED)


# -- follow-ups and quiet applications ---------------------------------------------------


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


def _quiet_names(tracker: Tracker) -> list[str]:
    return [q.application.company for q in tracker.reminders.ghost_candidates(quiet_days=14)]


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


# -- posting status ----------------------------------------------------------------------


def test_posting_status_stamps_the_current_date(tracker: Tracker, clock: FakeClock) -> None:
    app = applied(tracker, "Acme")
    clock.advance(days=3)
    updated = tracker.applications.set_posting_status(app.id, PostingStatus.CLOSED)
    assert updated.posting_status is PostingStatus.CLOSED
    assert updated.last_checked == date(2026, 12, 21)
    assert tracker.applications.search(posting_status=PostingStatus.CLOSED) == [updated]


# -- counts ------------------------------------------------------------------------------


def test_counts_for_an_empty_tracker(tracker: Tracker) -> None:
    stats = tracker.reports.analytics()
    assert (stats.total.applied, stats.total.responded, stats.total.response_rate) == (0, 0, 0.0)
    assert (stats.by_status, stats.wishlist) == ({}, 0)


def test_counts_include_replies_even_after_the_status_moved_on(tracker: Tracker) -> None:
    ids = [applied(tracker, f"C{i}").id for i in range(10)]
    for app_id in ids[:3]:
        tracker.applications.change_status(app_id, Status.REJECTED)
    tracker.applications.change_status(ids[3], Status.SCREENING)
    tracker.applications.change_status(ids[4], Status.GHOSTED)  # no reply: does not count
    tracker.applications.change_status(ids[5], Status.INTERVIEW)
    tracker.applications.change_status(ids[5], Status.GHOSTED)  # replied once, then went quiet
    add(tracker, "Wish", "Dream job")  # wishlist entries are not applications

    stats = tracker.reports.analytics()
    assert stats.total.applied == 10
    assert stats.total.responded == 5
    assert stats.total.response_rate == 0.5
    assert stats.by_status == {"applied": 4, "screening": 1, "rejected": 3, "ghosted": 2}
    assert stats.wishlist == 1


def test_bulk_import_has_a_size_limit(tracker: Tracker) -> None:
    with pytest.raises(InvalidInputError, match="at most 500"):
        tracker.applications.add_many([{"company": f"C{i}", "role": "R"} for i in range(501)])
    assert tracker.applications.search() == []


def test_the_same_posting_with_parameters_reordered_is_a_duplicate(
    tracker: Tracker,
) -> None:
    add(tracker, "Acme", url="https://x.com/job?id=1&team=2")
    with pytest.raises(DuplicateApplicationError, match="already tracked"):
        add(tracker, "Other", "Other role", url="https://x.com/job?team=2&id=1")


def test_search_and_duplicates_ignore_case_spacing_and_yo(tracker: Tracker) -> None:
    tracker.applications.add(
        NewApplication(company="Ёлка", role="Backend  Developer", tags=["Удалёнка"])
    )
    assert [a.company for a in tracker.applications.search(company="ЕЛКА")] == ["Ёлка"]
    assert [a.company for a in tracker.applications.search(tag="удаленка")] == ["Ёлка"]
    with pytest.raises(DuplicateApplicationError, match="already tracked"):
        tracker.applications.add(NewApplication(company="елка", role="backend developer"))


# -- times in the user's timezone ----------------------------------------------------------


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
