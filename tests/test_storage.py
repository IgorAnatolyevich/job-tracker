import os
import sqlite3
import stat
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from job_tracker.domain.applications import draft_application
from job_tracker.domain.errors import NotFoundError
from job_tracker.domain.models import ApplicationDraft, NewApplication, PostingStatus
from job_tracker.domain.statuses import Status
from job_tracker.storage import SCHEMA_VERSION, SchemaTooNewError, Storage, migrations

from .conftest import UTC_PLUS_2

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)


def make(company: str = "Acme", role: str = "Senior Java Developer", **extra) -> ApplicationDraft:
    """A ready-to-store draft, decided by the domain as the service would."""
    new = NewApplication(company=company, role=role, **extra)
    return draft_application(new, today=NOW.date(), follow_up_days=None)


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
    created = storage.add(make(company="Яндекс", tags=["Удаленка"]), now=NOW)
    assert storage.get(created.id).company == "Яндекс"
    assert storage.get(created.id).tags == ["удаленка"]


def test_lookups_use_the_stored_keys(storage: Storage) -> None:
    storage.add(make(company="Ёлка", role="Разработчик", tags=["удалёнка"]), now=NOW)
    assert len(storage.find_by_keys("елка", "разработчик")) == 1
    assert storage.find_by_keys("Ёлка", "Разработчик") == []  # keys are compared as given
    assert [a.company for a in storage.search(tag="удаленка")] == ["Ёлка"]
    assert [a.company for a in storage.search(company_key_contains="лка")] == ["Ёлка"]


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


def test_find_by_keys(storage: Storage) -> None:
    storage.add(make(company="Яндекс", role="Backend  Developer"), now=NOW)
    assert len(storage.find_by_keys("яндекс", "backend developer")) == 1
    assert storage.find_by_keys("яндекс", "other role") == []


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

    def test_company_key_search_matches_part_of_the_key(self, storage: Storage) -> None:
        assert [a.company for a in storage.search(company_key_contains="ндек")] == ["Яндекс"]

    def test_like_wildcards_are_treated_literally(self, storage: Storage) -> None:
        found = storage.search(company_key_contains="100%")
        assert [a.company for a in found] == ["100% Fintech"]
        assert storage.search(company_key_contains="%") == [storage.get(3)]

    def test_filter_by_tag(self, storage: Storage) -> None:
        assert [a.company for a in storage.search(tag="remote")] == ["Acme"]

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


def test_find_by_url(storage: Storage) -> None:
    created = storage.add(make(url="https://linkedin.com/jobs/view/7?trk=x"), now=NOW)
    assert storage.find_by_url("https://linkedin.com/jobs/view/7") == [created]
    assert storage.find_by_url("https://linkedin.com/jobs/view/8") == []


def test_search_without_limit_returns_everything(storage: Storage) -> None:
    for i in range(120):
        storage.add(make(f"C{i}"), now=NOW)
    assert len(storage.search(limit=None)) == 120


# -- transactions ------------------------------------------------------------------------


def test_atomic_rolls_back_everything_on_error(storage: Storage) -> None:
    with pytest.raises(RuntimeError), storage.atomic():
        storage.add(make("A"), now=NOW)
        storage.add(make("B"), now=NOW)
        raise RuntimeError("boom")
    assert storage.search() == []


def test_nested_atomic_error_undoes_only_the_inner_block(storage: Storage) -> None:
    with storage.atomic():
        storage.add(make("Kept"), now=NOW)
        with pytest.raises(RuntimeError), storage.atomic():
            storage.add(make("Undone"), now=NOW)
            raise RuntimeError("boom")
        storage.add(make("Also kept"), now=NOW)
    assert sorted(a.company for a in storage.search()) == ["Also kept", "Kept"]


def test_write_lock_is_shared_between_processes(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    with Storage(db) as first, Storage(db, busy_timeout=0.1) as second:
        with first.atomic():
            first.add(make("A"), now=NOW)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                second.add(make("B"), now=NOW)
        assert [a.company for a in second.search()] == ["A"]


# -- files and migrations ----------------------------------------------------------------


def test_data_survives_reopening_and_schema_version_is_recorded(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "tracker.db"  # parent directory does not exist yet
    with Storage(db) as store:
        store.add(make(), now=NOW)
    with Storage(db) as store:  # second open must not re-run migrations
        assert store.get(1).company == "Acme"
    with sqlite3.connect(db) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_home_directory_in_the_path_is_expanded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    with Storage("~/data/tracker.db") as store:
        store.add(make(), now=NOW)
    assert (tmp_path / "data" / "tracker.db").exists()
    assert not (tmp_path / "~").exists()


def test_a_database_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    with sqlite3.connect(db) as raw:
        raw.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(SchemaTooNewError, match="newer"):
        Storage(db)


def test_a_failed_migration_leaves_the_version_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "tracker.db"
    broken = (*migrations.MIGRATIONS, "CREATE TABLE t (x); THIS IS NOT SQL;")
    monkeypatch.setattr(migrations, "MIGRATIONS", broken)
    with pytest.raises(sqlite3.OperationalError):
        Storage(db)
    with sqlite3.connect(db) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == len(broken) - 1
        tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "t" not in tables


def _version_1_database(path: Path) -> None:
    """A database as the first release left it, including rows the old rules allowed."""
    with sqlite3.connect(path) as raw:
        raw.executescript(migrations.MIGRATIONS[0])
        raw.execute("PRAGMA user_version = 1")
        stamp = "2026-12-01T09:00:00+00:00"
        rows = [
            # id, company, key, applied_on, status, tags
            (1, "Ёлка", "ёлка", None, "applied", '["удалёнка"]'),
            (2, "Wish", "wish", "2026-12-05", "withdrawn", "[]"),
            (3, "Kept", "kept", "2026-11-20", "withdrawn", "[]"),
            (4, "Dream", "dream", None, "wishlist", "[]"),
        ]
        for app_id, company, key, applied_on, status, tags in rows:
            raw.execute(
                "INSERT INTO applications (id, company, role, company_key, role_key,"
                " applied_on, status, tags, created_at, updated_at)"
                " VALUES (?, ?, 'Dev', ?, 'dev', ?, ?, ?, ?, ?)",
                (app_id, company, key, applied_on, status, tags, stamp, stamp),
            )
        history = [(2, "wishlist", "withdrawn"), (3, "applied", "withdrawn")]
        for app_id, before, after in history:
            raw.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, ?, ?)",
                (app_id, stamp, before, after),
            )


def test_migration_2_repairs_data_written_under_the_old_rules(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    _version_1_database(db)
    with Storage(db) as store:
        assert store.get(1).applied_on == date(2026, 12, 1)  # sent, date was missing
        assert store.get(1).tags == ["удаленка"]
        assert len(store.find_by_keys("елка", "dev")) == 1
        assert store.get(2).applied_on is None  # withdrawn straight from the wishlist
        assert store.get(3).applied_on == date(2026, 11, 20)  # really applied, then withdrawn
        assert store.get(4).applied_on is None


def test_migration_3_treats_existing_follow_ups_as_set_by_hand(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    _version_1_database(db)
    with sqlite3.connect(db) as raw:
        raw.execute("UPDATE applications SET follow_up_on = '2026-12-20' WHERE id = 1")
    with Storage(db) as store:
        app = store.get(1)
        assert (app.follow_up_on, app.follow_up_auto) == (date(2026, 12, 20), False)


def test_undoing_the_creation_entry_is_refused(storage: Storage) -> None:
    storage.add(make("A", "B", applied_on=date(2026, 12, 1)), now=NOW)
    with pytest.raises(ValueError, match="creation entry"):
        storage.undo_last_change(1, clear_applied_on=False, now=NOW)


def test_migration_4_puts_stored_url_parameters_in_order(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    _version_1_database(db)
    with sqlite3.connect(db) as raw:
        raw.execute("UPDATE applications SET url = 'https://x.com/job?team=2&id=1' WHERE id = 1")
        raw.execute("UPDATE applications SET url = 'not a url' WHERE id = 3")
    with Storage(db) as store:
        assert store.get(1).url == "https://x.com/job?id=1&team=2"
        assert store.get(3).url == "not a url"  # left alone, not lost
        assert store.find_by_url("https://x.com/job?id=1&team=2") == [store.get(1)]


def test_a_failed_migration_closes_the_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(conn: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("boom")

    db = tmp_path / "tracker.db"
    monkeypatch.setattr(migrations, "MIGRATIONS", (*migrations.MIGRATIONS, broken))
    with pytest.raises(sqlite3.OperationalError, match="boom"):
        Storage(db)
    db.unlink()  # on Windows this fails while a connection still holds the file


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_a_new_database_is_private(tmp_path: Path) -> None:
    db = tmp_path / "private" / "tracker.db"
    Storage(db).close()
    assert stat.S_IMODE(db.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(db.stat().st_mode) == 0o600


def test_the_frozen_url_cleaning_of_migration_4_matches_the_rules_it_shipped_with() -> None:
    # Guards the copy, not the live rules: those may change, the migration may not.
    from job_tracker.storage.migrations import _v4_clean_url

    cases = {
        "https://WWW.LinkedIn.com/jobs/view/123/?trackingId=x&refId=y": (
            "https://linkedin.com/jobs/view/123"
        ),
        "https://boards.greenhouse.io/acme/jobs/1?gh_src=a&b=2&a=1#top": (
            "https://boards.greenhouse.io/acme/jobs/1?a=1&b=2"
        ),
        "http://user:pw@[::1]:8080/x/?utm_source=z": "http://[::1]:8080/x",
    }
    for raw, cleaned in cases.items():
        assert _v4_clean_url(raw) == cleaned
    with pytest.raises(ValueError):
        _v4_clean_url("ftp://example.com/file")
