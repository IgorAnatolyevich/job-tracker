"""Settings from the environment, read once at startup."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from .domain.reminders import DEFAULT_FOLLOW_UP_DAYS


def default_db_path(env: Mapping[str, str] = os.environ) -> Path:
    """JOB_TRACKER_DB, or ~/.job-tracker/tracker.db; ``~`` is expanded."""
    override = env.get("JOB_TRACKER_DB")
    path = Path(override) if override else Path.home() / ".job-tracker" / "tracker.db"
    return path.expanduser()


def follow_up_days_from_env(env: Mapping[str, str] = os.environ) -> int | None:
    """JOB_TRACKER_FOLLOW_UP_DAYS: days until the automatic follow-up; 0 turns it off."""
    raw = env.get("JOB_TRACKER_FOLLOW_UP_DAYS")
    if raw is None or not raw.strip():
        return DEFAULT_FOLLOW_UP_DAYS
    try:
        days = int(raw)
    except ValueError:
        raise SystemExit(
            f"JOB_TRACKER_FOLLOW_UP_DAYS must be a whole number, got {raw!r}"
        ) from None
    if days < 0:
        raise SystemExit("JOB_TRACKER_FOLLOW_UP_DAYS must not be negative")
    return days or None


@dataclass(frozen=True)
class Settings:
    db_path: Path
    follow_up_days: int | None

    @property
    def export_dir(self) -> Path:
        """Exports go next to the database."""
        return self.db_path.parent / "exports"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Self:
        return cls(db_path=default_db_path(env), follow_up_days=follow_up_days_from_env(env))
