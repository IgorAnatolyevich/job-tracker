"""The repositories: storing and finding applications, history, notes."""

from datetime import UTC, date, datetime, timedelta

import pytest

from job_tracker.domain.errors import NotFoundError
from job_tracker.domain.models import PostingStatus
from job_tracker.domain.statuses import Status
from job_tracker.storage import Storage

from ..builders import NOW, UTC_PLUS_2, draft


def test_add_and_get_roundtrip(storage: Storage) -> None:
    created = storage.applications.add(
        draft(
            url="https://www.linkedin.com/jobs/view/1/?trackingId=x",
            applied_on=date(2026, 12, 10),
            follow_up_on=date(2026, 12, 20),
            tags=["Remote", "Fintech"],
        ),
        now=NOW,
    )
    assert created.id == 1
    assert created == storage.applications.get(1)
    assert created.url == "https://linkedin.com/jobs/view/1"
    assert created.source == "linkedin"
    assert created.status is Status.APPLIED
    assert created.posting_status is PostingStatus.UNKNOWN
    assert created.follow_up_on == date(2026, 12, 20)
    assert created.tags == ["remote", "fintech"]


def test_timestamps_are_stored_in_utc_without_microseconds(storage: Storage) -> None:
    moment = datetime(2026, 12, 18, 12, 0, 30, 999999, tzinfo=UTC_PLUS_2)
    created = storage.applications.add(draft(), now=moment)
    assert created.created_at == datetime(2026, 12, 18, 10, 0, 30, tzinfo=UTC)


def test_naive_datetimes_are_rejected(storage: Storage) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        storage.applications.add(draft(), now=datetime(2026, 12, 18, 12, 0))


def test_non_latin_text_roundtrips(storage: Storage) -> None:
    created = storage.applications.add(draft(company="Яндекс", tags=["Удаленка"]), now=NOW)
    assert storage.applications.get(created.id).company == "Яндекс"
    assert storage.applications.get(created.id).tags == ["удаленка"]


def test_lookups_use_the_stored_keys(storage: Storage) -> None:
    storage.applications.add(draft(company="Ёлка", role="Разработчик", tags=["удалёнка"]), now=NOW)
    assert len(storage.applications.find_by_keys("елка", "разработчик")) == 1
    assert (
        storage.applications.find_by_keys("Ёлка", "Разработчик") == []
    )  # keys are compared as given
    assert [a.company for a in storage.applications.search(tag="удаленка")] == ["Ёлка"]
    assert [a.company for a in storage.applications.search(company_key_contains="лка")] == ["Ёлка"]


def test_adding_records_the_initial_status_in_history(storage: Storage) -> None:
    created = storage.applications.add(draft(applied_on=date(2026, 12, 10)), now=NOW)
    history = storage.history.of(created.id)
    assert [(h.from_status, h.to_status) for h in history] == [(None, Status.APPLIED)]


def test_set_status_updates_the_row_and_appends_history(storage: Storage) -> None:
    created = storage.applications.add(draft(applied_on=date(2026, 12, 10)), now=NOW)
    later = NOW + timedelta(days=2)
    updated = storage.applications.set_status(created.id, Status.SCREENING, now=later)
    assert updated.status is Status.SCREENING
    assert [(h.from_status, h.to_status) for h in storage.history.of(created.id)] == [
        (None, Status.APPLIED),
        (Status.APPLIED, Status.SCREENING),
    ]


def test_set_status_can_fill_in_the_application_date(storage: Storage) -> None:
    created = storage.applications.add(draft(), now=NOW)
    updated = storage.applications.set_status(
        created.id, Status.APPLIED, now=NOW, applied_on=date(2026, 12, 18)
    )
    assert updated.applied_on == date(2026, 12, 18)


def test_missing_application_raises(storage: Storage) -> None:
    with pytest.raises(NotFoundError):
        storage.applications.get(1)
    with pytest.raises(NotFoundError):
        storage.applications.set_follow_up(1, date(2026, 12, 20), now=NOW)
    with pytest.raises(NotFoundError):
        storage.notes.add(1, "hello", now=NOW)
    with pytest.raises(NotFoundError):
        storage.applications.set_status(1, Status.APPLIED, now=NOW)


def test_notes_are_kept_in_order(storage: Storage) -> None:
    created = storage.applications.add(draft(), now=NOW)
    storage.notes.add(created.id, "first", now=NOW)
    storage.notes.add(created.id, "second", now=NOW + timedelta(hours=1))
    assert [n.text for n in storage.notes.of(created.id)] == ["first", "second"]


def test_set_posting_status_stamps_the_check_date(storage: Storage) -> None:
    created = storage.applications.add(draft(), now=NOW)
    updated = storage.applications.set_posting_status(
        created.id, PostingStatus.CLOSED, checked_on=date(2026, 12, 18), now=NOW
    )
    assert updated.posting_status is PostingStatus.CLOSED
    assert updated.last_checked == date(2026, 12, 18)


def test_find_by_keys(storage: Storage) -> None:
    storage.applications.add(draft(company="Яндекс", role="Backend  Developer"), now=NOW)
    assert len(storage.applications.find_by_keys("яндекс", "backend developer")) == 1
    assert storage.applications.find_by_keys("яндекс", "other role") == []


class TestSearch:
    @pytest.fixture(autouse=True)
    def _data(self, storage: Storage) -> None:
        storage.applications.add(
            draft("Acme", "Java Dev", applied_on=date(2026, 12, 10), tags=["remote"]), now=NOW
        )
        storage.applications.add(draft("Яндекс", "Go Dev", applied_on=date(2026, 12, 12)), now=NOW)
        storage.applications.add(
            draft("100% Fintech", "Backend", applied_on=date(2026, 12, 14)), now=NOW
        )
        storage.applications.add(draft("Wishlist Co", "Dream job"), now=NOW)  # wishlist, no date
        storage.applications.set_status(1, Status.REJECTED, now=NOW)

    def test_without_filters_newest_application_first(self, storage: Storage) -> None:
        companies = [a.company for a in storage.applications.search()]
        assert companies == ["Wishlist Co", "100% Fintech", "Яндекс", "Acme"]

    def test_filter_by_status(self, storage: Storage) -> None:
        found = storage.applications.search(statuses=[Status.REJECTED])
        assert [a.company for a in found] == ["Acme"]

    def test_empty_status_list_matches_nothing(self, storage: Storage) -> None:
        assert storage.applications.search(statuses=[]) == []

    def test_company_key_search_matches_part_of_the_key(self, storage: Storage) -> None:
        assert [a.company for a in storage.applications.search(company_key_contains="ндек")] == [
            "Яндекс"
        ]

    def test_like_wildcards_are_treated_literally(self, storage: Storage) -> None:
        found = storage.applications.search(company_key_contains="100%")
        assert [a.company for a in found] == ["100% Fintech"]
        assert storage.applications.search(company_key_contains="%") == [
            storage.applications.get(3)
        ]

    def test_filter_by_tag(self, storage: Storage) -> None:
        assert [a.company for a in storage.applications.search(tag="remote")] == ["Acme"]

    def test_filter_by_posting_status(self, storage: Storage) -> None:
        storage.applications.set_posting_status(
            2, PostingStatus.CLOSED, checked_on=date(2026, 12, 18), now=NOW
        )
        assert [a.id for a in storage.applications.search(posting_status=PostingStatus.CLOSED)] == [
            2
        ]

    def test_limit(self, storage: Storage) -> None:
        assert len(storage.applications.search(limit=2)) == 2

    def test_follow_up_filter_orders_by_date_and_skips_unset(self, storage: Storage) -> None:
        storage.applications.set_follow_up(3, date(2026, 12, 25), now=NOW)
        storage.applications.set_follow_up(2, date(2026, 12, 20), now=NOW)
        found = storage.applications.follow_ups_until(date(2026, 12, 31), statuses=list(Status))
        assert [a.id for a in found] == [2, 3]
        assert storage.applications.follow_ups_until(date(2026, 12, 22), statuses=list(Status)) == [
            storage.applications.get(2)
        ]


def test_find_by_url(storage: Storage) -> None:
    created = storage.applications.add(draft(url="https://linkedin.com/jobs/view/7?trk=x"), now=NOW)
    assert storage.applications.find_by_url("https://linkedin.com/jobs/view/7") == [created]
    assert storage.applications.find_by_url("https://linkedin.com/jobs/view/8") == []


def test_search_without_limit_returns_everything(storage: Storage) -> None:
    for i in range(120):
        storage.applications.add(draft(f"C{i}"), now=NOW)
    assert len(storage.applications.search(limit=None)) == 120


def test_undoing_the_creation_entry_is_refused(storage: Storage) -> None:
    storage.applications.add(draft("A", "B", applied_on=date(2026, 12, 1)), now=NOW)
    with pytest.raises(ValueError, match="creation entry"):
        storage.applications.undo_last_change(1, clear_applied_on=False, now=NOW)


def test_count_by_status(storage: Storage) -> None:
    storage.applications.add(draft("A", applied_on=NOW.date()), now=NOW)
    storage.applications.add(draft("B", applied_on=NOW.date()), now=NOW)
    storage.applications.add(draft("C"), now=NOW)
    assert storage.applications.count(Status.APPLIED) == 2
    assert storage.applications.count(Status.WISHLIST) == 1
    assert storage.applications.count(Status.OFFER) == 0


def test_by_ids_returns_the_known_ones_by_id(storage: Storage) -> None:
    first = storage.applications.add(draft("A"), now=NOW)
    second = storage.applications.add(draft("B"), now=NOW)
    found = storage.applications.by_ids([second.id, first.id, 999])
    assert sorted(found) == [first.id, second.id]
    assert found[second.id].company == "B"
    assert storage.applications.by_ids([]) == {}
