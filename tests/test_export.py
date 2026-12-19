"""CSV export: readable in spreadsheets, safe to open."""

import csv
from datetime import date, datetime
from pathlib import Path

from job_tracker.export import applications_csv, write_exports
from job_tracker.models import InterviewKind, NewApplication
from job_tracker.service import TrackerService

from .conftest import UTC_PLUS_2


def test_export_writes_both_files_that_excel_reads_as_utf8(
    service: TrackerService, tmp_path: Path
) -> None:
    app = service.add_application(
        NewApplication(company="Ёлка", role="Dev", applied_on=date(2026, 12, 10), tags=["a", "b"])
    )
    service.schedule_interview(
        app.id, datetime(2026, 12, 22, 15, 0, tzinfo=UTC_PLUS_2), InterviewKind.HR, with_whom="Анна"
    )
    apps_file, interviews_file = service.export_csv(tmp_path / "exports")

    raw = apps_file.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM: Excel then reads UTF-8
    rows = list(csv.DictReader(apps_file.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0]["company"] == "Ёлка"
    assert rows[0]["status"] == "screening"
    assert rows[0]["tags"] == "a; b"

    meetings = list(csv.DictReader(interviews_file.read_text(encoding="utf-8-sig").splitlines()))
    assert meetings[0]["company"] == "Ёлка"
    assert meetings[0]["with_whom"] == "Анна"
    assert meetings[0]["scheduled_at"] == "2026-12-22T15:00:00+02:00"


def test_cells_that_look_like_formulas_are_defused(service: TrackerService) -> None:
    service.add_application(NewApplication(company="=HYPERLINK(1)", role="@SUM(A1)"))
    text = applications_csv(service.search())
    row = next(csv.DictReader(text.splitlines()))
    assert row["company"] == "'=HYPERLINK(1)"
    assert row["role"] == "'@SUM(A1)"


def test_an_empty_tracker_exports_headers_only(tmp_path: Path) -> None:
    paths = write_exports(tmp_path, date(2026, 12, 18), [], [])
    assert [p.read_text(encoding="utf-8-sig").count("\n") for p in paths] == [1, 1]
