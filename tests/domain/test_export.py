"""CSV text: the columns, readable values, and cells a spreadsheet must not run."""

import csv
import io

from job_tracker.domain.export import (
    APPLICATION_COLUMNS,
    INTERVIEW_COLUMNS,
    applications_csv,
    interviews_csv,
)
from job_tracker.domain.statuses import Status

from ..builders import application, at, interview


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_applications_come_with_a_header_and_readable_values() -> None:
    app = application(Status.SCREENING, tags=["remote", "java"], source="linkedin")
    header, row = _rows(applications_csv([app]))
    assert tuple(header) == APPLICATION_COLUMNS
    values = dict(zip(header, row, strict=True))
    assert values["status"] == "screening"
    assert values["applied_on"] == "2026-12-01"
    assert values["follow_up_on"] == ""
    assert values["tags"] == "remote; java"


def test_a_cell_that_looks_like_a_formula_is_shown_as_text() -> None:
    (_, row) = _rows(applications_csv([application(company='=HYPERLINK("x")')]))
    assert row[1] == '\'=HYPERLINK("x")'


def test_interviews_name_their_company_and_role() -> None:
    apps = [application(company="Globex")]
    header, row = _rows(interviews_csv([interview(at(22))], apps))
    assert tuple(header) == INTERVIEW_COLUMNS
    values = dict(zip(header, row, strict=True))
    assert (values["company"], values["role"]) == ("Globex", "Dev")
    assert values["scheduled_at"].startswith("2026-12-22T15:00")
