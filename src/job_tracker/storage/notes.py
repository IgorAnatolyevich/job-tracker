"""Free-text notes on applications."""

from datetime import datetime

from ..domain.models import Note
from .sql import Table, new_id, ts


class NoteRepository(Table):
    """The notes table."""

    def add(self, app_id: int, text: str, *, now: datetime) -> Note:
        stamp = ts(now)
        with self._atomic():
            self._require_application(app_id)
            cursor = self._conn.execute(
                "INSERT INTO notes (application_id, created_at, text) VALUES (?, ?, ?)",
                (app_id, stamp, text),
            )
        created_at = datetime.fromisoformat(stamp)
        return Note(id=new_id(cursor), application_id=app_id, created_at=created_at, text=text)

    def of(self, app_id: int) -> list[Note]:
        rows = self._rows("SELECT * FROM notes WHERE application_id = ? ORDER BY id", (app_id,))
        return [
            Note(
                id=r["id"],
                application_id=r["application_id"],
                created_at=datetime.fromisoformat(r["created_at"]),
                text=r["text"],
            )
            for r in rows
        ]
