"""SQLite persistence. Plain SQL, no ORM: the schema is small and easy to read.

All timestamps are stored as UTC ISO-8601 strings with second precision, so they sort
correctly as text. Callers always pass timezone-aware datetimes.

Concurrency: one connection per Storage, guarded by a re-entrant lock (the MCP SDK calls sync
tools from worker threads). Writes run in ``BEGIN IMMEDIATE`` transactions, which also
serialize them against other processes using the same file, e.g. two MCP clients.
"""

import contextlib
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Self

from .errors import NotFoundError
from .models import (
    Application,
    Interview,
    InterviewKind,
    InterviewOutcome,
    NewApplication,
    Note,
    PostingStatus,
    StatusChange,
    norm_key,
)
from .statuses import Status
from .urls import clean_url, detect_source


def _reclean_urls(conn: sqlite3.Connection) -> None:
    """Store every URL in its current canonical form (query parameters are now sorted)."""
    rows = conn.execute("SELECT id, url FROM applications WHERE url IS NOT NULL").fetchall()
    for app_id, url in rows:
        try:
            cleaned = clean_url(url)
        except ValueError:
            continue  # stored before validation existed: leave it as it is
        if cleaned != url:
            conn.execute("UPDATE applications SET url = ? WHERE id = ?", (cleaned, app_id))


# Each migration is SQL, or a function for changes SQL cannot express.
_MIGRATIONS: tuple[str | Callable[[sqlite3.Connection], None], ...] = (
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
    # 2: applied_on means "was actually sent"; URL lookup; 'ё' folds to 'е' in keys and tags
    """
    CREATE INDEX idx_applications_url ON applications(url);

    UPDATE applications
       SET company_key = replace(company_key, 'ё', 'е'),
           role_key    = replace(role_key, 'ё', 'е'),
           tags        = replace(tags, 'ё', 'е');

    -- wishlist entries that were withdrawn were never sent
    UPDATE applications SET applied_on = NULL
     WHERE status = 'withdrawn'
       AND EXISTS (SELECT 1 FROM status_history h
                    WHERE h.application_id = applications.id
                      AND h.from_status = 'wishlist' AND h.to_status = 'withdrawn');

    -- entries created past the wishlist without a date were sent when they were recorded
    UPDATE applications SET applied_on = substr(created_at, 1, 10)
     WHERE applied_on IS NULL AND status NOT IN ('wishlist', 'withdrawn');
    """,
    # 3: remember whether the follow-up date was planned automatically (existing ones were not)
    """
    ALTER TABLE applications ADD COLUMN follow_up_auto INTEGER NOT NULL DEFAULT 0;
    """,
    # 4: URLs with query parameters in canonical (sorted) order
    _reclean_urls,
    # 5: interviews as events
    """
    CREATE TABLE interviews (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id   INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        scheduled_at     TEXT NOT NULL,
        duration_minutes INTEGER,
        kind             TEXT NOT NULL,
        with_whom        TEXT,
        location         TEXT,
        outcome          TEXT NOT NULL DEFAULT 'scheduled',
        notes            TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL
    );
    CREATE INDEX idx_interviews_application ON interviews(application_id);
    CREATE INDEX idx_interviews_scheduled_at ON interviews(scheduled_at);
    """,
)

SCHEMA_VERSION = len(_MIGRATIONS)


class SchemaTooNewError(RuntimeError):
    """The database was written by a newer version of job-tracker."""


def _create_private(db: Path) -> None:
    """Create the database's folder and file readable by the owner only, if they are new.

    The notes and the list of applications are personal. On POSIX, the default umask would
    leave them readable by every user of the machine. Existing files keep their permissions;
    on Windows the user profile is already private and the modes have no effect.
    """
    if not db.parent.exists():
        db.parent.mkdir(mode=0o700, parents=True)
    if not db.exists():
        with contextlib.suppress(FileExistsError):  # another process created it first
            db.touch(mode=0o600, exist_ok=False)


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
    def __init__(self, path: str | Path = ":memory:", *, busy_timeout: float = 10.0) -> None:
        target = str(path)
        if target != ":memory:":
            resolved = Path(path).expanduser()
            _create_private(resolved)
            target = str(resolved)
        # isolation_level=None: transactions are opened explicitly by atomic().
        self._conn = sqlite3.connect(
            target, timeout=busy_timeout, check_same_thread=False, isolation_level=None
        )
        try:
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._lock = threading.RLock()
            self._depth = 0  # nesting level of atomic() blocks
            if target != ":memory:":
                self._enable_wal()
            self._migrate()
        except BaseException:
            self._conn.close()  # do not leave the file open behind a failed constructor
            raise

    # -- lifecycle -----------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _enable_wal(self) -> None:
        # WAL lets readers in one process work while another process writes. If another
        # connection holds the file the switch fails; keep the current journal mode then.
        with contextlib.suppress(sqlite3.OperationalError):
            self._conn.execute("PRAGMA journal_mode = WAL")

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Run the block as one write transaction.

        The outermost block takes the database write lock up front (``BEGIN IMMEDIATE``), so a
        read-check-write sequence inside it cannot interleave with another thread or process.
        Nested blocks become savepoints: an error caught inside the outer block undoes only
        the nested block's writes.
        """
        with self._lock:
            outermost = self._depth == 0
            savepoint = f"sp{self._depth}"
            self._conn.execute("BEGIN IMMEDIATE" if outermost else f"SAVEPOINT {savepoint}")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outermost:
                    self._conn.execute("ROLLBACK")
                else:
                    self._conn.execute(f"ROLLBACK TO {savepoint}")
                    self._conn.execute(f"RELEASE {savepoint}")
                raise
            self._depth -= 1
            try:
                self._conn.execute("COMMIT" if outermost else f"RELEASE {savepoint}")
            except BaseException:
                if outermost and self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def _user_version(self) -> int:
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    def _migrate(self) -> None:
        with self._lock:
            current = self._user_version()
            if current > SCHEMA_VERSION:
                raise SchemaTooNewError(
                    f"database schema version {current} is newer than this program supports "
                    f"({SCHEMA_VERSION}); upgrade job-tracker"
                )
            for version in range(current + 1, SCHEMA_VERSION + 1):
                # The schema change and the version bump commit together or not at all.
                migration = _MIGRATIONS[version - 1]
                try:
                    if isinstance(migration, str):
                        # executescript commits any open transaction, so the script carries
                        # its own BEGIN and COMMIT.
                        self._conn.executescript(
                            f"BEGIN IMMEDIATE;\n{migration}\n"
                            f"PRAGMA user_version = {version};\nCOMMIT;"
                        )
                    else:
                        self._conn.execute("BEGIN IMMEDIATE")
                        if self._user_version() >= version:
                            self._conn.execute("ROLLBACK")
                            continue  # another process applied it while we waited
                        migration(self._conn)
                        self._conn.execute(f"PRAGMA user_version = {version}")
                        self._conn.execute("COMMIT")
                except sqlite3.Error:
                    if self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                    if self._user_version() >= version:
                        continue  # another process applied this migration first
                    raise

    # -- writes --------------------------------------------------------------------------

    def add(
        self, new: NewApplication, *, now: datetime, follow_up_auto: bool = False
    ) -> Application:
        status = new.resolved_status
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
                    norm_key(new.company),
                    norm_key(new.role),
                    new.url,
                    detect_source(new.url) if new.url else None,
                    _iso(new.applied_on),
                    status.value,
                    _iso(new.follow_up_on),
                    int(follow_up_auto and new.follow_up_on is not None),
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
                (app_id, stamp, status.value),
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

    def find_by_company_role(self, company: str, role: str) -> list[Application]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM applications WHERE company_key = ? AND role_key = ? ORDER BY id",
                (norm_key(company), norm_key(role)),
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
        company: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        applied_from: date | None = None,
        applied_to: date | None = None,
        follow_up_on_or_before: date | None = None,
        limit: int | None = 100,
    ) -> list[Application]:
        """Filtered applications. ``limit=None`` returns every match."""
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

    def split_imported_reply(
        self, app_id: int, *, applied_at: datetime, replied_at: datetime
    ) -> None:
        """Turn the creation entry "-> <reply status>" into "-> applied" plus "applied -> reply".

        For applications imported in a status that already shows a reply: the reply gets the
        moment it really came, so the timing analytics can use it.
        """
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
                (Status.APPLIED.value, _ts(applied_at), first["id"]),
            )
            self._conn.execute(
                "INSERT INTO status_history (application_id, changed_at, from_status, to_status)"
                " VALUES (?, ?, ?, ?)",
                (app_id, _ts(replied_at), Status.APPLIED.value, first["to_status"]),
            )
