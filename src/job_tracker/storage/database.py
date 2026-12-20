"""The SQLite connection: opening the file, transactions, migrations.

Concurrency: one connection per Database, guarded by a re-entrant lock (the MCP SDK calls sync
tools from worker threads). Writes run in ``BEGIN IMMEDIATE`` transactions, which also
serialize them against other processes using the same file, e.g. two MCP clients.
"""

import contextlib
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from . import migrations

# Seconds to wait for another connection's write lock before giving up.
DEFAULT_BUSY_TIMEOUT = 10.0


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


class Database:
    def __init__(
        self, path: str | Path = ":memory:", *, busy_timeout: float = DEFAULT_BUSY_TIMEOUT
    ) -> None:
        target = str(path)
        if target != ":memory:":
            resolved = Path(path).expanduser()
            _create_private(resolved)
            target = str(resolved)
        # isolation_level=None: transactions are opened explicitly by atomic().
        self.conn = sqlite3.connect(
            target, timeout=busy_timeout, check_same_thread=False, isolation_level=None
        )
        try:
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.lock = threading.RLock()
            self._depth = 0  # nesting level of atomic() blocks
            if target != ":memory:":
                self._enable_wal()
            self._migrate()
        except BaseException:
            self.conn.close()  # do not leave the file open behind a failed constructor
            raise

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def _enable_wal(self) -> None:
        # WAL lets readers in one process work while another process writes. If another
        # connection holds the file the switch fails; keep the current journal mode then.
        with contextlib.suppress(sqlite3.OperationalError):
            self.conn.execute("PRAGMA journal_mode = WAL")

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Run the block as one write transaction.

        The outermost block takes the database write lock up front (``BEGIN IMMEDIATE``), so a
        read-check-write sequence inside it cannot interleave with another thread or process.
        Nested blocks become savepoints: an error caught inside the outer block undoes only
        the nested block's writes.
        """
        with self.lock:
            outermost = self._depth == 0
            savepoint = f"sp{self._depth}"
            self.conn.execute("BEGIN IMMEDIATE" if outermost else f"SAVEPOINT {savepoint}")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outermost:
                    self.conn.execute("ROLLBACK")
                else:
                    self.conn.execute(f"ROLLBACK TO {savepoint}")
                    self.conn.execute(f"RELEASE {savepoint}")
                raise
            self._depth -= 1
            try:
                self.conn.execute("COMMIT" if outermost else f"RELEASE {savepoint}")
            except BaseException:
                if outermost and self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise

    def _user_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def _migrate(self) -> None:
        steps = migrations.MIGRATIONS
        latest = len(steps)
        with self.lock:
            current = self._user_version()
            if current > latest:
                raise SchemaTooNewError(
                    f"database schema version {current} is newer than this program supports "
                    f"({latest}); upgrade job-tracker"
                )
            for version in range(current + 1, latest + 1):
                # The schema change and the version bump commit together or not at all.
                migration = steps[version - 1]
                try:
                    if isinstance(migration, str):
                        # executescript commits any open transaction, so the script carries
                        # its own BEGIN and COMMIT.
                        self.conn.executescript(
                            f"BEGIN IMMEDIATE;\n{migration}\n"
                            f"PRAGMA user_version = {version};\nCOMMIT;"
                        )
                    else:
                        self.conn.execute("BEGIN IMMEDIATE")
                        if self._user_version() >= version:
                            self.conn.execute("ROLLBACK")
                            continue  # another process applied it while we waited
                        migration(self.conn)
                        self.conn.execute(f"PRAGMA user_version = {version}")
                        self.conn.execute("COMMIT")
                except sqlite3.Error:
                    if self.conn.in_transaction:
                        self.conn.execute("ROLLBACK")
                    if self._user_version() >= version:
                        continue  # another process applied this migration first
                    raise
