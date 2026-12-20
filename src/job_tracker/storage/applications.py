"""Applications. A change of status is recorded in the history in the same transaction."""

import json
import sqlite3
from collections.abc import Collection, Sequence
from datetime import date, datetime

from ..domain.errors import NotFoundError
from ..domain.models import Application, ApplicationDraft, PostingStatus
from ..domain.statuses import Status
from .database import Database
from .history import HistoryRepository
from .sql import Table, Where, like_escape, new_id, stored, to_date, ts

_NEWEST_FIRST = "ORDER BY COALESCE(applied_on, substr(created_at, 1, 10)) DESC, id DESC"


def _to_application(row: sqlite3.Row) -> Application:
    return Application(
        id=row["id"],
        company=row["company"],
        role=row["role"],
        url=row["url"],
        source=row["source"],
        applied_on=to_date(row["applied_on"]),
        status=Status(row["status"]),
        posting_status=PostingStatus(row["posting_status"]),
        last_checked=to_date(row["last_checked"]),
        follow_up_on=to_date(row["follow_up_on"]),
        follow_up_auto=bool(row["follow_up_auto"]),
        tags=json.loads(row["tags"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class ApplicationRepository(Table):
    """The applications table; every status change also goes into the history."""

    def __init__(self, db: Database, history: HistoryRepository) -> None:
        super().__init__(db)
        self._history = history

    # -- writes --------------------------------------------------------------------------

    def add(self, new: ApplicationDraft, *, now: datetime) -> Application:
        stamp = ts(now)
        with self._atomic():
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
                    stored(new.applied_on),
                    stored(new.status),
                    stored(new.follow_up_on),
                    int(new.follow_up_auto and new.follow_up_on is not None),
                    json.dumps(new.tags, ensure_ascii=False),
                    stamp,
                    stamp,
                ),
            )
            app_id = new_id(cursor)
            self._history.record(app_id, None, new.status, at=now)
            return self.get(app_id)

    def set_status(
        self, app_id: int, status: Status, *, now: datetime, applied_on: date | None = None
    ) -> Application:
        with self._atomic():
            current = self.get(app_id)
            self._update(
                app_id,
                "status = ?, applied_on = COALESCE(?, applied_on)",
                (status, applied_on),
                now,
            )
            self._history.record(app_id, current.status, status, at=now)
            return self.get(app_id)

    def undo_last_change(self, app_id: int, *, clear_applied_on: bool, now: datetime) -> None:
        """Remove the latest status change and put the application back in its old status.

        The caller decides whether undoing is allowed.
        """
        with self._atomic():
            undone = self._history.remove_latest(app_id)  # never the creation entry
            self._update(
                app_id,
                "status = ?, applied_on = CASE WHEN ? THEN NULL ELSE applied_on END",
                (undone.from_status, int(clear_applied_on)),
                now,
            )

    def set_follow_up(
        self, app_id: int, on: date | None, *, now: datetime, auto: bool = False
    ) -> Application:
        """Set or clear the follow-up date. ``auto`` marks a date planned by the program."""
        return self._update(
            app_id,
            "follow_up_on = ?, follow_up_auto = ?",
            (on, int(auto and on is not None)),
            now,
        )

    def set_posting_status(
        self, app_id: int, posting_status: PostingStatus, *, checked_on: date, now: datetime
    ) -> Application:
        return self._update(
            app_id, "posting_status = ?, last_checked = ?", (posting_status, checked_on), now
        )

    def _update(
        self, app_id: int, assignment: str, params: tuple[object, ...], now: datetime
    ) -> Application:
        values = [stored(p) for p in params]
        with self._atomic():
            cursor = self._conn.execute(
                f"UPDATE applications SET {assignment}, updated_at = ? WHERE id = ?",  # noqa: S608
                (*values, ts(now), app_id),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"application {app_id} not found")
            return self.get(app_id)

    # -- reads ---------------------------------------------------------------------------

    def get(self, app_id: int) -> Application:
        rows = self._rows("SELECT * FROM applications WHERE id = ?", (app_id,))
        if not rows:
            raise NotFoundError(f"application {app_id} not found")
        return _to_application(rows[0])

    def by_ids(self, ids: Collection[int]) -> dict[int, Application]:
        """The applications with these ids, by id; unknown ids are left out."""
        if not ids:
            return {}
        where = Where()
        where.one_of("id", sorted(set(ids)))
        return {app.id: app for app in self._select(str(where), where.params)}

    def find_by_keys(self, company_key: str, role_key: str) -> list[Application]:
        """Applications stored with exactly these company and role keys."""
        return self._select(
            "WHERE company_key = ? AND role_key = ? ORDER BY id", (company_key, role_key)
        )

    def find_by_url(self, url: str) -> list[Application]:
        """Applications with exactly this (already cleaned) URL."""
        return self._select("WHERE url = ? ORDER BY id", (url,))

    def search(
        self,
        *,
        statuses: Sequence[Status] | None = None,
        company_key_contains: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        limit: int | None = None,
    ) -> list[Application]:
        """Filtered applications, newest first; ``limit=None`` returns every match.

        ``company_key_contains`` and ``tag`` are compared with the stored keys and tags as
        they are: normalize them first.
        """
        where = Where()
        if statuses is not None:
            if not statuses:
                return []
            where.one_of("status", [s.value for s in statuses])
        if company_key_contains:
            where.add("company_key LIKE ? ESCAPE '\\'", f"%{like_escape(company_key_contains)}%")
        if tag:
            where.add("EXISTS (SELECT 1 FROM json_each(applications.tags) WHERE value = ?)", tag)
        if posting_status:
            where.add("posting_status = ?", posting_status.value)
        return self._select(
            f"{where} {_NEWEST_FIRST} LIMIT ?", (*where.params, -1 if limit is None else limit)
        )

    def count(self, status: Status) -> int:
        """How many applications are in this status."""
        rows = self._rows("SELECT COUNT(*) FROM applications WHERE status = ?", (status.value,))
        return int(rows[0][0])

    def follow_ups_until(self, day: date, *, statuses: Sequence[Status]) -> list[Application]:
        """Applications in these statuses with a follow-up date on or before ``day``, by date."""
        where = Where()
        where.one_of("status", [s.value for s in statuses])
        where.add("follow_up_on IS NOT NULL AND follow_up_on <= ?", day.isoformat())
        return self._select(f"{where} ORDER BY follow_up_on, id", where.params)

    def _select(self, rest: str, params: Sequence[object]) -> list[Application]:
        rows = self._rows(f"SELECT * FROM applications {rest}", list(params))  # noqa: S608
        return [_to_application(row) for row in rows]
