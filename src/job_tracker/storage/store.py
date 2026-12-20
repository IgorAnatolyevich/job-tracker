"""The database and its repositories, one per table. No ORM, no business rules.

Values arrive decided (keys, source, status): the repositories store and find them, they do
not judge them. Writes that span tables run in one transaction; ``atomic()`` lets a service
make several calls one transaction too.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Self

from .applications import ApplicationRepository
from .database import DEFAULT_BUSY_TIMEOUT, Database
from .history import HistoryRepository
from .interviews import InterviewRepository
from .notes import NoteRepository


class Storage:
    """One database and a repository per table, sharing its connection and transactions."""

    def __init__(
        self, path: str | Path = ":memory:", *, busy_timeout: float = DEFAULT_BUSY_TIMEOUT
    ) -> None:
        self._db = Database(path, busy_timeout=busy_timeout)
        self.history = HistoryRepository(self._db)
        self.applications = ApplicationRepository(self._db, self.history)
        self.notes = NoteRepository(self._db)
        self.interviews = InterviewRepository(self._db)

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
