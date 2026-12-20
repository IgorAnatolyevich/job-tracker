"""Importing a search under way: many applications at once, and reply dates."""

import sqlite3
from datetime import UTC, date, datetime

import pytest

from job_tracker.domain.errors import (
    InvalidInputError,
    NotAllowedError,
)
from job_tracker.domain.models import NewApplication
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker
from job_tracker.storage import Storage

from ..conftest import UTC_PLUS_2, FakeClock


def add(tracker: Tracker, company: str = "Acme", role: str = "Java Dev", **extra):
    return tracker.applications.add(NewApplication(company=company, role=role, **extra))


def applied(tracker: Tracker, company: str, role: str = "Java Dev"):
    return add(tracker, company, role, applied_on=date(2026, 12, 10))


def imported(tracker: Tracker, status: Status, company: str = "Acme"):
    return add(tracker, company, applied_on=date(2026, 12, 10), status=status)


def test_bulk_import_skips_bad_items_and_duplicates_inside_the_batch(
    tracker: Tracker,
) -> None:
    result = tracker.imports.add_many(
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
    tracker.imports.add_many([{"company": "Acme", "role": "Dev", "allow_duplicate": value}])
    assert len(tracker.applications.search()) == created


def test_bulk_allow_duplicate_rejects_nonsense(tracker: Tracker) -> None:
    result = tracker.imports.add_many(
        [{"company": "Acme", "role": "Dev", "allow_duplicate": "maybe"}]
    )
    assert result.created == []
    assert "allow_duplicate" in result.skipped[0].reason


def test_bulk_import_stores_nothing_when_something_unexpected_fails(
    tracker: Tracker, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_add = storage.applications.add
    calls = 0

    def flaky_add(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return real_add(*args, **kwargs)

    monkeypatch.setattr(storage.applications, "add", flaky_add)
    with pytest.raises(sqlite3.OperationalError):
        tracker.imports.add_many([{"company": "A", "role": "R"}, {"company": "B", "role": "R"}])
    assert tracker.applications.search() == []


def test_reply_date_splits_the_imported_entry(tracker: Tracker) -> None:
    app = imported(tracker, Status.REJECTED)
    history = tracker.imports.set_reply_date(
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
        tracker.imports.set_reply_date(app.id, datetime(2026, 12, 17, 9, 0, tzinfo=UTC_PLUS_2))
    history = tracker.imports.set_reply_date(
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
        tracker.imports.set_reply_date(app.id, replied_at)


def test_reply_date_only_for_applications_imported_already_answered(
    tracker: Tracker,
) -> None:
    reply = datetime(2026, 12, 14, 9, 0, tzinfo=UTC_PLUS_2)
    tracked = applied(tracker, "Tracked")
    tracker.applications.change_status(tracked.id, Status.REJECTED)  # history already has the date
    waiting = applied(tracker, "Waiting")  # no reply at all
    split = imported(tracker, Status.REJECTED, "Split")
    tracker.imports.set_reply_date(split.id, reply)  # second call: already split
    for app_id in (tracked.id, waiting.id, split.id):
        with pytest.raises(NotAllowedError, match="did not start out answered"):
            tracker.imports.set_reply_date(app_id, reply)


def test_bulk_import_has_a_size_limit(tracker: Tracker) -> None:
    with pytest.raises(InvalidInputError, match="at most 500"):
        tracker.imports.add_many([{"company": f"C{i}", "role": "R"} for i in range(501)])
    assert tracker.applications.search() == []
