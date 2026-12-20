"""Queries: applications, notes, status history and interviews in SQLite. No ORM.

All timestamps are stored as UTC ISO-8601 strings with second precision, so they sort
correctly as text. Callers always pass timezone-aware datetimes. Values arrive decided
(keys, source, status): this module stores and finds them, it does not judge them.
"""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Self

from ..domain.errors import NotFoundError
from ..domain.models import (
    Application,
    ApplicationDraft,
    Interview,
    InterviewKind,
    InterviewOutcome,
    Note,
    PostingStatus,
    StatusChange,
)
from ..domain.statuses import Status
from .database import DEFAULT_BUSY_TIMEOUT, Database


def _ts(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return moment.astimezone(UTC).replace(microsecond=0).isoformat()


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _placeholders(count: int) -> str:
    return ",".join("?" * count)


def _to_application(row: sqlite3.Row) -> Application:
    return Application(
        id=row["id"],
        company=row["company"],
        role=row["role"],
        url=row["url"],
        source=row["source"],
        applied_on=_date(row["applied_on"]),
        status=Status(row["status"]),
        posting_status=PostingStatus(row["posting_status"]),
        last_checked=_date(row["last_checked"]),
        follow_up_on=_date(row["follow_up_on"]),
        follow_up_auto=bool(row["follow_up_auto"]),
        tags=json.loads(row["tags"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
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


def _to_status_change(row: sqlite3.Row) -> StatusChange:
    return StatusChange(
        application_id=row["application_id"],
        changed_at=datetime.fromisoformat(row["changed_at"]),
        from_status=Status(row["from_status"]) if row["from_status"] else None,
        to_status=Status(row["to_status"]),
    )


class Storage:
    def __init__(
        self, path: str | Path = ":memory:", *, busy_timeout: float = DEFAULT_BUSY_TIMEOUT
    ) -> None:
        self._db = Database(path, busy_timeout=busy_timeout)
        self._conn = self._db.conn
        self._lock = self._db.lock

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """One write transaction; nested blocks become savepoints (see ``Database.atomic``)."""
        with self._db.atomic():
            yield

    # -- writes --------------------------------------------------------------------------

    def add(self, new: ApplicationDraft, *, now: datetime) -> Application:
        stamp = _ts(now)
        with self.atomic():
            cursor = self._conn.execute(
                """
                INSERT INTO applications
                    (company, role, company_key, role_key, url, source, applied_on, status,
                     follow_up_on, follow_up_auto, tags, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new.company,
                    new.role,
                    new.company_key,
                    new.role_key,
                    new.url,
                    new.source,
                    _iso(new.applied_on),
                    new.status.value,
                    _iso(new.follow_up_on),
                    int(new.follow_up_auto and new.follow_up_on is not None),
                    json.dumps(new.tags, ensure_ascii=False),
                    stamp,
                    stamp,
                ),
            )
            app_id = cursor.lastrowid
            if app_id is None:
                raise RuntimeError("SQLite did not return the new row id")
            self._conn.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, NULL, ?)",
                (app_id, stamp, new.status.value),
            )
            return self.get(app_id)

    def set_status(
        self, app_id: int, status: Status, *, now: datetime, applied_on: date | None = None
    ) -> Application:
        stamp = _ts(now)
        with self.atomic():
            current = self.get(app_id)
            self._conn.execute(
                "UPDATE applications SET status = ?, applied_on = COALESCE(?, applied_on),"
                " updated_at = ? WHERE id = ?",
                (status.value, _iso(applied_on), stamp, app_id),
            )
            self._conn.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, ?, ?)",
                (app_id, stamp, current.status.value, status.value),
            )
            return self.get(app_id)

    def undo_last_change(
        self, app_id: int, *, clear_applied_on: bool, now: datetime
    ) -> StatusChange:
        """Delete the latest status change and put the application back in its old status.

        Returns the deleted change. The caller decides whether undoing is allowed.
        """
        with self.atomic():
            last = self._conn.execute(
                "SELECT * FROM status_history WHERE application_id = ?"
                " ORDER BY changed_at DESC, id DESC LIMIT 1",
                (app_id,),
            ).fetchone()
            if last is None:
                raise NotFoundError(f"application {app_id} not found")
            change = _to_status_change(last)
            if change.from_status is None:
                raise ValueError("the creation entry cannot be undone")
            self._conn.execute("DELETE FROM status_history WHERE id = ?", (last["id"],))
            self._conn.execute(
                "UPDATE applications SET status = ?,"
                " applied_on = CASE WHEN ? THEN NULL ELSE applied_on END,"
                " updated_at = ? WHERE id = ?",
                (change.from_status.value, int(clear_applied_on), _ts(now), app_id),
            )
            return change

    def set_follow_up(
        self, app_id: int, on: date | None, *, now: datetime, auto: bool = False
    ) -> Application:
        """Set or clear the follow-up date. ``auto`` marks a date planned by the program."""
        return self._update(
            app_id,
            "follow_up_on = ?, follow_up_auto = ?",
            (_iso(on), int(auto and on is not None)),
            now,
        )

    def set_posting_status(
        self, app_id: int, posting_status: PostingStatus, *, checked_on: date, now: datetime
    ) -> Application:
        return self._update(
            app_id,
            "posting_status = ?, last_checked = ?",
            (posting_status.value, checked_on.isoformat()),
            now,
        )

    def add_note(self, app_id: int, text: str, *, now: datetime) -> Note:
        stamp = _ts(now)
        with self.atomic():
            self.get(app_id)  # raises NotFoundError for unknown ids
            cursor = self._conn.execute(
                "INSERT INTO notes (application_id, created_at, text) VALUES (?, ?, ?)",
                (app_id, stamp, text),
            )
            note_id = cursor.lastrowid
        if note_id is None:
            raise RuntimeError("SQLite did not return the new row id")
        return Note(
            id=note_id, application_id=app_id, created_at=datetime.fromisoformat(stamp), text=text
        )

    def _update(
        self, app_id: int, assignment: str, params: tuple[object, ...], now: datetime
    ) -> Application:
        stamp = _ts(now)
        with self.atomic():
            cursor = self._conn.execute(
                f"UPDATE applications SET {assignment}, updated_at = ? WHERE id = ?",  # noqa: S608
                (*params, stamp, app_id),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"application {app_id} not found")
            return self.get(app_id)

    # -- reads ---------------------------------------------------------------------------

    def get(self, app_id: int) -> Application:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM applications WHERE id = ?", (app_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"application {app_id} not found")
        return _to_application(row)

    def find_by_keys(self, company_key: str, role_key: str) -> list[Application]:
        """Applications stored with exactly these company and role keys."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM applications WHERE company_key = ? AND role_key = ? ORDER BY id",
                (company_key, role_key),
            ).fetchall()
        return [_to_application(row) for row in rows]

    def find_by_url(self, url: str) -> list[Application]:
        """Applications with exactly this (already cleaned) URL."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM applications WHERE url = ? ORDER BY id", (url,)
            ).fetchall()
        return [_to_application(row) for row in rows]

    def search(
        self,
        *,
        statuses: Sequence[Status] | None = None,
        company_key_contains: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        applied_from: date | None = None,
        applied_to: date | None = None,
        follow_up_on_or_before: date | None = None,
        limit: int | None = 100,
    ) -> list[Application]:
        """Filtered applications. ``limit=None`` returns every match.

        ``company_key_contains`` and ``tag`` are compared with the stored keys and tags as
        they are: normalize them first.
        """
        if statuses is not None and not statuses:
            return []
        clauses: list[str] = []
        params: list[object] = []
        if statuses is not None:
            clauses.append(f"status IN ({_placeholders(len(statuses))})")
            params.extend(s.value for s in statuses)
        if company_key_contains:
            clauses.append("company_key LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(company_key_contains)}%")
        if tag:
            clauses.append("EXISTS (SELECT 1 FROM json_each(applications.tags) WHERE value = ?)")
            params.append(tag)
        if posting_status:
            clauses.append("posting_status = ?")
            params.append(posting_status.value)
        if applied_from:
            clauses.append("applied_on >= ?")
            params.append(applied_from.isoformat())
        if applied_to:
            clauses.append("applied_on <= ?")
            params.append(applied_to.isoformat())
        if follow_up_on_or_before:
            clauses.append("follow_up_on IS NOT NULL AND follow_up_on <= ?")
            params.append(follow_up_on_or_before.isoformat())

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = (
            "ORDER BY follow_up_on, id"
            if follow_up_on_or_before
            else "ORDER BY COALESCE(applied_on, substr(created_at, 1, 10)) DESC, id DESC"
        )
        sql = f"SELECT * FROM applications {where} {order} LIMIT ?"  # noqa: S608
        with self._lock:
            rows = self._conn.execute(sql, (*params, -1 if limit is None else limit)).fetchall()
        return [_to_application(row) for row in rows]

    def notes(self, app_id: int) -> list[Note]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM notes WHERE application_id = ? ORDER BY id", (app_id,)
            ).fetchall()
        return [
            Note(
                id=r["id"],
                application_id=r["application_id"],
                created_at=datetime.fromisoformat(r["created_at"]),
                text=r["text"],
            )
            for r in rows
        ]

    def history(self, app_id: int) -> list[StatusChange]:
        """Status changes of one application in the order they happened."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM status_history WHERE application_id = ? ORDER BY changed_at, id",
                (app_id,),
            ).fetchall()
        return [_to_status_change(r) for r in rows]

    def all_history(self) -> list[StatusChange]:
        """Every status change of every application, in order per application."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM status_history ORDER BY application_id, changed_at, id"
            ).fetchall()
        return [_to_status_change(r) for r in rows]

    # -- interviews ----------------------------------------------------------------------

    # Columns update_interview may change; values are always passed as parameters.
    _INTERVIEW_FIELDS = frozenset(
        {"scheduled_at", "duration_minutes", "kind", "with_whom", "location", "outcome", "notes"}
    )

    def add_interview(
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
        stamp = _ts(now)
        with self.atomic():
            self.get(app_id)  # raises NotFoundError for unknown ids
            cursor = self._conn.execute(
                "INSERT INTO interviews (application_id, scheduled_at, duration_minutes, kind,"
                " with_whom, location, outcome, notes, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    app_id,
                    _ts(scheduled_at),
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
            interview_id = cursor.lastrowid
            if interview_id is None:
                raise RuntimeError("SQLite did not return the new row id")
            return self.get_interview(interview_id)

    def update_interview(
        self, interview_id: int, changes: dict[str, object], *, now: datetime
    ) -> Interview:
        """Change the given fields. Datetimes and enums are converted for storage."""
        unknown = set(changes) - self._INTERVIEW_FIELDS
        if unknown:
            raise ValueError(f"not interview fields: {sorted(unknown)}")
        values: list[object] = []
        for value in changes.values():
            if isinstance(value, datetime):
                value = _ts(value)
            elif isinstance(value, (InterviewKind, InterviewOutcome)):
                value = value.value
            values.append(value)
        assignments = ", ".join(f"{name} = ?" for name in changes)
        with self.atomic():
            cursor = self._conn.execute(
                f"UPDATE interviews SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608
                (*values, _ts(now), interview_id),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"interview {interview_id} not found")
            return self.get_interview(interview_id)

    def get_interview(self, interview_id: int) -> Interview:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM interviews WHERE id = ?", (interview_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"interview {interview_id} not found")
        return _to_interview(row)

    def interviews(
        self,
        *,
        app_id: int | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        outcomes: Sequence[InterviewOutcome] | None = None,
    ) -> list[Interview]:
        """Interviews by start time, optionally of one application, in [start, end)."""
        clauses: list[str] = []
        params: list[object] = []
        if app_id is not None:
            clauses.append("application_id = ?")
            params.append(app_id)
        if start is not None:
            clauses.append("scheduled_at >= ?")
            params.append(_ts(start))
        if end is not None:
            clauses.append("scheduled_at < ?")
            params.append(_ts(end))
        if outcomes is not None:
            if not outcomes:
                return []
            clauses.append(f"outcome IN ({_placeholders(len(outcomes))})")
            params.extend(o.value for o in outcomes)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM interviews {where} ORDER BY scheduled_at, id",  # noqa: S608
                params,
            ).fetchall()
        return [_to_interview(r) for r in rows]

    def split_first_change(
        self, app_id: int, *, first_status: Status, first_at: datetime, second_at: datetime
    ) -> None:
        """Split the creation entry "-> X" into "-> first_status" at ``first_at`` plus
        "first_status -> X" at ``second_at``. The caller decides when that is right."""
        with self.atomic():
            first = self._conn.execute(
                "SELECT id, to_status FROM status_history WHERE application_id = ?"
                " ORDER BY changed_at, id LIMIT 1",
                (app_id,),
            ).fetchone()
            if first is None:
                raise NotFoundError(f"application {app_id} not found")
            self._conn.execute(
                "UPDATE status_history SET to_status = ?, changed_at = ? WHERE id = ?",
                (first_status.value, _ts(first_at), first["id"]),
            )
            self._conn.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, ?, ?)",
                (app_id, _ts(second_at), first_status.value, first["to_status"]),
            )
