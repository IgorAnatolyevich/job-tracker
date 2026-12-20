"""The status history: every change of status, in the order it happened."""

import sqlite3
from datetime import datetime

from ..domain.errors import NotFoundError
from ..domain.models import StatusChange
from ..domain.statuses import Status
from .sql import Table, stored, ts

_INSERT = (
    "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
    " VALUES (?, ?, ?, ?)"
)


def _to_status_change(row: sqlite3.Row) -> StatusChange:
    return StatusChange(
        application_id=row["application_id"],
        changed_at=datetime.fromisoformat(row["changed_at"]),
        from_status=Status(row["from_status"]) if row["from_status"] else None,
        to_status=Status(row["to_status"]),
    )


class HistoryRepository(Table):
    """The status_history table: written by the applications, read by the rules."""

    def record(
        self, app_id: int, from_status: Status | None, to_status: Status, *, at: datetime
    ) -> None:
        """Add a change; ``from_status`` is None for the status an application was added with."""
        with self._atomic():
            self._conn.execute(
                _INSERT,
                (app_id, ts(at), stored(from_status), stored(to_status)),
            )

    def remove_latest(self, app_id: int) -> StatusChange:
        """Delete the latest change and return it. The creation entry cannot be removed."""
        with self._atomic():
            rows = self._rows(
                "SELECT * FROM status_history WHERE application_id = ?"
                " ORDER BY changed_at DESC, id DESC LIMIT 1",
                (app_id,),
            )
            if not rows:
                raise NotFoundError(f"application {app_id} not found")
            change = _to_status_change(rows[0])
            if change.from_status is None:
                raise ValueError("the creation entry cannot be undone")
            self._conn.execute("DELETE FROM status_history WHERE id = ?", (rows[0]["id"],))
            return change

    def split_first_change(
        self, app_id: int, *, first_status: Status, first_at: datetime, second_at: datetime
    ) -> None:
        """Split the creation entry "-> X" into "-> first_status" at ``first_at`` plus
        "first_status -> X" at ``second_at``. The caller decides when that is right."""
        with self._atomic():
            rows = self._rows(
                "SELECT id, to_status FROM status_history WHERE application_id = ?"
                " ORDER BY changed_at, id LIMIT 1",
                (app_id,),
            )
            if not rows:
                raise NotFoundError(f"application {app_id} not found")
            first = rows[0]
            self._conn.execute(
                "UPDATE status_history SET to_status = ?, changed_at = ? WHERE id = ?",
                (stored(first_status), ts(first_at), first["id"]),
            )
            self._conn.execute(
                _INSERT, (app_id, ts(second_at), stored(first_status), first["to_status"])
            )

    def of(self, app_id: int) -> list[StatusChange]:
        """Status changes of one application in the order they happened."""
        rows = self._rows(
            "SELECT * FROM status_history WHERE application_id = ? ORDER BY changed_at, id",
            (app_id,),
        )
        return [_to_status_change(r) for r in rows]

    def all(self) -> list[StatusChange]:
        """Every status change of every application, in order per application."""
        rows = self._rows("SELECT * FROM status_history ORDER BY application_id, changed_at, id")
        return [_to_status_change(r) for r in rows]
