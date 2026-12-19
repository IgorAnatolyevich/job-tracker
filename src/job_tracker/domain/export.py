"""CSV text of applications and interviews, for Excel or Google Sheets.

Only the text is made here; whoever saves it should write UTF-8 with a byte order mark,
since without it Excel shows Cyrillic and other non-Latin text as garbage. Cells that a
spreadsheet would run as a formula are defused, since company names and notes often come
from job postings and emails.
"""

import csv
import io
from collections.abc import Iterable, Sequence
from datetime import date

from .models import Application, Interview

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

APPLICATION_COLUMNS = (
    "id",
    "company",
    "role",
    "status",
    "applied_on",
    "follow_up_on",
    "source",
    "url",
    "posting_status",
    "tags",
    "created_at",
)
INTERVIEW_COLUMNS = (
    "id",
    "application_id",
    "company",
    "role",
    "scheduled_at",
    "kind",
    "outcome",
    "duration_minutes",
    "with_whom",
    "location",
    "notes",
)


def _cell(value: object) -> str:
    if value is None:
        return ""
    text = value.isoformat() if isinstance(value, date) else str(value)
    # A leading quote makes spreadsheets show the text instead of evaluating it.
    return f"'{text}" if text.startswith(_FORMULA_START) else text


def _csv(columns: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([_cell(value) for value in row] for row in rows)
    return out.getvalue()


def applications_csv(apps: Iterable[Application]) -> str:
    return _csv(
        APPLICATION_COLUMNS,
        (
            (
                a.id,
                a.company,
                a.role,
                a.status.value,
                a.applied_on,
                a.follow_up_on,
                a.source,
                a.url,
                a.posting_status.value,
                "; ".join(a.tags),
                a.created_at,
            )
            for a in apps
        ),
    )


def interviews_csv(interviews: Iterable[Interview], apps: Sequence[Application]) -> str:
    by_id = {a.id: a for a in apps}
    return _csv(
        INTERVIEW_COLUMNS,
        (
            (
                i.id,
                i.application_id,
                by_id[i.application_id].company,
                by_id[i.application_id].role,
                i.scheduled_at,
                i.kind.value,
                i.outcome.value,
                i.duration_minutes,
                i.with_whom,
                i.location,
                i.notes,
            )
            for i in interviews
        ),
    )
