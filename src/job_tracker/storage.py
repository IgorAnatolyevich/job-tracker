"""SQLite persistence. Plain SQL, no ORM: the schema is small and easy to read.

All timestamps are stored as UTC ISO-8601 strings with second precision, so they sort
correctly as text. Callers always pass timezone-aware datetimes.
"""

import json
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Self

from .errors import NotFoundError
from .models import (
    RESPONDED_STATUSES,
    Application,
    NewApplication,
    Note,
    PostingStatus,
    Status,
    StatusChange,
    norm_key,
)
from .urls import detect_source

_MIGRATIONS: tuple[str, ...] = (
    # 1: initial schema
    """
    CREATE TABLE applications (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        company        TEXT NOT NULL,
        role           TEXT NOT NULL,
        company_key    TEXT NOT NULL,
        role_key       TEXT NOT NULL,
        url            TEXT,
        source         TEXT,
        applied_on     TEXT,
        status         TEXT NOT NULL,
        posting_status TEXT NOT NULL DEFAULT 'unknown',
        last_checked   TEXT,
        follow_up_on   TEXT,
        tags           TEXT NOT NULL DEFAULT '[]',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    );
    CREATE INDEX idx_applications_status ON applications(status);
    CREATE INDEX idx_applications_company_role ON applications(company_key, role_key);

    CREATE TABLE notes (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        created_at     TEXT NOT NULL,
        text           TEXT NOT NULL
    );

    CREATE TABLE status_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        changed_at     TEXT NOT NULL,
        from_status    TEXT,
        to_status      TEXT NOT NULL
    );
    CREATE INDEX idx_status_history_application ON status_history(application_id);
    """,
)

SCHEMA_VERSION = len(_MIGRATIONS)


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
        tags=json.loads(row["tags"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class Storage:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        # The MCP server may call us from worker threads, so access is serialized by a lock.
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()
        self._migrate()

    # -- lifecycle -----------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._conn:  # commits on success, rolls back on error
            yield self._conn

    def _migrate(self) -> None:
        with self._lock:
            current = self._conn.execute("PRAGMA user_version").fetchone()[0]
            for version, script in enumerate(_MIGRATIONS[current:], start=current + 1):
                self._conn.executescript(script)
                self._conn.execute(f"PRAGMA user_version = {version}")

    # -- writes --------------------------------------------------------------------------

    def add(self, new: NewApplication, *, now: datetime) -> Application:
        assert new.status is not None  # always set by NewApplication validation
        stamp = _ts(now)
        with self._tx() as conn:
            cursor = conn.execute(
                """
                INSERT INTO applications
                    (company, role, company_key, role_key, url, source, applied_on, status,
                     follow_up_on, tags, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new.company,
                    new.role,
                    norm_key(new.company),
                    norm_key(new.role),
                    new.url,
                    detect_source(new.url) if new.url else None,
                    _iso(new.applied_on),
                    new.status.value,
                    _iso(new.follow_up_on),
                    json.dumps(new.tags, ensure_ascii=False),
                    stamp,
                    stamp,
                ),
            )
            app_id = cursor.lastrowid
            assert app_id is not None
            conn.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, NULL, ?)",
                (app_id, stamp, new.status.value),
            )
        return self.get(app_id)

    def set_status(
        self, app_id: int, status: Status, *, now: datetime, applied_on: date | None = None
    ) -> Application:
        current = self.get(app_id)
        stamp = _ts(now)
        with self._tx() as conn:
            conn.execute(
                "UPDATE applications SET status = ?, applied_on = COALESCE(?, applied_on),"
                " updated_at = ? WHERE id = ?",
                (status.value, _iso(applied_on), stamp, app_id),
            )
            conn.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, ?, ?)",
                (app_id, stamp, current.status.value, status.value),
            )
        return self.get(app_id)

    def set_follow_up(self, app_id: int, on: date | None, *, now: datetime) -> Application:
        self._update(app_id, "follow_up_on = ?", (_iso(on),), now)
        return self.get(app_id)

    def set_posting_status(
        self, app_id: int, posting_status: PostingStatus, *, checked_on: date, now: datetime
    ) -> Application:
        self._update(
            app_id,
            "posting_status = ?, last_checked = ?",
            (posting_status.value, checked_on.isoformat()),
            now,
        )
        return self.get(app_id)

    def add_note(self, app_id: int, text: str, *, now: datetime) -> Note:
        self.get(app_id)  # raises NotFoundError for unknown ids
        stamp = _ts(now)
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO notes (application_id, created_at, text) VALUES (?, ?, ?)",
                (app_id, stamp, text),
            )
            note_id = cursor.lastrowid
        assert note_id is not None
        return Note(
            id=note_id, application_id=app_id, created_at=datetime.fromisoformat(stamp), text=text
        )

    def _update(self, app_id: int, assignment: str, params: tuple, now: datetime) -> None:
        with self._tx() as conn:
            cursor = conn.execute(
                f"UPDATE applications SET {assignment}, updated_at = ? WHERE id = ?",  # noqa: S608
                (*params, _ts(now), app_id),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"application {app_id} not found")

    # -- reads ---------------------------------------------------------------------------

    def get(self, app_id: int) -> Application:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM applications WHERE id = ?", (app_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"application {app_id} not found")
        return _to_application(row)

    def find_by_company_role(self, company: str, role: str) -> list[Application]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM applications WHERE company_key = ? AND role_key = ? ORDER BY id",
                (norm_key(company), norm_key(role)),
            ).fetchall()
        return [_to_application(row) for row in rows]

    def search(
        self,
        *,
        statuses: Sequence[Status] | None = None,
        company: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        applied_from: date | None = None,
        applied_to: date | None = None,
        follow_up_on_or_before: date | None = None,
        limit: int = 100,
    ) -> list[Application]:
        if statuses is not None and not statuses:
            return []
        clauses: list[str] = []
        params: list[object] = []
        if statuses is not None:
            clauses.append(f"status IN ({_placeholders(len(statuses))})")
            params.extend(s.value for s in statuses)
        if company:
            clauses.append("company_key LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(norm_key(company))}%")
        if tag:
            clauses.append("EXISTS (SELECT 1 FROM json_each(applications.tags) WHERE value = ?)")
            params.append(norm_key(tag))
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
            rows = self._conn.execute(sql, (*params, max(1, limit))).fetchall()
        return [_to_application(row) for row in rows]

    def stale(
        self, statuses: Sequence[Status], *, last_change_on_or_before: datetime
    ) -> list[Application]:
        """Applications in the given statuses whose last status change is at or before a moment."""
        if not statuses:
            return []
        sql = f"""
            SELECT a.* FROM applications a
            WHERE a.status IN ({_placeholders(len(statuses))})
              AND (
                SELECT MAX(h.changed_at) FROM status_history h WHERE h.application_id = a.id
              ) <= ?
            ORDER BY a.applied_on, a.id
        """  # noqa: S608
        with self._lock:
            rows = self._conn.execute(
                sql, (*(s.value for s in statuses), _ts(last_change_on_or_before))
            ).fetchall()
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
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM status_history WHERE application_id = ? ORDER BY id", (app_id,)
            ).fetchall()
        return [
            StatusChange(
                application_id=r["application_id"],
                changed_at=datetime.fromisoformat(r["changed_at"]),
                from_status=Status(r["from_status"]) if r["from_status"] else None,
                to_status=Status(r["to_status"]),
            )
            for r in rows
        ]

    def funnel_counts(self) -> tuple[dict[str, int], int, int]:
        """Return (count per current status, applied total, applications that got a reply)."""
        responded_values = [s.value for s in RESPONDED_STATUSES]
        with self._lock:
            by_status = {
                row["status"]: row["n"]
                for row in self._conn.execute(
                    "SELECT status, COUNT(*) AS n FROM applications GROUP BY status"
                )
            }
            applied = self._conn.execute(
                "SELECT COUNT(*) FROM applications WHERE status != ?", (Status.WISHLIST.value,)
            ).fetchone()[0]
            responded = self._conn.execute(
                "SELECT COUNT(DISTINCT application_id) FROM status_history"
                f" WHERE to_status IN ({_placeholders(len(responded_values))})",  # noqa: S608
                responded_values,
            ).fetchone()[0]
        return by_status, applied, responded
