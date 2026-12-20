"""Interviews of applications."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from ..domain.errors import NotFoundError
from ..domain.models import Interview, InterviewKind, InterviewOutcome
from .sql import Table, Where, new_id, ts

# Columns ``update`` may change; values are always passed as parameters.
_CHANGEABLE = frozenset(
    {"scheduled_at", "duration_minutes", "kind", "with_whom", "location", "outcome", "notes"}
)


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


def _stored(value: object) -> object:
    """A field value as the column holds it."""
    if isinstance(value, datetime):
        return ts(value)
    if isinstance(value, (InterviewKind, InterviewOutcome)):
        return value.value
    return value


class InterviewRepository(Table):
    def add(
        self,
        app_id: int,
        *,
        scheduled_at: datetime,
        kind: InterviewKind,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        notes: str | None = None,
        now: datetime,
    ) -> Interview:
        stamp = ts(now)
        with self._atomic():
            self._require_application(app_id)
            cursor = self._conn.execute(
                "INSERT INTO interviews (application_id, scheduled_at, duration_minutes, kind,"
                " with_whom, location, outcome, notes, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    app_id,
                    ts(scheduled_at),
                    duration_minutes,
                    kind.value,
                    with_whom,
                    location,
                    InterviewOutcome.SCHEDULED.value,
                    notes,
                    stamp,
                    stamp,
                ),
            )
            return self.get(new_id(cursor))

    def update(self, interview_id: int, changes: dict[str, object], *, now: datetime) -> Interview:
        """Change the given fields. Datetimes and enums are converted for storage."""
        unknown = set(changes) - _CHANGEABLE
        if unknown:
            raise ValueError(f"not interview fields: {sorted(unknown)}")
        assignments = ", ".join(f"{name} = ?" for name in changes)
        values = [_stored(value) for value in changes.values()]
        with self._atomic():
            cursor = self._conn.execute(
                f"UPDATE interviews SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608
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
            f"SELECT * FROM interviews {where} ORDER BY scheduled_at, id",  # noqa: S608
            where.params,
        )
        return [_to_interview(r) for r in rows]
