"""CSV export: readable in spreadsheets, safe to open."""

import csv
from datetime import date, datetime
from pathlib import Path

import pytest

from job_tracker.domain.export import applications_csv, interviews_csv
from job_tracker.domain.models import InterviewKind, NewApplication
from job_tracker.services import Tracker
from job_tracker.storage.files import write_text_files

from .conftest import UTC_PLUS_2


def test_export_has_both_tables_named_by_date(tracker: Tracker) -> None:
    app = tracker.applications.add(
        NewApplication(company="Ёлка", role="Dev", applied_on=date(2026, 12, 10), tags=["a", "b"])
    )
    tracker.interviews.schedule(
        app.id, datetime(2026, 12, 22, 15, 0, tzinfo=UTC_PLUS_2), InterviewKind.HR, with_whom="Анна"
    )
    files = tracker.reports.export_csv().files
    assert list(files) == ["applications-2026-12-18.csv", "interviews-2026-12-18.csv"]

    rows = list(csv.DictReader(files["applications-2026-12-18.csv"].splitlines()))
    assert rows[0]["company"] == "Ёлка"
    assert rows[0]["status"] == "screening"
    assert rows[0]["tags"] == "a; b"

    meetings = list(csv.DictReader(files["interviews-2026-12-18.csv"].splitlines()))
    assert meetings[0]["company"] == "Ёлка"
    assert meetings[0]["with_whom"] == "Анна"
    assert meetings[0]["scheduled_at"] == "2026-12-22T15:00:00+02:00"


def test_cells_that_look_like_formulas_are_defused(tracker: Tracker) -> None:
    tracker.applications.add(NewApplication(company="=HYPERLINK(1)", role="@SUM(A1)"))
    text = applications_csv(tracker.applications.search())
    row = next(csv.DictReader(text.splitlines()))
    assert row["company"] == "'=HYPERLINK(1)"
    assert row["role"] == "'@SUM(A1)"


def test_an_empty_tracker_exports_headers_only() -> None:
    assert applications_csv([]).count("\n") == 1
    assert interviews_csv([], []).count("\n") == 1


def test_files_are_written_as_utf8_that_excel_reads(tmp_path: Path) -> None:
    (path,) = write_text_files(tmp_path / "exports", {"a.csv": "Ёлка\n"})
    assert path == tmp_path / "exports" / "a.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM: Excel then reads UTF-8
    assert path.read_text(encoding="utf-8-sig") == "Ёлка\n"


def test_only_plain_file_names_are_written(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="plain file name"):
        write_text_files(tmp_path, {"../escape.csv": "x"})
