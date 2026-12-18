import contextlib
import sqlite3
import threading
from datetime import UTC, date, datetime

import pytest

from job_tracker.errors import (
    DuplicateApplicationError,
    InvalidInputError,
    InvalidTransitionError,
    NotAllowedError,
    NotFoundError,
)
from job_tracker.models import NewApplication, PostingStatus
from job_tracker.service import TrackerService
from job_tracker.statuses import Status
from job_tracker.storage import Storage

from .conftest import UTC_PLUS_2, FakeClock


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


def test_same_posting_url_is_refused_even_under_another_name(service: TrackerService) -> None:
    add(service, "Acme", "Java Dev", url="https://www.linkedin.com/jobs/view/1/?trk=feed")
    with pytest.raises(DuplicateApplicationError, match="this posting"):
        add(service, "ACME Inc", "Java Developer", url="https://linkedin.com/jobs/view/1")
    forced = service.add_application(
        NewApplication(
            company="ACME Inc", role="Java Developer", url="https://linkedin.com/jobs/view/1"
        ),
        allow_duplicate=True,
    )
    assert forced.id == 2


def test_an_entry_past_the_wishlist_without_a_date_is_dated_today(
    service: TrackerService,
) -> None:
    assert add(service, "A", status=Status.APPLIED).applied_on == date(2026, 12, 18)
    assert add(service, "B", status=Status.INTERVIEW).applied_on == date(2026, 12, 18)
    assert add(service, "C", status=Status.WITHDRAWN).applied_on is None
    assert add(service, "D").applied_on is None  # wishlist


# -- bulk import -------------------------------------------------------------------------


def test_bulk_import_skips_bad_items_and_duplicates_inside_the_batch(
    service: TrackerService,
) -> None:
    result = service.add_applications(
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
    service: TrackerService, value: object, created: int
) -> None:
    add(service, "Acme", "Dev")
    service.add_applications([{"company": "Acme", "role": "Dev", "allow_duplicate": value}])
    assert len(service.search()) == created


def test_bulk_allow_duplicate_rejects_nonsense(service: TrackerService) -> None:
    result = service.add_applications(
        [{"company": "Acme", "role": "Dev", "allow_duplicate": "maybe"}]
    )
    assert result.created == []
    assert "allow_duplicate" in result.skipped[0].reason


def test_bulk_import_stores_nothing_when_something_unexpected_fails(
    service: TrackerService, storage: Storage, monkeypatch: pytest.MonkeyPatch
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
        service.add_applications([{"company": "A", "role": "R"}, {"company": "B", "role": "R"}])
    assert service.search() == []


# -- status changes ----------------------------------------------------------------------


def test_status_change_records_history_and_optional_note(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.SCREENING, note="HR call on Monday")
    details = service.details(app.id)
    notes, history = details.notes, details.history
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
    service: TrackerService, path: list[Status], backwards: Status
) -> None:
    app = applied(service, "Acme")
    for step in path:
        service.change_status(app.id, step)
    with pytest.raises(InvalidTransitionError, match="undo_status_change"):
        service.change_status(app.id, backwards)
    assert service.get(app.id).status is path[-1]
    assert len(service.details(app.id).history) == len(path) + 1  # nothing recorded


def test_every_stage_can_skip_ahead_and_end(service: TrackerService) -> None:
    for end in (Status.REJECTED, Status.WITHDRAWN):
        app = applied(service, f"Skip {end}")
        service.change_status(app.id, Status.OFFER)
        assert service.change_status(app.id, end).status is end


def test_undo_takes_back_a_wrong_change(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.SCREENING)
    service.change_status(app.id, Status.OFFER, note="meant interview")
    restored, undone = service.undo_status_change(app.id)
    assert (undone.from_status, undone.to_status) == (Status.SCREENING, Status.OFFER)
    assert restored.status is Status.SCREENING
    history = service.details(app.id).history
    assert [h.to_status for h in history] == [Status.APPLIED, Status.SCREENING]
    assert [n.text for n in service.details(app.id).notes] == ["meant interview"]  # notes stay
    assert service.change_status(app.id, Status.INTERVIEW).status is Status.INTERVIEW


def test_undo_can_reopen_a_finished_application(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.REJECTED)
    restored, _ = service.undo_status_change(app.id)
    assert restored.status is Status.APPLIED
    assert restored.follow_up_on is not None and restored.follow_up_auto


def test_undoing_the_send_puts_the_entry_back_on_the_wishlist(service: TrackerService) -> None:
    app = add(service)
    service.change_status(app.id, Status.APPLIED)
    restored, _ = service.undo_status_change(app.id)
    assert (restored.status, restored.applied_on, restored.follow_up_on) == (
        Status.WISHLIST,
        None,
        None,
    )
    assert service.analytics().total.applied == 0


def test_undo_stops_at_the_status_the_application_was_added_with(
    service: TrackerService,
) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.SCREENING)
    service.undo_status_change(app.id)
    with pytest.raises(NotAllowedError, match="no status change to undo"):
        service.undo_status_change(app.id)
    with pytest.raises(NotFoundError):
        service.undo_status_change(999)


def test_cannot_go_back_to_the_wishlist(service: TrackerService) -> None:
    app = applied(service, "Acme")
    with pytest.raises(InvalidTransitionError, match="wishlist"):
        service.change_status(app.id, Status.WISHLIST)


def test_finishing_an_application_clears_its_follow_up(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.set_follow_up(app.id, date(2026, 12, 20))
    assert service.change_status(app.id, Status.REJECTED).follow_up_on is None


def test_a_finished_application_cannot_get_a_follow_up(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.REJECTED)
    with pytest.raises(NotAllowedError, match="nothing to follow up"):
        service.set_follow_up(app.id, date(2026, 12, 20))
    assert service.set_follow_up(app.id, None).follow_up_on is None  # clearing is harmless


def test_withdrawing_a_wishlist_entry_does_not_count_as_applying(
    service: TrackerService,
) -> None:
    app = add(service)
    assert service.change_status(app.id, Status.WITHDRAWN).applied_on is None
    assert service.analytics().total.applied == 0


@pytest.mark.parametrize("status", [Status.REJECTED, Status.GHOSTED])
def test_a_wishlist_entry_must_be_sent_before_it_can_be_rejected_or_ghosted(
    service: TrackerService, status: Status
) -> None:
    app = add(service)
    with pytest.raises(InvalidTransitionError, match="mark it applied first"):
        service.change_status(app.id, status)


def test_a_recruiter_reaching_out_moves_a_wishlist_entry_forward(service: TrackerService) -> None:
    app = add(service)
    updated = service.change_status(app.id, Status.SCREENING)
    assert updated.applied_on == date(2026, 12, 18)
    assert service.analytics().total.responded == 1


def test_status_change_with_its_note_is_all_or_nothing(
    service: TrackerService, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = applied(service, "Acme")

    def broken_note(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(storage, "add_note", broken_note)
    with pytest.raises(sqlite3.OperationalError):
        service.change_status(app.id, Status.SCREENING, note="HR call")
    assert service.get(app.id).status is Status.APPLIED
    assert [h.to_status for h in storage.history(app.id)] == [Status.APPLIED]


def test_concurrent_status_changes_cannot_both_win(
    service: TrackerService, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two threads read 'applied' and both try to finish the application.

    The barrier makes the race happen every time if the read and the write are not atomic.
    """
    app = applied(service, "Acme")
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
            service.change_status(app.id, status)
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
    service: TrackerService, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_find = storage.find_by_company_role
    barrier = threading.Barrier(2, timeout=0.5)

    def slow_find(company: str, role: str):
        found = real_find(company, role)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return found

    monkeypatch.setattr(storage, "find_by_company_role", slow_find)

    def add_once() -> None:
        with contextlib.suppress(DuplicateApplicationError):
            add(service)

    threads = [threading.Thread(target=add_once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(service.search()) == 1


# -- reply dates for imported applications -----------------------------------------------


def imported(service: TrackerService, status: Status, company: str = "Acme"):
    return add(service, company, applied_on=date(2026, 12, 10), status=status)


def test_reply_date_splits_the_imported_entry(service: TrackerService) -> None:
    app = imported(service, Status.REJECTED)
    history = service.set_reply_date(app.id, datetime(2026, 12, 14, 8, 0, tzinfo=UTC_PLUS_2))
    assert [(h.from_status, h.to_status) for h in history] == [
        (None, Status.APPLIED),
        (Status.APPLIED, Status.REJECTED),
    ]
    assert history[0].changed_at == datetime(2026, 12, 9, 22, 0, tzinfo=UTC)  # 10 Dec, local
    assert history[1].changed_at == datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
    stats = service.analytics()
    assert stats.first_response_days.max_days == 4
    assert stats.days_in_stage["applied"].max_days == 4
    assert service.analytics().total.responded == 1
    assert service.get(app.id).status is Status.REJECTED


def test_reply_date_keeps_later_changes_in_order(service: TrackerService, clock: FakeClock) -> None:
    clock.now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC_PLUS_2)
    app = imported(service, Status.SCREENING)
    clock.now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC_PLUS_2)
    service.change_status(app.id, Status.INTERVIEW)
    clock.now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)

    with pytest.raises(InvalidInputError, match="after the next recorded status change"):
        service.set_reply_date(app.id, datetime(2026, 12, 17, 9, 0, tzinfo=UTC_PLUS_2))
    history = service.set_reply_date(app.id, datetime(2026, 12, 14, 9, 0, tzinfo=UTC_PLUS_2))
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
    service: TrackerService, replied_at: datetime, message: str
) -> None:
    app = imported(service, Status.REJECTED)
    with pytest.raises(InvalidInputError, match=message):
        service.set_reply_date(app.id, replied_at)


def test_reply_date_only_for_applications_imported_already_answered(
    service: TrackerService,
) -> None:
    reply = datetime(2026, 12, 14, 9, 0, tzinfo=UTC_PLUS_2)
    tracked = applied(service, "Tracked")
    service.change_status(tracked.id, Status.REJECTED)  # history already has the date
    waiting = applied(service, "Waiting")  # no reply at all
    split = imported(service, Status.REJECTED, "Split")
    service.set_reply_date(split.id, reply)  # second call: already split
    for app_id in (tracked.id, waiting.id, split.id):
        with pytest.raises(NotAllowedError, match="update_status"):
            service.set_reply_date(app_id, reply)


# -- notes and arguments -----------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   ", "x" * 5001])
def test_empty_or_huge_notes_are_refused(service: TrackerService, text: str) -> None:
    app = add(service)
    with pytest.raises(InvalidInputError):
        service.add_note(app.id, text)


def test_a_blank_note_with_a_status_change_is_ignored(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.change_status(app.id, Status.SCREENING, note="  ")
    notes = service.details(app.id).notes
    assert notes == []


def test_notes_are_stripped(service: TrackerService) -> None:
    app = add(service)
    assert service.add_note(app.id, "  call back  ").text == "call back"


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda s: s.search(limit=0), "limit"),
        (lambda s: s.search(limit=501), "limit"),
        (lambda s: s.follow_ups_due(within_days=-1), "within_days"),
        (lambda s: s.ghost_candidates(quiet_days=0), "quiet_days"),
    ],
)
def test_out_of_range_arguments_are_refused_not_clamped(
    service: TrackerService, call, message: str
) -> None:
    with pytest.raises(InvalidInputError, match=message):
        call(service)


def test_unknown_application_raises(service: TrackerService) -> None:
    with pytest.raises(NotFoundError):
        service.change_status(42, Status.APPLIED)


# -- follow-ups and quiet applications ---------------------------------------------------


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


def test_follow_ups_due_is_not_truncated(service: TrackerService) -> None:
    for i in range(600):
        app = add(service, f"C{i}")
        service.set_follow_up(app.id, date(2026, 12, 1))
    assert len(service.follow_ups_due()) == 600


def test_a_follow_up_can_be_cleared(service: TrackerService) -> None:
    app = applied(service, "Acme")
    service.set_follow_up(app.id, date(2026, 12, 18))
    service.set_follow_up(app.id, None)
    assert service.follow_ups_due() == []


def _quiet_names(service: TrackerService) -> list[str]:
    return [q.application.company for q in service.ghost_candidates(quiet_days=14)]


def test_quiet_applications_wait_for_the_threshold(
    service: TrackerService, clock: FakeClock
) -> None:
    add(service, "Acme", applied_on=date(2026, 12, 18))
    assert _quiet_names(service) == []
    clock.advance(days=13)
    assert _quiet_names(service) == []
    clock.advance(days=1)
    assert _quiet_names(service) == ["Acme"]


def test_a_status_change_resets_quiet_time_and_offers_are_never_ghosting(
    service: TrackerService, clock: FakeClock
) -> None:
    screening = applied(service, "Screening")
    offer = applied(service, "Offer")
    service.change_status(offer.id, Status.OFFER)
    clock.advance(days=20)
    service.change_status(screening.id, Status.SCREENING)  # fresh change today
    assert _quiet_names(service) == []


# -- posting status ----------------------------------------------------------------------


def test_posting_status_stamps_the_current_date(service: TrackerService, clock: FakeClock) -> None:
    app = applied(service, "Acme")
    clock.advance(days=3)
    updated = service.set_posting_status(app.id, PostingStatus.CLOSED)
    assert updated.posting_status is PostingStatus.CLOSED
    assert updated.last_checked == date(2026, 12, 21)
    assert service.search(posting_status=PostingStatus.CLOSED) == [updated]


# -- counts ------------------------------------------------------------------------------


def test_counts_for_an_empty_tracker(service: TrackerService) -> None:
    stats = service.analytics()
    assert (stats.total.applied, stats.total.responded, stats.total.response_rate) == (0, 0, 0.0)
    assert (stats.by_status, stats.wishlist) == ({}, 0)


def test_counts_include_replies_even_after_the_status_moved_on(service: TrackerService) -> None:
    ids = [applied(service, f"C{i}").id for i in range(10)]
    for app_id in ids[:3]:
        service.change_status(app_id, Status.REJECTED)
    service.change_status(ids[3], Status.SCREENING)
    service.change_status(ids[4], Status.GHOSTED)  # no reply: does not count
    service.change_status(ids[5], Status.INTERVIEW)
    service.change_status(ids[5], Status.GHOSTED)  # replied once, then went quiet
    add(service, "Wish", "Dream job")  # wishlist entries are not applications

    stats = service.analytics()
    assert stats.total.applied == 10
    assert stats.total.responded == 5
    assert stats.total.response_rate == 0.5
    assert stats.by_status == {"applied": 4, "screening": 1, "rejected": 3, "ghosted": 2}
    assert stats.wishlist == 1


def test_bulk_import_has_a_size_limit(service: TrackerService) -> None:
    with pytest.raises(InvalidInputError, match="at most 500"):
        service.add_applications([{"company": f"C{i}", "role": "R"} for i in range(501)])
    assert service.search() == []


def test_the_same_posting_with_parameters_reordered_is_a_duplicate(
    service: TrackerService,
) -> None:
    add(service, "Acme", url="https://x.com/job?id=1&team=2")
    with pytest.raises(DuplicateApplicationError, match="already tracked"):
        add(service, "Other", "Other role", url="https://x.com/job?team=2&id=1")
