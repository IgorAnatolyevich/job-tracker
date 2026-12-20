"""The database: transactions, locking between processes, files and migrations."""

import os
import sqlite3
import stat
from datetime import date, datetime
from pathlib import Path

import pytest

from job_tracker.domain.applications import draft_application
from job_tracker.domain.models import ApplicationDraft, NewApplication
from job_tracker.storage import SCHEMA_VERSION, SchemaTooNewError, Storage, migrations

from ..conftest import UTC_PLUS_2

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)


def make(company: str = "Acme", role: str = "Senior Java Developer", **extra) -> ApplicationDraft:
    """A ready-to-store draft, decided by the domain as the service would."""
    new = NewApplication(company=company, role=role, **extra)
    return draft_application(new, today=NOW.date(), follow_up_days=None)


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


def test_atomic_rolls_back_everything_on_error(storage: Storage) -> None:
    with pytest.raises(RuntimeError), storage.atomic():
        storage.applications.add(make("A"), now=NOW)
        storage.applications.add(make("B"), now=NOW)
        raise RuntimeError("boom")
    assert storage.applications.search() == []


def test_nested_atomic_error_undoes_only_the_inner_block(storage: Storage) -> None:
    with storage.atomic():
        storage.applications.add(make("Kept"), now=NOW)
        with pytest.raises(RuntimeError), storage.atomic():
            storage.applications.add(make("Undone"), now=NOW)
            raise RuntimeError("boom")
        storage.applications.add(make("Also kept"), now=NOW)
    assert sorted(a.company for a in storage.applications.search()) == ["Also kept", "Kept"]


def test_write_lock_is_shared_between_processes(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    with Storage(db) as first, Storage(db, busy_timeout=0.1) as second:
        with first.atomic():
            first.applications.add(make("A"), now=NOW)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                second.applications.add(make("B"), now=NOW)
        assert [a.company for a in second.applications.search()] == ["A"]


def test_data_survives_reopening_and_schema_version_is_recorded(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "tracker.db"  # parent directory does not exist yet
    with Storage(db) as store:
        store.applications.add(make(), now=NOW)
    with Storage(db) as store:  # second open must not re-run migrations
        assert store.applications.get(1).company == "Acme"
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
        store.applications.add(make(), now=NOW)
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


def test_migration_2_repairs_data_written_under_the_old_rules(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    _version_1_database(db)
    with Storage(db) as store:
        assert store.applications.get(1).applied_on == date(2026, 12, 1)  # sent, date was missing
        assert store.applications.get(1).tags == ["удаленка"]
        assert len(store.applications.find_by_keys("елка", "dev")) == 1
        assert store.applications.get(2).applied_on is None  # withdrawn straight from the wishlist
        assert store.applications.get(3).applied_on == date(
            2026, 11, 20
        )  # really applied, then withdrawn
        assert store.applications.get(4).applied_on is None


def test_migration_3_treats_existing_follow_ups_as_set_by_hand(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    _version_1_database(db)
    with sqlite3.connect(db) as raw:
        raw.execute("UPDATE applications SET follow_up_on = '2026-12-20' WHERE id = 1")
    with Storage(db) as store:
        app = store.applications.get(1)
        assert (app.follow_up_on, app.follow_up_auto) == (date(2026, 12, 20), False)


def test_migration_4_puts_stored_url_parameters_in_order(tmp_path: Path) -> None:
    db = tmp_path / "tracker.db"
    _version_1_database(db)
    with sqlite3.connect(db) as raw:
        raw.execute("UPDATE applications SET url = 'https://x.com/job?team=2&id=1' WHERE id = 1")
        raw.execute("UPDATE applications SET url = 'not a url' WHERE id = 3")
    with Storage(db) as store:
        assert store.applications.get(1).url == "https://x.com/job?id=1&team=2"
        assert store.applications.get(3).url == "not a url"  # left alone, not lost
        assert store.applications.find_by_url("https://x.com/job?id=1&team=2") == [
            store.applications.get(1)
        ]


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
