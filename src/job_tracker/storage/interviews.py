"""Interviews of applications."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from ..domain.errors import NotFoundError
from ..domain.models import (
    Interview,
    InterviewChanges,
    InterviewKind,
    InterviewOutcome,
    NewInterview,
)
from .sql import Table, Where, new_id, stored, ts


def _to_interview(row: sqlite3.Row) -> Interview:
    return Interview(
        id=row["id"],
        application_id=row["application_id"],
        scheduled_at=datetime.fromisoformat(row["scheduled_at"]),
        duration_minutes=row["duration_minutes"],
        kind=InterviewKind(row["kind"]),
        with_whom=row["with_whom"],
        location=row["location"],
        outcome=InterviewOutcome(row["outcome"]),
        notes=row["notes"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class InterviewRepository(Table):
    """The interviews table."""

    def add(self, app_id: int, new: NewInterview, *, now: datetime) -> Interview:
        """Store a new meeting of the application, as scheduled; its start must be aware."""
        stamp = ts(now)
        with self._atomic():
            self._require_application(app_id)
            cursor = self._conn.execute(
                "INSERT INTO interviews (application_id, scheduled_at, duration_minutes, kind,"
                " with_whom, location, outcome, notes, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    app_id,
                    ts(new.scheduled_at),
                    new.duration_minutes,
                    stored(new.kind),
                    new.with_whom,
                    new.location,
                    stored(InterviewOutcome.SCHEDULED),
                    new.notes,
                    stamp,
                    stamp,
                ),
            )
            return self.get(new_id(cursor))

    def update(self, interview_id: int, changes: InterviewChanges, *, now: datetime) -> Interview:
        """Store the fields the changes give; a new start must be aware."""
        fields = changes.changes()
        # Column names are the model's field names, never input; values are parameters.
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [stored(value) for value in fields.values()]
        with self._atomic():
            cursor = self._conn.execute(
                f"UPDATE interviews SET {assignments}, updated_at = ? WHERE id = ?",
                (*values, ts(now), interview_id),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"interview {interview_id} not found")
            return self.get(interview_id)

    def get(self, interview_id: int) -> Interview:
        rows = self._rows("SELECT * FROM interviews WHERE id = ?", (interview_id,))
        if not rows:
            raise NotFoundError(f"interview {interview_id} not found")
        return _to_interview(rows[0])

    def find(
        self,
        *,
        app_id: int | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        outcomes: Sequence[InterviewOutcome] | None = None,
    ) -> list[Interview]:
        """Interviews by start time, optionally of one application, in [start, end)."""
        where = Where()
        if app_id is not None:
            where.add("application_id = ?", app_id)
        if start is not None:
            where.add("scheduled_at >= ?", ts(start))
        if end is not None:
            where.add("scheduled_at < ?", ts(end))
        if outcomes is not None:
            if not outcomes:
                return []
            where.one_of("outcome", [o.value for o in outcomes])
        rows = self._rows(
            f"SELECT * FROM interviews {where} ORDER BY scheduled_at, id",
            where.params,
        )
        return [_to_interview(r) for r in rows]
