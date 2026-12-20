"""Adding applications, the status lifecycle, undo, notes and follow-up dates."""

import contextlib
import sqlite3
import threading
from datetime import date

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

from ..conftest import FakeClock


def add(tracker: Tracker, company: str = "Acme", role: str = "Java Dev", **extra):
    return tracker.applications.add(NewApplication(company=company, role=role, **extra))


def applied(tracker: Tracker, company: str, role: str = "Java Dev"):
    return add(tracker, company, role, applied_on=date(2026, 12, 10))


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

    monkeypatch.setattr(storage.notes, "add", broken_note)
    with pytest.raises(sqlite3.OperationalError):
        tracker.applications.change_status(app.id, Status.SCREENING, note="HR call")
    assert tracker.applications.get(app.id).status is Status.APPLIED
    assert [h.to_status for h in storage.history.of(app.id)] == [Status.APPLIED]


def test_concurrent_status_changes_cannot_both_win(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two threads read 'applied' and both try to finish the application.

    The barrier makes the race happen every time if the read and the write are not atomic.
    """
    app = applied(tracker, "Acme")
    real_get = storage.applications.get
    barrier = threading.Barrier(2, timeout=0.5)

    def slow_get(app_id: int):
        found = real_get(app_id)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return found

    monkeypatch.setattr(storage.applications, "get", slow_get)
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

    history = storage.history.of(app.id)
    assert len(errors) == 1
    assert len(history) == 2
    assert history[1].from_status is Status.APPLIED


def test_concurrent_adds_of_the_same_application_create_one(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_find = storage.applications.find_by_keys
    barrier = threading.Barrier(2, timeout=0.5)

    def slow_find(company: str, role: str):
        found = real_find(company, role)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return found

    monkeypatch.setattr(storage.applications, "find_by_keys", slow_find)

    def add_once() -> None:
        with contextlib.suppress(DuplicateApplicationError):
            add(tracker)

    threads = [threading.Thread(target=add_once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(tracker.applications.search()) == 1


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


def test_posting_status_stamps_the_current_date(tracker: Tracker, clock: FakeClock) -> None:
    app = applied(tracker, "Acme")
    clock.advance(days=3)
    updated = tracker.applications.set_posting_status(app.id, PostingStatus.CLOSED)
    assert updated.posting_status is PostingStatus.CLOSED
    assert updated.last_checked == date(2026, 12, 21)
    assert tracker.applications.search(posting_status=PostingStatus.CLOSED) == [updated]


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
