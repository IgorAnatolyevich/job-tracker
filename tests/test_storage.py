import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from job_tracker.errors import NotFoundError
from job_tracker.models import NewApplication, PostingStatus, Status
from job_tracker.storage import SCHEMA_VERSION, Storage

from .conftest import UTC_PLUS_2

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)


def make(company: str = "Acme", role: str = "Senior Java Developer", **extra) -> NewApplication:
    return NewApplication(company=company, role=role, **extra)


def test_add_and_get_roundtrip(storage: Storage) -> None:
    created = storage.add(
        make(
            url="https://www.linkedin.com/jobs/view/1/?trackingId=x",
            applied_on=date(2026, 12, 10),
            follow_up_on=date(2026, 12, 20),
            tags=["Remote", "Fintech"],
        ),
        now=NOW,
    )
    assert created.id == 1
    assert created == storage.get(1)
    assert created.url == "https://linkedin.com/jobs/view/1"
    assert created.source == "linkedin"
    assert created.status is Status.APPLIED
    assert created.posting_status is PostingStatus.UNKNOWN
    assert created.follow_up_on == date(2026, 12, 20)
    assert created.tags == ["remote", "fintech"]


def test_timestamps_are_stored_in_utc_without_microseconds(storage: Storage) -> None:
    moment = datetime(2026, 12, 18, 12, 0, 30, 999999, tzinfo=UTC_PLUS_2)
    created = storage.add(make(), now=moment)
    assert created.created_at == datetime(2026, 12, 18, 10, 0, 30, tzinfo=UTC)


def test_naive_datetimes_are_rejected(storage: Storage) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        storage.add(make(), now=datetime(2026, 12, 18, 12, 0))


def test_non_latin_text_roundtrips(storage: Storage) -> None:
    created = storage.add(make(company="Яндекс", tags=["удалёнка"]), now=NOW)
    assert storage.get(created.id).company == "Яндекс"
    assert storage.get(created.id).tags == ["удалёнка"]


def test_adding_records_the_initial_status_in_history(storage: Storage) -> None:
    created = storage.add(make(applied_on=date(2026, 12, 10)), now=NOW)
    history = storage.history(created.id)
    assert [(h.from_status, h.to_status) for h in history] == [(None, Status.APPLIED)]


def test_set_status_updates_the_row_and_appends_history(storage: Storage) -> None:
    created = storage.add(make(applied_on=date(2026, 12, 10)), now=NOW)
    later = NOW + timedelta(days=2)
    updated = storage.set_status(created.id, Status.SCREENING, now=later)
    assert updated.status is Status.SCREENING
    assert [(h.from_status, h.to_status) for h in storage.history(created.id)] == [
        (None, Status.APPLIED),
        (Status.APPLIED, Status.SCREENING),
    ]


def test_set_status_can_fill_in_the_application_date(storage: Storage) -> None:
    created = storage.add(make(), now=NOW)
    updated = storage.set_status(created.id, Status.APPLIED, now=NOW, applied_on=date(2026, 12, 18))
    assert updated.applied_on == date(2026, 12, 18)


def test_missing_application_raises(storage: Storage) -> None:
    with pytest.raises(NotFoundError):
        storage.get(1)
    with pytest.raises(NotFoundError):
        storage.set_follow_up(1, date(2026, 12, 20), now=NOW)
    with pytest.raises(NotFoundError):
        storage.add_note(1, "hello", now=NOW)
    with pytest.raises(NotFoundError):
        storage.set_status(1, Status.APPLIED, now=NOW)


def test_notes_are_kept_in_order(storage: Storage) -> None:
    created = storage.add(make(), now=NOW)
    storage.add_note(created.id, "first", now=NOW)
    storage.add_note(created.id, "second", now=NOW + timedelta(hours=1))
    assert [n.text for n in storage.notes(created.id)] == ["first", "second"]


def test_set_posting_status_stamps_the_check_date(storage: Storage) -> None:
    created = storage.add(make(), now=NOW)
    updated = storage.set_posting_status(
        created.id, PostingStatus.CLOSED, checked_on=date(2026, 12, 18), now=NOW
    )
    assert updated.posting_status is PostingStatus.CLOSED
    assert updated.last_checked == date(2026, 12, 18)


def test_find_by_company_role_ignores_case_and_spacing(storage: Storage) -> None:
    storage.add(make(company="Яндекс", role="Backend  Developer"), now=NOW)
    assert len(storage.find_by_company_role("яндекс", "backend developer")) == 1
    assert storage.find_by_company_role("Яндекс", "Other role") == []


class TestSearch:
    @pytest.fixture(autouse=True)
    def _data(self, storage: Storage) -> None:
        storage.add(
            make("Acme", "Java Dev", applied_on=date(2026, 12, 10), tags=["remote"]), now=NOW
        )
        storage.add(make("Яндекс", "Go Dev", applied_on=date(2026, 12, 12)), now=NOW)
        storage.add(make("100% Fintech", "Backend", applied_on=date(2026, 12, 14)), now=NOW)
        storage.add(make("Wishlist Co", "Dream job"), now=NOW)  # wishlist, no date
        storage.set_status(1, Status.REJECTED, now=NOW)

    def test_without_filters_newest_application_first(self, storage: Storage) -> None:
        companies = [a.company for a in storage.search()]
        assert companies == ["Wishlist Co", "100% Fintech", "Яндекс", "Acme"]

    def test_filter_by_status(self, storage: Storage) -> None:
        found = storage.search(statuses=[Status.REJECTED])
        assert [a.company for a in found] == ["Acme"]

    def test_empty_status_list_matches_nothing(self, storage: Storage) -> None:
        assert storage.search(statuses=[]) == []

    def test_company_search_is_case_insensitive_for_cyrillic(self, storage: Storage) -> None:
        assert [a.company for a in storage.search(company="яндекс")] == ["Яндекс"]

    def test_like_wildcards_are_treated_literally(self, storage: Storage) -> None:
        assert [a.company for a in storage.search(company="100%")] == ["100% Fintech"]
        assert storage.search(company="%") == [storage.get(3)]

    def test_filter_by_tag(self, storage: Storage) -> None:
        assert [a.company for a in storage.search(tag="Remote")] == ["Acme"]

    def test_filter_by_application_date_range(self, storage: Storage) -> None:
        found = storage.search(applied_from=date(2026, 12, 11), applied_to=date(2026, 12, 13))
        assert [a.company for a in found] == ["Яндекс"]

    def test_filter_by_posting_status(self, storage: Storage) -> None:
        storage.set_posting_status(2, PostingStatus.CLOSED, checked_on=date(2026, 12, 18), now=NOW)
        assert [a.id for a in storage.search(posting_status=PostingStatus.CLOSED)] == [2]

    def test_limit(self, storage: Storage) -> None:
        assert len(storage.search(limit=2)) == 2

    def test_follow_up_filter_orders_by_date_and_skips_unset(self, storage: Storage) -> None:
        storage.set_follow_up(3, date(2026, 12, 25), now=NOW)
        storage.set_follow_up(2, date(2026, 12, 20), now=NOW)
        found = storage.search(follow_up_on_or_before=date(2026, 12, 31))
        assert [a.id for a in found] == [2, 3]


def test_stale_uses_the_latest_status_change(storage: Storage) -> None:
    old = storage.add(
        make("Old", "Dev", applied_on=date(2026, 11, 1)), now=NOW - timedelta(days=30)
    )
    fresh = storage.add(
        make("Fresh", "Dev", applied_on=date(2026, 12, 17)), now=NOW - timedelta(days=1)
    )
    cutoff = NOW - timedelta(days=14)
    stale = storage.stale([Status.APPLIED], last_change_on_or_before=cutoff)
    assert [a.id for a in stale] == [old.id]
    assert fresh.id not in [a.id for a in stale]
    assert storage.stale([], last_change_on_or_before=cutoff) == []


def test_funnel_counts(storage: Storage) -> None:
    for i in range(3):
        storage.add(make(f"C{i}", "Dev", applied_on=date(2026, 12, 10)), now=NOW)
    storage.add(make("Wish", "Dev"), now=NOW)
    storage.set_status(1, Status.REJECTED, now=NOW)
    storage.set_status(2, Status.GHOSTED, now=NOW)
    by_status, applied, responded = storage.funnel_counts()
    assert by_status == {"applied": 1, "rejected": 1, "ghosted": 1, "wishlist": 1}
    assert (applied, responded) == (3, 1)


def test_data_survives_reopening_and_schema_version_is_recorded(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "tracker.db"  # parent directory does not exist yet
    with Storage(db) as store:
        store.add(make(), now=NOW)
    with Storage(db) as store:  # second open must not re-run migrations
        assert store.get(1).company == "Acme"
    with sqlite3.connect(db) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
