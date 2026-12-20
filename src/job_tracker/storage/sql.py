"""What the repositories share: value conversions and building WHERE clauses.

All timestamps are stored as UTC ISO-8601 strings with second precision, so they sort
correctly as text. Callers always pass timezone-aware datetimes.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from enum import Enum

from ..domain.errors import NotFoundError
from .database import Database


def ts(moment: datetime) -> str:
    """A moment as stored: UTC, whole seconds."""
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return moment.astimezone(UTC).replace(microsecond=0).isoformat()


def stored(value: object) -> object:
    """A value as a column holds it: moments as UTC text, dates as ISO text, enums by value."""
    if isinstance(value, datetime):
        return ts(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


def to_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def like_escape(text: str) -> str:
    """Text to match literally inside a LIKE pattern with ESCAPE '\\'."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def new_id(cursor: sqlite3.Cursor) -> int:
    """The id of the row an INSERT just created."""
    if cursor.lastrowid is None:
        raise RuntimeError("SQLite did not return the new row id")
    return cursor.lastrowid


class Where:
    """A WHERE clause built one filter at a time; values always go in as parameters."""

    def __init__(self) -> None:
        self._clauses: list[str] = []
        self.params: list[object] = []

    def add(self, clause: str, *params: object) -> None:
        self._clauses.append(clause)
        self.params.extend(params)

    def one_of(self, column: str, values: list[str]) -> None:
        self.add(f"{column} IN ({','.join('?' * len(values))})", *values)

    def __str__(self) -> str:
        return f"WHERE {' AND '.join(self._clauses)}" if self._clauses else ""


class Table:
    """A repository over one table of the shared database."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._conn = db.conn
        self._lock = db.lock

    @contextmanager
    def _atomic(self) -> Iterator[None]:
        with self._db.atomic():
            yield

    def _rows(self, sql: str, params: tuple[object, ...] | list[object] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _require_application(self, app_id: int) -> None:
        """Raise NotFoundError for an unknown application id."""
        if not self._rows("SELECT 1 FROM applications WHERE id = ?", (app_id,)):
            raise NotFoundError(f"application {app_id} not found")
